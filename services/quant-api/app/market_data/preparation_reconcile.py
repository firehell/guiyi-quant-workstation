"""Read back one completed maintenance scope, never fetch or republish bars."""

import argparse
from contextlib import contextmanager
from datetime import UTC, date, datetime
import hashlib
import json
from pathlib import Path
import re

from app.market_data.contract_preparation import (
    FREQUENCIES, PreparationDemand, PreparationError, _digest, _safe_code,
)
from app.market_data.contract_preparation_retention import retained_reservations, unique_json_fields
from app.market_data.contract_preparation_runtime import (
    build_contract_preparation, contract_preparation_state_path, operational_preparation_scopes,
)


def _require(condition, reason):
    if not condition:
        raise PreparationError("PREPARATION_RECONCILE_" + reason)


def _verified_receipt(demand, frequency, unit, digest):
    from app.market_data.after_market_history import _bytes
    from app.runtime_handover import runtime_directory

    _require(re.fullmatch("[a-f0-9]{64}", digest or ""), "RECEIPT_REQUIRED")
    directory = runtime_directory() / "market-foundation" / "manual-maintenance" / demand.product / demand.contract
    path = directory / (digest + ".json")
    _require(path.resolve() == path, "UNSAFE_PATH")
    raw = _bytes(path, max_bytes=512_000)
    report = json.loads(raw, object_pairs_hook=unique_json_fields)
    _require(hashlib.sha256(raw).hexdigest() == digest and report["schema_version"] == 2
             and report["command"] == "data.contract-warmup" and report["readonly"] is False
             and report["symbol"] == demand.product and report["contract"] == demand.contract
             and report["frequency"] == frequency and report["provider"] == "rqdata"
             and report["effective_window"] == {"start": demand.listed_date.isoformat(),
                                                "through": demand.through.isoformat()}
             and report["status"] == "passed" and report["applied"] > 0
             and report["blocked"] == report["failed"] == 0 and not report["failures"]
             and re.fullmatch("[a-f0-9]{64}", report["plan_sha256"])
             and report["plan_sha256"] != unit["plan_sha256"], "RECEIPT_MISMATCH")


def _reserved(unit, budget, contract_key):
    history = unit.get("history", [])
    _require(len(history) == unit["attempts"] and all(
        history[-1].get(key) == unit.get(key) for key in (
            "status", "plan_sha256", "started_at", "reserved_requests", "reserved_bars", "reason"
        )), "HISTORY_DRIFT")
    for name in ("requests", "bars"):
        amounts = [item.get("reserved_" + name) for item in history]
        _require(all(type(cost) is int and cost >= 0 for cost in amounts)
                 and budget["contracts"][contract_key][name] >= sum(amounts)
                 and budget[name] == sum(c[name] for c in budget["contracts"].values()), "BUDGET_DRIFT")


def _read_plan(preparation, demand, state, receipt):
    record = state["requests"].get(demand.key)
    _require(record and record["identity"]["trading_day"] == demand.trading_day.isoformat()
             and set(record["units"]) == set(FREQUENCIES), "SCOPE_MISMATCH")
    protected = retained_reservations(state)
    budget = state["budgets"].get(demand.trading_day.isoformat(), {})
    changes = {}
    linked = None
    for freq, unit in record["units"].items():
        if unit["status"] == "READY":
            continue
        _require((demand.key, freq) not in protected, "PROTECTED")
        _require(unit["status"] in {"WAITING_DEPENDENCY", "READBACK_REQUIRED"}, "ACTIVE")
        if unit["attempts"]:
            _require(unit["status"] == "READBACK_REQUIRED", "ACTIVE")
            _reserved(unit, budget, demand.contract_key)
            _verified_receipt(demand, freq, unit, receipt)
            linked = freq
        changes[freq] = unit["status"]
    if changes:
        _require(not receipt or linked, "UNEXPECTED_RECEIPT")
        for freq in FREQUENCIES:
            _require(preparation.readback(demand, freq), "INCOMPLETE")
    fingerprint = _digest((state["binding_id"], demand.key, record, budget, receipt))
    return {"contract": demand.contract, "through": demand.through.isoformat(),
            "plan_sha256": fingerprint, "previous": changes, "receipt_sha256": receipt}


def reconcile(preparation, authority, *, expected=None, receipt=None):
    """Dry run needs no file creation. Apply locks in the same order as normal tick."""
    if expected is None:
        with authority(False) as (demand, _):
            return _read_plan(preparation, demand, preparation.snapshot(), receipt)
    _require(re.fullmatch("[a-f0-9]{64}", expected), "INVALID_PLAN")
    with preparation._exclusive() as locked:
        _require(locked, "BUSY")
        with authority(True) as (demand, lease):
            state = preparation.snapshot()
            plan = _read_plan(preparation, demand, state, receipt)
            if not plan["previous"]:
                return plan
            _require(plan["plan_sha256"] == expected and preparation.snapshot() == state, "DRIFT")
            now = datetime.now(UTC).isoformat()
            for freq in plan["previous"]:
                unit = state["requests"][demand.key]["units"][freq]
                unit["reconciliation"] = {"from_status": unit["status"], "reason": unit.pop("reason", None),
                                          "plan_sha256": expected, "receipt_sha256": receipt if unit["attempts"] else None, "at": now}
                unit.update(status="READY", validated_at=now)
            lease.assert_held()
            preparation._write(state)
            _require(preparation.snapshot() == state, "COMMIT_UNKNOWN")
            return plan


def run(contract, day, through, *, expected=None, receipt=None):
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from app.db.url import normalize_database_url
    from app.private_settings import private_dependency_settings
    from app.market_data.catalog import MarketCatalog
    from app.market_data.composition import build_database_coverage_source
    from app.market_data.day_preparation import catalog_day_ready
    from app.market_data.market_data_service import MarketDataService
    from app.market_data.operational_universe import load_operational_products
    from app.market_data.storage import CanonicalMonthlyStore

    match = re.fullmatch(r"([A-Z]{1,4})[0-9]{3,4}", contract)
    products = load_operational_products()
    _require(match and match[1].lower() in products, "INVALID_CONTRACT")
    product = match[1].lower()
    values, _ = private_dependency_settings(contract_preparation_state_path().with_name("market-minute.env"))
    root = Path(values["GUIYI_CANONICAL_DATA_ROOT"])
    engine = create_engine(normalize_database_url(values["DATABASE_URL"]),
                           connect_args={"options": "-c default_transaction_read_only=on"})
    factory = sessionmaker(bind=engine)

    @contextmanager
    def authority(lock):
        with factory() as session:
            catalog = MarketCatalog(session, root)
            lease = catalog.acquire_maintenance_lock() if lock else None
            _require(not lock or lease, "MAINTENANCE_BUSY")
            try:
                service = MarketDataService(catalog, CanonicalMonthlyStore(root))
                _require(catalog_day_ready(session, (product,), day)
                         and service.dominant_segment_for_day(product, day).contract == contract
                         and build_database_coverage_source(session).latest_complete_day((product,)) >= through,
                         "AUTHORITY_DRIFT")
                fact = catalog.contract_fact(product, contract)
                frequencies, scope = operational_preparation_scopes(products)[product]
                yield PreparationDemand(product, contract, day, fact.listed_date, fact.expired_date,
                                        through, frequencies, scope), lease
            finally:
                if lease:
                    lease.release()
    try:
        prep = build_contract_preparation(factory, canonical_root=root, products=products, formal_minute=True)
        return reconcile(prep, authority, expected=expected, receipt=receipt)
    finally:
        engine.dispose()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--contract", required=True)
    parser.add_argument("--trading-day", required=True, type=date.fromisoformat)
    parser.add_argument("--through", required=True, type=date.fromisoformat)
    parser.add_argument("--receipt-sha256")
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--expected-plan-sha256")
    args = parser.parse_args()
    if args.apply != (args.expected_plan_sha256 is not None):
        parser.error("--apply and --expected-plan-sha256 must be supplied together")
    try:
        result = run(args.contract, args.trading_day, args.through,
                     expected=args.expected_plan_sha256, receipt=args.receipt_sha256)
        print(json.dumps({"readonly": not args.apply, **result}))
    except Exception as exc:
        print(json.dumps({"status": "blocked", "reason": _safe_code(exc)}))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
