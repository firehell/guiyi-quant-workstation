"""Read-only inventory of the inputs and legacy streams for the Newow backfill."""

from datetime import date, datetime
from pathlib import Path
import re
from typing import get_args

from sqlalchemy import func, select

from app.db.readonly import readonly_transaction
from app.market_data.operational_universe import load_operational_products
from app.models.market_tables import MainContractMap, MarketDataset, MarketPartition
from app.reference_trading.models import ReferenceStream

from .contracts import Frequency, eligibility, guided_choices
from .plus_inputs import SHANGHAI
from .worker import Settings


def _local_day(value: datetime) -> date:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("NAIVE_MARKET_TIMESTAMP")
    return value.astimezone(SHANGHAI).date()


def _minute_file_exists(bundle: Path, contract: str) -> bool:
    if re.fullmatch(r"[A-Z]{1,8}\d{3,4}", contract) is None:
        raise ValueError("INVALID_PHYSICAL_CONTRACT")
    path = bundle / "h5" / "future" / f"{contract}.h5"
    return path.is_file() and path.resolve() == path


def inventory_newow(through: date, *, session_factory, bundle: Path | None = None) -> dict:
    products = tuple(sorted(load_operational_products()))
    frequencies = get_args(Frequency)
    native = {row["strategy_id"]: row for row in eligibility() if row["strategy_id"].startswith("newow_")}
    if bundle is None:
        bundle = Settings.local().bundle_path()
    if bundle is not None:
        bundle = bundle.resolve(strict=True)
        if not (bundle / "h5" / "future").is_dir():
            raise ValueError("PLUS_EXECUTION_MINUTES_MISSING")

    mapping = MainContractMap
    dataset, partition = MarketDataset, MarketPartition
    partition_start = func.coalesce(partition.source_coverage_start, partition.coverage_start)
    partition_end = func.coalesce(partition.source_coverage_end, partition.coverage_end)
    with session_factory() as session, readonly_transaction(session, timeout_seconds=60):
        physical = session.execute(
            select(dataset.symbol, dataset.frequency, func.min(partition_start), func.max(partition_end))
            .join(partition, partition.dataset_id == dataset.id)
            .where(dataset.kind == "contract", dataset.symbol.in_(products), dataset.frequency.in_(frequencies))
            .group_by(dataset.symbol, dataset.frequency)
        )
        coverage = {
            (symbol, frequency): {"first_endpoint_day": _local_day(start), "last_endpoint_day": _local_day(end)}
            for symbol, frequency, start, end in physical if start is not None and end is not None
        }
        mapped_days = session.execute(
            select(mapping.symbol, mapping.trade_date, mapping.contract_code, mapping.created_at)
            .where(mapping.symbol.in_(products), mapping.trade_date <= through, mapping.rank == 1)
            .order_by(mapping.symbol, mapping.trade_date)
        ).all()
        strategy = func.replace(ReferenceStream.strategy_code, "-", "_")
        reference = session.execute(
            select(ReferenceStream.recording_mode, ReferenceStream.enabled, func.count())
            .where(strategy.in_(tuple(native)))
            .group_by(ReferenceStream.recording_mode, ReferenceStream.enabled)
            .order_by(ReferenceStream.recording_mode, ReferenceStream.enabled)
        ).all()

    minute_file = {
        contract: _minute_file_exists(bundle, contract)
        for contract in sorted({row.contract_code for row in mapped_days})
    } if bundle is not None else {}
    mapped: dict[str, list[tuple[date, str, datetime]]] = {product: [] for product in products}
    for symbol, day, contract, created in mapped_days:
        mapped[symbol].append((day, contract, created))

    scopes = []
    for product in products:
        rows = mapped[product]
        missing = {}
        for day, contract, _ in rows:
            if minute_file.get(contract) is False:
                period = missing.setdefault(contract, {"from": day, "through": day, "mapped_days": 0})
                period["through"] = day
                period["mapped_days"] += 1
        scopes.append({
            "product": product,
            "physical_catalog_envelopes": {f: coverage.get((product, f)) for f in frequencies},
            "mapped_first_day": rows[0][0] if rows else None,
            "mapped_last_day": rows[-1][0] if rows else None,
            "mapped_days": len(rows),
            "mapping_inserted_after_trading_day": sum(_local_day(created) > day for day, _, created in rows),
            "missing_plus_minute_files": missing if bundle is not None else None,
        })
    trial_count = sum(
        row["status"] == "TRIAL" and row["product"] in products and row["signal_frequency"] in frequencies
        for row in native.values()
    )
    return {
        "schema_version": 1,
        "command": "backtest.inventory-newow",
        "readonly": True,
        "status": "blocked",
        "through": through,
        "target_combinations": len(products) * len(frequencies) * len(native),
        "current_physical_trial_combinations": trial_count,
        "guided_candidate_combinations": sum(len(row["frequencies"]) for row in guided_choices()
                                             if row["product"] in products),
        "blockers": ["POINT_IN_TIME_RANK1_EVIDENCE_MISSING", "PLUS_SIGNAL_PUBLICATION_EVIDENCE_MISSING",
                     "PLUS_POINT_IN_TIME_TRADING_PARAMETERS_UNAVAILABLE"],
        "strategy_admission": [
            {key: row[key] for key in ("strategy_id", "status", "product", "signal_frequency", "reason")}
            for row in native.values()
        ],
        "reference_streams": [
            {"recording_mode": mode, "enabled": enabled, "streams": count} for mode, enabled, count in reference
        ],
        "native_contract_minute_files": {
            "checked": len(minute_file), "missing": sum(not exists for exists in minute_file.values()),
            "status": "file_presence_only" if bundle is not None else "bundle_not_configured",
        },
        "products": scopes,
    }
