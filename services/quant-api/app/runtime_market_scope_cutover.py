"""Promote an archived Tick scope on the same Redis without rewriting its journal."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from hashlib import sha256
import json
import os
from pathlib import Path
import re
from time import monotonic, sleep
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import urlopen

from app.market_data.after_market import _evidence_hash
from app.market_data.catalog import MarketCatalog
from app.market_data.day_preparation import catalog_day_fingerprint, catalog_day_ready
from app.market_data.domain import normalize_contract_for_symbol
from app.market_data.live_market import RedisLiveStore
from app.market_data.market_data_service import MarketDataService
from app.market_data.market_phase import MarketPhase, MarketPhaseResolver
from app.market_data.market_archive import current_retained_receipt, verified_retained_cleanup
from app.market_data.market_foundation_scope import formal_tick_initial_day, require_formal_tick_binding
from app.market_data.observation_stream import DAILY_LIMIT, TTL_SECONDS, ObservationStream, _text
from app.market_data.operational_universe import load_operational_products
from app.market_data.product_retirement import INDEX_FUTURES_SCOPE_ADDITIONS, RS_RETIREMENT_SCOPE_DELTA
from app.market_data.session_clock import session_windows_for_trading_day
from app.market_data.storage import CanonicalMonthlyStore
from app.reference_trading.recovery_campaign import digest
from app.runtime_cohort import TICK_COHORT_KIND, _resolution_source, continuous_services, registry, require
from app.runtime_cohort_errors import CohortError
from app.runtime_deployment import owner_process_matches
from app.runtime_handover import _read, _write, owner_lock_available, read_service_state, request_drain
from app.runtime_identity import file_snapshot, launchd_environments, read_launchd_service
from app.runtime_market_cohort_host import _bound_operational_products, _redis
from app.runtime_market_source_handover import _journal_snapshot, redis_instance
from app.runtime_market_direct_start import INDEX_ADMISSION, MarketDirectStartHost, _KIND, _validate_plan

_ARCHIVE_REQUIRED = "MARKET_SCOPE_CUTOVER_ARCHIVE_UNPROVEN"
_JOURNAL_REQUIRED = "MARKET_SCOPE_CUTOVER_JOURNAL_UNPROVEN"
_OWNER_REQUIRED = "MARKET_SCOPE_CUTOVER_OWNER_UNPROVEN"
_QUIET_REQUIRED = "MARKET_SCOPE_CUTOVER_QUIET_WINDOW_UNPROVEN"
_SCOPE_CAS = """
local active, retained = redis.call('GET', KEYS[1]), redis.call('GET', KEYS[2])
if active ~= ARGV[1] or retained or redis.call('GET', KEYS[3]) ~= ARGV[3]
    or redis.call('GET', KEYS[4]) ~= ARGV[4] then return 0 end
for index = 5, 7, 2 do
    local arg = index == 5 and 4 or 6
    local last = redis.call('XREVRANGE', KEYS[index], '+', '-', 'COUNT', 1)
    local count = tonumber(ARGV[arg + 1])
    if #last ~= 1 or last[1][1] ~= ARGV[arg] or redis.call('XLEN', KEYS[index]) ~= count
        or redis.call('HLEN', KEYS[index + 1]) ~= count then return 0 end
end
local ttl = redis.call('PTTL', KEYS[1])
if ttl <= 0 then return 0 end
redis.call('SET', KEYS[2], active, 'EX', ARGV[8])
redis.call('SET', KEYS[1], ARGV[2], 'KEEPTTL')
return 1
"""


def prior_tick_scope(products):
    return tuple(sorted(set(products) | RS_RETIREMENT_SCOPE_DELTA))


def archived_tick_frontier(
    client, archive_root, *, day, products, archive_commit, now, retirement=None, admission=None,
):
    """Pin terminal cursors and original stream/index bytes without changing their TTLs."""
    store = RedisLiveStore(client)
    receipt = current_retained_receipt(archive_root, now=now)
    cleanup = verified_retained_cleanup(store, archive_root, day=day, products=products, now=now)
    require(receipt is not None and receipt.trading_day == day and set(receipt.revisions) == set(products)
            and cleanup is not None and cleanup["code_commit"] == archive_commit
            and cleanup["canonical_readback"] == receipt.revisions
            and cleanup["rank1_matches_snapshot"] is True
            and cleanup["formal_rank1_sha256"] == cleanup["snapshot_sha256"], _ARCHIVE_REQUIRED)
    streams, subscriptions = _tick_journals(client, day, products, retirement=retirement, admission=admission)
    require(_evidence_hash(subscriptions) == cleanup["formal_rank1_sha256"], _ARCHIVE_REQUIRED)
    return {"archive": receipt.identity, "archive_commit": archive_commit, "prior_day": day.isoformat(),
            "rank1_sha256": cleanup["formal_rank1_sha256"], "streams": streams}


@dataclass(frozen=True)
class RetirementPrefix:
    day: date
    plan_sha256: str
    anchor_sha256: str
    selection_sha256: str
    previous: dict[str, str]
    successor: dict[str, str]
    streams: dict[str, dict]


def _switched_retirement_anchor(runtime_dir, day, selection, subscriptions, streams):
    """Find the switched Tick cohort that carried the original RS prefix forward."""
    for path in sorted((runtime_dir / "cohort-attempts").glob("*/state.json")):
        state = json.loads(file_snapshot(path, private=True, limit=65536)[0])
        verified = state.get("effects", {}).get("verified", {})
        if (state.get("phase") != "switched" or verified.get("frontier_preserved") is not True
                or verified.get("continuous_identity") != "matched"):
            continue
        plan = json.loads(file_snapshot(path.with_name("plan.json"), private=True, limit=8 * 1024 * 1024)[0])
        if plan.get("kind") != TICK_COHORT_KIND:
            continue
        frontier = plan.get("tick", {}).get("frontier", {})
        journals = frontier.get("journals", {})
        if journals.get("prior_selection_sha256") != selection or frontier.get("initial_day") != day.isoformat():
            continue
        window = plan.get("window", {})
        if window.get("day") != day.isoformat() or window.get("subscriptions") != subscriptions:
            continue
        carried = journals["streams"]
        if not all(carried[kind][day.isoformat()][field] == proof[field]
                   for kind, proof in streams.items() for field in ("tail", "count", "sha256")):
            continue
        identity = plan["plan_sha256"]
        if (identity == path.parent.name == state.get("plan_sha256")
                and identity == digest({key: value for key, value in plan.items() if key != "plan_sha256"})):
            return identity
    raise CohortError(_JOURNAL_REQUIRED)


def _same_admission_config_after_restart(plan, runtime_config_sha256):
    return (isinstance(runtime_config_sha256, str)
            and re.fullmatch(r"[a-f0-9]{64}", runtime_config_sha256) is not None
            and plan.get("config_sha256") == runtime_config_sha256)


def retirement_prefix(client, runtime_dir: Path | None, *, runtime_config_sha256=None) -> RetirementPrefix | None:
    """Use the exact previous selection and byte frontier from a scope cutover."""
    if runtime_dir is None:
        return None
    days = sorted(set(ObservationStream(client, kind="source").days())
                  | set(ObservationStream(client, kind="completed").days()))
    markers = [
        (day, raw) for day in days
        if (raw := client.get(_retained_subscription_key(day))) is not None
    ]
    if not markers:
        return None
    require(len(markers) == 1, _JOURNAL_REQUIRED)
    day, raw = markers[0]
    retained = _text(raw)
    candidates = []
    for path in sorted((runtime_dir / "market-direct-start-attempts").glob("*/plan.json")):
        try:
            plan = json.loads(file_snapshot(path, private=True, limit=8 * 1024 * 1024)[0])
            authority = plan.get("authority", {})
            frozen = authority.get("retained_tick", {})
            if plan.get("day") != day.isoformat() or frozen.get("quiet_window") is not True:
                continue
            _validate_plan(plan)
            index_admission = authority.get("scope_change") == INDEX_ADMISSION
            verified_path = path.with_name("scope-verified.json")
            if index_admission and not os.path.lexists(verified_path):
                continue
            selection = sha256(retained.encode()).hexdigest()
            initial = formal_tick_initial_day(client)
            require(plan["plan_sha256"] == path.parent.name
                    and initial is not None and frozen["initial_day"] == initial.isoformat()
                    and (initial <= day if index_admission else initial == day)
                    and re.fullmatch(r"[a-f0-9]{64}", plan["target_instance"])
                    and frozen["redis_instance"] == plan["target_instance"]
                    and frozen["selection_sha256"] == selection
                    and frozen["prior_subscription_json"] == retained, _JOURNAL_REQUIRED)
            before, after = json.loads(retained), authority["subscriptions"]
            require(isinstance(before, dict) and isinstance(after, dict) and after, _JOURNAL_REQUIRED)
            if index_admission:
                require((redis_instance(client) == plan["target_instance"]
                         or _same_admission_config_after_restart(plan, runtime_config_sha256))
                        and after.keys() - before.keys() == INDEX_FUTURES_SCOPE_ADDITIONS
                        and all(after.get(product) == contract for product, contract in before.items()),
                        _JOURNAL_REQUIRED)
            else:
                require(before.keys() - after.keys() == RS_RETIREMENT_SCOPE_DELTA
                        and all(before.get(product) == contract for product, contract in after.items()),
                        _JOURNAL_REQUIRED)
            streams = {kind: frozen["streams"][kind][day.isoformat()] for kind in ("source", "completed")}
            for proof in streams.values():
                require(type(proof["count"]) is int and 0 < proof["count"] <= DAILY_LIMIT
                        and re.fullmatch(r"[0-9]+-[0-9]+", proof["tail"])
                        and re.fullmatch(r"[a-f0-9]{64}", proof["sha256"]), _JOURNAL_REQUIRED)
            active = RedisLiveStore(client).subscriptions(day)
            require(active is None or active == after, _JOURNAL_REQUIRED)
            if index_admission:
                verified = json.loads(file_snapshot(verified_path, private=True, limit=65536)[0])
                generation = plan["new"]["services"]["market-feed"]["generation"]
                require(type(generation) is int and generation > 0
                        and verified == {"plan_sha256": plan["plan_sha256"], "generation": generation}, _JOURNAL_REQUIRED)
                anchor = plan["plan_sha256"]
            else:
                anchor = _switched_retirement_anchor(runtime_dir, day, selection, after, streams)
            candidates.append(RetirementPrefix(day, plan["plan_sha256"], anchor, selection, before, after, streams))
        except (AttributeError, KeyError, OSError, TypeError, ValueError):
            raise CohortError(_JOURNAL_REQUIRED) from None
    require(len(candidates) == 1 and client.get(_retained_subscription_key(day)) == raw, _JOURNAL_REQUIRED)
    return candidates[0]


def admitted_history(client, runtime_dir, current_day, products, *, runtime_config_sha256=None):
    if runtime_dir is None or len(products) != 59 or not INDEX_FUTURES_SCOPE_ADDITIONS <= set(products):
        return None
    days = {kind: set(ObservationStream(client, kind=kind).days()) for kind in ("source", "completed")}
    matches = []
    for path in sorted((runtime_dir / "market-direct-start-attempts").glob("*/scope-verified.json")):
        verification = json.loads(file_snapshot(path, private=True, limit=65536)[0])
        _, plan = _resolution_source(path.with_name("plan.json"))
        _validate_plan(plan)
        authority = plan["authority"]
        boundary = date.fromisoformat(plan["day"])
        if not any(day < boundary for partition in days.values() for day in partition):
            continue
        generation = plan["new"]["services"]["market-feed"]["generation"]
        require(type(generation) is int and generation > 0 and authority.get("scope_change") == INDEX_ADMISSION
                and boundary <= current_day
                and verification == {"plan_sha256": plan["plan_sha256"],
                                      "generation": generation}
                and path.parent.name == plan["plan_sha256"]
                and set(authority["subscriptions"]) == set(products)
                and (authority["retained_tick"]["redis_instance"] == redis_instance(client)
                     or _same_admission_config_after_restart(plan, runtime_config_sha256)), _JOURNAL_REQUIRED)
        retained = authority["retained_tick"]["streams"]
        matches.append({kind: {day: retained[kind][day.isoformat()]
                               for day in partition if day < boundary}
                        for kind, partition in days.items()})
    require(len(matches) <= 1, _JOURNAL_REQUIRED)
    return matches[0] if matches else None


def _tick_journals(client, day, products, *, completed_consumers=(), retirement=None,
                   retain_source_backlog=False, admission=None):
    subscriptions = {}
    allowed = set(products)
    admission = admission or {"source": {}, "completed": {}}
    predecessor_scope = allowed - INDEX_FUTURES_SCOPE_ADDITIONS
    deadline = monotonic() + 30

    def check_budget():
        require(monotonic() < deadline, "MARKET_SCOPE_CUTOVER_JOURNAL_TIMEOUT")

    def validate(kind, event):
        parts = event.channel.split(":")
        scope = predecessor_scope if event.trading_day in admission[kind] else allowed
        mapping = None
        if retirement is not None and event.trading_day == retirement.day:
            terminal = retirement.streams[kind]["tail"]
            prefix = tuple(map(int, event.stream_id.split("-"))) <= tuple(map(int, terminal.split("-")))
            mapping = retirement.previous if prefix else retirement.successor
            scope = mapping.keys()
        require(event.source_generation is not None and len(parts) == 4 and parts[:2] == ["live", "bar"]
                and parts[2] in scope, _JOURNAL_REQUIRED)
        product, frequency = parts[2:]
        contract = event.data.get("contract")
        require(isinstance(contract, str) and normalize_contract_for_symbol(product, contract) == contract,
                _JOURNAL_REQUIRED)
        if mapping is not None:
            require(mapping.get(product) == contract, _JOURNAL_REQUIRED)
            if kind == "source":
                require(frequency == "1m" and event.data.get("subscription_snapshot") == mapping, _JOURNAL_REQUIRED)
            else:
                require(event.confirmed_at is not None, _JOURNAL_REQUIRED)
            return
        if kind == "source":
            snapshot = event.data.get("subscription_snapshot")
            require(frequency == "1m" and isinstance(snapshot, dict) and set(snapshot) == scope
                    and snapshot.get(product) == contract, _JOURNAL_REQUIRED)
            previous = subscriptions.setdefault(event.trading_day, snapshot)
            require(snapshot == previous, _JOURNAL_REQUIRED)
        else:
            snapshot = subscriptions.get(event.trading_day)
            # A closed predecessor's verified source can expire before its
            # completed journal. Its exact frozen completed bytes still bind
            # the contract, and _journal_snapshot verifies them below.
            require(event.confirmed_at is not None and (
                snapshot is not None and snapshot.get(product) == contract
                or snapshot is None and event.trading_day in admission[kind]
            ), _JOURNAL_REQUIRED)

    streams = {}
    for kind, consumers in (("source", ("live",)), ("completed", completed_consumers)):
        stream = ObservationStream(client, kind=kind)
        sealed = dict(admission[kind])
        if retirement is not None and (retirement.day == day or retirement.day in stream.days()):
            sealed[retirement.day] = retirement.streams[kind]
        streams[kind] = _journal_snapshot(
            stream, day, consumers,
            retain=lambda _: None, check_budget=check_budget, validate_event=validate,
            sealed_prefixes=sealed, retain_source_backlog=retain_source_backlog,
        )
    require(all(streams[kind].get(day.isoformat()) == original
                for kind, partitions in admission.items() for day, original in partitions.items()), _JOURNAL_REQUIRED)
    mapping = retirement.successor if retirement is not None and day == retirement.day else subscriptions[day]
    return streams, mapping


class JournalPreservingMarketStartHost(MarketDirectStartHost):
    """Use the direct-start install/CAS flow with an already archived, drained Tick namespace."""

    def __init__(self, prior=None):
        super().__init__()
        self.prior = prior

    def _check_old(self, previous):
        require(previous is not None, _OWNER_REQUIRED)
        products = load_operational_products()
        require(_bound_operational_products(previous) == prior_tick_scope(products)
                and set(prior_tick_scope(products)) - set(products) == RS_RETIREMENT_SCOPE_DELTA,
                "MARKET_SCOPE_CUTOVER_PREDECESSOR_UNPROVEN")
        services = previous.services
        require("home-projection" in services
                and not services["home-projection"].enabled, _OWNER_REQUIRED)
        market = services["after-market"]
        require(market.enabled and all(
            services[name].enabled and (services[name].root, services[name].commit, services[name].generation)
            == (market.root, market.commit, market.generation)
            for name in ("api", "web", "market-feed", "live", "reference-worker")
        ), _OWNER_REQUIRED)
        self.verify_release(Path(market.root), market.tag, market.commit)
        if self.prior is not None:
            require(self.prior["archive_commit"] == market.commit, _ARCHIVE_REQUIRED)
        return market.commit

    def _retained(self, settings, *, day, archive_commit):
        database, canonical = self._storage(settings)
        products = self.predecessor_products()
        with _redis(settings["REDIS_URL"]) as client:
            require_formal_tick_binding(client, database, canonical)
            initial = formal_tick_initial_day(client)
            require(initial is not None and initial <= day, _JOURNAL_REQUIRED)
            proof = archived_tick_frontier(client, self.directory / "market-foundation",
                                          day=day, products=products, archive_commit=archive_commit, now=self.now())
            return {**proof, "initial_day": initial.isoformat(), "redis_instance": redis_instance(client)}

    def predecessor_products(self):
        return prior_tick_scope(load_operational_products())

    def _previous_start(self):
        if self.prior is None:
            previous = self.bindings()
            archive_commit = self._check_old(previous)
            pointer = _read(self.directory / "cohort-release.json") or {}
            require(pointer.get("kind") == _KIND and pointer.get("phase") == "switched", _OWNER_REQUIRED)
            previous_sha = pointer.get("plan_sha256")
        else:
            previous, archive_commit = None, self.prior["archive_commit"]
            previous_sha = self.prior["previous_plan"]
        require(isinstance(previous_sha, str) and re.fullmatch(r"[a-f0-9]{64}", previous_sha) is not None,
                _OWNER_REQUIRED)
        source = self.directory / "market-direct-start-attempts" / previous_sha / "plan.json"
        _, old_plan = _resolution_source(source)
        _validate_plan(old_plan)
        require(old_plan["plan_sha256"] == previous_sha
                and old_plan["config_sha256"] == self.settings()[1]
                and registry(old_plan["new"]).services["after-market"].commit == archive_commit
                and (previous is None or registry(old_plan["new"]) == previous), _OWNER_REQUIRED)
        return previous_sha, archive_commit, old_plan

    def authority(self, settings, root, day):
        previous_sha, archive_commit, old_plan = self._previous_start()
        return self._archived_authority(settings, root, day, archive_commit, old_plan=old_plan,
                                        previous_sha=previous_sha)

    def _archived_authority(self, settings, root, day, archive_commit, *, old_plan=None, previous_sha=None):
        with _redis(settings["REDIS_URL"]) as client:
            source = ObservationStream(client, kind="source")
            completed = ObservationStream(client, kind="completed")
            prior_day = source.registered_day("live")
            require(prior_day is not None and day > prior_day and not client.exists(
                RedisLiveStore._subscription_key(day), source.key(day), source.identity_key(day),
                source.cursor_key("live", day), completed.key(day), completed.identity_key(day),
            ), _JOURNAL_REQUIRED)
        proof = self._retained(settings, day=prior_day, archive_commit=archive_commit)
        if old_plan is not None:
            require(proof["redis_instance"] == old_plan["target_instance"]
                    and proof["initial_day"] == old_plan["day"], _JOURNAL_REQUIRED)
            proof["previous_plan"] = previous_sha
        super_proof = super().authority(settings, root, day)
        require(super_proof["prior_day"] == proof["prior_day"], _ARCHIVE_REQUIRED)
        return {**super_proof, "retained_tick": proof}

    def target_instance(self, settings, authority):
        return authority["retained_tick"]["redis_instance"]

    def _check_retained(self, plan, settings):
        archived = plan["authority"]["retained_tick"]
        proof = self._retained(settings, day=date.fromisoformat(archived["prior_day"]),
                               archive_commit=archived["archive_commit"])
        require(proof == {k: v for k, v in archived.items() if k != "previous_plan"}, _JOURNAL_REQUIRED)

    def prepare_retained_scope(self, previous, plan, settings, attempt, *, before_drain=None):
        self._check_old(previous)
        self._check_retained(plan, settings)
        old = previous.services
        wanted = tuple(old[name] for name in continuous_services(previous) if old[name].enabled)
        drains_path = attempt / "scope-drains.json"
        drains = _read(drains_path) or {}
        exits_path = attempt / "scope-exits.json"
        exits = _read(exits_path) or {}
        # Read-only warmup first, even if a preceding attempt was interrupted.
        candidate = registry(plan["new"]).services["market-feed"]
        database, canonical = self._storage(settings)
        with _redis(settings["REDIS_URL"]) as client:
            binding = require_formal_tick_binding(client, database, canonical)
        self._prove_staged_warmup(candidate, settings, binding, direct=True)

        pending = []
        for service in wanted:
            name = service.service
            if name in exits:
                continue
            state = read_service_state(name, runtime_dir=self.directory)
            loaded = self.loaded(service, allow_idle=True)
            require(state is not None and loaded is not None and str(state.get("pid")) == str(loaded)
                    and state.get("generation") == service.generation, _OWNER_REQUIRED)
            output = read_launchd_service(service.label, root=Path(service.root))
            require(output is not None and any(env.get("GUIYI_RUNTIME_ENV") == str(self.target_config)
                    for env in launchd_environments(output)), _OWNER_REQUIRED)
            control = _read(self.directory / f"{name}.handover.json") or {}
            reserved = drains.get(name)
            if reserved is not None and control.get("generation") == service.generation:
                require(control.get("phase") == "drain" and control.get("request_id") == reserved,
                        _OWNER_REQUIRED)
                continue
            require(state.get("phase") == "active" and owner_process_matches(state, service)
                    and not (control.get("phase") == "drain" and control.get("generation") == service.generation),
                    _OWNER_REQUIRED)
            pending.append(service)

        if before_drain is not None:
            require(pending, _OWNER_REQUIRED)
            before_drain()
        for service in pending:
            name = service.service

            def remember(identifier):
                drains[name] = identifier
                _write(drains_path, drains)

            request_drain(name, generation=service.generation, runtime_dir=self.directory,
                          before_install=remember, request_id=drains.get(name))

        for service in wanted:
            name = service.service
            if name in exits:
                require(self.definition_absent(service), "MARKET_SCOPE_CUTOVER_EXIT_UNKNOWN")
                self._await_old_absent(service, int(exits[name]), deadline=min(self.deadline, monotonic() + 20))
                continue
            while monotonic() < self.deadline:
                state = read_service_state(name, runtime_dir=self.directory) or {}
                loaded = self.loaded(service, allow_idle=True)
                if (loaded is not None and state.get("phase") == "parked"
                        and str(state.get("pid")) == str(loaded) and state.get("generation") == service.generation
                        and owner_lock_available(name, runtime_dir=self.directory)):
                    break
                sleep(0.1)
            else:
                require(False, "MARKET_SCOPE_CUTOVER_DRAIN_TIMEOUT")
            self.launch("disable", f"gui/{os.getuid()}/{service.label}")
            exits[name] = int(loaded)
            _write(exits_path, exits)  # No repeat of a bootout with unknown effects.
            self._bootout_old_once(service, loaded, deadline=min(self.deadline, monotonic() + 30))
        self._check_retained(plan, settings)

    def stage(self, plan, settings, *, may_exist):
        # All data and cursor state remain in place.
        self._check_retained(plan, settings)

    def verify_staged(self, plan, settings):
        self._check_retained(plan, settings)

    def read_target(self, plan, *, bound):
        settings, observed_hash = self.settings()
        require(observed_hash == plan["config_sha256"], "MARKET_DIRECT_START_CONFIG_DRIFT")
        if bound:
            database, canonical = self._storage(settings)
            with _redis(settings["REDIS_URL"]) as client:
                require_formal_tick_binding(client, database, canonical)
                initial = formal_tick_initial_day(client)
                require(redis_instance(client) == plan["target_instance"] and initial is not None
                        and initial.isoformat() == plan["authority"]["retained_tick"]["initial_day"], _JOURNAL_REQUIRED)
            return "bound"
        self._check_retained(plan, settings)
        return "retained"

    def _ready_on_target(self, plan, settings, args, *, feed):
        new = registry(plan["new"])
        modes = {}
        with _redis(settings["REDIS_URL"]) as client:
            require(redis_instance(client) == args["expected_instance"], _JOURNAL_REQUIRED)
            require_formal_tick_binding(client, args["database"], args["canonical"])
            for name in continuous_services(new):
                if not new.services[name].enabled or name == "market-feed" and not feed:
                    continue
                binding = new.services[name]
                state = read_service_state(name, runtime_dir=self.directory)
                if not (state and state.get("phase") == "active" and state.get("ready") is True
                        and state.get("generation") == binding.generation
                        and owner_process_matches(state, binding)
                        and not owner_lock_available(name, runtime_dir=self.directory)
                        and 0 <= (self.now() - datetime.fromisoformat(state["at"])).total_seconds() <= 30):
                    return None
                if name == "market-feed" and not self._feed_closed_healthy(
                    binding, state, {**plan["authority"], "mode": "closed_idle"}, redis=client,
                ):
                    return None
                if name in ("market-feed", "live"):
                    closed = state.get("proof", {}).get("closed_cleaned") or {}
                    if (closed.get("status") != "CLOSED_CLEANED"
                            or closed.get("trading_day") != plan["authority"]["prior_day"]):
                        return None
                if name == "reference-worker":
                    from app.market_data.newow.market_reference_after_close import REFERENCE_CALCULATION_PAUSED

                    proof = state.get("proof", {})
                    if (proof.get("reference_receipts") != "waiting_archive"
                            and not (proof.get("reference_receipts") == REFERENCE_CALCULATION_PAUSED
                                     and "market_archive_receipt" in proof and proof["market_archive_receipt"] is None)):
                        return None
                modes[name] = "active"
        return modes

    def verify_scope_api(self, plan):
        def get(path, query=None):
            url = "http://127.0.0.1:8000" + path
            if query:
                url += "?" + urlencode(query)
            try:
                with urlopen(url, timeout=5) as response:
                    return response.status, json.load(response)
            except HTTPError as error:
                with error:
                    return error.code, json.load(error)

        products = set(plan["authority"]["subscriptions"])
        status, directory = get("/api/v1/market/product-directory")
        actual = [row["product"].lower() for row in directory["items"]]
        require(status == 200 and set(actual) == products and len(actual) == len(products),
                "MARKET_SCOPE_CUTOVER_API_DIRECTORY_DRIFT")
        version_status, health = get("/api/health")
        require(version_status == 200 and health.get("version") == registry(plan["new"]).services["api"].tag[1:],
                "MARKET_SCOPE_CUTOVER_API_VERSION_DRIFT")
        end = (self.now() - timedelta(minutes=1)).isoformat()
        scope = {"symbol": "rs", "frequency": "1d", "series_kind": "actual_dominant"}
        for path, query in (
            ("/api/v1/market/bars/page", {**scope, "before": end, "limit": 1}),
            ("/api/v1/market/indicators/chart-window", {**scope, "first": end, "last": end,
                                                     "count": 1, "studies": "ema10"}),
        ):
            code, payload = get(path, query)
            require(code == 409 and payload.get("detail", {}).get("code") == "PRODUCT_RETIRED",
                    "MARKET_SCOPE_CUTOVER_API_RETIREMENT_UNPROVEN")
        return {"api_version": health["version"], "products": len(products), "rs": "PRODUCT_RETIRED"}

    def start_new(self, plan, *, verify_running_only):
        super().start_new(plan, verify_running_only=verify_running_only)
        if not verify_running_only:
            settings, _ = self.settings()
            self._check_retained(plan, settings)
        return self.verify_scope_api(plan)



class IndexAdmissionMarketStartHost(JournalPreservingMarketStartHost):
    """Extend the verified 57-product scope at the next trading-day boundary."""

    def predecessor_products(self):
        current = load_operational_products()
        require(len(current) == 59 and INDEX_FUTURES_SCOPE_ADDITIONS <= set(current),
                "MARKET_SCOPE_CUTOVER_TARGET_UNPROVEN")
        return tuple(product for product in current if product not in INDEX_FUTURES_SCOPE_ADDITIONS)

    def _check_old(self, previous):
        require(previous is not None and _bound_operational_products(previous) == self.predecessor_products(),
                "MARKET_SCOPE_CUTOVER_PREDECESSOR_UNPROVEN")
        services = previous.services
        market = services["after-market"]
        require(market.enabled and "home-projection" in services and not services["home-projection"].enabled,
                _OWNER_REQUIRED)
        for name in ("market-feed", "live", "reference-worker", "late-provider-recovery", "weekly-audit"):
            current = services[name]
            require((name not in {"market-feed", "live", "reference-worker"} or current.enabled)
                    and (not current.enabled or (current.root, current.commit, current.generation)
                         == (market.root, market.commit, market.generation)), _OWNER_REQUIRED)
        require(all(services[name].enabled for name in ("api", "web")), _OWNER_REQUIRED)
        for binding in services.values():
            if binding.enabled:
                self.verify_release(Path(binding.root), binding.tag, binding.commit)
        if self.prior is not None:
            require(self.prior["archive_commit"] == market.commit, _ARCHIVE_REQUIRED)
        return market.commit

    def authority(self, settings, root, day):
        commit = self.prior["archive_commit"] if self.prior is not None else self._check_old(self.bindings())
        with self._catalog_session(settings) as (session, _):
            require(catalog_day_ready(session, load_operational_products(), day),
                    "MARKET_SCOPE_CUTOVER_TARGET_CATALOG_UNPROVEN")
        proof = self._archived_authority(settings, root, day, commit)
        require(set(proof["subscriptions"]) == set(self.predecessor_products()) | INDEX_FUTURES_SCOPE_ADDITIONS,
                "MARKET_SCOPE_CUTOVER_TARGET_UNPROVEN")
        return {**proof, "scope_change": INDEX_ADMISSION}

    def check_predecessor_quiescent(self, previous, plan, settings, attempt):
        if "market-feed" not in (_read(attempt / "scope-drains.json") or {}):
            feed = previous.services["market-feed"]
            state = read_service_state("market-feed", runtime_dir=self.directory) or {}
            authority = plan["authority"]
            closed = state.get("proof", {}).get("closed_cleaned") or {}
            require(state.get("phase") == "active" and state.get("ready") is True
                    and owner_process_matches(state, feed)
                    and closed.get("status") == "CLOSED_CLEANED"
                    and closed.get("trading_day") == authority["prior_day"], _OWNER_REQUIRED)
            window = {**authority, "phases": {product: authority["phases"][product]
                                              for product in self.predecessor_products()}}
            with _redis(settings["REDIS_URL"]) as client:
                require(self._feed_closed_healthy(feed, state, window, redis=client), _OWNER_REQUIRED)
        self._check_admission_calendars(previous)

    def _check_admission_calendars(self, previous):
        for name, binding in previous.services.items():
            if name in continuous_services(previous) or not binding.enabled:
                continue
            output = read_launchd_service(binding.label, root=Path(binding.root))
            if output is not None:
                self._assert_old_job_idle(binding, output)


def _retained_subscription_key(day):
    return f"live:scope-cutover:{day.isoformat()}:prior-subscriptions"


def _same_day_tick_proof(client, day, subscriptions, *, completed_consumers=(), admit_index=False):
    source = ObservationStream(client, kind="source")
    require(source.registered_day("live") == day, _JOURNAL_REQUIRED)
    key = RedisLiveStore._subscription_key(day)
    active, retained = client.mget(key, _retained_subscription_key(day))
    original = retained if retained is not None else active
    require(isinstance(original, (bytes, str)), _JOURNAL_REQUIRED)
    mapping = json.loads(original)
    if admit_index:
        require(INDEX_FUTURES_SCOPE_ADDITIONS <= subscriptions.keys(), _JOURNAL_REQUIRED)
        prior_products = tuple(sorted(subscriptions.keys() - INDEX_FUTURES_SCOPE_ADDITIONS))
        matches = isinstance(mapping, dict) and all(subscriptions.get(p) == mapping.get(p) for p in prior_products)
    else:
        prior_products = prior_tick_scope(subscriptions)
        matches = isinstance(mapping, dict) and all(mapping.get(p) == contract for p, contract in subscriptions.items())
    require(isinstance(mapping, dict) and tuple(sorted(mapping)) == prior_products
            and matches
            and (retained is None or active is not None and json.loads(active) == subscriptions),
            _JOURNAL_REQUIRED)
    streams, journal_mapping = _tick_journals(client, day, prior_products, completed_consumers=completed_consumers)
    require(journal_mapping == mapping, _JOURNAL_REQUIRED)
    original = _text(original)
    proof = {"selection_sha256": sha256(original.encode()).hexdigest(),
             "prior_subscription_json": original, "streams": streams}
    return proof, original, retained is not None


def _commit_same_day_selection(client, day, subscriptions, old_proof, *, may_exist, admit_index=False):
    proof, original, staged = _same_day_tick_proof(client, day, subscriptions, admit_index=admit_index)
    require(proof == old_proof, _JOURNAL_REQUIRED)
    if staged:
        require(may_exist, _JOURNAL_REQUIRED)
        return
    source = ObservationStream(client, kind="source")
    completed = ObservationStream(client, kind="completed")
    source_row = proof["streams"]["source"][day.isoformat()]
    completed_row = proof["streams"]["completed"][day.isoformat()]
    keys = (
        RedisLiveStore._subscription_key(day), _retained_subscription_key(day),
        source.registration_key("live"), source.cursor_key("live", day),
        source.key(day), source.identity_key(day), completed.key(day), completed.identity_key(day),
    )
    require(client.eval(
        _SCOPE_CAS, len(keys), *keys, original,
        json.dumps(subscriptions, sort_keys=True, separators=(",", ":")),
        day.isoformat(), source_row["tail"], source_row["count"],
        completed_row["tail"], completed_row["count"], 2 * TTL_SECONDS,
    ) == 1, _JOURNAL_REQUIRED)


def _verify_bound_index_prefix(client, day, plan):
    """Verify the frozen frontier even when restart recovery has a live suffix."""
    authority = plan["authority"]
    frozen = authority["retained_tick"]
    before = json.loads(frozen["prior_subscription_json"])
    after = authority["subscriptions"]
    require(after.keys() - before.keys() == INDEX_FUTURES_SCOPE_ADDITIONS
            and all(after.get(product) == contract for product, contract in before.items()), _JOURNAL_REQUIRED)
    partitions = frozen["streams"]
    current = {kind: rows[day.isoformat()] for kind, rows in partitions.items()}
    identity = plan["plan_sha256"]
    prefix = RetirementPrefix(day, identity, identity, frozen["selection_sha256"], before, after, current)
    previous = {
        kind: {old_day: rows[old_day.isoformat()] for old_day in ObservationStream(client, kind=kind).days()
               if old_day < day and old_day.isoformat() in rows}
        for kind, rows in partitions.items()
    }
    streams, mapping = _tick_journals(client, day, after, retirement=prefix, admission=previous,
                                      retain_source_backlog=True)
    source = streams["source"][day.isoformat()]
    cursor = source["cursors"]["live"]
    old_tail, tail = current["source"]["tail"], source["tail"]
    low, position, high = (tuple(map(int, identifier.split("-"))) for identifier in (old_tail, cursor, tail))
    require(mapping == after and low <= position <= high, _JOURNAL_REQUIRED)


class QuietWindowMarketStartHost(JournalPreservingMarketStartHost):
    """Switch the remaining sessions of the registered day without rewriting received observations."""

    admit_index = False

    def authority(self, settings, root, day):
        previous_sha, archive_commit, old_plan = self._previous_start()
        facts = self.closed_day_authority(settings, day)
        subscriptions = facts["subscriptions"]
        proof, staged = self._quiet_proof(settings, day, subscriptions)
        require(proof["redis_instance"] == old_plan["target_instance"]
                and proof["initial_day"] == old_plan["day"]
                and (self.prior is not None or not staged), _JOURNAL_REQUIRED)
        return {**facts, "retained_tick": {**proof, "previous_plan": previous_sha,
                "archive_commit": archive_commit, "quiet_window": True}}

    def closed_day_authority(self, settings, day):
        products = load_operational_products()
        old_products = set(self.predecessor_products())
        now = self.now()
        with self._catalog_session(settings) as (session, canonical):
            resolver = MarketPhaseResolver(session)
            market = MarketDataService(MarketCatalog(session, canonical), CanonicalMonthlyStore(canonical))
            require(catalog_day_ready(session, products, day), _QUIET_REQUIRED)
            phases, windows, subscriptions, upcoming = {}, {}, {}, []
            observed_prefix = False
            close = timedelta(seconds=60)
            for product in sorted(old_products | set(products)):
                phase = resolver.resolve(product, now)
                # The retiring product is still relevant to the predecessor's
                # quiescence, even though its public market endpoints are gone.
                starts = session_windows_for_trading_day(
                    session, exchange=market.catalog.exchange_for_symbol(product), symbol=product, trading_day=day,
                )
                future = [window for window in starts if window.start > now]
                require(phase.phase is MarketPhase.CLOSED and phase.trading_day in (None, day)
                        and future and phase.next_session_start == future[0].start
                        and future[0].start > now + timedelta(seconds=660)
                        and all(window.start > now or window.end + close < now
                                for window in starts), _QUIET_REQUIRED)
                next_phase = resolver.resolve(product, future[0].start)
                require(next_phase.phase is MarketPhase.TRADING and next_phase.trading_day == day
                        and next_phase.current_session == future[0], _QUIET_REQUIRED)
                if product not in old_products:
                    require(len(future) == len(starts), _QUIET_REQUIRED)
                observed_prefix |= any(window.end < now for window in starts)
                if product in products:
                    phases[product] = {"phase": phase.phase.value}
                    windows[product] = [[v.start.isoformat(), v.end.isoformat()] for v in starts]
                    subscriptions[product] = market.dominant_segment_for_day(product, day).contract
                upcoming.append(future[0].start)
            require(observed_prefix, _QUIET_REQUIRED)
            facts = catalog_day_fingerprint(session, products, day)
        return {"prior_day": day.isoformat(), "first_session": min(upcoming).isoformat(),
                "subscriptions": subscriptions, "phases": phases, "sessions_sha256": _evidence_hash(windows),
                "catalog_sha256": facts, "mode": "closed_idle"}

    def _quiet_proof(self, settings, day, subscriptions):
        database, canonical = self._storage(settings)
        with _redis(settings["REDIS_URL"]) as client:
            require_formal_tick_binding(client, database, canonical)
            initial = formal_tick_initial_day(client)
            require(initial is not None and initial <= day, _JOURNAL_REQUIRED)
            proof, _, staged = _same_day_tick_proof(client, day, subscriptions, admit_index=self.admit_index)
            return {**proof, "initial_day": initial.isoformat(),
                    "redis_instance": redis_instance(client)}, staged

    def _check_retained(self, plan, settings, *, staged=None):
        authority = plan["authority"]
        previous = authority["retained_tick"]
        proof, selected = self._quiet_proof(settings, date.fromisoformat(plan["day"]), authority["subscriptions"])
        require(proof == {key: previous[key] for key in proof}
                and (staged is None or selected is staged), _JOURNAL_REQUIRED)
        return selected

    def stage(self, plan, settings, *, may_exist):
        self._check_retained(plan, settings)
        authority = plan["authority"]
        previous = authority["retained_tick"]
        with _redis(settings["REDIS_URL"]) as client:
            require(redis_instance(client) == plan["target_instance"], _JOURNAL_REQUIRED)
            _commit_same_day_selection(
                client, date.fromisoformat(plan["day"]), authority["subscriptions"],
                {key: previous[key] for key in ("selection_sha256", "prior_subscription_json", "streams")}, may_exist=may_exist,
                admit_index=self.admit_index,
            )

    def verify_staged(self, plan, settings):
        self._check_retained(plan, settings, staged=True)

    def read_target(self, plan, *, bound):
        settings, observed_hash = self.settings()
        require(observed_hash == plan["config_sha256"], "MARKET_DIRECT_START_CONFIG_DRIFT")
        if not bound:
            return "scope_staged" if self._check_retained(plan, settings) else "retained"
        database, canonical = self._storage(settings)
        authority = plan["authority"]
        day = date.fromisoformat(plan["day"])
        with _redis(settings["REDIS_URL"]) as client:
            require_formal_tick_binding(client, database, canonical)
            initial = formal_tick_initial_day(client)
            retained = client.get(_retained_subscription_key(day))
            prior = authority["retained_tick"]
            require(redis_instance(client) == plan["target_instance"]
                    and initial == date.fromisoformat(prior["initial_day"])
                    and RedisLiveStore(client).subscriptions(day) == authority["subscriptions"]
                    and ObservationStream(client, kind="source").registered_day("live") == day
                    and retained is not None and _text(retained) == prior["prior_subscription_json"],
                    _JOURNAL_REQUIRED)
            if self.admit_index:
                _verify_bound_index_prefix(client, day, plan)
        return "bound"

    def _ready_on_target(self, plan, settings, args, *, feed):
        authority = plan["authority"]
        window = {**authority, "window_end": authority["first_session"]}
        if not self._active_target_ready({**plan, "authority": window}, settings, args, feed=feed):
            return None
        return True

    def start_new(self, plan, *, verify_running_only):
        # For the quiet window, no replayed or synthetic minute can establish
        # that intake is already live. The published subscription is read back.
        proof = super().start_new(plan, verify_running_only=verify_running_only)
        return {**proof, "activation_mode": "same_day_quiet_window", "subscriptions": proof["products"]}


class QuietWindowIndexAdmissionHost(QuietWindowMarketStartHost, IndexAdmissionMarketStartHost):
    """Admit IC and IM before their first session on an already registered day."""

    admit_index = True

    def authority(self, settings, root, day):
        from app.runtime_workstation_schema import verify_installed_schema

        commit = self.prior["archive_commit"] if self.prior is not None else self._check_old(self.bindings())
        verify_installed_schema(root, settings["DATABASE_URL"])
        facts = self.closed_day_authority(settings, day)
        proof, staged = self._quiet_proof(settings, day, facts["subscriptions"])
        require(self.prior is not None or not staged, _JOURNAL_REQUIRED)
        return {**facts, "scope_change": INDEX_ADMISSION,
                "retained_tick": {**proof, "archive_commit": commit, "quiet_window": True}}

    def check_predecessor_quiescent(self, previous, plan, settings, attempt):
        self._check_retained(plan, settings, staged=False)
        feed = previous.services["market-feed"]
        state = read_service_state("market-feed", runtime_dir=self.directory) or {}
        authority = plan["authority"]
        phases = {product: authority["phases"][product] for product in self.predecessor_products()}
        with _redis(settings["REDIS_URL"]) as client:
            require(state.get("phase") == "active" and state.get("ready") is True
                    and owner_process_matches(state, feed)
                    and self._feed_closed_healthy(feed, state, {**authority, "phases": phases}, redis=client),
                    _OWNER_REQUIRED)
        self._check_admission_calendars(previous)

    def stage(self, plan, settings, *, may_exist):
        fresh = self.closed_day_authority(settings, date.fromisoformat(plan["day"]))
        require(monotonic() < self.deadline and all(plan["authority"][key] == value for key, value in fresh.items()),
                _QUIET_REQUIRED)
        super().stage(plan, settings, may_exist=may_exist)

    def check_admission_restore(self, old, plan, settings):
        self._check_retained(plan, settings, staged=False)
        self._check_admission_restore_window(old, plan)
