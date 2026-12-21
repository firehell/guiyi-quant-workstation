"""Causal short protection candidates over completed JM charts, for research review."""

from dataclasses import dataclass, replace
from datetime import datetime
from decimal import Decimal

from . import subing_original_short_holding as holding
from . import subing_original_structure_review as chart
from .compute.price_action import strict_pivot


POLICY = "subing_original_short_structure_hypothesis_v2"


@dataclass(frozen=True)
class LowPivot:
    bar_end: datetime
    low: Decimal
    dif: Decimal


@dataclass(frozen=True)
class BottomCandidate:
    identity: str
    market_identity: tuple[str, str, str, str]
    prior: LowPivot
    recent: LowPivot
    known_bar_end: datetime
    known_at: datetime


@dataclass(frozen=True)
class BoxBreak:
    identity: str
    market_identity: tuple[str, str, str, str]
    box: chart.RangeCandidate
    bar_end: datetime
    known_at: datetime
    close: Decimal


@dataclass(frozen=True)
class ShortStructurePoint:
    identity: tuple[str, str, str, str]
    bar_end: datetime
    confirmed_at: datetime
    coverage_ok: bool
    close: Decimal
    bottom: BottomCandidate | None = None
    later_golden_cross: BottomCandidate | None = None
    box_break: BoxBreak | None = None
    box_reentry: BoxBreak | None = None
    box_observation: str | None = None


@dataclass(frozen=True)
class ShortStructureState:
    market: chart.ReviewState
    latest_pivot: LowPivot | None = None
    waiting_cross: BottomCandidate | None = None
    broken_box: BoxBreak | None = None
    last_broken_box_id: str | None = None


def initial_state(product: str, contract: str, frequency: str, segment_id: str) -> ShortStructureState:
    return ShortStructureState(chart.initial_state(product, contract, frequency, segment_id))


def _low_pivot(bars: tuple[chart.ReviewBar, ...]) -> LowPivot | None:
    if len(bars) != 5 or any(b.dif is None or b.dea is None for b in bars):
        return None
    center = bars[2]
    surrounds = (bars[:2], bars[3:])
    lows = (tuple(bar.low for bar in side) for side in surrounds)
    highs = (tuple(bar.high for bar in side) for side in surrounds)
    if not strict_pivot(center.low, *lows, high=False) or strict_pivot(center.high, *highs, high=True):
        return None
    return LowPivot(center.bar_end, center.low, center.dif)


def _bottom_step(state: ShortStructureState, bars: tuple[chart.ReviewBar, ...],
                 observation: chart.ReviewBar, cross: str | None):
    latest, pending = state.latest_pivot, state.waiting_cross
    if observation.dif is None or observation.dea is None:
        return None, None, None, None
    pivot = _low_pivot(bars)
    candidate = None
    if pivot is not None:
        if latest is not None and pivot.low < latest.low and latest.dif < pivot.dif < 0:
            identity = ":".join((POLICY, observation.segment_id, observation.frequency,
                                 latest.bar_end.isoformat(), pivot.bar_end.isoformat()))
            candidate = BottomCandidate(identity, state.market.identity, latest, pivot,
                                        observation.bar_end, observation.confirmed_at)
        return pivot, candidate, candidate, None
    if cross == "GOLDEN" and pending is not None and pending.known_at <= observation.bar_end:
        return latest, None, None, pending
    return latest, pending, None, None


def _box_step(state: ShortStructureState, known: chart.RangeCandidate | None,
              bar: chart.ReviewBar, previous: chart.ReviewBar | None):
    broken, last_broken = state.broken_box, state.last_broken_box_id
    if broken is not None:
        lower, upper = broken.box.lower_proof.lower, broken.box.upper
        if lower < bar.close < upper and broken.known_at <= bar.bar_end:
            return None, last_broken, None, broken, "FIRST_STRICT_CLOSE_INSIDE_ORIGINAL_BOX"
        if bar.close > upper:
            return None, last_broken, None, None, "CLOSED_ABOVE_BOX_WITHOUT_PROVED_INTERIOR_CLOSE"
        if bar.close in (lower, upper):
            return broken, last_broken, None, None, "BOX_BOUNDARY_ACTION_UNPROVEN"
        return broken, last_broken, None, None, None
    if known is None or previous is None or known.box_id == last_broken:
        return None, last_broken, None, None, None
    proof = known.lower_proof
    if (
        proof.confirmed_at < bar.bar_end and previous.confirmed_at <= bar.bar_end
        and proof.lower <= previous.close <= known.upper and bar.close < proof.lower
    ):
        identity = ":".join((POLICY, proof.evidence_id, bar.bar_end.isoformat()))
        event = BoxBreak(identity, state.market.identity, known, bar.bar_end, bar.confirmed_at, bar.close)
        return event, known.box_id, event, None, "FIRST_STRICT_CLOSE_BELOW_KNOWN_BOX"
    return None, last_broken, None, None, None


def step(state: ShortStructureState, bar: chart.ReviewBar) -> tuple[ShortStructureState, ShortStructurePoint]:
    """Advance once using an authoritative predecessor/coverage proof on the input bar."""
    market, point = chart.step(state.market, bar)
    outline = (market.identity, bar.bar_end, bar.confirmed_at, bar.coverage_ok, bar.close)
    if not bar.coverage_ok:
        return ShortStructureState(market), ShortStructurePoint(*outline)
    previous = state.market.bars[-1] if state.market.bars else None
    latest, waiting, bottom, cross = _bottom_step(state, market.bars, bar, point.cross)
    broken, box_id, formed, reentry, box_note = _box_step(state, point.known_range, bar, previous)
    return ShortStructureState(market, latest, waiting, broken, box_id), ShortStructurePoint(
        *outline, bottom, cross, formed, reentry, box_note,
    )


@dataclass(frozen=True)
class ShortStructureHolding:
    existing_policy: holding.ShortHoldingStep
    if_hypothesis_independently_confirmed: holding.ShortHoldingStep | None = None


def review_holding(
    position: holding.ShortPosition, frame: holding.ShortHoldingFrame, point: ShortStructurePoint,
) -> ShortStructureHolding:
    """Keep independently supported decisions separate from hypothetical geometry."""
    bar = frame.bar
    if (
        point.identity[:3] != (bar.product, bar.contract, bar.frequency)
        or (point.bar_end, point.confirmed_at, point.coverage_ok, point.close)
        != (bar.bar_end, bar.confirmed_at, frame.coverage_ok, bar.close)
    ):
        raise ValueError("ORIGINAL_SHORT_STRUCTURE_FRAME_MISMATCH")
    actual = holding.advance_short_holding(position, frame)
    if actual.exit is not None or actual.status in ("FLAT", "OBSERVE") or not frame.coverage_ok:
        return ShortStructureHolding(actual)
    box, bottom = frame.range_reentry, frame.bottom_divergence
    event = point.box_reentry
    if event is not None and box is None and event.known_at < position.opened_at:
        proof = event.box.lower_proof
        if (
            event.market_identity != point.identity
            or (proof.product, proof.contract, proof.frequency) != point.identity[:3]
            or not proof.confirmed_bar_end <= proof.confirmed_at < event.bar_end <= event.known_at < bar.bar_end
            or not event.close < proof.lower < bar.close < event.box.upper
        ):
            raise ValueError("ORIGINAL_SHORT_STRUCTURE_BOX_WITNESS")
        box = holding.RangeReentry(bar.contract, bar.frequency, proof.lower, event.box.upper,
                                  proof.confirmed_at, event.bar_end, event.close, event.identity)
    candidate = point.bottom
    if candidate is not None and bottom is None and candidate.known_at > position.opened_at:
        if (
            candidate.market_identity != point.identity
            or (candidate.known_bar_end, candidate.known_at) != (bar.bar_end, bar.confirmed_at)
            or not candidate.prior.bar_end < candidate.recent.bar_end < bar.bar_end
            or not candidate.recent.low < candidate.prior.low
            or not candidate.prior.dif < candidate.recent.dif < 0
        ):
            raise ValueError("ORIGINAL_SHORT_STRUCTURE_BOTTOM_WITNESS")
        bottom = holding.BottomDivergence(bar.contract, bar.frequency, candidate.known_bar_end,
                                          candidate.known_at, candidate.identity)
    if (box, bottom) == (frame.range_reentry, frame.bottom_divergence):
        return ShortStructureHolding(actual)
    conditional = holding.advance_short_holding(position, replace(frame, range_reentry=box, bottom_divergence=bottom))
    return ShortStructureHolding(actual, conditional)
