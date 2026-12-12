"""Bind Original previous-low observations to receipts in an offline JM replay."""

from dataclasses import dataclass, fields, replace
from datetime import datetime

from . import subing_original_break_sequence as sequence
from .subing_original.decision import DecisionFrame, DecisionState, FillReceipt
from .subing_original_jm_research_v3 import _typed_state


POLICY = "subing_original_jm_previous_low_ledger_v1"
FIRST_30M = "JM_HANDED_30M_FIRST_PREVIOUS_LOW"


@dataclass(frozen=True)
class OpeningWitness:
    position_id: str
    contract: str
    fill_id: str
    filled_at: datetime


@dataclass(frozen=True)
class ReductionReceipt:
    fill_id: str
    quantity: int
    filled_at: datetime


@dataclass(frozen=True)
class FirstReductionLedger:
    position_id: str
    contract: str
    basis_since: datetime
    break_bar_end: datetime
    ordered_at: datetime
    intent_id: str
    requested: int
    receipts: tuple[ReductionReceipt, ...] = ()
    second_observed_before_settlement: bool = False

    @property
    def received(self) -> int:
        return sum(fill.quantity for fill in self.receipts)

    @property
    def settled_at(self) -> datetime | None:
        return self.receipts[-1].filled_at if self.requested and self.received == self.requested else None


@dataclass(frozen=True)
class BreakLedgerState(sequence.BreakSequenceState):
    opening_witness: OpeningWitness | None = None
    first_30m_reduction: FirstReductionLedger | None = None


def _scope(state):
    return (state.exit_state.position_id, state.contract, state.period.active_frequency,
            state.period.active_since) if state.exit_state is not None else None


def _witnesses(state):
    opening = getattr(state, "opening_witness", None)
    reduction = getattr(state, "first_30m_reduction", None)
    scope = _scope(state)
    if opening is not None and (
        scope is None or (opening.position_id, opening.contract) != scope[:2]
        or opening.fill_id not in state.fill_ids or opening.filled_at.utcoffset() is None
        or opening.filled_at > scope[3] or scope[2] == "15m" and (
            opening.filled_at != scope[3] or not sequence._opening_anchored(state)
        )
    ):
        raise ValueError("ORIGINAL_BREAK_LEDGER_OPENING_WITNESS")
    if reduction is not None:
        held = state.exit_state
        pending = held.pending if held is not None else None
        fill_ids = {receipt.fill_id for receipt in reduction.receipts}
        pending_matches = pending is not None and (pending.action == "CLEAR" or (
            pending.intent_id == reduction.intent_id and FIRST_30M in pending.reasons
            and pending.confirmed_at == reduction.ordered_at and pending.quantity == reduction.requested
            and pending.remaining == reduction.requested - reduction.received
        ))
        if (
            scope != (reduction.position_id, reduction.contract, "30m", reduction.basis_since)
            or opening is None or state.as_of is None or reduction.break_bar_end.utcoffset() is None
            or reduction.ordered_at.utcoffset() is None
            or not reduction.basis_since < reduction.break_bar_end <= reduction.ordered_at <= state.as_of
            or held.first_break_at != reduction.break_bar_end
            or type(reduction.requested) is not int or reduction.requested < 1
            or any(type(receipt.quantity) is not int or receipt.quantity < 1 or receipt.filled_at.utcoffset() is None
                   or not reduction.ordered_at < receipt.filled_at <= state.as_of for receipt in reduction.receipts)
            or reduction.received > reduction.requested
            or len(fill_ids) != len(reduction.receipts) or not fill_ids <= state.fill_ids or opening.fill_id in fill_ids
            or bool(reduction.settled_at) != held.reduced_once
            or reduction.settled_at is None and not pending_matches
        ):
            raise ValueError("ORIGINAL_BREAK_LEDGER_REDUCTION_WITNESS")
    return opening, reduction


def _with_ledger(state, opening, reduction):
    tracked = state.previous_low_sequence
    if tracked is not None and tracked.frequency == "30m" and opening is None:
        tracked = replace(tracked, prefix_proven=False)
    promoted = {f.name: getattr(state, f.name) for f in fields(sequence.BreakSequenceState)}
    promoted["previous_low_sequence"] = tracked
    return BreakLedgerState(**promoted, opening_witness=opening, first_30m_reduction=reduction)


def _before_30m(state, opening, reduction):
    held = state.exit_state
    prefix = getattr(state, "previous_low_sequence", None)
    prefix_proven = held.last_bar_end is None if prefix is None else (
        prefix.prefix_proven and prefix.last_bar_end == held.last_bar_end
        and (prefix.position_id, prefix.contract, prefix.frequency, prefix.active_since) == _scope(state)
    )
    first_settled = reduction is not None and reduction.settled_at is not None and (
        reduction.break_bar_end == held.first_break_at and prefix is not None and prefix_proven
        and prefix.first_at == reduction.break_bar_end
    )
    if (
        opening is None or not prefix_proven
        or held.reduced_once and not first_settled or reduction is not None and reduction.second_observed_before_settlement
    ):
        state = _typed_state(state)
        state = replace(state, holding_progress=replace(state.holding_progress, prior_low_sequence_proven=False))
    # The older reviewer also supports given B11 chart premises. A ledger
    # run must never treat that stamp as an actual reduction receipt.
    stamp = getattr(state, "first_previous_low_reduction", None)
    if stamp is not None and (not first_settled or stamp.source != "SIMULATED_FILL"
            or stamp.known_at != reduction.settled_at or stamp.fill_id != reduction.receipts[-1].fill_id):
        state = replace(state, first_previous_low_reduction=None)
    return state


def advance_jm_research(state: DecisionState, frame: DecisionFrame, **options):
    """Apply reviewed actions to an owned position with scoped first-reduction proof."""
    opening, reduction = _witnesses(state)
    scope = _scope(state)
    if scope is not None and scope[2] == "30m":
        state = _before_30m(state, opening, reduction)
    result = sequence.advance_jm_research(state, frame, **options)
    decision = result.decision
    updated = decision.state
    if _scope(updated) != scope:
        reduction = None
        updated = replace(updated, first_reduction_observation=None, first_previous_low_reduction=None)
    bar, intent = frame.exit, decision.exit
    tracked = updated.previous_low_sequence
    if (
        opening is not None and reduction is None and decision.status == "EXIT_INTENT" and bar is not None
        and intent.action == "REDUCE" and FIRST_30M in intent.reasons and tracked is not None
        and tracked.prefix_proven and tracked.first_at == bar.bar_end
    ):
        reduction = FirstReductionLedger(
            intent.position_id, intent.contract, updated.period.active_since,
            bar.bar_end, intent.confirmed_at, intent.intent_id, intent.quantity,
        )
    if reduction is not None and reduction.settled_at is None and tracked is not None and tracked.second_at is not None:
        reduction = replace(reduction, second_observed_before_settlement=True)
    return replace(result, decision=replace(decision, state=_with_ledger(updated, opening, reduction)))


def apply_jm_research_fill(state: DecisionState, fill: FillReceipt) -> BreakLedgerState:
    """Retain partial fills without treating an outstanding reduction as settled."""
    opening, reduction = _witnesses(state)
    updated = sequence.apply_jm_research_fill(state, fill)
    if fill.action == "OPEN":
        opening = OpeningWitness(fill.decision_id, fill.contract, fill.fill_id, fill.fill_at)
        reduction = None
    elif reduction is not None and fill.decision_id == reduction.intent_id:
        receipt = ReductionReceipt(fill.fill_id, fill.quantity, fill.fill_at)
        reduction = replace(reduction, receipts=(*reduction.receipts, receipt))
    if not updated.quantity:
        opening, reduction = None, None
    return _with_ledger(updated, opening, reduction)
