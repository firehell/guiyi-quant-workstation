"""Course-scoped short protection observations alongside the existing exit policy."""

from dataclasses import dataclass, fields, replace
from datetime import datetime
from decimal import Decimal

from . import subing_original_short_holding as holding


POLICY = "subing_original_short_course_review_v14_2"
_BOTTOM = "C011_R02_CONFIRMED_BOTTOM_DIVERGENCE_PROTECTION_ONLY"
_ACTIONS = {
    "C004_R01_CLOSE_ABOVE_PREVIOUS_HIGH": "REVIEW_REDUCE_OR_CLOSE",
    "MANAGING_EMA_ABOVE_SHORT_CONTEXT_C003_R03_C009_R03": "REVIEW_MOVING_AVERAGE_PROTECTION",
    "C004_R03_BELOW_BOX_BREAKOUT_REENTERED_BOX": "REVIEW_FAILED_BREAKOUT_STOP",
    _BOTTOM: "REVIEW_PROFIT_PROTECTION",
    "C005_R05_PROFIT_AND_HIGHER_SUPPORT_OBSERVED_HANDOVER_CLOCK_UNKNOWN": "REVIEW_HIGHER_PERIOD",
}


@dataclass(frozen=True)
class ChartMA21:
    product: str
    contract: str
    frequency: str
    bar_end: datetime
    known_at: datetime
    value: Decimal
    source_identity: str


@dataclass(frozen=True)
class ShortReviewPosition(holding.ShortPosition):
    reviewed_bottom_sources: frozenset[tuple[str, str]] = frozenset()


@dataclass(frozen=True)
class ShortProtectionReview:
    holding: holding.ShortHoldingStep
    observations: tuple[str, ...]
    review_actions: tuple[str, ...]


def _fresh_bottom(position, frame):
    proof, bar = frame.bottom_divergence, frame.bar
    state = position.decision
    held = state.exit_state
    seen = getattr(position, "reviewed_bottom_sources", frozenset())
    if (
        proof is None or held is None or bar.frequency != held.basis_frequency
        or (proof.contract, proof.frequency, proof.confirmed_bar_end) != (bar.contract, bar.frequency, bar.bar_end)
        or not isinstance(proof.source_identity, str) or not proof.source_identity.strip()
        or not holding._aware(proof.confirmed_at) or bar.bar_end <= held.basis_since
        or not bar.bar_end <= proof.confirmed_at <= bar.confirmed_at
        or state.as_of is not None and proof.confirmed_at <= state.as_of
        or (held.position_id, proof.source_identity) in seen
    ):
        return None
    return proof


def review_short_holding(position: holding.ShortPosition, frame: holding.ShortHoldingFrame,
                         *, chart_ma21: ChartMA21 | None = None) -> ShortProtectionReview:
    """Keep chart MA21 distinct from computed EMA21 and leave unresolved quantities to review."""
    bar = frame.bar
    if chart_ma21 is not None and (
        (chart_ma21.product, chart_ma21.contract, chart_ma21.frequency, chart_ma21.bar_end)
        != (bar.product, bar.contract, bar.frequency, bar.bar_end)
        or not holding._aware(chart_ma21.known_at) or not bar.bar_end <= chart_ma21.known_at <= bar.confirmed_at
        or not holding._decimal(chart_ma21.value, positive=True) or not chart_ma21.source_identity.strip()
    ):
        raise ValueError("ORIGINAL_SHORT14_CHART_MA_IDENTITY")
    bottom = _fresh_bottom(position, frame)
    step = holding.advance_short_holding(position, replace(frame, bottom_divergence=bottom))
    observations = step.observations
    if _BOTTOM in observations:
        prior = getattr(position, "reviewed_bottom_sources", frozenset())
        observed = ShortReviewPosition(**{field.name: getattr(step.position, field.name)
                                         for field in fields(holding.ShortPosition)},
                                       reviewed_bottom_sources=prior | {(position.decision.exit_state.position_id,
                                                                         bottom.source_identity)})
        step = replace(step, position=observed)
    if step.status != "WAIT_EVIDENCE" or step.position.decision.exit_state.last_bar_end != bar.bar_end:
        return ShortProtectionReview(step, observations, ())
    actions = [_ACTIONS[fact] for fact in observations if fact in _ACTIONS]
    if chart_ma21 is not None and bar.close > chart_ma21.value:
        observations += ("C004_R01_CLOSE_ABOVE_CHART_MA21",)
        actions.append("REVIEW_MOVING_AVERAGE_PROTECTION")
    return ShortProtectionReview(step, observations, tuple(dict.fromkeys(actions)))
