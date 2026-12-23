"""Owner-approved SH2703 source exceptions. Never synthesize a completed event."""
from datetime import UTC, date, datetime
from decimal import Decimal

import pandas as pd

from app.market_data.domain import BarFrequency, ContractError, DatasetKind

RULE = "sh2703-20261223-missing-turnover-v1"
DAY = date(2026, 12, 23)
SOURCE_SHA = "8a14f39247b3106ec94a7bf705c519e87b35afcf6f366af1860d6cc993c053bb"
REVISED_SHA = "0f41c22c5413fe740c8ae581495d9d8be5c879a96bed7ff75b5b262b34ab9442"
FIELDS = ("open", "high", "low", "close", "volume", "open_interest", "turnover")
ORIGINAL = {
    datetime(2026, 12, 22, 14, 31, tzinfo=UTC): (1525, 1525, 1524, 1524, 75, 230197, -603300),
    datetime(2026, 12, 23, 5, 40, tzinfo=UTC): (1529, 1529, 1528, 1529, 143, 228433, -1939260),
}


def _target(key):
    return (key.kind is DatasetKind.CONTRACT and key.symbol == "sh"
            and key.series_or_contract == "SH2703" and key.frequency is BarFrequency.M1)


def approved_minute(row, key, end, day):
    if not _target(key) or end not in ORIGINAL:
        return row
    expected = ORIGINAL[end]
    try:
        raw = pd.Timestamp(row.get("datetime", row.get("index")))
        raw = raw.tz_localize("Asia/Shanghai") if raw.tzinfo is None else raw
        if raw.tz_convert("UTC") != pd.Timestamp(end) or day != DAY or row["order_book_id"] != "SH2703":
            raise ValueError
        aliases = ("turnover", "total_turnover", "amount")
        amounts = [Decimal(str(row[k])) for k in aliases if row.get(k) is not None]
        if not amounts or any(not x.is_finite() or x != amounts[0] for x in amounts):
            raise ValueError
        if amounts[0] > 0:  # A corrected upstream record follows ordinary validation.
            return row
        if amounts[0] not in (0, expected[-1]) or any(
            Decimal(str(row[k])) != v for k, v in zip(FIELDS[:-2], expected[:-2], strict=True)
        ):
            raise ValueError
        oi = [Decimal(str(row[k])) for k in ("open_interest", "open_oi", "close_oi") if k in row]
        if not oi or any(x != expected[-2] for x in oi):
            raise ValueError
    except (KeyError, TypeError, ValueError, ArithmeticError) as exc:
        raise ContractError(field="approved_turnover", reason="source_preimage_mismatch") from exc
    return {**row, **{k: None for k in aliases if k in row}}


def partition_policy(key, bars):
    if not _target(key):
        return None
    records = []
    for bar in bars:
        if bar.bar_end not in ORIGINAL or bar.turnover is not None:
            continue
        expected = ORIGINAL[bar.bar_end]
        if bar.trading_day != DAY or tuple(getattr(bar, k) for k in FIELDS[:-1]) != expected[:-1]:
            raise ContractError(field="approved_turnover", reason="canonical_policy_mismatch")
        records.append(dict(bar_end=bar.bar_end.isoformat(), original=dict(zip(FIELDS, expected, strict=True))))
    if records:
        return dict(rule_id=RULE, contract="SH2703", trading_day=str(DAY), raw_response_sha256=SOURCE_SHA,
                    revised_response_sha256=REVISED_SHA, revised_turnover=0,
                    authority="owner_approved_local_correction", turnover=None, records=records)
    return None
