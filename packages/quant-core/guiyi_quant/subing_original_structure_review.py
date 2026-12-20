"""Completed-bar range and top-divergence hypotheses for the JM owner review."""

from dataclasses import dataclass, replace
from datetime import datetime
from decimal import Decimal

from .compute.price_action import strict_pivot
from .indicators import subing_range, subing_trend
from .indicators.subing_macd import cross_point
from .subing_original_jm_research_v3 import ConfirmedRangeLower, ConfirmedTopDivergence


POLICY = "jm_original_structure_review_02_v1"
SUPPORTED = frozenset(("15m", "30m", "60m"))


@dataclass(frozen=True)
class ReviewBar:
    product: str
    contract: str
    frequency: str
    segment_id: str
    bar_end: datetime
    confirmed_at: datetime
    previous_bar_end: datetime | None
    high: Decimal
    low: Decimal
    close: Decimal
    dif: Decimal | None
    dea: Decimal | None
    completed: bool = True
    coverage_ok: bool = True


@dataclass(frozen=True)
class RangeCandidate:
    lower_proof: ConfirmedRangeLower
    upper: Decimal
    box_id: str
    revision: int


@dataclass(frozen=True)
class ReviewPoint:
    bar_end: datetime
    known_range: RangeCandidate | None = None
    formed_range: RangeCandidate | None = None
    range_phase: str | None = None
    first_close_below_range: bool = False
    newly_confirmed_top: ConfirmedTopDivergence | None = None
    later_death_top: ConfirmedTopDivergence | None = None
    cross: str | None = None
    coverage_ok: bool = True


@dataclass(frozen=True)
class ReviewState:
    identity: tuple[str, str, str, str]
    bars: tuple[ReviewBar, ...] = ()
    last_end: datetime | None = None
    last_confirmed_at: datetime | None = None
    latest_high: ReviewBar | None = None
    pending_top: ConfirmedTopDivergence | None = None
    trend: subing_trend.TrendState | None = None
    range_state: subing_range.State | None = None
    range_candidate: RangeCandidate | None = None
    broken_range_id: str | None = None


def initial_state(product: str, contract: str, frequency: str, segment_id: str) -> ReviewState:
    if product != "jm" or not contract or not segment_id or frequency not in SUPPORTED:
        raise ValueError("ORIGINAL_REVIEW_STRUCTURE_SCOPE")
    range_available = frequency != "15m"
    return ReviewState(
        (product, contract, frequency, segment_id),
        trend=subing_trend.initial_state(contract, frequency) if range_available else None,
        range_state=subing_range.initial_state(contract, frequency) if range_available else None,
    )


def _strict_prior(value, current):
    return value.confirmed_at < current.confirmed_at and value.confirmed_at <= current.bar_end


def _range_step(state, bar):
    if state.range_state is None:
        return state, None, None
    trend, measure = subing_trend.step(
        state.trend, contract=bar.contract, frequency=bar.frequency, bar_end=bar.bar_end,
        high=float(bar.high), low=float(bar.low), close=float(bar.close),
    )
    next_range, point = subing_range.step(
        state.range_state, contract=bar.contract, frequency=bar.frequency, bar_end=bar.bar_end,
        high=bar.high, low=bar.low, close=bar.close,
        atr=Decimal(str(measure.atr14)) if measure.atr14 is not None else None,
        trend_direction=measure.direction,
    )
    box = next_range.box
    candidate = None
    formed = None
    if box is not None and not next_range.retired:
        previous = state.range_candidate
        if previous is not None and (previous.box_id, previous.revision) == (box.box_id, box.revision):
            candidate = previous
        else:
            proof = ConfirmedRangeLower(
                bar.product, bar.contract, bar.frequency,
                f"{POLICY}:{bar.segment_id}:{box.box_id}:{box.revision}", bar.bar_end, bar.confirmed_at, box.lower,
            )
            candidate = formed = RangeCandidate(proof, box.upper, box.box_id, box.revision)
    return replace(state, trend=trend, range_state=next_range, range_candidate=candidate), formed, point.phase


def _new_top(bars, previous_high, bar):
    if len(bars) < 5 or any(past.dif is None or past.dea is None for past in bars):
        return previous_high, False, None
    center = bars[2]
    high = strict_pivot(center.high, tuple(b.high for b in bars[:2]), tuple(b.high for b in bars[3:]), high=True)
    low = strict_pivot(center.low, tuple(b.low for b in bars[:2]), tuple(b.low for b in bars[3:]), high=False)
    if not high or low:
        return previous_high, False, None
    if (previous_high is None or previous_high.dif is None or center.dif is None
            or center.high <= previous_high.high or center.dif >= previous_high.dif):
        return center, True, None
    proof = ConfirmedTopDivergence(
        bar.product, bar.contract, bar.frequency,
        f"{POLICY}:{bar.segment_id}:{bar.frequency}:{previous_high.bar_end.isoformat()}:{center.bar_end.isoformat()}",
        bar.bar_end, bar.confirmed_at, previous_high.bar_end, center.bar_end,
        previous_high.high, center.high, previous_high.dif, center.dif,
    )
    return center, True, proof


def step(state: ReviewState, bar: ReviewBar) -> tuple[ReviewState, ReviewPoint]:
    """Advance one verified physical completed bar and emit availability-timed hypotheses."""
    identity = (bar.product, bar.contract, bar.frequency, bar.segment_id)
    if identity != state.identity:
        raise ValueError("ORIGINAL_REVIEW_STRUCTURE_IDENTITY")
    if not bar.completed or (
        bar.bar_end.utcoffset() is None or bar.confirmed_at.utcoffset() is None or bar.confirmed_at < bar.bar_end
        or bar.previous_bar_end is not None and (
            bar.previous_bar_end.utcoffset() is None or bar.previous_bar_end >= bar.bar_end)
        or state.last_end is not None and (bar.bar_end <= state.last_end or bar.confirmed_at <= state.last_confirmed_at)
    ):
        raise ValueError("ORIGINAL_REVIEW_STRUCTURE_CLOCK")
    if not bar.coverage_ok:
        return (
            replace(initial_state(*identity), last_end=bar.bar_end, last_confirmed_at=bar.confirmed_at),
            ReviewPoint(bar.bar_end, coverage_ok=False),
        )
    if state.last_end is not None and state.last_end != bar.previous_bar_end:
        raise ValueError("ORIGINAL_REVIEW_STRUCTURE_GAP")
    prices = (bar.high, bar.low, bar.close)
    if (not all(isinstance(value, Decimal) and value.is_finite() and value > 0 for value in prices)
            or not bar.low <= bar.close <= bar.high
            or any(not isinstance(value, Decimal) or not value.is_finite()
                   for value in (bar.dif, bar.dea) if value is not None)):
        raise ValueError("ORIGINAL_REVIEW_STRUCTURE_VALUES")
    previous = state.bars[-1] if state.bars and _strict_prior(state.bars[-1], bar) else None
    known = state.range_candidate
    if known is not None and not _strict_prior(known.lower_proof, bar):
        known = None
    below = bool(
        known is not None and known.box_id != state.broken_range_id and previous is not None
        and previous.close >= known.lower_proof.lower > bar.close
    )
    cross = None
    if previous is not None and all(val is not None for val in (previous.dif, previous.dea, bar.dif, bar.dea)):
        cross = cross_point((previous.dif, previous.dea), bar.dif, bar.dea).cross
    bars = (*state.bars, bar)[-5:]
    latest_high, changed, top = _new_top(bars, state.latest_high, bar)
    pending = state.pending_top
    later_death = (
        pending if not changed and pending is not None and cross == "DEATH" and _strict_prior(pending, bar)
        and pending.confirmed_bar_end < bar.bar_end else None
    )
    if changed or later_death:
        pending = top
    if bar.dif is None or bar.dea is None:
        latest_high, pending = None, None
    next_state, formed, phase = _range_step(state, bar)
    next_state = replace(
        next_state, bars=bars, last_end=bar.bar_end, last_confirmed_at=bar.confirmed_at,
        latest_high=latest_high, pending_top=pending, broken_range_id=known.box_id if below else state.broken_range_id,
    )
    return next_state, ReviewPoint(bar.bar_end, known, formed, phase, below, top, later_death, cross)
