"""Switch published services over a retained formal minute journal."""

from contextlib import nullcontext
from dataclasses import replace
from datetime import date, datetime, timedelta
from hashlib import sha256
import json
import os
from pathlib import Path
from time import monotonic, sleep
from urllib.request import urlopen

from alembic.script import ScriptDirectory
from sqlalchemy import text

from app.market_data.canonical_publication import before_daily_publication
from app.market_data.catalog import MarketCatalog
from app.market_data.contract_preparation_runtime import verify_live_preparation_handoff
from app.market_data.day_preparation import catalog_day_fingerprint, catalog_day_ready
from app.market_data.live_market import RedisLiveStore
from app.market_data.market_data_service import MarketDataError, MarketDataService
from app.market_data.market_phase import MarketPhase, MarketPhaseResolver
from app.market_data.market_archive import current_retained_receipt, formal_archive_root, verified_retained_cleanup
from app.market_data.market_foundation_scope import formal_minute_initial_day, require_formal_minute_binding
from app.market_data.observation_stream import ObservationStream
from app.market_data.operational_universe import load_operational_products
from app.market_data.product_retirement import (
    load_retired_products, predecessor_44_market_scope, predecessor_51_market_scope,
)
from app.market_data.session_clock import SHANGHAI
from app.market_data.storage import CanonicalMonthlyStore
from app.runtime_bindings import BindingRegistry
from app.market_release_identity import MARKET_SERVICES, market_release_version
from app.runtime_cohort import CALENDARS, continuous_services, registry, require
from app.runtime_deployment import (
    _backtest_path_fingerprint, _formal_backtest_path, _quiet_backtest_port, owner_process_matches,
)
from app.runtime_handover import _read, _write, owner_lock_available, read_service_state, request_drain
from app.runtime_identity import launchd_environments, read_launchd_service
from app.runtime_market_cohort_host import _bound_operational_products, _redis
from app.runtime_market_direct_start import (
    MINUTE_RETIREMENT, MINUTE_SAME_SCOPE_RELEASE, MarketDirectStartHost, _target_bindings,
)
from app.runtime_market_source_handover import _consumers, redis_instance
from app.reference_trading.recovery_campaign import digest

_JOURNAL = "MINUTE_RETIREMENT_JOURNAL_UNPROVEN"
_SCOPE = "MINUTE_RETIREMENT_PREDECESSOR_UNPROVEN"
_OWNER = "MINUTE_RETIREMENT_OWNER_UNPROVEN"
_WINDOW = "MINUTE_RELEASE_QUIET_WINDOW_UNPROVEN"


def _proof(stream, day, consumers):
    require(_consumers(stream) == consumers, _JOURNAL)
    tail = stream.tail(day)
    require(tail != "0-0" and all(
        stream.registered_day(name) == day and stream.cursor(name, day) == tail for name in consumers
    ), _JOURNAL)
    keys = [stream.key(day), stream.identity_key(day),
            *(stream.cursor_key(name, day) for name in consumers)]
    payloads = [stream.redis.dump(key) for key in keys]
    require(all(isinstance(value, bytes) for value in payloads)
            and stream.redis.xlen(keys[0]) == stream.redis.hlen(keys[1])
            and stream.tail(day) == tail
            and all(stream.cursor(name, day) == tail for name in consumers), _JOURNAL)
    return {"tail": tail, "keys": {key: sha256(value).hexdigest() for key, value in zip(keys, payloads, strict=True)}}


def _target_empty(client, day):
    source = ObservationStream(client, kind="source")
    completed = ObservationStream(client, kind="completed")
    require(not client.exists(source.key(day), source.identity_key(day), source.cursor_key("live", day),
                              completed.key(day), completed.identity_key(day))
            and RedisLiveStore(client).cleanup_readback(day) == {"remaining_bar_keys": 0, "subscription_present": False},
            "MINUTE_RETIREMENT_TARGET_DAY_OCCUPIED")


def _matches_archive(state, authority):
    proof = state.get("proof", {}).get("closed_cleaned") or {}
    retained = authority["retained_minute"]
    return (proof.get("status") == "CLOSED_CLEANED" and proof.get("cleanup_verified") is True
            and proof.get("trading_day") == authority["prior_day"]
            and proof.get("source_commit") == retained["archive_commit"]
            and proof.get("source_cursor") == retained["streams"]["source"]["tail"])


class RetainedMinuteStartHost(MarketDirectStartHost):
    def __init__(self, *, plan=None, same_scope=False, after_archive=False, before_archive=False):
        super().__init__()
        self.plan = plan
        self.same_scope = same_scope
        self.after_archive = after_archive if plan is None else plan["authority"].get("after_archive", False)
        self.before_archive = before_archive if plan is None else plan["authority"].get("before_archive", False)
        require(type(self.after_archive) is bool and (not self.after_archive or same_scope), _WINDOW)
        require(type(self.before_archive) is bool and
                (not self.before_archive or (same_scope and not self.after_archive)), _WINDOW)
        if plan is not None and same_scope:
            prior = date.fromisoformat(plan["authority"]["prior_day"])
            day = date.fromisoformat(plan["day"])
            require(prior < day if self.after_archive else prior == day, _WINDOW)

    def may_relabel_predecessor(self, name):
        return name in {"market-feed", "live"} or super().may_relabel_predecessor(name)

    def retained_minute_bindings(self, previous, root, tag, commit, contracts, component):
        self._archive_owner(previous)
        new = _target_bindings(previous, root, tag, commit, contracts)
        require({name: row.enabled for name, row in new.services.items()}
                == {name: row.enabled for name, row in previous.services.items()}, _SCOPE)
        market_tag, market_commit = component
        version = market_release_version(market_tag)
        drift = "MINUTE_RELEASE_COMPONENT_DRIFT"
        require(version is not None, drift)
        inherited = market_commit != commit
        if inherited:
            from app.runtime_market_environment import inherited_market_source
            require(self.same_scope and inherited_market_source(root, market_tag, market_commit), drift)
        else:
            self.verify_release(root, market_tag, commit)
        if self.same_scope:
            old_version = market_release_version(previous.services["after-market"].tag)
            if old_version is None:
                from app.runtime_market_cohort_host import _candidate_market_component
                old_tag, _ = _candidate_market_component(Path(previous.services["after-market"].root))
                old_version = market_release_version(old_tag)
            require(old_version is not None and (version == old_version if inherited else version > old_version), drift)
        require(self.contracts(root) == contracts, "MINUTE_RETIREMENT_COMPONENT_DRIFT")
        from app.runtime_market_environment import uses_market_environment, verify_market_environments

        require(uses_market_environment(root, "market-feed"), "MARKET_RELEASE_ENVIRONMENT_UNPROVEN")
        result = BindingRegistry(1, {
            name: replace(binding, tag=market_tag)
            if name in MARKET_SERVICES and not inherited else binding for name, binding in new.services.items()
        })
        verify_market_environments(result.services.values())
        return result

    def _archive_owner(self, bindings):
        require(bindings is not None, _SCOPE)
        products = _bound_operational_products(bindings)
        require(products in self._allowed_predecessors(), _SCOPE)
        market = bindings.services["after-market"]
        require(market.enabled and all(
            bindings.services[name].enabled and
            (bindings.services[name].root, bindings.services[name].tag, bindings.services[name].commit,
             bindings.services[name].generation) == (market.root, market.tag, market.commit, market.generation)
            for name in MARKET_SERVICES),
            _SCOPE)
        self.verify_release(Path(market.root), market.tag, market.commit)
        return market.commit, products

    def _allowed_predecessors(self):
        products = load_operational_products()
        require(len(products) == 43, _SCOPE)
        if self.same_scope:
            return (products,)
        return predecessor_44_market_scope(products), predecessor_51_market_scope(products)

    def _quiet_authority(self, settings, root, day):
        now = self.now()
        civil = now.astimezone(SHANGHAI).date()
        between_sessions = civil < day and self.same_scope and not (self.before_archive or self.after_archive)
        require(civil == day or between_sessions, _WINDOW)
        night_closed = False
        products = load_operational_products()
        phases, subscriptions, windows, next_starts = {}, {}, {}, []
        next_sessions = {}
        if self.before_archive:
            require(before_daily_publication(day, now + timedelta(seconds=660)), _WINDOW)
        with self._catalog_session(settings) as (session, canonical):
            installed = session.scalars(text("SELECT version_num FROM alembic_version")).all()
            heads = ScriptDirectory(str(root / "services/quant-api/alembic")).get_heads()
            require(len(heads) == 1 and installed == heads, "MARKET_DIRECT_START_SCHEMA_UNPROVEN")
            require(catalog_day_ready(session, products, day), "MINUTE_RELEASE_RANK1_UNPROVEN")
            resolver = MarketPhaseResolver(session)
            market = MarketDataService(MarketCatalog(session, canonical), CanonicalMonthlyStore(canonical))
            for product in products:
                phase = resolver.resolve(product, now)
                sessions = market.session_windows(symbol=product, trading_day=day)
                require(phase.phase in {MarketPhase.CLOSED, MarketPhase.BREAK} and phase.current_session is None
                        and phase.trading_day == (None if between_sessions else day) and phase.next_session_start is not None
                        and phase.next_session_start > now + timedelta(seconds=660)
                        and not any(window.end <= now < window.end + timedelta(seconds=60) for window in sessions),
                        _WINDOW)
                if between_sessions:
                    # A non-trading civil date has no trading_day. Keep the registered
                    # journal only across its own completed night and first day session.
                    prior = market.previous_trading_day(product, day)
                    start = phase.next_session_start
                    require(phase.phase is MarketPhase.CLOSED and prior < civil
                            and start.astimezone(SHANGHAI).date() == day
                            and start == min((w.start for w in sessions if w.start > now), default=None), _WINDOW)
                    opening = resolver.resolve(product, start)
                    require(opening.phase is MarketPhase.TRADING and opening.trading_day == day
                            and opening.current_session is not None and opening.current_session.start == start, _WINDOW)
                    past = [w for w in sessions if w.start <= now]
                    if past:
                        require(all(w.start.astimezone(SHANGHAI).date() == prior
                                    and w.end + timedelta(seconds=60) <= now for w in past)
                                and resolver.completed_observation_trading_day(product, now) == day, _WINDOW)
                        night_closed = True
                elif self.before_archive:
                    # The registered day's physical contracts remain authoritative.
                    # Prove the next boundary from Session, without selecting its contracts.
                    require(phase.phase is MarketPhase.CLOSED and sessions
                            and max(w.end for w in sessions) + timedelta(seconds=60) <= now
                            and resolver.completed_observation_trading_day(product, now) == day, _WINDOW)
                    opening = resolver.resolve(product, phase.next_session_start)
                    require(opening.phase is MarketPhase.TRADING and opening.trading_day is not None
                            and opening.trading_day > day and opening.current_session is not None
                            and opening.current_session.start == phase.next_session_start, _WINDOW)
                    next_sessions[product] = [opening.trading_day.isoformat(), phase.next_session_start.isoformat()]
                else:
                    require(phase.next_session_start in {window.start for window in sessions}, _WINDOW)
                phases[product] = {"phase": phase.phase.value}
                subscriptions[product] = market.dominant_segment_for_day(product, day).contract
                windows[product] = [[window.start.isoformat(), window.end.isoformat()] for window in sessions]
                next_starts.append(phase.next_session_start)
            catalog = catalog_day_fingerprint(session, products, day)
        require(not between_sessions or night_closed, _WINDOW)
        if self.before_archive:
            require(len({row[0] for row in next_sessions.values()}) == 1, _WINDOW)
        next_start = min(next_starts).isoformat()
        return {"prior_day": day.isoformat(), "subscriptions": subscriptions, "phases": phases,
                "sessions_sha256": digest(windows), "catalog_sha256": catalog, "mode": "closed_idle",
                "first_session": next_start, "window_end": next_start,
                **({"before_archive": True, "next_sessions": next_sessions} if self.before_archive else {})}

    def _retained_scope_release(self, settings, day, commit, products, subscriptions):
        database, canonical = self._storage(settings)
        with _redis(settings["REDIS_URL"]) as client:
            binding = require_formal_minute_binding(client, database, canonical)
            instance = redis_instance(client)
            initial = formal_minute_initial_day(client)
            require(initial is not None and initial <= day and set(subscriptions) == set(products)
                    and RedisLiveStore(client).subscriptions(day) == subscriptions, _JOURNAL)
            snapshot = client.dump(RedisLiveStore._subscription_key(day))
            require(isinstance(snapshot, bytes), _JOURNAL)
            streams = {kind: _proof(ObservationStream(client, kind=kind), day, consumers)
                       for kind, consumers in (("source", ("live",)), ("completed", ()))}
            require(redis_instance(client) == instance
                    and client.dump(RedisLiveStore._subscription_key(day)) == snapshot, _JOURNAL)
        return {"instance": instance, "binding": binding, "initial_day": initial.isoformat(),
                "archive_commit": commit, "products": list(products), "streams": streams,
                "subscriptions_sha256": sha256(snapshot).hexdigest()}

    def _retained(self, settings, day, archive_commit, products, *, target_day=None):
        database, canonical = self._storage(settings)
        archive_root = formal_archive_root()
        require(products in self._allowed_predecessors(), _SCOPE)
        with _redis(settings["REDIS_URL"]) as client:
            binding = require_formal_minute_binding(client, database, canonical)
            instance = redis_instance(client)
            initial = formal_minute_initial_day(client)
            require(initial is not None and initial <= day, _JOURNAL)
            if target_day is not None:
                _target_empty(client, target_day)
            now = self.now()
            receipt = current_retained_receipt(archive_root, now=now)
            cleanup = verified_retained_cleanup(RedisLiveStore(client), archive_root, day=day, products=products, now=now)
            require(receipt is not None and receipt.trading_day == day and set(receipt.revisions) == set(products)
                    and cleanup is not None and cleanup["code_commit"] == archive_commit
                    and cleanup["canonical_readback"] == receipt.revisions and cleanup["rank1_matches_snapshot"] is True,
                    "MINUTE_RETIREMENT_ARCHIVE_UNPROVEN")
            streams = {kind: _proof(ObservationStream(client, kind=kind), day, consumers)
                       for kind, consumers in (("source", ("live",)), ("completed", ()))}
            require(redis_instance(client) == instance, _JOURNAL)
        return {"instance": instance, "binding": binding, "initial_day": initial.isoformat(),
                "archive": receipt.identity, "archive_commit": archive_commit,
                "products": list(products), "streams": streams}

    def _preopen_authority(self, settings, root, day):
        pending = ("MINUTE_RELEASE_NEXT_DAY_RANK1_PENDING" if self.same_scope
                   else "MINUTE_RETIREMENT_NEXT_DAY_RANK1_PENDING")
        try:
            authority = super().authority(settings, root, day)
        except MarketDataError as error:
            if error.code != "MAIN_CONTRACT_MAP_MISSING":
                raise
            from app.runtime_cohort_errors import CohortError

            raise CohortError(pending) from None
        with self._catalog_session(settings) as (session, canonical):
            products = load_operational_products()
            require(catalog_day_ready(session, products, day), pending)
            authority["catalog_sha256"] = catalog_day_fingerprint(session, products, day)
            if self.after_archive:
                prior = date.fromisoformat(authority["prior_day"])
                market = MarketDataService(MarketCatalog(session, canonical), CanonicalMonthlyStore(canonical))
                now = self.now()
                resolver = MarketPhaseResolver(session)
                for product in products:
                    # The cold-start cleanup reader must accept the registered day too.
                    phase = resolver.resolve(product, now)
                    require(phase.phase is MarketPhase.CLOSED and phase.trading_day in {None, prior}, _WINDOW)
                    windows = market.session_windows(symbol=product, trading_day=prior)
                    require(windows and max(w.end for w in windows) + timedelta(seconds=60) <= now, _WINDOW)
                require(datetime.fromisoformat(authority["first_session"]) > now + timedelta(seconds=660), _WINDOW)
                authority["after_archive"] = True
        return authority

    def authority(self, settings, root, day):
        intraday = self.same_scope and not self.after_archive
        authority = (self._quiet_authority if intraday else self._preopen_authority)(settings, root, day)
        if self.plan is None:
            commit, products = self._archive_owner(self.bindings())
        else:
            retained = self.plan["authority"]["retained_minute"]
            commit, products = retained["archive_commit"], tuple(retained["products"])
        if intraday:
            if self.before_archive:
                # Do not admit an already published or cleaned day as pre-archive.
                receipt = current_retained_receipt(formal_archive_root(), now=self.now())
                require(receipt is None or receipt.trading_day < day, _WINDOW)
            proof = self._retained_scope_release(settings, day, commit, products, authority["subscriptions"])
        else:
            prior_day = date.fromisoformat(authority["prior_day"])
            proof = self._retained(settings, prior_day, commit, products, target_day=day)
        if self.same_scope:
            authority["preparation_sha256"] = verify_live_preparation_handoff(root, formal_minute=True)
        return {**authority, "scope_change": MINUTE_SAME_SCOPE_RELEASE if self.same_scope else MINUTE_RETIREMENT,
                "retained_minute": proof}

    def target_instance(self, settings, authority):
        return authority["retained_minute"]["instance"]

    def _check_retained(self, plan, settings):
        authority = plan["authority"]
        retained = authority["retained_minute"]
        if self.same_scope and not self.after_archive:
            require(retained == self._retained_scope_release(settings, date.fromisoformat(plan["day"]),
                    retained["archive_commit"], tuple(retained["products"]), authority["subscriptions"]), _JOURNAL)
            return
        require(retained == self._retained(settings, date.fromisoformat(authority["prior_day"]),
                                           retained["archive_commit"], tuple(retained["products"]),
                                           target_day=date.fromisoformat(plan["day"])), _JOURNAL)

    def check_predecessor_quiescent(self, old, plan, settings, attempt):
        commit, products = self._archive_owner(old)
        retained = plan["authority"]["retained_minute"]
        require(commit == retained["archive_commit"] and list(products) == retained["products"], _SCOPE)
        self._check_retained(plan, settings)
        api = old.services["api"]
        self._backtest_path(api, read_service_state("api", runtime_dir=self.directory) or {})
        for name in CALENDARS:
            binding = old.services[name]
            if plan["predecessor_installation"][name]["loaded"]:
                output = read_launchd_service(binding.label, root=Path(binding.root))
                require(output is not None, _OWNER)
                self._assert_old_job_idle(binding, output)
        for name in MARKET_SERVICES:
            binding = old.services[name]
            if plan["predecessor_installation"][name]["loaded"]:
                output = read_launchd_service(binding.label, root=Path(binding.root))
                require(output is not None and any(
                    env.get("GUIYI_RUNTIME_ENV") == str(self.target_config)
                    for env in launchd_environments(output)
                ), _OWNER)
        phases = plan["authority"]["phases"] if self.same_scope else None
        self._prove_feed_closed(old.services["market-feed"], settings, products, phases=phases,
                                archive=plan["authority"] if self.after_archive else None)
        if self.after_archive:
            live = old.services["live"]
            deadline = min(self.deadline, monotonic() + 10)
            while monotonic() < deadline:
                state = read_service_state("live", runtime_dir=self.directory) or {}
                if (state.get("generation") == live.generation and state.get("phase") == "active"
                        and state.get("ready") is True and owner_process_matches(state, live)
                        and 0 <= (self.now() - datetime.fromisoformat(state["at"])).total_seconds() <= 30
                        and _matches_archive(state, plan["authority"])):
                    break
                sleep(0.2)
            else:
                require(False, "MINUTE_RELEASE_PREDECESSOR_LIVE_UNPROVEN")
        new = registry(plan["new"])
        if self.same_scope:
            self._check_admission_restore_window(old, plan)
        self._prove_staged_warmup(new.services["api"], settings,
                                  plan["authority"]["retained_minute"]["binding"], direct=True)

    def _prove_feed_closed(self, feed, settings, previous, *, phases=None, archive=None):
        now = self.now()
        if phases is None:
            phases = {product: {"phase": "CLOSED"} for product in previous}
        with self._catalog_session(settings) as (session, _):
            resolver = MarketPhaseResolver(session)
            require(all(resolver.resolve(product, now).phase.value == phases[product]["phase"] for product in previous),
                    "MINUTE_RETIREMENT_PREDECESSOR_SESSION_OPEN")
        window = {"mode": "closed_idle", "phases": phases}
        deadline = monotonic() + 5
        with _redis(settings["REDIS_URL"]) as client:
            while monotonic() < deadline:
                state = read_service_state("market-feed", runtime_dir=self.directory) or {}
                if (state.get("generation") == feed.generation and owner_process_matches(state, feed)
                        and (archive is None or _matches_archive(state, archive))
                        and self._feed_closed_healthy(feed, state, window, redis=client)):
                    return
                sleep(0.2)
        require(False, "MINUTE_RETIREMENT_PREDECESSOR_FEED_UNPROVEN")

    @staticmethod
    def _backtest_path(binding, state):
        path = _formal_backtest_path(binding, for_bundle_update=True)
        require(path is not None and state.get("proof", {}).get("backtest_store_path_sha256")
                == _backtest_path_fingerprint(path), "WORKSTATION_BACKTEST_STORE_UNPROVEN")
        return path

    def prepare_retained_scope(self, old, plan, settings, attempt, *, before_drain=None):
        retained = plan["authority"]["retained_minute"]
        require(self._archive_owner(old) == (retained["archive_commit"], tuple(retained["products"])), _SCOPE)
        self._check_retained(plan, settings)
        if self.before_archive:
            from app.runtime_scheduled import ScheduledBackend

            # Check under the maintenance guards, before recording a drain or
            # parking any service. Stage verifies again before copying history.
            ScheduledBackend().preserve_after_market(
                old.services["after-market"], registry(plan["new"]).services["after-market"],
                check_only=True, unpublished_day=plan["day"])
        drains_path = attempt / "scope-drains.json"
        exits_path = attempt / "scope-exits.json"
        drains, exits = _read(drains_path) or {}, _read(exits_path) or {}
        if before_drain is not None:
            before_drain()
        for name in continuous_services(old):
            binding = old.services[name]
            if not binding.enabled:
                continue
            pid = plan["predecessor_installation"][name]["loaded_pid"]
            require(pid is not None and int(pid) > 1, _OWNER)
            if name in exits:
                require(exits[name] == int(pid), _OWNER)
                self._await_old_absent(binding, int(pid), deadline=min(self.deadline, monotonic() + 30))
                continue
            self._drain_scope_owner(binding, pid, drains, drains_path)
            self.launch("disable", f"gui/{os.getuid()}/{binding.label}")
            exits[name] = int(pid)
            _write(exits_path, exits)
            self._bootout_old_once(binding, int(pid), deadline=min(self.deadline, monotonic() + 30))
        self._check_retained(plan, settings)

    def _drain_scope_owner(self, binding, pid, drains, path):
        name = binding.service
        state = read_service_state(name, runtime_dir=self.directory) or {}
        require(str(self.loaded(binding, allow_idle=True)) == str(pid)
                and state.get("generation") == binding.generation and str(state.get("pid")) == str(pid)
                and owner_process_matches(state, binding), _OWNER)
        current = _read(self.directory / f"{name}.handover.json") or {}
        token = drains.get(name)
        pending = current.get("generation") == binding.generation and current.get("phase") == "drain"
        require(not pending or token is not None and current.get("request_id") == token, _OWNER)
        guard = nullcontext()
        if name == "api" and not pending:
            guard = _quiet_backtest_port(self._backtest_path(binding, state))
        with guard:
            if not pending:
                require(state.get("phase") == "active", _OWNER)
                def remember(identifier):
                    drains[name] = identifier
                    _write(path, drains)

                request_drain(name, generation=binding.generation, runtime_dir=self.directory,
                              request_id=token, before_install=remember)
            deadline = min(self.deadline, monotonic() + 25)
            while monotonic() < deadline:
                state = read_service_state(name, runtime_dir=self.directory) or {}
                if (state.get("phase") == "parked" and state.get("generation") == binding.generation
                        and str(state.get("pid")) == str(pid) and owner_process_matches(state, binding)
                        and owner_lock_available(name, runtime_dir=self.directory)):
                    return
                sleep(0.1)
            require(False, "MINUTE_RETIREMENT_OWNER_DRAIN_TIMEOUT")

    def stage(self, plan, settings, *, may_exist):
        self._check_retained(plan, settings)
        if self.same_scope:
            from app.runtime_scheduled import ScheduledBackend

            old = self.bindings().services["after-market"]
            new = registry(plan["new"]).services["after-market"]
            ScheduledBackend().preserve_after_market(
                old, new, unpublished_day=plan["day"] if self.before_archive else None)

    def verify_staged(self, plan, settings):
        self._check_retained(plan, settings)

    def check_admission_restore(self, old, plan, settings):
        if self.same_scope:
            self._check_retained(plan, settings)
            self._check_admission_restore_window(old, plan)
            return
        super().check_admission_restore(old, plan, settings)

    def read_target(self, plan, *, bound):
        settings, config_hash = self.settings()
        require(config_hash == plan["config_sha256"], "MARKET_DIRECT_START_CONFIG_DRIFT")
        if not bound:
            self._check_retained(plan, settings)
            return "retained"
        database, canonical = self._storage(settings)
        retained = plan["authority"]["retained_minute"]
        with _redis(settings["REDIS_URL"]) as client:
            initial = formal_minute_initial_day(client)
            require(initial is not None and initial.isoformat() == retained["initial_day"]
                    and redis_instance(client) == retained["instance"]
                    and require_formal_minute_binding(client, database, canonical) == retained["binding"], _JOURNAL)
        return "bound"

    def _await_direct(self, plan, settings, args, *, feed):
        if self.same_scope and not self.after_archive:
            deadline = min(self.deadline, monotonic() + 90)
            binding = registry(plan["new"]).services["market-feed"]
            while monotonic() < deadline:
                if self._active_target_ready(plan, settings, args, feed=feed):
                    if feed:
                        state = read_service_state("market-feed", runtime_dir=self.directory) or {}
                        with _redis(settings["REDIS_URL"]) as client:
                            if not self._feed_closed_healthy(binding, state, plan["authority"], redis=client):
                                sleep(0.2)
                                continue
                    self._check_retained(plan, settings)
                    return
                sleep(0.2)
            require(False, "MINUTE_RELEASE_OWNERS_NOT_READY")
        bindings = registry(plan["new"])
        names = ("api", "web", "live") + (("market-feed",) if feed else ())
        window = {**plan["authority"], "registered_trading_day": plan["authority"]["prior_day"]}
        deadline = min(self.deadline, monotonic() + 90)
        with _redis(settings["REDIS_URL"]) as client:
            while monotonic() < deadline:
                self.read_target(plan, bound=True)
                now = self.now()
                ready = True
                for name in names:
                    binding = bindings.services[name]
                    state = read_service_state(name, runtime_dir=self.directory) or {}
                    if not (state.get("phase") == "active" and state.get("ready") is True
                            and state.get("generation") == binding.generation and owner_process_matches(state, binding)
                            and not owner_lock_available(name, runtime_dir=self.directory)
                            and 0 <= (now - datetime.fromisoformat(state["at"])).total_seconds() <= 30):
                        ready = False
                        break
                    if name in {"live", "market-feed"}:
                        cleaned = state.get("proof", {}).get("closed_cleaned") or {}
                        if (cleaned.get("status") != "CLOSED_CLEANED" or
                                cleaned.get("trading_day") != window["registered_trading_day"] or
                                self.after_archive and not _matches_archive(state, window)):
                            ready = False
                            break
                    if name == "live":
                        pulse = json.loads(client.get("live:heartbeat") or b"{}")
                        if not (pulse.get("available") is True and pulse.get("runtime_commit") == binding.commit
                                and pulse.get("runtime_generation") == binding.generation
                                and pulse.get("runtime_tag") == binding.tag
                                and 0 <= (now - datetime.fromisoformat(pulse["generated_at"])).total_seconds() <= 30):
                            ready = False
                            break
                    if name == "market-feed" and not self._feed_closed_healthy(binding, state, window, redis=client):
                        ready = False
                        break
                if ready:
                    if self.after_archive:
                        require(self.now() < datetime.fromisoformat(window["first_session"]), _WINDOW)
                    if feed:
                        self._check_retained(plan, settings)
                    return True
                sleep(0.2)
        require(False, "MINUTE_RETIREMENT_OWNERS_NOT_READY")

    def start_new(self, plan, *, verify_running_only):
        require(not (self.same_scope and verify_running_only), _WINDOW)
        if self.before_archive:
            # Admission already reserved the full budget immediately before
            # binding. Starting consumes that budget, it must not reserve it again.
            require(before_daily_publication(date.fromisoformat(plan["day"]), self.now()), _WINDOW)
        settings, _ = self.settings()
        if verify_running_only:
            day = date.fromisoformat(plan["day"])
            with _redis(settings["REDIS_URL"]) as client:
                source = ObservationStream(client, kind="source")
                require(source.registered_day("live") == day
                        and RedisLiveStore(client).subscriptions(day) == plan["authority"]["subscriptions"],
                        "MINUTE_RETIREMENT_ACTIVE_SUBSCRIPTION_DRIFT")
                for row in plan["authority"]["retained_minute"]["streams"].values():
                    for key, expected in row["keys"].items():
                        dumped = client.dump(key)
                        require(isinstance(dumped, bytes) and sha256(dumped).hexdigest() == expected, _JOURNAL)
        super().start_new(plan, verify_running_only=verify_running_only)
        if not verify_running_only:
            self._check_retained(plan, settings)
        with urlopen("http://127.0.0.1:8000/api/v1/market/product-directory", timeout=5) as response:
            products = [item["product"] for item in json.load(response)["items"]]
        expected = set(load_operational_products())
        require(len(products) == len(expected) and set(products) == expected
                and set(plan["authority"]["subscriptions"]) == expected
                and load_retired_products().isdisjoint(products),
                "MINUTE_RETIREMENT_API_SCOPE_DRIFT")
        return {"products": len(products), "same_redis": True}
