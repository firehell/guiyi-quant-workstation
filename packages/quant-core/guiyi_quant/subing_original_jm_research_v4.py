"""Offline JM Original policy with the approved Review 02 holding combination."""

from dataclasses import dataclass, fields, replace
from datetime import datetime
from decimal import Decimal

from .subing_original.decision import DecisionFrame, DecisionState, DecisionStep, FillReceipt
from .subing_original.exits import ExitObligation
from .subing_original_jm_research import RecordedOpening
from .subing_original_jm_research_v3 import (
    ConfirmedRangeLower, ConfirmedTopDivergence, JmResearchState, JmResearchStep,
    advance_jm_research as advance_v3, apply_jm_research_fill as apply_fill_v3,
)
from .subing_original_structure_review import ReviewPoint


POLICY = "subing_original_jm_owner_review_02_v4"
B11_EVIDENCE = "OWNER_ORIGINAL_REVIEW_02_JM:B11"
_B11_REASON = "JM_30M_PREVIOUS_LOW_THEN_CONFIRMED_TOP_DIVERGENCE"
_FIRST_30M_LOW = "JM_HANDED_30M_FIRST_PREVIOUS_LOW"
_RECORDED_ENTRY_OPTIONS = frozenset(("prior_local_ema21", "daily_context", "near_zero"))


@dataclass(frozen=True)
class FirstPreviousLowReduction:
    position_id: str
    basis_since: datetime
    break_bar_end: datetime
    known_at: datetime
    source: str
    fill_id: str | None = None


@dataclass(frozen=True)
class JmResearchV4State(JmResearchState):
    first_previous_low_reduction: FirstPreviousLowReduction | None = None


def _v4_state(state: JmResearchState) -> JmResearchV4State:
    return state if isinstance(state, JmResearchV4State) else JmResearchV4State(**{
        field.name: getattr(state, field.name) for field in fields(JmResearchState)
    })


def _reduce_after_previous_low(state, frame, decision: DecisionStep, structure_point: ReviewPoint | None) -> DecisionStep:
    bar = frame.exit
    if (
        decision.status != "WAIT_EVIDENCE" or decision.reasons != ("SUBSEQUENT_REDUCTION_UNCONFIRMED",)
        or not isinstance(state, JmResearchV4State) or state.quantity != 3 or bar is None or bar.frequency != "30m"
        or bar.ema21 is None or bar.previous_low is None or not (bar.close > bar.ema21 and bar.close >= bar.previous_low)
        or structure_point is None or structure_point.later_death_top is None or structure_point.cross != "DEATH"
    ):
        return decision
    before, progress = state.exit_state, state.holding_progress
    next_progress = decision.state.holding_progress
    proof = structure_point.later_death_top
    first = state.first_previous_low_reduction
    if (
        before.pending is not None or not before.reduced_once or before.first_break_at is None
        or not progress.prior_low_sequence_proven or proof != next_progress.top_divergence or not bar.raw_macd_cross
        or first is None or (first.position_id, first.basis_since, first.break_bar_end) != (
            before.position_id, before.basis_since, before.first_break_at,
        )
        or first.source not in ("SIMULATED_FILL", "GIVEN_RESEARCH_POSITION")
        or (first.fill_id not in state.fill_ids if first.source == "SIMULATED_FILL" else first.fill_id is not None)
        or state.as_of is None or first.known_at.utcoffset() is None
        or not first.break_bar_end < first.known_at <= state.as_of or not first.known_at < proof.confirmed_at
        or not before.first_break_at < proof.confirmed_bar_end < bar.bar_end
        or not proof.confirmed_at < bar.confirmed_at
        or next_progress.consumed_structure_ids - progress.consumed_structure_ids != {proof.evidence_id}
    ):
        return decision
    intent = ExitObligation(
        f"{before.position_id}:{POLICY}:REDUCE:{bar.bar_end.isoformat()}",
        before.position_id, state.contract, "REDUCE", 1, 1, bar.confirmed_at, (_B11_REASON,),
        (POLICY, B11_EVIDENCE, proof.evidence_id),
    )
    technical = replace(decision.state.exit_state, pending=intent)
    return replace(decision, state=replace(decision.state, exit_state=technical),
                   status="EXIT_INTENT", reasons=intent.reasons, exit=intent)


def advance_jm_research(
    state: DecisionState, frame: DecisionFrame, *,
    range_lower: ConfirmedRangeLower | None = None, top_divergence: ConfirmedTopDivergence | None = None,
    active_bar_started_at: datetime | None = None, previous_close: Decimal | None = None,
    recorded_opening: RecordedOpening | None = None, structure_point: ReviewPoint | None = None,
    **entry_options,
) -> JmResearchStep:
    """Preserve Review 01 transitions and apply the isolated v6 entry and Review 02 exit policy."""
    opening = frame.entry
    if opening is not None and (
        (opening.product, opening.contract, opening.frequency) != ("jm", state.contract, "15m")
        or opening.confirmed_at != frame.at
    ):
        raise ValueError("JM_OWNER_REVIEW_ENTRY_FRAME")
    if recorded_opening is not None and entry_options.get("volume_scenario", "ACTUAL") != "ACTUAL":
        raise ValueError("JM_OWNER_REVIEW_RECORDED_OPENING_SCOPE")
    if structure_point is not None and (
        frame.exit is None or structure_point.bar_end != frame.exit.bar_end or not structure_point.coverage_ok
        or structure_point.later_death_top is not None and (structure_point.cross != "DEATH" or not frame.exit.raw_macd_cross)
        or structure_point.first_close_below_range and structure_point.known_range is None
    ):
        raise ValueError("JM_REVIEW02_STRUCTURE_FRAME_IDENTITY")
    if structure_point is not None:
        current_range = structure_point.known_range.lower_proof if structure_point.first_close_below_range else None
        current_top = structure_point.later_death_top or structure_point.newly_confirmed_top
        if (range_lower is not None and range_lower != current_range
                or top_divergence is not None and top_divergence != current_top):
            raise ValueError("JM_REVIEW02_STRUCTURE_EVIDENCE_CONFLICT")
        range_lower, top_divergence = current_range, current_top
        repeated = (
            state.exit_state is not None and state.exit_state.last_bar_end is not None
            and frame.exit.frequency == state.exit_state.basis_frequency
            and frame.exit.bar_end <= state.exit_state.last_bar_end
        )
        if repeated:
            range_lower, top_divergence = None, None
        elif isinstance(state, JmResearchState):
            stored = state.holding_progress
            if any(old is not None and current is not None and old.evidence_id == current.evidence_id and old != current
                   for old, current in ((stored.range_lower, current_range), (stored.top_divergence, current_top))):
                raise ValueError("JM_REVIEW02_STRUCTURE_EVIDENCE_CONFLICT")
            state = replace(state, holding_progress=replace(
                stored, range_lower=stored.range_lower if stored.range_lower == current_range else None,
                top_divergence=stored.top_divergence if stored.top_divergence == current_top else None,
            ))
    baseline = advance_v3(
        state, frame if recorded_opening is not None else replace(frame, entry=None),
        range_lower=range_lower, top_divergence=top_divergence,
        active_bar_started_at=active_bar_started_at, previous_close=previous_close, recorded_opening=recorded_opening,
        **{name: value for name, value in entry_options.items() if name in _RECORDED_ENTRY_OPTIONS},
    )
    decision = replace(baseline.decision, state=_v4_state(baseline.decision.state))
    if opening is None or state.quantity or state.pending_entry is not None:
        return replace(baseline, decision=_reduce_after_previous_low(state, frame, decision, structure_point))

    from .subing_original_entry_v6 import evaluate_jm_15m_long_v6

    entry = evaluate_jm_15m_long_v6(opening, **entry_options)
    if recorded_opening is not None:
        return replace(baseline, decision=decision, entry=entry)
    decision = replace(
        decision, state=replace(decision.state, pending_entry=entry.intent),
        status=entry.status, reasons=entry.reasons,
    )
    return replace(baseline, decision=decision, entry=entry)


def apply_jm_research_fill(state: DecisionState, fill: FillReceipt) -> JmResearchV4State:
    updated = _v4_state(apply_fill_v3(state, fill))
    if fill.action == "OPEN" or not updated.quantity:
        return replace(updated, first_previous_low_reduction=None)
    held = state.exit_state
    if (
        fill.action == "REDUCE" and state.quantity == 4 and updated.quantity == 3 and state.period.active_frequency == "30m"
        and held.first_break_at is not None and not held.reduced_once and held.pending.quantity == fill.quantity == 1
        and _FIRST_30M_LOW in held.pending.reasons
    ):
        return replace(updated, first_previous_low_reduction=FirstPreviousLowReduction(
            held.position_id, held.basis_since, held.first_break_at, fill.fill_at, "SIMULATED_FILL", fill.fill_id,
        ))
    return updated
