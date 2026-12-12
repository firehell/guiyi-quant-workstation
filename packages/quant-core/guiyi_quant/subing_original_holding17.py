"""Keep evidenced short protection, discretionary actions and research analogues distinct."""

from dataclasses import dataclass, fields, replace
from datetime import datetime
from decimal import Decimal

from . import subing_original_short14 as reviewed
from . import subing_original_short_structure as structure


POLICY = "original_short_multiperiod_holding_v17"
PREVIOUS_HIGH = "C004_R01_CLOSE_ABOVE_PREVIOUS_HIGH"
INDEPENDENT_BOTTOM = "C011_R02_CONFIRMED_BOTTOM_DIVERGENCE_PROTECTION_ONLY"
INDEPENDENT_BOX = "C004_R03_BELOW_BOX_BREAKOUT_REENTERED_BOX"
HANDOVER = "C005_R05_PROFIT_AND_HIGHER_SUPPORT_OBSERVED_HANDOVER_CLOCK_UNKNOWN"
REVIEW_REASONS = {
    PREVIOUS_HIGH: "PREVIOUS_HIGH_PROTECT_WITH_SIZE_UNCONFIRMED",
    INDEPENDENT_BOTTOM: "BOTTOM_DIVERGENCE_REDUCE_WITH_SIZE_UNCONFIRMED",
    INDEPENDENT_BOX: "FAILED_BREAKOUT_STOP_WITH_SIZE_UNCONFIRMED",
}


@dataclass(frozen=True)
class ProtectionReview:
    position_id: str
    contract: str
    frequency: str
    basis_since: datetime
    bar_end: datetime
    known_at: datetime
    reasons: tuple[str, ...]

    def __post_init__(self):
        if (type(self.reasons) is not tuple or not self.reasons
                or any(reason not in REVIEW_REASONS.values() for reason in self.reasons)
                or len(set(self.reasons)) != len(self.reasons)):
            raise ValueError("HOLDING17_REVIEW_REASONS")


@dataclass(frozen=True)
class HoldingPosition(reviewed.ShortReviewPosition):
    unresolved: ProtectionReview | None = None

    def __post_init__(self):
        super().__post_init__()
        review = self.unresolved
        if review is None:
            return
        state, scope = self.decision, _scope(self)
        if review.contract != state.contract or (scope is not None and (
            review.position_id, review.contract, review.frequency, review.basis_since,
        ) != scope):
            raise ValueError("HOLDING17_REVIEW_SCOPE")
        if (state.as_of is None or not all(reviewed.holding._aware(at) for at in
                (review.basis_since, review.bar_end, review.known_at))
                or not review.basis_since < review.bar_end <= review.known_at <= state.as_of
                or scope is not None and (state.exit_state.last_bar_end is None
                                          or review.bar_end > state.exit_state.last_bar_end)):
            raise ValueError("HOLDING17_REVIEW_CLOCK")


@dataclass(frozen=True)
class Assessment:
    holding: reviewed.holding.ShortHoldingStep
    course_actions: tuple[str, ...]
    conditional_structure: tuple[str, ...]
    hypothetical_handover: bool
    withheld_known_clear: tuple[str, ...] = ()

    @property
    def unresolved(self) -> ProtectionReview | None:
        return self.holding.position.unresolved


def _scope(position):
    held = position.decision.exit_state
    return (held.position_id, held.contract, held.basis_frequency, held.basis_since) if held is not None else None


def _position(position, unresolved):
    if isinstance(position, HoldingPosition):
        return replace(position, unresolved=unresolved)
    values = {field.name: getattr(position, field.name) for field in fields(reviewed.holding.ShortPosition)}
    sources = getattr(position, "reviewed_bottom_sources", frozenset())
    return HoldingPosition(**values, reviewed_bottom_sources=sources, unresolved=unresolved)


def start(position: reviewed.holding.ShortPosition) -> HoldingPosition:
    """Enroll an opening cursor once. An already advanced legacy position cannot recover missing reviews."""
    if isinstance(position, HoldingPosition):
        return position
    held = position.decision.exit_state
    if (held is None or held.last_bar_end is not None or position.last_trading_day is not None
            or position.decision.as_of != position.opened_at):
        raise ValueError("HOLDING17_OPENING_CURSOR")
    return _position(position, None)


def assess(position: HoldingPosition, frame, point: structure.ShortStructurePoint, *,
           chart_sma21: Decimal | None = None) -> Assessment:
    """An unresolved prior quantity makes later automatic exits contingent on reconciliation."""
    if not isinstance(position, HoldingPosition):
        raise ValueError("HOLDING17_POSITION_CURSOR")
    bar = frame.bar
    scope = _scope(position)
    unresolved = position.unresolved
    if (point.identity[:3], point.bar_end, point.confirmed_at, point.close, point.coverage_ok) != (
        (bar.product, bar.contract, bar.frequency), bar.bar_end, bar.confirmed_at, bar.close, frame.coverage_ok,
    ):
        raise ValueError("HOLDING17_STRUCTURE_FRAME")
    review = reviewed.review_short_holding(position, frame)
    step = review.holding
    observations = step.observations
    acts, shapes = [], []
    withheld = ()
    if step.status == "EXIT_INTENT" and unresolved is not None:
        withheld = step.exit.reasons
        technical = replace(step.position.decision.exit_state, pending=None)
        decision = replace(step.position.decision, exit_state=technical)
        step = replace(step, position=replace(step.position, decision=decision), status="WAIT_RECONCILIATION", exit=None,
                       reasons=("EARLIER_PROTECTION_SIZE_UNRESOLVED",))
    if step.status not in ("WAIT_EVIDENCE", "WAIT_RECONCILIATION") or scope is None or (
            not frame.coverage_ok or bar.frequency != scope[2] or bar.bar_end <= scope[3]):
        step = replace(step, position=_position(step.position, unresolved))
        return Assessment(step, (), (), False, withheld)

    acts.extend(reason for fact, reason in REVIEW_REASONS.items() if fact in observations)
    if acts and unresolved is None:
        unresolved = ProtectionReview(*scope, bar.bar_end, bar.confirmed_at, tuple(acts))
    if unresolved is not None and step.status == "WAIT_EVIDENCE":
        step = replace(step, status="WAIT_RECONCILIATION", reasons=("PROTECTION_SIZE_UNRESOLVED",))

    if chart_sma21 is not None:
        if not chart_sma21.is_finite() or chart_sma21 <= 0:
            raise ValueError("HOLDING17_CHART_SMA21")
        if bar.close > chart_sma21 and bar.frequency == "15m":
            acts.append("CLASSROOM_SS2401_JM2405_SHORT_MA21_FLATTEN_IF_RULE_IN_SCOPE")
    candidate = structure.review_holding(position, frame, point).if_hypothesis_independently_confirmed
    if candidate is not None:
        if INDEPENDENT_BOTTOM in candidate.observations and INDEPENDENT_BOTTOM not in observations:
            shapes.append("CANDIDATE_BOTTOM_REDUCE_IF_INDEPENDENTLY_CONFIRMED")
        if INDEPENDENT_BOX in candidate.observations and INDEPENDENT_BOX not in observations:
            shapes.append("CANDIDATE_FAILED_BREAKOUT_STOP_IF_CONFIRMED_ENTRY_THESIS")
    step = replace(step, position=_position(step.position, unresolved))
    return Assessment(step, tuple(acts), tuple(shapes), HANDOVER in observations and unresolved is None,
                      withheld)
