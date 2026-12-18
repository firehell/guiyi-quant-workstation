"""Normal Market-process historical preparation; no Reference/provider coupling."""
from __future__ import annotations

from copy import deepcopy
from datetime import UTC, date, datetime, timedelta
import hashlib
import json
import os
import re
import stat
from pathlib import Path
from threading import Event, Thread

from app.market_data.contract_preparation import (
    ContractPreparation, FREQUENCIES, STATES, VERSION, PreparationDemand, PreparationPlan, PreparationError, _digest, _safe_code, enqueue_request,
)
from app.market_data import contract_preparation_retention as retention
from app.market_data.market_phase import MarketPhase
from app.market_data.product_retirement import (
    MARKET_FOUNDATION_RETIRED_PRODUCTS, PRODUCT_RETIREMENT_43_DELTA, PRODUCT_RETIREMENT_44_DELTA, PRODUCT_RETIREMENT_51_DELTA, assert_not_retired,
)


def contract_preparation_state_path():
    # Stable across approved release worktree switches; never rooted in checkout.
    return Path.home() / "Library/Application Support/GuiyiQuant/market-contract-preparation.json"


def preparation_handoff_digest(path=None, *, candidate_root=None, expected_binding_id=None, require_state=False):
    """Read the durable preparation frontier while the old writer is fenced."""
    path = path if path is not None else contract_preparation_state_path()
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        if require_state or expected_binding_id == retention.RETAINED_BINDING_ID:
            raise PreparationError("CONTRACT_PREPARATION_RETENTION_UNPROVEN") from None
        return None
    except OSError:
        raise PreparationError("CONTRACT_PREPARATION_HANDOFF_UNPROVEN") from None
    try:
        with os.fdopen(fd, "rb") as stream:
            info = os.fstat(stream.fileno())
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                    or info.st_mode & 0o077 or info.st_size > 16_000_000):
                raise ValueError
            raw = stream.read(16_000_001)
        value = json.loads(raw, object_pairs_hook=retention.unique_json_fields)
        if (len(raw) != info.st_size or value["version"] != VERSION
                or not isinstance(value["budgets"], dict)):
            raise ValueError
        units = [(key, frequency, unit) for key, record in value["requests"].items()
                 for frequency, unit in record["units"].items()]
        if any(unit["status"] not in STATES or type(unit["attempts"]) is not int
               or unit["attempts"] not in {0, 1, 2} for _, _, unit in units):
            raise ValueError
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        raise PreparationError("CONTRACT_PREPARATION_HANDOFF_UNPROVEN") from None
    try:
        if expected_binding_id and value.get("binding_id") != expected_binding_id:
            raise ValueError
        retained = retention.retained_reservations(value)
    except (ValueError, TypeError, KeyError, AttributeError):
        raise PreparationError("CONTRACT_PREPARATION_RETENTION_UNPROVEN") from None
    if any(
        unit["status"] == "INFLIGHT"
        or (unit["attempts"] and (key, frequency) not in retained
            and (unit["status"] == "READBACK_REQUIRED" or (retained and unit["status"] != "READY")))
        for key, frequency, unit in units
    ):
        raise PreparationError("CONTRACT_PREPARATION_READBACK_REQUIRED")
    if retained:
        try:
            if expected_binding_id is not None and expected_binding_id != retention.RETAINED_BINDING_ID:
                raise ValueError
            retention.verify_retention_candidate(candidate_root)
        except (OSError, ValueError):
            raise PreparationError("CONTRACT_PREPARATION_RETENTION_UNPROVEN") from None
    return hashlib.sha256(raw).hexdigest()


def preparation_binding_id(database, canonical_root, products, *, formal_minute):
    host = {"catalog": database.render_as_string(hide_password=True), "canonical_root": str(Path(canonical_root).resolve())}
    scope = set(products) | PRODUCT_RETIREMENT_43_DELTA | PRODUCT_RETIREMENT_44_DELTA | PRODUCT_RETIREMENT_51_DELTA
    if formal_minute:
        scope.update(MARKET_FOUNDATION_RETIRED_PRODUCTS)
        # The approved ledger predates IC/IM. Bind only this existing ledger to
        # the extended formal scope and keep every original request key.
        if {"ic", "im"} <= scope:
            predecessor = _digest({**host, "products": sorted(scope - {"ic", "im"})})
            if predecessor == retention.RETAINED_BINDING_ID:
                return predecessor
    return _digest({**host, "products": sorted(scope)})


def loaded_live_uses_formal_minute(binding):
    from app.runtime_identity import launchd_environments, read_launchd_service

    if not binding.enabled:
        return False
    output = read_launchd_service(binding.label, root=Path(binding.root))
    if output is None:
        return False
    return any(
        Path(env.get("GUIYI_RUNTIME_ENV", "")).name == "market-minute.env"
        or env.get("GUIYI_MARKET_SOURCE") == "rqdata_minute"
        for env in launchd_environments(output)
    )


def verify_live_preparation_handoff(candidate_root, *, formal_minute=False):
    """Resolve the target preparation identity using the stable formal minute settings."""
    from app.db.url import normalize_database_url
    from app.market_data.operational_universe import load_operational_products
    from app.private_settings import private_dependency_settings
    from sqlalchemy.engine import make_url

    path = contract_preparation_state_path()
    settings_path = path.with_name("market-minute.env")
    expected = None
    if formal_minute or os.path.lexists(settings_path):
        try:
            values, _ = private_dependency_settings(settings_path)
            universe = Path(candidate_root) / "data/universe"
            products = load_operational_products(universe / "operational_products.txt",
                active_path=universe / "active_products.txt", retired_path=universe / "retired_products.txt")
            expected = preparation_binding_id(make_url(normalize_database_url(values["DATABASE_URL"])),
                values["GUIYI_CANONICAL_DATA_ROOT"], products, formal_minute=True)
        except (KeyError, OSError, ValueError):
            raise PreparationError("CONTRACT_PREPARATION_HANDOFF_UNPROVEN") from None
    # A reviewed state must never enter a different candidate namespace. An
    # empty authority here is only applicable to unrelated legacy hosts.
    return preparation_handoff_digest(path, candidate_root=Path(candidate_root),
                                      expected_binding_id=expected or "", require_state=expected is not None)


def build_contract_preparation_requester(*, state_path=None):
    """Safe consumer rendezvous, deliberately constructing no provider or manager."""
    path = Path(state_path) if state_path is not None else contract_preparation_state_path()
    def request(product, contract, trading_day, frequencies):
        assert_not_retired(product)
        return enqueue_request(path, product, contract, trading_day, frequencies)
    return request


def discover_demands(*, now, products, resolver, scopes, dominant, contract_fact, completed_day,
                     confirmed=None):
    """Use the next actual Session only after the previous owner is complete."""
    demands = []
    for product in products:
        if product not in scopes:
            continue
        days = set()
        closed_now = False
        opening = None
        for instant in (now, now + timedelta(minutes=30)):
            phase = resolver.resolve(product, instant)
            if instant == now:
                closed_now = phase.phase is MarketPhase.CLOSED
                opening = getattr(phase, "next_session_start", None)
            if phase.phase is MarketPhase.UNKNOWN:
                raise ValueError("CONTRACT_PREPARATION_AUTHORITY_UNAVAILABLE")
            if phase.phase in {MarketPhase.TRADING, MarketPhase.BREAK}:
                if phase.trading_day is None:
                    raise ValueError("CONTRACT_PREPARATION_AUTHORITY_UNAVAILABLE")
                days.add(phase.trading_day)
        cutoff = None
        if closed_now:
            # CLOSED.trading_day is a civil/display fact. Recovery after a night
            # close uses only the existing resolver's latest started Session.
            owner = resolver.completed_observation_trading_day(product, now)
            if owner is None:
                if not days:
                    raise ValueError("CONTRACT_PREPARATION_AUTHORITY_UNAVAILABLE")
            else:
                cutoff = completed_day(product)
                if type(cutoff) is not date or cutoff > owner:
                    raise ValueError("CONTRACT_PREPARATION_AUTHORITY_UNAVAILABLE")
                if cutoff < owner:
                    days.add(owner)
                elif not days and confirmed is not None and opening and opening > now:
                    # Resolve the opening itself: an evening or Friday night may
                    # belong to another civil date. Never advance metadata here.
                    next_phase = resolver.resolve(product, opening)
                    day = next_phase.trading_day
                    if (next_phase.phase is not MarketPhase.TRADING or day is None
                            or day <= cutoff or not confirmed(product, day)):
                        raise PreparationError("CONTRACT_PREPARATION_NEXT_DAY_PENDING")
                    days.add(day)
        for day in sorted(days):
            if cutoff is None:
                cutoff = completed_day(product)
            contract = dominant(product, day)
            fact = contract_fact(product, contract)
            frequencies, fingerprint = scopes[product]
            demands.append(PreparationDemand(
                product, contract, day, fact.listed_date, fact.expired_date,
                cutoff, frequencies, fingerprint,
            ))
    return tuple(demands)


def operational_preparation_scopes(products):
    """Use the bound Market universe and its physical history frequencies."""
    return {
        product: (FREQUENCIES, _digest(("operational_products", product, FREQUENCIES)))
        for product in products
    }


def build_contract_preparation(session_factory, *, canonical_root, products, state_path=None,
                               manager_factory=None, clock=None, formal_minute=False):
    """Native plan/apply composition, using independent sessions for MDS readback."""
    from app.market_data.catalog import MarketCatalog
    from app.market_data.composition import build_historical_data_manager, build_database_coverage_source
    from app.market_data.market_data_service import MarketDataService
    from app.market_data.storage import CanonicalMonthlyStore
    from app.market_data.historical_data_manager import ContractWarmupRequest
    from app.market_data.market_phase import MarketPhaseResolver
    from app.market_data.domain import BarFrequency, ContractTradingDayQuery
    from app.market_data.domain import RQDATA_INTRADAY_HISTORY_START
    actual_clock = clock or (lambda: datetime.now(UTC))
    manager_factory = manager_factory or build_historical_data_manager
    products = tuple(products)
    root = Path(canonical_root).resolve()
    path = Path(state_path) if state_path is not None else contract_preparation_state_path()
    retired = PRODUCT_RETIREMENT_43_DELTA | PRODUCT_RETIREMENT_44_DELTA | PRODUCT_RETIREMENT_51_DELTA
    if formal_minute:
        retired |= MARKET_FOUNDATION_RETIRED_PRODUCTS
    # Keep the original ledger binding and unresolved reservations across the
    # Market cutover. New demand is confined to the bound operational universe.
    # Database identity remains private: only its hash is persisted.
    with session_factory() as session:
        binding_id = preparation_binding_id(session.get_bind().url, root, products, formal_minute=formal_minute)

    def read_service(session):
        return MarketDataService(MarketCatalog(session, root), CanonicalMonthlyStore(root))

    def admitted(session, now, selected_products):
        from app.market_data.day_preparation import catalog_day_ready
        catalog = MarketCatalog(session, root)
        coverage = build_database_coverage_source(session)
        data = read_service(session)
        return discover_demands(
            now=now, products=selected_products, resolver=MarketPhaseResolver(session),
            scopes=operational_preparation_scopes(products),
            dominant=lambda product, day: data.dominant_segment_for_day(product, day).contract,
            contract_fact=catalog.contract_fact,
            completed_day=lambda product: coverage.latest_complete_day_with_refresh_at((product,), now=now)[0],
            confirmed=lambda product, day: catalog_day_ready(session, (product,), day),
        )

    waiting_authority = {}

    def discover(now):
        demands, waiting = [], {}
        previous = {}
        for product in products:
            # Normal discovery isolates independent operational products. A
            # missing published rank1/Session/contract fact grants no attempt and
            # cannot prevent another product's proved identity from preparing.
            try:
                with session_factory() as session:
                    selected = admitted(session, now, (product,))
                    demands.extend(selected)
                    for item in selected:
                        try:
                            previous[item.key] = read_service(session).dominant_segment_for_day(
                                product, item.through).contract
                        except Exception:
                            # Comparison is optional; never use it as the new rank.
                            previous[item.key] = None
            except Exception as error:
                code = _safe_code(error)
                waiting[product] = {"product": product, "status": "WAITING_AUTHORITY",
                                    "reason": code if code != "CONTRACT_PREPARATION_FAILED"
                                    else "CONTRACT_PREPARATION_AUTHORITY_UNAVAILABLE"}
        waiting_authority.clear()
        waiting_authority.update(waiting)
        preparation.current = tuple((item, previous[item.key]) for item in demands)
        # Reserve the short preparation window for changed contracts first.
        return tuple(sorted(demands, key=lambda item: previous[item.key] == item.contract))

    def native_request(demand, frequency, *, apply=False, plan_sha256=None):
        return ContractWarmupRequest(demand.product, demand.contract, demand.through,
                                     frequency=frequency, apply=apply, expected_plan_sha256=plan_sha256)

    def plan(demand, frequency, check):
        with session_factory() as session:
            manager = manager_factory(session, data_root=root)
            frozen = manager.contract_warmup(native_request(demand, frequency), check_budget=check).plan
            if (frozen.listed_date != demand.listed_date or frozen.expired_date != demand.expired_date
                    or frozen.requested_through != demand.through):
                raise ValueError("CONTRACT_PREPARATION_IDENTITY_DRIFT")
            targets = [t for t in frozen.target_windows if t["dataset"][3] == frequency]
            return PreparationPlan(frozen.plan_sha256, frozen.provider_request_count, frozen.expected_bar_count,
                                   tuple(sorted({f"{t['year']:04}-{t['month']:02}" for t in targets})),
                                   sum(t["missing_bar_count"] for t in targets))

    def apply(demand, frequency, frozen, reserve, check):
        with session_factory() as session:
            manager = manager_factory(session, data_root=root)
            def before_apply():
                # One fresh read-only authority transaction under the native
                # global lease. Queued work cannot reuse an earlier Session/day,
                # lifecycle, rank1, scope or completed-cutoff admission.
                from app.db.readonly import readonly_transaction
                with session_factory() as authority_session, readonly_transaction(authority_session, timeout_seconds=20):
                    current = admitted(authority_session, actual_clock(), (demand.product,))
                    if demand not in current:
                        raise PreparationError("CONTRACT_PREPARATION_AUTHORITY_DRIFT")
                reserve()
            receipt = manager.contract_warmup(
                native_request(demand, frequency, apply=True, plan_sha256=frozen.plan_sha256),
                before_apply=before_apply, check_budget=check,
            )
            reasons = {item.get("reason_code") for item in receipt.failures}
            if reasons == {"maintenance_locked"}:
                return {"status": "busy"}
            reason = next(iter(reasons)) if len(reasons) == 1 else None
            return {"status": receipt.status, "applied": receipt.applied, "reason": reason}

    def readback(demand, frequency):
        # Fresh transaction, fresh MDS/store; no stale ORM/cache proof from apply.
        with session_factory() as session:
            manager = manager_factory(session, data_root=root)
            frozen = manager.contract_warmup(native_request(demand, frequency)).plan
            if frozen.target_windows:
                return False
            data = read_service(session)
            data.query_contract_trading_days(ContractTradingDayQuery(
                demand.product, demand.contract, BarFrequency(frequency),
                max(demand.listed_date, RQDATA_INTRADAY_HISTORY_START)
                if frequency in {"1m", "5m", "15m", "30m", "60m"} else demand.listed_date, demand.through,
            ))
            return True

    preparation = ContractPreparation(state_path=path, binding_id=binding_id,
                                      discover=discover, plan=plan, apply=apply, readback=readback,
                                      retained_products=retired, event_clock=lambda: datetime.now(UTC))
    preparation.current = ()
    preparation.authority_waiting = lambda: tuple(dict(waiting_authority[product]) for product in sorted(waiting_authority))
    return preparation


class ContractPreparationWorker:
    """One background thread in Market process, separate from quotes/Reference."""
    def __init__(self, preparation, *, interval=60, clock=None):
        self.preparation = preparation
        self.interval = interval
        self.clock = clock or (lambda: datetime.now(UTC))
        self._stop = Event()
        self._thread = None
        self.error = None
        self._summary = {"error": None, "counts": {}, "active": [], "active_truncated": False, "budgets": {},
                         "authority_waiting": [], "authority_waiting_truncated": False}
        if hasattr(preparation, "on_write"):
            preparation.on_write = self._cache_state
        self._original_apply = preparation.apply if hasattr(preparation, "apply") else None
        if self._original_apply is not None:
            def guarded_apply(demand, frequency, frozen, reserve, check):
                def boundary():
                    if self._stop.is_set():
                        raise PreparationError("CONTRACT_PREPARATION_SHUTDOWN")
                    check()
                return self._original_apply(demand, frequency, frozen, reserve, boundary)
            preparation.apply = guarded_apply

    def start(self):
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = Thread(target=self._run, name="market-contract-preparation", daemon=True)
        self._thread.start()

    def _run(self):
        while not self._stop.is_set():
            try:
                self.error = self.preparation.tick(self.clock())
            except Exception:
                self.error = "CONTRACT_PREPARATION_FAILED"
            try:
                self._cache_state(self.preparation.snapshot())
            except Exception:
                self._summary = {"error": "CONTRACT_PREPARATION_STATE_INVALID", "counts": {},
                                 "active": [], "active_truncated": False, "budgets": {},
                                 "authority_waiting": [], "authority_waiting_truncated": False}
            self._stop.wait(self.interval)

    def stop(self, *, timeout=5):
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout)
            if self._thread.is_alive():
                raise RuntimeError("CONTRACT_PREPARATION_DRAIN_PENDING")

    def _cache_state(self, state):
        """Background-only in-memory summary; durable publication calls this per unit."""
        from app.market_data.preparation_status import current_rows
        counts, active = {}, []
        retained_products = getattr(self.preparation, "retained_products", frozenset())
        current = getattr(self.preparation, "current", None)
        rows = current_rows(current, state) if current is not None else None
        requests = (state["requests"].values() if rows is None else
                    ({"identity": row, "units": row["units"]} for row in rows))
        for request in requests:
            identity = request.get("identity", {})
            if identity.get("product") in retained_products:
                continue
            for frequency, unit in request["units"].items():
                status = unit["status"]
                counts[status] = counts.get(status, 0) + 1
                if status == "READY":
                    continue
                reason = unit.get("reason")
                if reason is not None and (not isinstance(reason, str) or not re.fullmatch(r"[A-Z_]{1,100}", reason)):
                    reason = "CONTRACT_PREPARATION_READBACK_REQUIRED"
                active.append({"product": identity["product"], "contract": identity["contract"],
                               "trading_day": identity["trading_day"], "frequency": frequency,
                               "status": status, "reason": reason})
        priority = {"INFLIGHT": 0, "WAITING_SOURCE": 1, "WAITING_LEASE": 2, "PENDING": 3, "WAITING_DEPENDENCY": 4}
        active.sort(key=lambda item: (priority.get(item["status"], 5),
                                     -date.fromisoformat(item["trading_day"]).toordinal(), item["product"], item["frequency"]))
        budgets = {day: {field: state["budgets"][day][field] for field in ("requests", "bars")}
                   for day in sorted(state.get("budgets", {}))[-3:]}
        authority_waiting = (self.preparation.authority_waiting()
                             if hasattr(self.preparation, "authority_waiting") else ())
        if authority_waiting:
            counts["WAITING_AUTHORITY"] = len(authority_waiting)
        self._summary = {"error": self.error, "counts": counts, "active": active[:16],
                         **({"rows": rows} if rows is not None else {}),
                         "active_truncated": len(active) > 16, "budgets": budgets,
                         "authority_waiting": [dict(item) for item in authority_waiting[:16]],
                         "authority_waiting_truncated": len(authority_waiting) > 16}

    def snapshot(self):
        # Quote/heartbeat threads only copy this bounded cache. No filesystem,
        # Catalog, archive, provider or cross-process lock access is permitted.
        summary = self._summary
        return {"running": self._thread is not None and self._thread.is_alive(),
                **({"rows": deepcopy(summary["rows"])} if "rows" in summary else {}),
                "error": summary["error"], "counts": dict(summary["counts"]),
                "active": [dict(item) for item in summary["active"]],
                "active_truncated": summary["active_truncated"],
                "budgets": {day: dict(value) for day, value in summary["budgets"].items()},
                "authority_waiting": [dict(item) for item in summary["authority_waiting"]],
                "authority_waiting_truncated": summary["authority_waiting_truncated"]}
