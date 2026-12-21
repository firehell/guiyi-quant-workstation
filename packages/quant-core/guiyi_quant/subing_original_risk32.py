"""Opening pressure and recheck hypothesis without training on P18 decisions."""
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal

from . import subing_original_risk31 as prior

POLICY = "subing_original_opening32_completed_15m_vwap_strength_v1"
RECHECK = frozenset(("P17_RANGE_EXIT_CONFIRMED", "VWAP_STRENGTH_RECHECK"))
MINUTES_15 = timedelta(minutes=15)


@dataclass(frozen=True, slots=True)
class VWAPClose:
    contract: str
    trading_day: date
    ended_at: datetime
    known_at: datetime
    value: Decimal | None
    source: str
    width: timedelta


@dataclass(frozen=True, slots=True)
class OpeningDecision:
    reason: str
    first_exit_at: datetime | None = None
    completed_inside: int = 0
    checked: tuple[datetime, ...] = ()
    price_delta: Decimal | None = None
    vwap_delta: Decimal | None = None


def review_opening_discipline(
    opening: prior.OpeningRange | None, closes: tuple[prior.RangeClose, ...], vwap: tuple[VWAPClose, ...],
    *, side: str, signal_frequency: str, signal_end: datetime, as_of: datetime,
) -> OpeningDecision:
    """Retain the proven range exit and require positive pressure inside the range."""
    if (signal_end.utcoffset() is None or as_of.utcoffset() is None or as_of < signal_end
            or any(bar.ended_at.utcoffset() is None for bar in closes)):
        raise ValueError("RISK32_SIGNAL_CLOCK")
    if any(bar.ended_at > signal_end for bar in closes):
        return OpeningDecision("WAIT_SIGNAL_PREFIX_CONTAINS_LATER_CLOSE")
    range_review = prior.review_opening_range(
        opening, closes, (), side=side, signal_frequency=signal_frequency, as_of=as_of, calibration_at=as_of,
    )
    if range_review.first_exit_at is not None:
        return OpeningDecision(range_review.reason, range_review.first_exit_at)
    count = range_review.completed_inside
    if count == 0 or opening is None or range_review.reason == "P18_ZERO_WIDTH_UNPROVEN":
        return OpeningDecision(range_review.reason, completed_inside=count)
    if (opening.product, opening.contract, side, signal_frequency) != ("jm", "JM2605", "LONG", "15m"):
        return OpeningDecision("OPENING_STRENGTH_SCOPE_UNPROVEN", completed_inside=count)
    if len(closes) < 2 or closes[-1].ended_at != signal_end:
        return OpeningDecision("WAIT_TWO_FULL_15M_CLOSES_AT_SIGNAL", completed_inside=count)

    previous, current = closes[-2:]
    checked = previous.ended_at, current.ended_at
    values = vwap[-2:]
    if len(values) != 2 or any(
        (point.contract, point.trading_day, point.ended_at) != (bar.contract, bar.trading_day, bar.ended_at)
        or point.known_at.utcoffset() is None or not bar.ended_at <= point.known_at <= as_of
        or not point.source or point.value is None or not point.value.is_finite() or point.value <= 0
        for point, bar in zip(values, (previous, current), strict=True)
    ):
        return OpeningDecision("WAIT_VERIFIED_VWAP", completed_inside=count, checked=checked)
    older, latest = values
    if any(point.width != MINUTES_15 for point in values):
        return OpeningDecision("WAIT_TWO_FULL_15M_CLOSES_AT_SIGNAL", completed_inside=count, checked=checked)
    price_delta = current.close - previous.close
    vwap_delta = latest.value - older.value
    strengthening = (previous.close > older.value and current.close > latest.value
                     and price_delta > 0 and vwap_delta > 0)
    reason = "VWAP_STRENGTH_RECHECK" if strengthening else "STILL_IN_RANGE_WITHOUT_STRENGTH"
    return OpeningDecision(reason, completed_inside=count, checked=checked,
                           price_delta=price_delta, vwap_delta=vwap_delta)


def qualify_entry(base_action: str, decision: OpeningDecision) -> str:
    """A recheck can preserve an existing eligible entry, never create one."""
    return base_action if base_action not in prior.OPEN_ACTIONS or decision.reason in RECHECK else "WAIT_OPENING_RANGE"
