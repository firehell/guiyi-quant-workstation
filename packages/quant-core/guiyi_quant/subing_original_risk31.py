"""Versioned opening-range decisions for offline Original research."""
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal

POLICY = "subing_original_opening_range31_review15_v1"
ALLOW = frozenset(("P17_RANGE_EXIT_CONFIRMED", "P18_RESEARCH_ALLOW"))
OPEN_ACTIONS = frozenset(("OPEN", "OPEN_LONG", "OPEN_SHORT", "CONDITIONAL_ENTRY"))


@dataclass(frozen=True, slots=True)
class OpeningRange:
    product: str
    contract: str
    trading_day: date
    lower: Decimal
    upper: Decimal
    known_at: datetime
    source: str
    expected_15m: tuple[datetime, ...]


@dataclass(frozen=True, slots=True)
class RangeClose:
    contract: str
    trading_day: date
    frequency: str
    ended_at: datetime
    known_at: datetime
    close: Decimal
    source: str


@dataclass(frozen=True, slots=True)
class RangeAnchor:
    identity: str
    product: str
    contract: str
    side: str
    frequency: str
    trading_day: date
    observed_at: datetime
    reviewed_at: datetime
    completed_inside: int
    allow: bool
    source: str


@dataclass(frozen=True, slots=True)
class RangeDecision:
    reason: str
    completed_inside: int = 0
    position_in_range: Decimal | None = None
    first_exit_at: datetime | None = None
    witnesses: tuple[str, ...] = ()


def review_opening_range(
    opening: OpeningRange | None, closes: tuple[RangeClose, ...], anchors: tuple[RangeAnchor, ...],
    *, side: str, signal_frequency: str, as_of: datetime, calibration_at: datetime,
    include_target_day: bool = False, require_earlier_market_day: bool = True,
) -> RangeDecision:
    """Check completed 15m closes, then compare only coherent P18 evidence."""
    if side not in ("LONG", "SHORT") or any(at.utcoffset() is None for at in (as_of, calibration_at)):
        raise ValueError("RISK31_DECISION_CLOCK_OR_SIDE")
    if opening is None:
        return RangeDecision("OPENING_RANGE_NOT_YET_KNOWN")
    if (not opening.source or not opening.product or not opening.contract or opening.known_at.utcoffset() is None
            or any(not value.is_finite() or value <= 0 for value in (opening.lower, opening.upper))
            or opening.lower > opening.upper
            or any(at.utcoffset() is None or at <= opening.known_at for at in opening.expected_15m)
            or opening.expected_15m != tuple(sorted(set(opening.expected_15m)))):
        raise ValueError("RISK31_RANGE_PROOF")
    if as_of < opening.known_at:
        return RangeDecision("OPENING_RANGE_NOT_YET_KNOWN")
    expected = tuple(at for at in opening.expected_15m if at < as_of)
    if tuple(bar.ended_at for bar in closes) != expected or any(
        (bar.contract, bar.trading_day, bar.frequency) != (opening.contract, opening.trading_day, "15m")
        or not bar.source or bar.known_at.utcoffset() is None or not bar.ended_at <= bar.known_at <= as_of
        or not bar.close.is_finite() or bar.close <= 0 for bar in closes
    ):
        return RangeDecision("P17_COMPLETED_15M_PREFIX_UNPROVEN")
    if not closes:
        return RangeDecision("P17_WAIT_FIRST_CLOSE_AFTER_OPENING_RANGE")

    first_exit = next((bar.ended_at for bar in closes if not opening.lower <= bar.close <= opening.upper), None)
    latest = closes[-1].close
    if first_exit is not None:
        return RangeDecision("P17_RANGE_EXIT_CONFIRMED", first_exit_at=first_exit)

    if opening.lower == opening.upper:
        return RangeDecision("P18_ZERO_WIDTH_UNPROVEN", len(closes))
    location = (latest - opening.lower) / (opening.upper - opening.lower)
    if (opening.product, signal_frequency, side) != ("jm", "15m", "LONG"):
        return RangeDecision("P18_SCOPE_UNPROVEN", len(closes), location)
    allowed, waiting = [], []
    for sample in anchors:
        if (sample.product, sample.contract, sample.frequency, sample.side) != (
                opening.product, opening.contract, signal_frequency, side):
            continue
        if (sample.reviewed_at.utcoffset() is None or sample.observed_at.utcoffset() is None
                or sample.reviewed_at < sample.observed_at or not sample.source or not sample.identity
                or type(sample.allow) is not bool or sample.completed_inside <= 0):
            raise ValueError("RISK31_CALIBRATION_PROOF")
        if (sample.reviewed_at > calibration_at
                or not include_target_day and sample.trading_day == opening.trading_day
                or require_earlier_market_day and (sample.trading_day >= opening.trading_day
                                                  or sample.observed_at >= as_of)):
            continue
        if sample.allow and len(closes) <= sample.completed_inside:
            allowed.append(sample.identity)
        if not sample.allow and len(closes) >= sample.completed_inside:
            waiting.append(sample.identity)
    reason = "P18_UNPROVEN"
    if allowed and not waiting:
        reason = "P18_RESEARCH_ALLOW"
    if waiting and not allowed:
        reason = "P18_RESEARCH_WAIT"
    return RangeDecision(reason, len(closes), location, witnesses=tuple(sorted((*allowed, *waiting))))


def qualify_entry(base_action: str, decision: RangeDecision) -> str:
    """Keep the existing entry finding unless a separate opening-range check blocks it."""
    return base_action if base_action not in OPEN_ACTIONS or decision.reason in ALLOW else "WAIT_OPENING_RANGE"
