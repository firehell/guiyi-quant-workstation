"""Quiet-window release of the installed Tick V2 cohort on its existing Redis."""

from __future__ import annotations

import argparse
from contextlib import contextmanager
from dataclasses import asdict
from datetime import date, datetime, timedelta
from hashlib import sha256
from importlib.metadata import PackageNotFoundError, version
import json
import os
from pathlib import Path
import plistlib
import re
import stat
import subprocess
from time import monotonic, sleep

from app.api.workstation_settings import PLUS, RESEARCH_PROFILE, api_profile, profile
from app.market_data.catalog import MarketCatalog
from app.market_data.day_preparation import catalog_day_fingerprint, catalog_day_ready
from app.market_data.live_market import RedisLiveStore
from app.market_data.market_archive import current_retained_receipt, formal_archive_directory, retained_cleanup_receipt
from app.market_data.market_data_service import MarketDataService
from app.market_data.market_foundation_scope import formal_tick_initial_day, require_formal_tick_binding
from app.market_data.market_phase import MarketPhase, MarketPhaseResolver
from app.market_data.observation_stream import ObservationStream
from app.market_data.operational_universe import load_operational_products
from app.market_data.newow.market_reference_after_close import REFERENCE_CALCULATION_PAUSED, _current_scope_receipt
from app.market_data.session_clock import session_windows_for_trading_day
from app.market_data.storage import CanonicalMonthlyStore
from app.reference_trading.recovery_campaign import digest
from app.runtime_bindings import (
    RETIRED_ALERT_SERVICE, alert_retirement_preimage, write_alert_retirement_bindings,
)
from app.runtime_bootstrap import BootstrapBackend
from app.runtime_cohort import (
    ALERT_RETIREMENT_KINDS, COLD_CUTOVER_KIND, CALENDARS,
    _resolution_source, apply_cohort, continuous_services,
    freeze_cohort, registry, require, validate,
)
from app.runtime_cohort_errors import CohortError
from app.runtime_cohort_host import CohortHost
from app.runtime_deployment import assert_no_unknown_deployment, owner_process_matches
from app.runtime_handover import (
    _read, _write, cancel_drain, deployment_lock, owner_lock_available, read_service_state,
    request_drain,
)
from app.runtime_identity import file_snapshot, launchd_arguments, launchd_environments, read_command, read_launchd_service
from app.runtime_market_cohort_host import _TICK_MARKER, _private_configuration, _redis
from app.runtime_market_recovery import RecoveryHost
from app.runtime_market_scope_cutover import (
    _retained_subscription_key, _same_day_tick_proof, _tick_journals, admitted_history, retirement_prefix,
)
from app.runtime_market_source_handover import redis_instance
from app.runtime_repository import repository_common_dir, verify_shared_release_identity
from app.runtime_alert_retirement import (
    ALERT_MARKER, historical_database, historical_redis, predecessor_heartbeat,
    require_no_predecessor_transport_override, require_predecessor_launch_environment,
    require_predecessor_transport_idle, verify_retirement_schema_sources,
)
from app.runtime_scheduled import ScheduledBackend
from app.runtime_workstation_forward import EXTERNAL
from app.runtime_workstation_schema import verify_installed_schema
from app.version import APP_VERSION
from app.workstation_port_release import isolated_port, parked_reference, quiet_backtest, verify_archive_reader

CONSUMERS = ("api", "web", "live", "reference-worker")
HOME_PROJECTION = "home-projection"
HOME_MARKER = "home-projection-enabled"
MARKERS = {
    "live": "market-runtime-enabled",
    "reference-worker": "reference-worker-enabled",
    "weekly-audit": "weekly-audit-enabled",
}
SCHEDULE_FIELDS = ("RunAtLoad", "KeepAlive", "StartCalendarInterval", "StartInterval", "WatchPaths", "QueueDirectories")


def _cohort_consumers(bindings):
    home = bindings.services.get(HOME_PROJECTION)
    return (*CONSUMERS, HOME_PROJECTION) if home is not None and home.enabled else CONSUMERS


def _cohort_markers(bindings):
    if HOME_PROJECTION in _cohort_consumers(bindings):
        return {**MARKERS, HOME_PROJECTION: HOME_MARKER}
    return MARKERS


def journal_frontier(redis, day, subscriptions, *, runtime_dir=None, retain_source_backlog=False):
    """Verify complete journals, indices and ACKs with the original envelope bytes."""
    require(RedisLiveStore(redis).subscriptions(day) == subscriptions, "TICK_COHORT_SUBSCRIPTIONS_DRIFT")
    retirement = retirement_prefix(redis, runtime_dir)
    admission = admitted_history(redis, runtime_dir, day, subscriptions)
    if retirement is not None:
        streams, mapping = _tick_journals(
            redis, day, tuple(subscriptions), retirement=retirement, retain_source_backlog=retain_source_backlog,
            admission=admission,
        )
        require(mapping == subscriptions and RedisLiveStore(redis).subscriptions(day) == subscriptions,
                "TICK_COHORT_JOURNAL_SCOPE_DRIFT")
        require(retirement_prefix(redis, runtime_dir) == retirement, "TICK_COHORT_RETAINED_SCOPE_UNPROVEN")
        for kind, partitions in streams.items():
            stream = ObservationStream(redis, kind=kind)
            require(tuple(d.isoformat() for d in stream.days()) == tuple(partitions),
                    "MARKET_SOURCE_RETENTION_DRIFT")
            for partition, proof in partitions.items():
                trading_day = date.fromisoformat(partition)
                require(stream.tail(trading_day) == proof["tail"]
                        and redis.xlen(stream.key(trading_day)) == proof["count"]
                        and redis.hlen(stream.identity_key(trading_day)) == proof["count"]
                        and all(stream.cursor(consumer, trading_day) == cursor
                                for consumer, cursor in proof["cursors"].items()), "MARKET_SOURCE_RETENTION_DRIFT")
        return {"streams": streams, "prior_selection_sha256": retirement.selection_sha256,
                "retirement_plan_sha256": retirement.plan_sha256, "retirement_anchor_sha256": retirement.anchor_sha256}
    if redis.exists(_retained_subscription_key(day)):
        proof, _, retained = _same_day_tick_proof(redis, day, subscriptions)
        require(retained, "TICK_COHORT_RETAINED_SCOPE_UNPROVEN")
        prior = proof["selection_sha256"]
        streams = proof["streams"]
    else:
        streams, mapping = _tick_journals(
            redis, day, tuple(subscriptions), retain_source_backlog=retain_source_backlog, admission=admission,
        )
        require(mapping == subscriptions, "TICK_COHORT_JOURNAL_SCOPE_DRIFT")
        prior = None
    return {"streams": streams, "prior_selection_sha256": prior}


class TickCohortHost(RecoveryHost):
    """The existing Tick owners retain their source, roles, scopes and offsets."""

    def bindings(self):
        return alert_retirement_preimage(home=self.home)[0]

    def binding_hash(self):
        return alert_retirement_preimage(home=self.home)[1]

    @property
    def backtest_path(self):
        return self.home / ".local/state/guiyi/backtest-center/research.sqlite3"

    def session_proof(self):
        return self._session_proof(same_day=True)

    def _session_proof(self, *, same_day):
        settings, _ = self.settings()
        products = load_operational_products()
        require(bool(products), "TICK_COHORT_SCOPE_DRIFT")
        with _redis(settings["REDIS_URL"]) as redis:
            day = ObservationStream(redis, kind="source").registered_day("live")
            require(day is not None, "TICK_COHORT_TRADING_DAY_UNPROVEN")
        now = self.now()
        with self._catalog_session(settings) as (session, canonical):
            resolver = MarketPhaseResolver(session)
            catalog = MarketCatalog(session, canonical)
            market = MarketDataService(catalog, CanonicalMonthlyStore(canonical))
            require(catalog_day_ready(session, products, day), "TICK_COHORT_CATALOG_UNPROVEN")
            subscriptions, windows, upcoming = {}, {}, []
            for product in products:
                phase = resolver.resolve(product, now)
                sessions = session_windows_for_trading_day(
                    session, exchange=catalog.exchange_for_symbol(product), symbol=product, trading_day=day,
                )
                quiet_phase = phase.phase is MarketPhase.CLOSED or (
                    same_day and phase.phase is MarketPhase.BREAK and phase.trading_day == day
                )
                require(
                    sessions and quiet_phase and phase.current_session is None
                    and phase.trading_day in (None, day) and phase.next_session_start
                    and phase.next_session_start > now + timedelta(seconds=660)
                    and all(now < item.start or item.end + timedelta(seconds=60) < now for item in sessions),
                    "TICK_COHORT_QUIET_WINDOW_REQUIRED",
                )
                next_phase = resolver.resolve(product, phase.next_session_start)
                require(next_phase.phase is MarketPhase.TRADING and next_phase.trading_day is not None
                        and (not same_day or (next_phase.trading_day == day
                             and any(item.start == phase.next_session_start for item in sessions))),
                        "TICK_COHORT_TRADING_DAY_WOULD_CHANGE")
                subscriptions[product] = market.dominant_segment_for_day(product, day).contract
                windows[product] = [(item.start.isoformat(), item.end.isoformat()) for item in sessions]
                upcoming.append(phase.next_session_start)
            return {
                "day": day.isoformat(), "subscriptions": subscriptions,
                "catalog_sha256": catalog_day_fingerprint(session, products, day),
                "session_sha256": digest(windows), "next_session": min(upcoming).isoformat(),
            }

    def protected(self, old):
        proof = super().protected(old)
        retired = old.services.get(RETIRED_ALERT_SERVICE)
        if retired is not None:
            marker = Path(retired.root) / ".run" / ALERT_MARKER
            proof["files"][str(marker)] = sha256(self.bytes(marker)).hexdigest()
        # Do not include private configuration in the generic originals copy.
        _, workstation_hash = api_profile(self.directory)
        research = self.directory / RESEARCH_PROFILE
        proof["private_profiles"] = {
            "workstation": workstation_hash, "tick": self.settings()[1],
        }
        if os.path.lexists(research):
            proof["private_profiles"]["research"] = profile(research, research=True)[1]
        for raw in tuple(proof["files"]):
            if not Path(raw).is_relative_to(self.directory) or Path(raw).name == "project.env":
                # Account profiles are protected by digest.
                if not any(Path(raw).is_relative_to(Path(item.root) / ".run") for item in old.services.values()):
                    proof["private_profiles"][raw] = proof["files"].pop(raw)
        root = Path(old.services["api"].root)
        disabled, _ = self.authorities(root)
        proof["external"] = {}
        for label in EXTERNAL:
            path = self.home / "Library/LaunchAgents" / (label + ".plist")
            output = read_launchd_service(label, root=root)
            proof["external"][label] = {
                "loaded": output is not None, "disabled": disabled.get(label),
                "command_sha256": digest(launchd_arguments(output)) if output else None,
                "plist_sha256": sha256(file_snapshot(path)[0]).hexdigest() if os.path.lexists(path) else None,
            }
        return proof

    retain_source_backlog = False

    def _journal_authority(self, redis, window):
        return journal_frontier(
            redis, date.fromisoformat(window["day"]), window["subscriptions"], runtime_dir=self.directory,
            retain_source_backlog=self.retain_source_backlog,
        )

    def frontier(self, window, *, retire_alert=False):
        settings, config = self.settings()
        day = date.fromisoformat(window["day"])
        products = tuple(window["subscriptions"])
        with _redis(settings["REDIS_URL"]) as redis:
            instance = redis_instance(redis)
            binding = require_formal_tick_binding(redis, *self._storage(settings))
            initial = formal_tick_initial_day(redis)
            require(initial is not None and initial <= day, "TICK_COHORT_REDIS_BINDING_DRIFT")
            journals = self._journal_authority(redis, window)
            retired = historical_redis(redis, day) if retire_alert else None
            require(redis_instance(redis) == instance, "TICK_COHORT_REDIS_INSTANCE_CHANGED")
        archive = formal_archive_directory()
        receipt = current_retained_receipt(archive, now=self.now())
        reference = _current_scope_receipt(receipt, set(products))
        deadline = min(getattr(self, "deadline", float("inf")), monotonic() + 60)

        def check_budget():
            require(monotonic() < deadline, "TICK_COHORT_REFERENCE_READBACK_TIMEOUT")

        reference_material = self.reference_material(archive, reference, check_budget=check_budget)
        cleanup = retained_cleanup_receipt(archive, day=day, products=products, now=self.now())
        if retire_alert:
            with self._catalog_session(settings) as (session, _):
                retired["database"] = historical_database(session)
            retired["transport_sha256"] = require_predecessor_transport_idle(self.target_config)
        return {
            "instance": instance, "binding": binding, "initial_day": initial.isoformat(),
            "config_sha256": config, "journals": journals,
            **({"retired_alert": retired} if retire_alert else {}),
            "archive_receipt": receipt.identity if receipt is not None else None,
            "reference_receipt": reference.identity if reference is not None else None,
            "reference_material_sha256": reference_material,
            "cleanup_sha256": digest(dict(cleanup)) if cleanup is not None else None,
        }

    def reference_material(self, archive, reference, *, check_budget):
        check_budget()
        return digest({"reference_retired": True})

    def definitions(self, plan):
        old, new = registry(plan["old"]), registry(plan["new"])
        target = new.services["api"]
        enabled = {item.label for item in old.services.values() if item.enabled}
        disabled, loaded = self.authorities(Path(target.root))
        require(loaded == enabled and all(disabled.get(item.label, False) is not item.enabled
                                          for item in old.services.values()),
                "TICK_COHORT_LAUNCHD_SCOPE_DRIFT")
        for name, previous in old.services.items():
            item = new.services.get(name)
            preimage = plan["installed"][name]
            installed = plistlib.loads(bytes.fromhex(preimage["plist_hex"]))
            wanted = plistlib.loads(self._plist(item)) if item is not None else None
            env = installed["EnvironmentVariables"]
            require(env.get("GUIYI_RUNTIME_ENV") == str(self.target_config),
                    "TICK_COHORT_NOT_FORMAL_RUNTIME")
            if item is not None and previous.label != item.label:
                require(not os.path.lexists(self.path(item)), "TICK_COHORT_TARGET_PLIST_CONFLICT")
            if name in CALENDARS:
                require(all(installed.get(key) == wanted.get(key) for key in SCHEDULE_FIELDS),
                        "TICK_COHORT_SCHEDULE_DRIFT")
                scheduler = ScheduledBackend()
                scheduler.freeze(previous)
                require(scheduler.idle(previous), "TICK_COHORT_CALENDAR_BUSY")
                BootstrapBackend()._assert_recovery_calendar_safe(wanted, ahead_minutes=12)
            elif previous.enabled:
                require(preimage["loaded"] and preimage["loaded_pid"] is not None,
                        "TICK_COHORT_OLD_OWNER_UNPROVEN")
                output = read_launchd_service(previous.label, root=Path(previous.root))
                environments = launchd_environments(output) if output else ()
                require(any(env.get("GUIYI_RUNTIME_ENV") == str(self.target_config) for env in environments),
                        "TICK_COHORT_NOT_FORMAL_RUNTIME")
                if plan["kind"] in ALERT_RETIREMENT_KINDS and name in {
                    RETIRED_ALERT_SERVICE, "reference-worker",
                }:
                    require_predecessor_launch_environment(env, environments)
                if name == RETIRED_ALERT_SERVICE:
                    self.prove_alert_predecessor(previous, plan["window"]["day"], pid=preimage["loaded_pid"])
                elif name == "reference-worker" and "parked_drain" in preimage:
                    self._prove_preserved_reference(plan, previous)
                else:
                    require("parked_drain" not in preimage, "TICK_COHORT_OLD_OWNER_UNPROVEN")
                    self.prove_predecessor(previous, preimage["loaded_pid"])
        for name in ("api", "web"):
            isolated_port(self, old.services[name], Path(target.root))

    def prove_predecessor(self, binding, pid):
        require(str(self.prove_running(binding)["pid"]) == str(pid), "TICK_COHORT_OLD_OWNER_UNPROVEN")

    def _prove_preserved_reference(self, plan, binding):
        control = self._preserved_drain(plan, "reference-worker")
        require(control is not None, "TICK_COHORT_OLD_OWNER_UNPROVEN")
        proof = parked_reference(self, binding, control["request_id"],
                                 owner_guard_held=getattr(self, "_holding_old_owner_guards", False))
        require(str(proof["pid"]) == str(plan["installed"][binding.service]["loaded_pid"]),
                "TICK_COHORT_OLD_OWNER_UNPROVEN")
        return proof

    def prove_alert_predecessor(self, binding, day, *, pid=None, restarted=False):
        state = self.restored_owner_state(RETIRED_ALERT_SERVICE) or {}
        require(
            state.get("phase") == "active" and state.get("generation") == binding.generation
            and state.get("pid") is not None
            and (pid is None or str(state["pid"]) == str(pid))
            and owner_process_matches(state, binding)
            and not owner_lock_available(RETIRED_ALERT_SERVICE, runtime_dir=self.directory, alert_predecessor=True),
            "ALERT_RETIREMENT_OLD_OWNER_UNPROVEN",
        )
        settings, _ = self.settings()
        with _redis(settings["REDIS_URL"]) as redis:
            predecessor_heartbeat(
                redis, binding, self.now(), day,
                not_before=datetime.fromisoformat(state["at"]) if restarted and state.get("ready") is False else None,
            )

    def schema_compatibility(self, old, new):
        from app.runtime_schema_compatibility import tracked_db_contract
        from app.runtime_workstation_schema import prove_tick_schema_sources

        target = new.services["api"]
        root = Path(target.root)
        new_files, new_heads = tracked_db_contract(root)
        candidates = {binding.root: binding.contracts["db"] for binding in old.services.values()
                      if binding.contracts["db"] != target.contracts["db"]}
        proofs = {}
        for old_root, old_digest in candidates.items():
            old_files, old_heads = tracked_db_contract(Path(old_root))
            proof = prove_tick_schema_sources(old_files, new_files, old_heads, new_heads)
            require(proof["old_db"] == old_digest and proof["new_db"] == target.contracts["db"],
                    "TICK_COHORT_OLD_CONTRACT_DRIFT")
            proofs[old_digest] = proof
        settings, _ = self.settings()
        verify_installed_schema(root, settings["DATABASE_URL"])
        return proofs

    def check_preparation_handoff(self, plan):
        from app.market_data.contract_preparation import PreparationError
        from app.market_data.contract_preparation_runtime import verify_live_preparation_handoff

        live = registry(plan["new"]).services["live"]
        try:
            verify_live_preparation_handoff(Path(live.root), formal_tick=True)
        except PreparationError as exc:
            raise CohortError(str(exc)) from None

    def tick_intent(self, plan):
        self.check_preparation_handoff(plan)
        old, new = registry(plan["old"]), registry(plan["new"])
        target = new.services["api"]
        root = Path(target.root)
        require(target.tag == "v" + APP_VERSION, "TICK_COHORT_RELEASE_VERSION_DRIFT")
        contracts, market = self.release(root, target.tag, target.commit, old)
        try:
            require(version("vnpy") == "4.4.0" and version("rqdatac") == "3.5.6.1",
                    "TICK_COHORT_EVENT_ENGINE_UNPROVEN")
        except PackageNotFoundError:
            raise CohortError("TICK_COHORT_EVENT_ENGINE_UNPROVEN") from None
        retire_alert = plan["kind"] in ALERT_RETIREMENT_KINDS
        require(target.contracts == contracts, "TICK_COHORT_TARGET_CONTRACT_DRIFT")
        if retire_alert:
            verify_retirement_schema_sources(Path(old.services["api"].root), root)
            require_no_predecessor_transport_override(root)
        elif any(item.contracts["db"] != contracts["db"] for item in old.services.values()):
            require(plan.get("schema_compatibility") == self.schema_compatibility(old, new),
                    "TICK_COHORT_SCHEMA_CHANGE_UNSUPPORTED")
        require(all(item.contracts == self.contracts(Path(item.root)) for item in old.services.values()),
                "TICK_COHORT_OLD_CONTRACT_DRIFT")
        products = tuple(load_operational_products())
        for name in ("market-feed", "live"):
            old_root = Path(old.services[name].root)
            require(tuple(self.bytes(old_root / "data/universe/operational_products.txt").decode().splitlines()) == products,
                    "TICK_COHORT_OLD_SCOPE_DRIFT")
        settings, _ = self.settings()
        schema = verify_installed_schema(root, settings["DATABASE_URL"])
        raw, _ = _private_configuration(self.target_config)
        require(not read_command(["/bin/launchctl", "getenv", "GUIYI_BACKTEST_STORE"], root=root)
                and not re.search(rb"(?m)^\s*(?:export\s+)?GUIYI_BACKTEST_STORE\s*=", raw),
                "TICK_COHORT_BACKTEST_ENV_CONFLICT")
        require(self.bytes(self.directory / "run-local-service.sh")
                == self.bytes(root / "scripts/ops/macos/runtime-service-dispatch.sh"),
                "TICK_COHORT_LAUNCHER_DRIFT")
        old_markers = _cohort_markers(old)
        if retire_alert:
            old_markers = {**old_markers, RETIRED_ALERT_SERVICE: ALERT_MARKER}
        for name, marker in old_markers.items():
            if name == HOME_PROJECTION:
                self._check_home_marker(old.services[name], required=True, error="TICK_COHORT_OLD_MARKER_UNPROVEN")
            else:
                require(self.bytes(Path(old.services[name].root) / ".run" / marker) == b"enabled\n",
                        "TICK_COHORT_OLD_MARKER_UNPROVEN")
        if retire_alert:
            require(not os.path.lexists(root / ".run" / ALERT_MARKER), "ALERT_RETIREMENT_TARGET_MARKER_PRESENT")
        self._check_home_marker(new.services[HOME_PROJECTION], required=False)
        values, workstation_hash = api_profile(self.directory)
        research = self.directory / RESEARCH_PROFILE
        research_hash = profile(research, research=True)[1] if os.path.lexists(research) else None
        require(PLUS <= values.keys() and Path(values["GUIYI_BACKTEST_PLUS_PYTHON"]).is_file()
                and os.access(values["GUIYI_BACKTEST_PLUS_PYTHON"], os.X_OK)
                and Path(values["GUIYI_BACKTEST_PLUS_BUNDLE"]).is_dir()
                and Path(values["GUIYI_BACKTEST_PLUS_COST_PROFILE"]).is_file(),
                "TICK_COHORT_API_PROFILE_UNPROVEN")
        verify_archive_reader(values, required=True)
        with quiet_backtest(self.backtest_path, reserve=False):
            pass
        self.definitions(plan)
        self.schedule_history(old)
        return {"market": list(market), "schema": schema, "api_profile_sha256": workstation_hash,
                "research_profile_sha256": research_hash,
                "frontier": self.frontier(plan["window"], retire_alert=retire_alert)}

    def check_plan(self, plan):
        super().check_plan(plan)
        target = registry(plan["new"]).services["api"]
        _verify_repository(registry(plan["old"]), Path(target.root), target.tag, target.commit)
        require(self.tick_intent(plan) == plan["tick"], "TICK_COHORT_INTENT_CHANGED")

    def prewarm(self, plan):
        from app.runtime_market_environment import verify_market_environments

        new = registry(plan["new"])
        verify_market_environments(new.services.values())
        settings, _ = self.settings()
        expected = plan["tick"]["frontier"]
        self.deadline = monotonic() + 60
        proof = self._prove_staged_warmup(new.services["api"], settings, expected["binding"], direct=True)
        require(proof["receipt"] == expected["reference_receipt"], "TICK_COHORT_REFERENCE_RECEIPT_DRIFT")
        if new.services[HOME_PROJECTION].enabled:
            self._prewarm_home_projection(new.services[HOME_PROJECTION], settings)
        return proof

    def _prewarm_home_projection(self, binding, settings):
        from app.compute_runtime.artifact import locked_core

        root = Path(binding.root)
        _, core_package = locked_core(root / "services/quant-api/quant-core-release.toml")
        env = {
            **os.environ, **settings, "GUIYI_PROJECT_ROOT": binding.root,
            "GUIYI_MARKET_SOURCE": "rqdata_tick", "PYTHONDONTWRITEBYTECODE": "1",
        }
        try:
            result = subprocess.run(
                [str(root / "services/quant-api/.venv/bin/python"), "-m", "app.runtime_cohort",
                 "warmup", HOME_PROJECTION],
                cwd=root, env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True,
                timeout=min(30, max(1, self.deadline - monotonic())), check=False,
            )
            value = json.loads(result.stdout.strip().splitlines()[-1])
            require(result.returncode == 0 and isinstance(value, dict)
                    and value.get("status") == "ready" and value.get("service") == HOME_PROJECTION
                    and value.get("proof") == {"runner_available": True}
                    and self._candidate_sources(value, root, binding.tag, core_package=core_package),
                    "TICK_COHORT_HOME_WARMUP_UNPROVEN")
        except (OSError, ValueError, IndexError, subprocess.TimeoutExpired):
            raise CohortError("TICK_COHORT_HOME_WARMUP_UNPROVEN") from None

    def _boundary(self, plan):
        require(self.session_proof() == plan["window"], "TICK_COHORT_SESSION_CHANGED")
        frontier = self.frontier(plan["window"], retire_alert=plan["kind"] in ALERT_RETIREMENT_KINDS)
        require(frontier == plan["tick"]["frontier"], "TICK_COHORT_FRONTIER_CHANGED")

    def drain(self, plan):
        old = registry(plan["old"])
        self.drains = {}
        owners = {}
        # Stop Feed production first, then park readers at the existing ACKs.
        for name in continuous_services(old):
            binding = old.services[name]
            guard = quiet_backtest(self.backtest_path, reserve=True) if name == "api" else None
            if guard is None:
                owners[name] = self._park(binding, plan)
            else:
                with guard:
                    owners[name] = self._park(binding, plan)
        settings, _ = self.settings()
        with _redis(settings["REDIS_URL"]) as redis:
            feed = json.loads(redis.get("live:feed:heartbeat") or "null")
        item = old.services["market-feed"]
        require(isinstance(feed, dict)
                and feed.get("runtime_generation") == item.generation
                and feed.get("runtime_commit") == item.commit
                and feed.get("runtime_root") == item.root
                and feed.get("runtime_tag") == item.tag
                and feed.get("input_pending_count") == feed.get("subscribed_count") == 0
                and feed.get("input_failure") is None
                and 0 <= (self.now() - datetime.fromisoformat(feed["generated_at"])).total_seconds() <= 90,
                "TICK_COHORT_FEED_CLOSE_UNPROVEN")
        self._boundary(plan)
        return {"owners": owners, "frontier": plan["tick"]["frontier"]}

    def park_timeout(self, item):
        return 30

    def _park(self, item, plan):
        if item.service == "reference-worker" and "parked_drain" in plan["installed"][item.service]:
            return self._prove_preserved_reference(plan, item)
        alert_predecessor = item.service == RETIRED_ALERT_SERVICE
        def record(request):
            self.drains[item.service] = request
            _write(self.attempt / ("park-" + item.service + ".json"), {
                "generation": item.generation, "request_id": request,
            })

        request_drain(
            item.service, generation=item.generation, runtime_dir=self.directory,
            before_install=record, alert_predecessor=alert_predecessor,
        )
        deadline = min(self.deadline, monotonic() + self.park_timeout(item))
        pid = plan["installed"][item.service]["loaded_pid"]
        while monotonic() < deadline:
            proof = read_service_state(
                item.service, runtime_dir=self.directory, alert_predecessor=alert_predecessor,
            ) or {}
            if (proof.get("phase") == "parked" and proof.get("generation") == item.generation
                    and str(proof.get("pid")) == str(pid)
                    and str(self.loaded(item, allow_idle=True)) == str(pid)
                    and owner_process_matches(proof, item)
                    and owner_lock_available(
                        item.service, runtime_dir=self.directory, alert_predecessor=alert_predecessor,
                    )):
                return proof
            sleep(0.1)
        raise CohortError("TICK_COHORT_PARK_TIMEOUT")

    @contextmanager
    def guards(self, plan):
        settings, _ = self.settings()
        with (self.guards_for_direct_start(registry(plan["old"]), settings),
              quiet_backtest(self.backtest_path, reserve=True)):
            self._holding_old_owner_guards = True
            try:
                self.check_preparation_handoff(plan)
                yield
            finally:
                self._holding_old_owner_guards = False

    def schedule_history(self, old):
        from app.market_data.after_market_history import NAME, read_history
        from app.market_data.late_provider_recovery import _formal_archive_blocker, _read as read_late

        run = Path(old.services["after-market"].root) / ".run"
        late = read_late(run / "late-provider-recovery-status.json")
        require(_formal_archive_blocker(run / "after-market-status.json", late) is None
                and all(row["state"] != "claimed" for row in late["runs"].values()),
                "TICK_COHORT_LATE_STATE_READBACK_REQUIRED")
        history = read_history(run / NAME, products=load_operational_products(), now=self.now())
        require(history is None or history["status"]["last_run"].get("error_code") != "COMMIT_OUTCOME_UNKNOWN",
                "TICK_COHORT_ARCHIVE_READBACK_REQUIRED")

    def preserve(self, plan, attempt):
        self.schedule_history(registry(plan["old"]))
        self._boundary(plan)
        retired_sha = None
        if plan["kind"] in ALERT_RETIREMENT_KINDS:
            old = registry(plan["old"])
            item = old.services[RETIRED_ALERT_SERVICE]
            active, identity, raw = alert_retirement_preimage(home=self.home)
            require(active == old and identity == plan["registry_sha256"], "COHORT_REGISTRY_DRIFT")
            require(self.definition_absent(item), "ALERT_RETIREMENT_OLD_OWNER_PRESENT")
            owner = self.restored_owner_state(RETIRED_ALERT_SERVICE)
            require(
                owner and owner["generation"] == item.generation
                and str(owner["pid"]) == str(plan["installed"][item.service]["loaded_pid"])
                and owner["phase"] in {"parked", "exited"},
                "ALERT_RETIREMENT_OLD_OWNER_UNPROVEN",
            )
            self._private_original(attempt / "alert-predecessor-registry.json", raw)
            self._private_original(
                attempt / "alert-predecessor.plist",
                bytes.fromhex(plan["installed"][item.service]["plist_hex"]),
            )
            _write(attempt / "alert-predecessor.json", {
                "owner": owner, "binding": asdict(item),
                "frontier": plan["tick"]["frontier"]["retired_alert"],
                "marker_sha256": sha256(self.bytes(Path(item.root) / ".run" / ALERT_MARKER)).hexdigest(),
            })
            self._sync_directory(attempt)
            retired_sha = sha256(self.bytes(attempt / "alert-predecessor.json")).hexdigest()
        proof = super().preserve(plan, attempt)
        if retired_sha is not None:
            proof["retired_alert_sha256"] = retired_sha
        return proof

    def suspend_calendars(self, plan):
        self.attempt = self.directory / "cohort-attempts" / plan["plan_sha256"]
        return super().suspend_calendars(plan)

    def _bootout_old_once(self, binding, pid, *, deadline):
        _write(self.attempt / ("bootout-" + binding.service + ".json"), {"label": binding.label, "pid": pid})
        return super()._bootout_old_once(binding, pid, deadline=deadline)

    def stop_old(self, plan, proof):
        result = CohortHost.stop_old(self, plan, proof)
        if "parked_drain" in plan["installed"]["reference-worker"]:
            return {**result, "old_pids_exited": False, "reference_parked_until_commit": True}
        return result

    def _retain_parked_predecessor(self, binding, plan):
        if binding.service != "reference-worker" or "parked_drain" not in plan["installed"][binding.service]:
            return False
        self._prove_preserved_reference(plan, binding)
        return True

    def _check_safe_old_transport(self, plan):
        if plan["kind"] in ALERT_RETIREMENT_KINDS:
            old = registry(plan["old"]).services[RETIRED_ALERT_SERVICE]
            require_no_predecessor_transport_override(Path(old.root))
            require(
                require_predecessor_transport_idle(self.target_config)
                == plan["tick"]["frontier"]["retired_alert"]["transport_sha256"],
                "ALERT_RETIREMENT_OLD_TRANSPORT_UNPROVEN",
            )

    def restore_old(self, plan):
        self._boundary(plan)
        self._check_safe_old_transport(plan)
        self._restoring_plan = plan
        if plan["kind"] in ALERT_RETIREMENT_KINDS:
            old = registry(plan["old"]).services[RETIRED_ALERT_SERVICE]
            alert_may_restart = (
                RETIRED_ALERT_SERVICE in getattr(self, "drains", {})
                or self.definition_absent(old)
            )
            require(
                not alert_may_restart or plan["tick"]["frontier"]["retired_alert"]["unresolved_count"] == 0,
                "ALERT_RETIREMENT_OLD_START_CAN_CHANGE_HISTORY",
            )
        self.deadline = monotonic() + 90
        for name in CALENDARS:
            BootstrapBackend()._assert_recovery_calendar_safe(
                plistlib.loads(bytes.fromhex(plan["installed"][name]["plist_hex"])), ahead_minutes=3,
            )
        return CohortHost.restore_old(self, plan)

    def restored_service_order(self, old):
        consumers = _cohort_consumers(old)
        if RETIRED_ALERT_SERVICE in old.services:
            consumers = (*consumers, RETIRED_ALERT_SERVICE)
        disabled_home = (HOME_PROJECTION,) if HOME_PROJECTION in old.services and HOME_PROJECTION not in consumers else ()
        return (*consumers, "market-feed", *CALENDARS, *disabled_home)

    def restored_owner_state(self, name):
        return read_service_state(
            name, runtime_dir=self.directory, alert_predecessor=name == RETIRED_ALERT_SERVICE,
        )

    def _old_start_record(self, binding):
        return self.attempt / ("restore-" + binding.service + ".json")

    def cancel_restored_drains(self, preserved):
        self._check_safe_old_transport(self._restoring_plan)
        super().cancel_restored_drains({*preserved, "market-feed", RETIRED_ALERT_SERVICE})
        alert_drain = getattr(self, "drains", {}).get(RETIRED_ALERT_SERVICE)
        if alert_drain is not None and RETIRED_ALERT_SERVICE not in preserved:
            cancel_drain(RETIRED_ALERT_SERVICE, request_id=alert_drain, runtime_dir=self.directory,
                         alert_predecessor=True)

    def prepare_restored_service(self, binding, plan):
        if binding.service != "market-feed":
            return
        old = registry(plan["old"])
        for name in self.restored_service_order(old):
            if name == "market-feed":
                break
            item = old.services[name]
            if name == RETIRED_ALERT_SERVICE:
                restarted = _read(self._old_start_record(item)) is not None
                deadline = min(self.deadline, monotonic() + 45)
                while True:
                    try:
                        self.prove_alert_predecessor(item, plan["window"]["day"], restarted=restarted)
                        break
                    except CohortError:
                        require(monotonic() < deadline, "ALERT_RETIREMENT_OLD_READINESS_UNPROVEN")
                        sleep(0.25)
            elif name != "reference-worker" or self._preserved_drain(plan, name) is None:
                self._wait_ready(item)
        self._boundary(plan)
        request = getattr(self, "drains", {}).get("market-feed")
        if request is not None:
            cancel_drain("market-feed", request_id=request, runtime_dir=self.directory)

    def start_restored_service(self, binding, plan):
        if binding.service in {RETIRED_ALERT_SERVICE, "reference-worker"}:
            self._check_safe_old_transport(plan)
        require(monotonic() < self.deadline, "TICK_COHORT_RESTORE_BUDGET_EXCEEDED")
        if binding.service in CALENDARS:
            BootstrapBackend()._assert_recovery_calendar_safe(plistlib.loads(self.bytes(self.path(binding))))
        record = self._old_start_record(binding)
        require(_read(record) is None, "TICK_COHORT_OLD_START_READBACK_REQUIRED")
        _write(record, {"label": binding.label, "generation": binding.generation})
        if binding.service in CALENDARS:
            return self.start_calendar(binding)
        return self.start(binding)

    def restore_bootout_boundary(self, binding, request, plan, *, deadline):
        record = _read(self._old_start_record(binding))
        if record is None:
            return super().restore_bootout_boundary(binding, request, plan, deadline=deadline)
        require(record == {"label": binding.label, "generation": binding.generation}
                and self.bytes(self.path(binding)) == bytes.fromhex(plan["installed"][binding.service]["plist_hex"]),
                "TICK_COHORT_OLD_START_READBACK_REQUIRED")
        output = read_launchd_service(binding.label, root=Path(binding.root))
        require(output is not None, "TICK_COHORT_OLD_START_READBACK_REQUIRED")
        self.verify_loaded(binding, output)
        if binding.service in CALENDARS:
            self.verify_calendar(binding)
        else:
            require(str(self.loaded(binding, allow_idle=True)) != str(request["pid"]),
                    "TICK_COHORT_OLD_START_READBACK_REQUIRED")

    def assert_protected(self, plan):
        return CohortHost.assert_protected(self, plan)

    @staticmethod
    def _check_home_marker(binding, *, required, error="TICK_COHORT_TARGET_MARKER_DRIFT"):
        path = Path(binding.root) / ".run" / HOME_MARKER
        if not os.path.lexists(path):
            require(not binding.enabled or not required, error)
            return
        require(binding.enabled, "TICK_COHORT_OPTIONAL_MARKER_PRESENT")
        try:
            content, identity = file_snapshot(path, limit=8)
            info = path.lstat()
        except (OSError, ValueError):
            raise CohortError(error) from None
        require(
            content == b"enabled\n" and stat.S_IMODE(info.st_mode) == 0o600
            and identity == (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns),
            error,
        )

    def verify_installed(self, new):
        super().verify_installed(new)
        self._check_home_marker(new.services[HOME_PROJECTION], required=True)

    def _changed_definitions(self, plan):
        old, new = registry(plan["old"]), registry(plan["new"])
        return [previous for name, previous in old.services.items()
                if name in new.services and previous.label != new.services[name].label]

    def _retire_replaced_definitions(self, plan):
        for previous in self._changed_definitions(plan):
            path = self.path(previous)
            require(self.definition_absent(previous)
                    and self.bytes(path) == bytes.fromhex(plan["installed"][previous.service]["plist_hex"]),
                    "TICK_COHORT_OLD_DEFINITION_DRIFT")
            path.unlink()
            self._sync_directory(path.parent)

    def _verify_replaced_definitions_absent(self, plan):
        for previous in self._changed_definitions(plan):
            require(self.definition_absent(previous) and not os.path.lexists(self.path(previous)),
                    "TICK_COHORT_OLD_DEFINITION_PRESENT")

    def install(self, plan, attempt):
        old, new = registry(plan["old"]), registry(plan["new"])
        self.attempt = attempt
        if plan["kind"] != COLD_CUTOVER_KIND:
            self._retire_replaced_definitions(plan)
        if plan["kind"] in ALERT_RETIREMENT_KINDS:
            alert = old.services[RETIRED_ALERT_SERVICE]
            path = self.path(alert)
            retained = self.bytes(attempt / "alert-predecessor.plist")
            require(self.bytes(path) == retained and self.definition_absent(alert),
                    "ALERT_RETIREMENT_OLD_DEFINITION_DRIFT")
            path.unlink()
            self._sync_directory(path.parent)
        for name, binding in new.services.items():
            path = self.path(binding)
            expected = plan["installed"][name]["sha256"] if binding.label == old.services[name].label else None
            self._install_file(path, self._plist(binding), attempt, {path.name: expected})
        for marker in _cohort_markers(new).values():
            path = Path(new.services["api"].root) / ".run" / marker
            if not os.path.lexists(path):
                self.install_marker(path)
            require(self.bytes(path) == b"enabled\n", "TICK_COHORT_TARGET_MARKER_DRIFT")
        self.verify_installed(new)
        return {"installed": sorted(new.services)}

    def verify_alert_retired(self, plan):
        if plan["kind"] not in ALERT_RETIREMENT_KINDS:
            return
        old = registry(plan["old"]).services[RETIRED_ALERT_SERVICE]
        target = registry(plan["new"]).services["api"]
        disabled, loaded = self.authorities(Path(target.root))
        require(
            disabled.get(old.label) is True and old.label not in loaded
            and read_launchd_service(old.label, root=Path(target.root)) is None
            and not os.path.lexists(self.path(old))
            and not os.path.lexists(Path(target.root) / ".run" / ALERT_MARKER),
            "ALERT_RETIREMENT_OLD_DEFINITION_PRESENT",
        )
        attempt = self.directory / "cohort-attempts" / plan["plan_sha256"]
        retired = _read(attempt / "alert-predecessor.json") or {}
        state = _read(attempt / "state.json") or {}
        expected_sha = state.get("effects", {}).get("preserve", {}).get("retired_alert_sha256")
        require(
            state.get("plan_sha256") == plan["plan_sha256"]
            and sha256(self.bytes(attempt / "alert-predecessor.json")).hexdigest() == expected_sha
            and sha256(self.bytes(attempt / "alert-predecessor-registry.json")).hexdigest() == plan["registry_sha256"]
            and self.bytes(attempt / "alert-predecessor.plist") == bytes.fromhex(plan["installed"][old.service]["plist_hex"])
            and retired.get("frontier") == plan["tick"]["frontier"]["retired_alert"],
            "ALERT_RETIREMENT_ORIGINALS_DRIFT",
        )

    def check_commit(self, plan):
        self.check_preparation_handoff(plan)
        new = super().check_commit(plan)
        self.verify_installed(new)
        self.verify_alert_retired(plan)
        self._verify_replaced_definitions_absent(plan)
        if plan["kind"] in ALERT_RETIREMENT_KINDS:
            settings, _ = self.settings()
            require(
                verify_installed_schema(Path(new.services["api"].root), settings["DATABASE_URL"])
                == plan["tick"]["schema"], "ALERT_RETIREMENT_SCHEMA_DRIFT",
            )
        self._boundary(plan)
        self._check_commit_window(plan)
        return new

    def _check_commit_window(self, plan):
        require(
            datetime.fromisoformat(plan["created_at"]) <= self.now() < datetime.fromisoformat(plan["expires_at"]),
            "COHORT_PLAN_EXPIRED",
        )
        require(monotonic() < self.deadline, "COHORT_DOWNTIME_EXCEEDED")

    def commit(self, plan):
        if plan["kind"] in ALERT_RETIREMENT_KINDS:
            return write_alert_retirement_bindings(
                self.check_commit(plan), home=self.home, expected_sha256=plan["registry_sha256"],
                before_write=lambda: self._check_commit_window(plan),
                **({"cold_cutover": True} if plan["kind"] == COLD_CUTOVER_KIND else {}),
            )
        return CohortHost.commit(self, plan)

    def _start_bound(self, binding):
        require(monotonic() < self.deadline, "COHORT_DOWNTIME_EXCEEDED")
        path = self.attempt / ("start-" + binding.service + ".json")
        requested = _read(path)
        intent = {"generation": binding.generation, "label": binding.label}
        if not self.definition_absent(binding):
            require(requested == intent, "TICK_COHORT_UNEXPECTED_OWNER")
            return False
        require(requested is None, "TICK_COHORT_START_READBACK_REQUIRED")
        _write(path, intent)
        action = self.start_calendar if binding.service in CALENDARS else self.start
        action(binding)
        return True

    def start_consumers(self, plan):
        new = registry(plan["new"])
        self._close_parked_reference_after_commit(plan, new)
        consumers = _cohort_consumers(new)
        for name in consumers:
            self._start_bound(new.services[name])
        return {"started": list(consumers)}

    def _close_parked_reference_after_commit(self, plan, new):
        name = "reference-worker"
        previous = registry(plan["old"]).services[name]
        before = plan["installed"][name]
        if "parked_drain" not in before:
            return
        require(self.bindings() == new, "TICK_COHORT_REFERENCE_CAS_UNPROVEN")
        pid = int(before["loaded_pid"])
        bootout = _read(self.attempt / f"bootout-{name}.json")
        started = _read(self.attempt / f"start-{name}.json")
        deadline = min(self.deadline, monotonic() + 30)
        if bootout is None:
            require(started is None, "TICK_COHORT_REFERENCE_BOOTOUT_READBACK_REQUIRED")
            self._preserved_drain(plan, name)
            loaded_pid = self.loaded(previous, allow_idle=True)
            if loaded_pid is not None:
                try:
                    self._prove_preserved_reference(plan, previous)
                except CohortError:
                    # The parked supervisor exits on a new binding. A failed
                    # live proof only admits the exact idle old definition.
                    loaded_pid = self.loaded(previous, allow_idle=True)
                    if loaded_pid is not None:
                        raise
            if loaded_pid is None:
                require(owner_lock_available(name, runtime_dir=self.directory),
                        "TICK_COHORT_REFERENCE_BOOTOUT_READBACK_REQUIRED")
            self.launch("disable", f"gui/{os.getuid()}/{previous.label}")
            self._bootout_old_once(previous, pid, deadline=deadline)
            return
        require(bootout == {"label": previous.label, "pid": pid}, "TICK_COHORT_REFERENCE_BOOTOUT_READBACK_REQUIRED")
        if started is None:
            self._await_old_absent(previous, pid, deadline=deadline)
        else:
            require(started == {"label": new.services[name].label, "generation": new.services[name].generation},
                    "TICK_COHORT_REFERENCE_BOOTOUT_READBACK_REQUIRED")
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                return
            raise CohortError("TICK_COHORT_REFERENCE_BOOTOUT_READBACK_REQUIRED")

    def _wait_ready(self, item):
        deadline = min(self.deadline, monotonic() + 45)
        while monotonic() < deadline:
            state = self.restored_owner_state(item.service) or {}
            if state.get("ready") is True:
                try:
                    return self.prove_running(item)
                except CohortError:
                    # Feed and Live clear ready during a poll.
                    if item.service not in {"market-feed", "live"}:
                        raise
            sleep(0.25)
        raise CohortError("TICK_COHORT_OWNER_NOT_READY")

    def consumers_ready(self, plan, proof):
        new = registry(plan["new"])
        self.verify_alert_retired(plan)
        ready = {name: self._wait_ready(new.services[name]) for name in _cohort_consumers(new)}
        state = read_service_state("reference-worker", runtime_dir=self.directory) or {}
        receipt = plan["tick"]["frontier"]["reference_receipt"]
        reference = state.get("proof", {})
        require(reference.get("reference_retired") is True
                and reference.get("reference_receipts") == REFERENCE_CALCULATION_PAUSED
                and "market_archive_receipt" in reference and reference["market_archive_receipt"] == receipt,
                "TICK_COHORT_REFERENCE_PAUSE_UNPROVEN")
        ready["reference-worker"] = {**ready["reference-worker"], "legacy_reference": REFERENCE_CALCULATION_PAUSED,
                                     "indicator_archive": reference.get("indicator_archive")}
        self._boundary(plan)
        return ready

    def start_feed(self, plan):
        self._boundary(plan)
        self._start_bound(registry(plan["new"]).services["market-feed"])
        return {"started": "market-feed"}

    def verify(self, plan, proof):
        feed = self._wait_ready(registry(plan["new"]).services["market-feed"])
        return {"continuous_identity": "matched", "consumers": self.consumers_ready(plan, proof),
                "feed": feed, "frontier_preserved": True}

    def restore_calendars(self, plan):
        new = registry(plan["new"])
        for name in CALENDARS:
            BootstrapBackend()._assert_recovery_calendar_safe(plistlib.loads(self._plist(new.services[name])))
        for name in CALENDARS:
            item = new.services[name]
            started = self._start_bound(item)
            self.verify_calendar(item)
            if not started:
                self.launch("enable", f"gui/{os.getuid()}/{item.label}")
        item = new.services[HOME_PROJECTION]
        if not item.enabled:
            require(self.definition_absent(item), "TICK_COHORT_OPTIONAL_OWNER_PRESENT")
            self.launch("disable", f"gui/{os.getuid()}/{item.label}")
        disabled, loaded = self.authorities(Path(new.services["api"].root))
        require(loaded == {item.label for item in new.services.values() if item.enabled}
                and all(disabled.get(item.label, False) is not item.enabled for item in new.services.values()),
                "TICK_COHORT_FINAL_REGISTRATION_UNPROVEN")
        self.verify_alert_retired(plan)
        self._verify_replaced_definitions_absent(plan)
        return {"calendar_registration_only": True, "identity": "matched"}

    def halt_unknown(self, plan):
        # Once CAS has been attempted a readback must establish which bindings
        # won. Leave the parked old group untouched. Drain loaded new roles.
        new = registry(plan["new"])
        if self.bindings() != new:
            return
        failed = []
        for name in ("market-feed", *_cohort_consumers(new)):
            if (name == "reference-worker" and "parked_drain" in plan["installed"][name]
                    and not os.path.lexists(self.attempt / f"start-{name}.json")):
                continue
            item = new.services[name]
            try:
                if not self.definition_absent(item):
                    self.request_drain(name, item.generation)
            except Exception:
                failed.append(name)
        for name in CALENDARS:
            item = new.services[name]
            try:
                self.launch("disable", f"gui/{os.getuid()}/{item.label}")
                if not self.definition_absent(item):
                    self.verify_calendar(item)
                    self.launch("bootout", f"gui/{os.getuid()}/{item.label}")
                    self._await_old_absent(item, None, deadline=monotonic() + 15)
                    path = self.attempt / ("start-" + name + ".json")
                    require(_read(path) == {"generation": item.generation, "label": item.label},
                            "TICK_COHORT_CALENDAR_READBACK_REQUIRED")
                    path.unlink()
                    self._sync_directory(self.attempt)
            except Exception:
                failed.append(name)
        if failed:
            _write(self.attempt / "halt-readback-required.json", {"services": failed})


def _verify_repository(old, root, tag, commit):
    require(old is not None, "TICK_COHORT_REGISTRY_MISSING")
    common = repository_common_dir(root)
    require(all(repository_common_dir(other) == common for other in {Path(item.root) for item in old.services.values()}),
            "TICK_COHORT_RELEASE_REPOSITORY_DRIFT")
    verify_shared_release_identity(root, tag, commit)


def freeze(host, *, candidate_root, tag, commit, retire_alert=False, cold_cutover=False):
    assert_no_unknown_deployment()
    raw, _ = _private_configuration(host.target_config)
    require(raw.splitlines().count(_TICK_MARKER) == 1, "TICK_COHORT_NOT_FORMAL_RUNTIME")
    plan = freeze_cohort(
        host, candidate_root=candidate_root, tag=tag, commit=commit,
        same_redis_tick=True, retire_alert=retire_alert, cold_cutover=cold_cutover,
    )
    old, _ = validate(plan, host.now(), same_redis_tick=True)
    _verify_repository(old, candidate_root, tag, commit)
    return plan


def read_outcome(host, plan):
    old, new = validate(plan, datetime.fromisoformat(plan["created_at"]), same_redis_tick=True)
    active = host.bindings()
    exact_old = active == old and host.binding_hash() == plan["registry_sha256"]
    expected_new = sha256(json.dumps(asdict(new), sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    exact_new = active == new and host.binding_hash() == expected_new
    side = "old" if exact_old else "new" if exact_new else "unknown"
    state = _read(host.directory / "cohort-release.json")
    attempt = host.directory / "cohort-attempts" / plan["plan_sha256"]
    if state and state.get("plan_sha256") == plan["plan_sha256"]:
        local = _read(attempt / "state.json")
        require(_resolution_source(attempt / "plan.json")[1] == plan and local
                and local.get("plan_sha256") == state["plan_sha256"] and isinstance(local.get("effects"), dict),
                "TICK_COHORT_JOURNAL_READBACK_REQUIRED")
        # Each update fsyncs the attempt before the global pointer. A crash
        # between the two leaves the newer record in the attempt directory.
        return {"registry": side, "phase": local["phase"], "attempt": attempt, "pointer_current": local == state}
    if os.path.lexists(attempt):
        local = _read(attempt / "state.json")
        require(exact_old and (state is None or state.get("phase") in {"switched", "cancelled"})
                and _resolution_source(attempt / "plan.json")[1] == plan
                and (local is None or local == {
                    "schema_version": 1, "plan_sha256": plan["plan_sha256"], "phase": "claimed", "effects": {},
                }), "TICK_COHORT_JOURNAL_READBACK_REQUIRED")
        return {"registry": side, "phase": "claim_before_pointer", "attempt": attempt, "pointer_current": False}
    return {"registry": side, "phase": "unclaimed", "attempt": attempt}


def restore(host, plan):
    """Restore the predecessor only when its exact pre-CAS binding won."""
    require(plan["kind"] != COLD_CUTOVER_KIND, "COLD_CUTOVER_FORWARD_ONLY")
    with deployment_lock(runtime_dir=host.directory):
        proof = read_outcome(host, plan)
        require(proof["registry"] == "old" and proof["phase"] not in {"unclaimed", "switched"},
                "TICK_COHORT_OLD_READBACK_REQUIRED")
        if proof["phase"] == "cancelled":
            if not proof["pointer_current"]:
                host.assert_installed(registry(plan["old"]), plan["installed"])
                _write(host.directory / "cohort-release.json", _read(proof["attempt"] / "state.json"))
            return {"status": "cancelled"}
        attempt = host.attempt = proof["attempt"]
        old, new = registry(plan["old"]), registry(plan["new"])
        assert_no_unknown_deployment(cohort_plan_sha256=plan["plan_sha256"])
        if proof["phase"] == "claim_before_pointer":
            require(host.installed(old) == plan["installed"], "TICK_COHORT_INSTALLED_DRIFT")
            state = {"schema_version": 1, "phase": "cancelled", "plan_sha256": plan["plan_sha256"],
                     "effects": {"restored_by_readback": True}}
            _write(attempt / "state.json", state)
            _write(host.directory / "cohort-release.json", state)
            return {"status": "cancelled"}
        host._boundary(plan)
        host.assert_protected(plan)
        host.bootout_requests = {}
        host.drains = {}
        for name, item in old.services.items():
            host.verify_release(Path(item.root), item.tag, item.commit)
            if name in new.services and item.label != new.services[name].label:
                require(host.definition_absent(new.services[name]), "TICK_COHORT_UNEXPECTED_OWNER")
            bootout = _read(attempt / ("bootout-" + name + ".json"))
            if bootout is not None:
                require(
                    bootout.get("label") == item.label
                    and str(bootout.get("pid")) == str(plan["installed"][name]["loaded_pid"]),
                    "TICK_COHORT_BOOTOUT_READBACK_REQUIRED",
                )
                host.bootout_requests[name] = bootout
            park = _read(attempt / ("park-" + name + ".json"))
            control = _read(host.directory / f"{name}.handover.json")
            if park is not None:
                require(park.get("generation") == item.generation
                        and re.fullmatch(r"[0-9a-f]{32}", park.get("request_id", "")),
                        "TICK_COHORT_DRAIN_READBACK_REQUIRED")
                if control and control.get("request_id") == park["request_id"]:
                    if control.get("phase") == "drain":
                        host._check_parked_control(name, item, control)
                        host.drains[name] = park["request_id"]
                    else:
                        require(control.get("phase") == "cancelled", "TICK_COHORT_DRAIN_READBACK_REQUIRED")
        host.restore_old(plan)
        host._boundary(plan)
        host.assert_protected(plan)
        state = _read(attempt / "state.json")
        state["phase"] = "cancelled"
        state["effects"]["restored_by_readback"] = True
        _write(attempt / "state.json", state)
        _write(host.directory / "cohort-release.json", state)
        return {"status": "cancelled"}


def resume(host, plan):
    """Finish a proved new binding without a second CAS or fallback to old code."""
    with deployment_lock(runtime_dir=host.directory):
        proof = read_outcome(host, plan)
        if proof["registry"] == "new" and proof["phase"] == "switched":
            if plan["kind"] in ALERT_RETIREMENT_KINDS:
                host.verify_alert_retired(plan)
            if not proof["pointer_current"]:
                host.verify_installed(registry(plan["new"]))
                host.assert_protected(plan)
                _write(host.directory / "cohort-release.json", _read(proof["attempt"] / "state.json"))
            return {"status": "switched"}
        require(proof["registry"] == "new" and proof["phase"] in {
            "committing", "committed", "consumers", "consumers_complete",
            "consumers_ready", "consumers_ready_complete", "feed", "feed_complete",
            "verified", "verified_complete", "calendars_on", "calendars_on_complete", "outcome_unknown",
        }, "TICK_COHORT_FORWARD_READBACK_REQUIRED")
        attempt = host.attempt = proof["attempt"]
        new = registry(plan["new"])
        assert_no_unknown_deployment(cohort_plan_sha256=plan["plan_sha256"])
        host.verify_installed(new)
        host.assert_protected(plan)
        if plan["kind"] == COLD_CUTOVER_KIND:
            require(host.session_proof() == plan["window"], "TICK_COHORT_SESSION_CHANGED")
        else:
            host._boundary(plan)
        if "schema_compatibility" in plan:
            host.check_schema_compatibility(plan)
        target = new.services["api"]
        host.verify_release(Path(target.root), target.tag, target.commit)
        state = _read(attempt / "state.json")
        host.deadline = monotonic() + plan["downtime_seconds"]
        for name in CALENDARS:
            BootstrapBackend()._assert_recovery_calendar_safe(plistlib.loads(host._plist(new.services[name])),
                                                              ahead_minutes=12)
        def release_parked(name):
            item = new.services[name]
            control = _read(host.directory / f"{name}.handover.json")
            if control and control.get("generation") == item.generation and control.get("phase") != "cancelled":
                host._check_parked_control(name, item, control)
                require(_read(attempt / ("start-" + name + ".json")) == {
                    "generation": item.generation, "label": item.label,
                } and not host.definition_absent(item), "TICK_COHORT_DRAIN_READBACK_REQUIRED")
                cancel_drain(name, request_id=control["request_id"], runtime_dir=host.directory)
        try:
            for name in _cohort_consumers(new):
                release_parked(name)
            host.start_consumers(plan)
            host.consumers_ready(plan, None)
            release_parked("market-feed")
            host.start_feed(plan)
            verified = host.verify(plan, None)
            calendars = host.restore_calendars(plan)
            host.assert_protected(plan)
        except Exception:
            host.halt_unknown(plan)
            raise CohortError("TICK_COHORT_FORWARD_READBACK_REQUIRED") from None
        state["phase"] = "switched"
        state["effects"]["verified"] = verified
        state["effects"]["calendars_on"] = calendars
        _write(attempt / "state.json", state)
        _write(host.directory / "cohort-release.json", state)
        return {"status": "switched", "readback": verified}


def main(argv=None):
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="mode", required=True)
    make = sub.add_parser("plan")
    make.add_argument("--candidate-root", type=Path, required=True)
    make.add_argument("--tag", required=True)
    make.add_argument("--commit", required=True)
    make.add_argument("--retire-alert", action="store_true")
    make.add_argument("--after-archive", action="store_true",
                      help="Use verified archive cleanup between two trading days on the same Redis.")
    make.add_argument("--cold-cutover", action="store_true",
                      help="Replace the exact installed Runtime after all old owners exit.")
    for mode in ("apply", "read", "resume", "restore"):
        sub.add_parser(mode).add_argument("--plan", type=Path, required=True)
    args = parser.parse_args(argv)
    def host_for(cold, *, after_archive=False, archived_commit=None):
        if cold:
            from app.runtime_cold_cutover import ColdCutoverHost

            return ColdCutoverHost()
        if after_archive:
            from app.runtime_tick_archive_window import ArchivedTickCohortHost

            return ArchivedTickCohortHost(archived_commit=archived_commit)
        return TickCohortHost()

    try:
        if args.mode == "plan":
            require(not args.after_archive or not (args.cold_cutover or args.retire_alert),
                    "TICK_COHORT_ARCHIVE_PLAN_INVALID")
            host = host_for(args.cold_cutover, after_archive=args.after_archive)
            out = freeze(host, candidate_root=args.candidate_root, tag=args.tag, commit=args.commit,
                         retire_alert=args.retire_alert or args.cold_cutover, cold_cutover=args.cold_cutover)
        else:
            _, plan = _resolution_source(args.plan)
            after_archive = "after_archive" in plan.get("window", {})
            archived_commit = None
            if after_archive:
                old, _ = validate(plan, datetime.fromisoformat(plan["created_at"]), same_redis_tick=True)
                archived_commit = old.services["after-market"].commit
            host = host_for(plan.get("kind") == COLD_CUTOVER_KIND, after_archive=after_archive,
                            archived_commit=archived_commit)
            if args.mode == "apply":
                out = apply_cohort(host, plan, same_redis_tick=True)
            elif args.mode == "resume":
                out = resume(host, plan)
            elif args.mode == "restore":
                out = restore(host, plan)
            else:
                report = read_outcome(host, plan)
                out = {k: v for k, v in report.items() if k != "attempt"}
                if plan["kind"] in ALERT_RETIREMENT_KINDS and report["registry"] == "new":
                    host.verify_alert_retired(plan)
                    out["old_alert_definition"] = "absent"
        print(json.dumps(out, sort_keys=True))
        return 0
    except Exception as error:
        code = str(error) if isinstance(error, CohortError) else ""
        if re.fullmatch(r"[A-Z][A-Z0-9_]{0,127}", code) is None:
            code = "TICK_COHORT_OPERATION_BLOCKED"
        print(json.dumps({"status": "blocked", "code": code}))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
