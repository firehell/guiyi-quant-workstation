"""Track completed previous-low breaks independently of simulated exits and fills."""

from dataclasses import dataclass, fields, replace
from datetime import datetime

from . import subing_original_position_v3 as reviewed
from .subing_original.decision import DecisionFrame, DecisionState, FillReceipt
from .subing_original.exits import ExitObligation, JM_15M_LONG_EXIT_V2


POLICY = "subing_original_jm_previous_low_sequence_v3"
SUPPORTED_PERIODS = ("15m", "30m")
O3 = ("O3-13", "O3-14", "O3-15")


@dataclass(frozen=True)
class PreviousLowSequence:
    position_id: str
    contract: str
    frequency: str
    active_since: datetime
    prefix_proven: bool
    first_at: datetime | None = None
    second_at: datetime | None = None
    last_break_at: datetime | None = None
    observed_breaks: int = 0
    intervening_before_second: int = 0
    last_bar_end: datetime | None = None


@dataclass(frozen=True)
class BreakSequenceState(reviewed.PositionDecisionState):
    previous_low_sequence: PreviousLowSequence | None = None


def _with_sequence(state: reviewed.PositionDecisionState, sequence: PreviousLowSequence | None) -> BreakSequenceState:
    if isinstance(state, BreakSequenceState):
        return replace(state, previous_low_sequence=sequence)
    return BreakSequenceState(**{field.name: getattr(state, field.name)
                                for field in fields(reviewed.PositionDecisionState)},
                              previous_low_sequence=sequence)


def _identity(state: DecisionState):
    held, period = state.exit_state, state.period
    if (
        held is None or state.product != "jm" or held.side != "LONG" or period.entry_frequency != "15m"
        or period.active_frequency not in SUPPORTED_PERIODS or held.rule_version != JM_15M_LONG_EXIT_V2
    ):
        return None
    return held.position_id, state.contract, period.active_frequency, period.active_since


def _opening_anchored(state: DecisionState) -> bool:
    return any(
        state.exit_state.episode_evidence_id == f"{receipt}:opening-zero-first-breaks" for receipt in state.fill_ids
    )


def _starting_sequence(state: DecisionState) -> PreviousLowSequence | None:
    scope = _identity(state)
    if scope is None:
        return None
    tracked = getattr(state, "previous_low_sequence", None)
    if tracked is not None and (tracked.position_id, tracked.contract, tracked.frequency, tracked.active_since) == scope:
        if tracked.prefix_proven and tracked.frequency == "15m" and not _opening_anchored(state):
            raise ValueError("ORIGINAL_BREAK_SEQUENCE_RESTORE_OPENING_EVIDENCE")
        return tracked
    held = state.exit_state
    # A live upgrade cannot reconstruct missing earlier observations from a first-reduction flag.
    opening_proven = scope[2] == "30m" or _opening_anchored(state)
    return PreviousLowSequence(*scope, held.last_bar_end is None and opening_proven, last_bar_end=held.last_bar_end)


def _update(sequence, bar):
    proven = sequence.prefix_proven and bar.previous_low is not None and (
        sequence.last_bar_end is None or sequence.last_bar_end == bar.previous_bar_end
    )
    if bar.previous_low is None or bar.close >= bar.previous_low:
        intervening = sequence.intervening_before_second + int(
            sequence.observed_breaks == 1 and bar.previous_low is not None
        )
        return replace(sequence, prefix_proven=proven, last_bar_end=bar.bar_end, intervening_before_second=intervening)
    count = sequence.observed_breaks + 1
    return replace(
        sequence, prefix_proven=proven, observed_breaks=count,
        first_at=sequence.first_at if count > 1 else bar.bar_end,
        second_at=bar.bar_end if count == 2 else sequence.second_at,
        last_break_at=bar.bar_end, last_bar_end=bar.bar_end,
    )


def _second_15m(state, decision, sequence, bar, extend_15m_interval):
    held = decision.state.exit_state
    if (
        sequence.frequency != "15m" or not sequence.prefix_proven or sequence.second_at != bar.bar_end
        or held.pending is not None and held.pending.action == "CLEAR"
    ):
        return decision
    long_gap = sequence.intervening_before_second > 3
    if long_gap and not extend_15m_interval:
        if decision.exit is None:
            return replace(decision, status="WAIT_EVIDENCE", reasons=("O3_LONGER_INTERVAL_ACTION_UNPROVEN",))
        return decision
    same_bar = decision.exit if decision.status == "EXIT_INTENT" else None
    reasons = tuple(dict.fromkeys(("O3_SECOND_PREVIOUS_LOW", *(same_bar.reasons if same_bar else ()))))
    scope = ("RESEARCH_ASSUMPTION_O3_INTERVAL_OVER_THREE",) if long_gap else O3
    evidence = tuple(dict.fromkeys((POLICY, JM_15M_LONG_EXIT_V2, *scope, *(same_bar.evidence_ids if same_bar else ()))))
    obligation = ExitObligation(
        f"{held.position_id}:{POLICY}:CLEAR:{bar.bar_end.isoformat()}", held.position_id, held.contract,
        "CLEAR", state.quantity, state.quantity, bar.confirmed_at, reasons, evidence,
    )
    progress = replace(decision.state.holding_progress, qualified_run=0, handover_blocked=True, restarted_15m=True)
    updated = replace(decision.state, exit_state=replace(held, pending=obligation), holding_progress=progress)
    return replace(decision, state=updated, status="EXIT_INTENT", reasons=reasons, exit=obligation, handover=None)


def advance_jm_research(state: DecisionState, frame: DecisionFrame, *, extend_15m_interval: bool = False, **options):
    """Reuse existing evidence checks and add only the proven 15m second-break action."""
    if type(extend_15m_interval) is not bool:
        raise ValueError("ORIGINAL_BREAK_SEQUENCE_RESEARCH_MODE")
    sequence = _starting_sequence(state)
    if sequence is not None and sequence.frequency == "15m" and not _opening_anchored(state):
        state = replace(state, exit_state=replace(state.exit_state, episode_evidence_id=None))
    result = reviewed.advance_jm_research(state, frame, **options)
    decision = result.decision
    bar = frame.exit
    if (
        sequence is not None and bar is not None and bar.frequency == sequence.frequency
        and sequence.last_bar_end != bar.bar_end
        and decision.state.exit_state is not None and decision.state.exit_state.last_bar_end == bar.bar_end
    ):
        sequence = _update(sequence, bar)
        decision = _second_15m(state, decision, sequence, bar, extend_15m_interval)
    scope = _identity(decision.state)
    if scope != _identity(state):
        sequence = _starting_sequence(decision.state)
    return replace(result, decision=replace(decision, state=_with_sequence(decision.state, sequence)))


def apply_jm_research_fill(state: DecisionState, fill: FillReceipt) -> BreakSequenceState:
    """Keep exit observations, but apply all actual quantity changes through the existing ledger."""
    sequence = _starting_sequence(state)
    updated = reviewed.apply_jm_research_fill(state, fill)
    if fill.action == "OPEN" or _identity(updated) != _identity(state):
        sequence = _starting_sequence(updated)
    return _with_sequence(updated, sequence)
