"""Read-only diagnostics for one completed physical-contract hour."""
from datetime import date, datetime
from hashlib import sha256

from sqlalchemy import DateTime, cast, func, select

from app.market_data.aggregation import bucket_window_for_bar, expected_intraday_ends
from app.market_data.domain import BarFrequency, DatasetKey, DatasetKind, canonical_bar_source_sha256
from app.market_data.market_data_service import MarketDataError, MarketDataService
from app.reference_trading.contracts import manifest_sha256
from app.reference_trading.models import ReferenceBatch, ReferenceCaptureReconciliation, ReferenceStream
from app.reference_trading.source_revisions import _capture_binding, _require, resolved_mismatches


def contract_hour_coverage(
    market: MarketDataService, *, symbol: str, contract: str, trading_day: date, endpoint: datetime,
    minute_input: bool = False, as_of: datetime | None = None,
) -> dict:
    """Diagnose the published minutes of one physical Session bucket."""
    windows = market.session_windows(symbol=symbol, trading_day=trading_day)
    matching = [window for window in windows if window.start < endpoint <= window.end]
    if len(matching) != 1 or endpoint.second or endpoint.microsecond:
        raise MarketDataError("SESSION_WINDOW_UNPROVEN")
    bucket = bucket_window_for_bar(matching[0], BarFrequency.H1, endpoint)
    if not minute_input and bucket.end != endpoint:
        raise MarketDataError("HOUR_ENDPOINT_NOT_EXPECTED")
    if as_of is not None and bucket.end > as_of:
        raise MarketDataError("HOUR_WINDOW_NOT_COMPLETED")
    expected_hours = market.expected_contract_replay_endpoints(
        symbol=symbol, contract=contract, trading_day=trading_day, since=trading_day,
        cutoff=bucket.end, frequency=BarFrequency.H1,
    )
    if (bucket.end, trading_day) not in expected_hours:
        raise MarketDataError("HOUR_ENDPOINT_NOT_EXPECTED")
    expected = expected_intraday_ends((bucket,), BarFrequency.M1)
    key = DatasetKey(DatasetKind.CONTRACT, symbol, contract, BarFrequency.M1)
    partitions = market.catalog.partitions(key, bucket.start, bucket.end)
    present = {}
    for partition in partitions:
        for bar in market._partition_bars(partition):
            if bucket.start < bar.bar_end <= bucket.end:
                if (bar.trading_day != trading_day or bar.bar_end not in expected
                        or bar.bar_end in present):
                    raise MarketDataError("BAR_IDENTITY_CONFLICT")
                present[bar.bar_end] = canonical_bar_source_sha256(bar)
    missing = [point for point in expected if point not in present]
    return {
        "symbol": symbol, "contract": contract, "trading_day": trading_day,
        "frequency": "60m", "start": bucket.start, "end": bucket.end,
        "source": "canonical_1m",
        "window_input_sha256": sha256("".join(present[t] for t in sorted(present)).encode()).hexdigest(),
        "expected": expected, "verified": sorted(present), "missing": missing if partitions else [],
        "first_missing": missing[0] if missing and partitions else None,
        "partition_available": bool(partitions),
        "status": ("partition_unavailable" if not partitions else "incomplete" if missing else "complete"),
    }


def hour_revision_history(session, *, symbol, contract, trading_day, endpoint, observed_at=None):
    """Read saved H1 evidence for one owner and endpoint, across source revisions."""
    capture = ReferenceBatch
    comparison = ReferenceCaptureReconciliation
    wire = capture.source_evidence["forward_capture_v1"]
    query = (select(capture, comparison)
             .join(ReferenceStream, ReferenceStream.stream_id == capture.stream_id)
             .outerjoin(comparison, comparison.capture_batch_id == capture.batch_id)
             .where(ReferenceStream.product == symbol, ReferenceStream.frequency == "60m",
                    ReferenceStream.recording_mode == "forward_observation",
                    capture.kind == "capture", wire["source_kind"].as_string() == "completed_live",
                    wire["eligibility"].as_string() == "completed_observation",
                    wire["input_payload"]["contract"].as_string() == contract,
                    wire["input_payload"]["bar"]["trading_day"].as_string() == trading_day.isoformat()))
    if observed_at is not None:
        query = query.where(capture.observed_at == observed_at)
    stamp = wire["bar_end"].as_string()
    if session.get_bind().dialect.name == "sqlite":
        query = query.where(func.julianday(stamp) == func.julianday(endpoint.isoformat()))
    else:
        query = query.where(cast(stamp, DateTime(timezone=True)) == endpoint)
    rows = session.execute(query.order_by(capture.batch_id, comparison.checked_at,
                                          comparison.reconciliation_id).limit(65)).all()
    _require(len(rows) <= 64)
    revisions = resolved_mismatches(session, [(item, row) for row, item in rows if item and item.status == "mismatch"])
    result = []
    for row, item in rows:
        original = _capture_binding(row)
        raw = original["input_payload"]["bar"]
        _require(datetime.fromisoformat(original["bar_end"]) == endpoint
                 and datetime.fromisoformat(raw["bar_end"]) == endpoint
                 and manifest_sha256(raw) == original["input_payload"].get("source_bar_sha256"))
        proof = revisions.get(item.reconciliation_id, {}).get("proof") if item else None
        result.append({
            "capture_id": row.batch_id, "comparison_id": item.reconciliation_id if item else None, "observed_at": original["observed_at"],
            "captured_sha256": original["input_payload"]["source_bar_sha256"],
            "status": "revised" if proof else item.status if item else "uncompared",
            "canonical_sha256": proof["canonical_sha256"] if proof else None,
            "source_revision": proof["source_revision"] if proof else None,
            "differences": proof["differences"] if proof else {},
        })
    return result
