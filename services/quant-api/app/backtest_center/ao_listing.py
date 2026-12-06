"""Verified pre-market-order SHFE sleeve for the original AO2311 rank-1 interval."""

from collections import defaultdict
from decimal import Decimal
from hashlib import sha256
from pathlib import Path
import json

from .errors import BacktestError

CONTRACT = "AO2311"
POLICY = "shfe_ao2311_listing_limit_research_v1"
ORDER_EVIDENCE_SHA256 = "e5d48ae2a5f4edf5ec397588a5dede18adab774c5670a5d8ec1594feac381a65"
FIRST_DAY, LAST_DAY = "2023-06-19", "2023-10-09"
PROOF_PATH = Path(__file__).with_name("inputs") / "shfe-ao2311-listing-limit-proof-v1.json"
ORDER_ERROR = "PLUS_HISTORICAL_ORDER_RULES_UNVERIFIED"
FEE_FIELDS = ("open_commission", "close_commission", "close_commission_today")
MARGIN_FIELDS = ("long_margin_ratio", "short_margin_ratio")


def _read_proof() -> dict:
    try:
        artifact = PROOF_PATH.read_bytes()
    except OSError:
        raise BacktestError(ORDER_ERROR) from None
    if sha256(artifact).hexdigest() != ORDER_EVIDENCE_SHA256:
        raise BacktestError(ORDER_ERROR)
    return json.loads(artifact)


def verify_unchanged() -> None:
    try:
        _read_proof()
    except BacktestError:
        raise BacktestError("PLUS_COST_PROFILE_CHANGED_DURING_RUN") from None


def check_order_terms(required, historical, signal_frequency, verified_sessions):
    if not required or signal_frequency not in {"15m", "30m", "60m"} or not verified_sessions:
        raise BacktestError(ORDER_ERROR)
    proof = _read_proof()
    rows = proof["official_settlement_days"]
    if (historical.historical_costs.member_sha256 != proof["historical_cost_member_sha256"]
            or any(day.isoformat() not in rows for day in required)):
        raise BacktestError(ORDER_ERROR)
    sessions_by_day = defaultdict(int)
    for session in verified_sessions:
        sessions_by_day[session.day] += int((session.end - session.start).total_seconds() // 60)
    for day in required:
        # Submit once per callback, and allow three reportable cancel actions.
        if not 0 < 4 * sessions_by_day[day] <= proof["rules"]["report_fee_free_messages"]:
            raise BacktestError("PLUS_ORDER_REPORT_FEE_UNVERIFIED")
        row = historical.historical_costs.rows[day]
        if Decimal(row["min_order_quantity"]) != 1 or row["max_order_quantity"] is not None:
            raise BacktestError(ORDER_ERROR)
        witness = rows[day.isoformat()]
        regular_fee = Decimal(witness["open_fee"])
        intraday_margin = Decimal(witness["intraday_margin"])
        settlement_margin = Decimal(witness["settlement_margin"])
        if (row["commission_type"] != "by_money"
                or tuple(Decimal(row[key]) for key in FEE_FIELDS) != (
                    regular_fee, regular_fee, Decimal(witness["close_today_fee"]),
                )
                or any(Decimal(row[key]) != intraday_margin for key in MARGIN_FIELDS)
                or any(Decimal(historical.margin_at_settlement[day][key]) != settlement_margin for key in MARGIN_FIELDS)):
            raise BacktestError("PLUS_HISTORICAL_COST_CONFLICT")
    sources = proof["sources"]
    return tuple(value for key, value in sources.items() if not key.endswith("_format")) + tuple(
        sources[key].format(YYYYMMDD=day.strftime("%Y%m%d"))
        for day in required for key in ("settlement_url_format", "daily_url_format")
    )


def limit_price(day, fact, *, buy, policy):
    if policy != POLICY or fact.day != day or not FIRST_DAY <= day.isoformat() <= LAST_DAY:
        raise BacktestError(ORDER_ERROR)
    return fact.limit_up if buy else fact.limit_down
