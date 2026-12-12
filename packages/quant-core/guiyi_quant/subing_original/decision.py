"""Offline Original decisions over an incrementally supplied completed prefix."""

from dataclasses import dataclass, replace
from datetime import datetime
from decimal import Decimal
from typing import Protocol

from . import exits
from .entry import ORIGINAL_REVIEWED, EntryDecision, EntryIntent, EntryObservation, evaluate_entry
from .holding import (ContinuationBar, ContinuationProgress, HandoverApproval, HandoverResult,
                      HoldingObservation, HoldingPeriod, evaluate_15m_continuation, evaluate_handover)

class FillReceipt(Protocol):
    @property
    def fill_id(self) -> str: ...

    @property
    def decision_id(self) -> str: ...

    @property
    def contract(self) -> str: ...

    @property
    def action(self) -> str: ...

    @property
    def side(self) -> str: ...

    @property
    def quantity(self) -> int: ...

    @property
    def bar_end(self) -> datetime: ...

    @property
    def fill_at(self) -> datetime: ...


class TerminalOrderReceipt(Protocol):
    @property
    def decision_id(self) -> str: ...

    @property
    def contract(self) -> str: ...

    @property
    def at(self) -> datetime: ...

    @property
    def status(self) -> str: ...


@dataclass(frozen=True)
class DecisionState:
    product: str
    contract: str
    as_of: datetime | None = None
    pending_entry: "EntryIntent | None" = None
    quantity: int = 0
    period: HoldingPeriod | None = None
    exit_state: exits.ExitState | None = None
    continuation: ContinuationProgress = ContinuationProgress()
    fill_ids: frozenset[str] = frozenset()

    def __post_init__(self):
        if (not self.product or not self.contract or type(self.quantity) is not int or self.quantity < 0
                or (self.as_of is not None and self.as_of.utcoffset() is None)
                or (self.quantity > 0) != (self.period is not None)
                or (self.quantity > 0) != (self.exit_state is not None)):
            raise ValueError("ORIGINAL_DECISION_STATE_IDENTITY")
        if self.exit_state and (
            (self.exit_state.product, self.exit_state.contract) != (self.product, self.contract)
            or self.exit_state.basis_frequency != self.period.active_frequency
            or self.exit_state.basis_since != self.period.active_since
        ):
            raise ValueError("ORIGINAL_DECISION_STATE_BASIS")


@dataclass(frozen=True)
class DecisionFrame:
    """An instant groups all same-time inputs; exit processing on the old basis runs first."""

    at: datetime
    entry: "EntryObservation | None" = None
    entry_policy: str = ORIGINAL_REVIEWED
    exit: exits.ExitObservation | None = None
    upper: HoldingObservation | None = None
    gross_floating: Decimal | None = None
    mark_at: datetime | None = None
    observation_only: bool = False
    approval: HandoverApproval | None = None
    continuation: ContinuationBar | None = None


@dataclass(frozen=True)
class DecisionStep:
    state: DecisionState
    status: str
    reasons: tuple[str, ...]
    entry: "EntryDecision | None" = None
    exit: exits.ExitObligation | None = None
    handover: HandoverResult | None = None


def _check_clock(state: DecisionState, at: datetime, *, advancing: bool) -> None:
    if (at.utcoffset() is None or state.as_of is not None
            and (at < state.as_of or advancing and at == state.as_of)):
        raise ValueError("ORIGINAL_DECISION_CLOCK_REGRESSION")


def advance(state: DecisionState, frame: DecisionFrame) -> DecisionStep:
    """Evaluate one instant, leaving quantity unchanged until execution confirms a fill."""
    _check_clock(state, frame.at, advancing=True)
    for fact in (frame.entry, frame.exit, frame.upper):
        if fact is not None and (
            (fact.product, fact.contract) != (state.product, state.contract) or fact.confirmed_at > frame.at
        ):
            raise ValueError("ORIGINAL_DECISION_FACT_IDENTITY")
    if any(fact is not None and fact.confirmed_at != frame.at for fact in (frame.entry, frame.exit)):
        raise ValueError("ORIGINAL_DECISION_OBSERVATION_TIME")
    if (frame.gross_floating is None) != (frame.mark_at is None) or (frame.mark_at is not None
            and (frame.mark_at.utcoffset() is None or frame.mark_at > frame.at
                 or state.period is not None and frame.mark_at < state.period.active_since)):
        raise ValueError("ORIGINAL_DECISION_MARK_TIME")
    state = replace(state, as_of=frame.at)
    if not state.quantity:
        if state.pending_entry:
            return DecisionStep(state, "ENTRY_PENDING", ("AWAIT_ENTRY_FILL",))
        if frame.entry is None:
            return DecisionStep(state, "FLAT", ("NO_ENTRY_OBSERVATION",))
        result = evaluate_entry(frame.entry, policy=frame.entry_policy)
        return DecisionStep(replace(state, pending_entry=result.intent), result.status, result.reasons, entry=result)
    result = None
    if frame.exit is not None:
        result = exits.evaluate_exit(state.exit_state, frame.exit, quantity=state.quantity)
        state = replace(state, exit_state=result.state)
    pending = state.exit_state.pending
    handover = None
    opening_handover = (
        (state.product, state.exit_state.side, state.period.entry_frequency, state.period.active_frequency)
        == ("jm", "LONG", "15m", "15m")
    )
    if opening_handover and frame.continuation is not None:
        if (frame.exit is None or frame.exit.frequency != "15m" or
                (frame.continuation.bar_end, frame.continuation.previous_bar_end) !=
                (frame.exit.bar_end, frame.exit.previous_bar_end)):
            raise ValueError("ORIGINAL_DECISION_CONTINUATION_IDENTITY")
    if opening_handover and frame.exit is not None and frame.exit.frequency == "15m":
        if result.status == "IGNORED":
            handover = HandoverResult(state.period, "INPUT_INSUFFICIENT", ("EXIT_OBSERVATION_NOT_ACCEPTED",))
        else:
            progress, handover = evaluate_15m_continuation(
                state.period, state.continuation, frame.exit, result, momentum=frame.continuation,
            )
            state = replace(state, continuation=progress)
    if frame.upper is not None and handover is None:
        checked_old = result is not None and result.status == "NO_ACTION" and frame.exit.confirmed_at == frame.at
        if frame.approval is not None and not pending and not checked_old:
            handover = HandoverResult(state.period, "INPUT_INSUFFICIENT", ("OLD_BASIS_EXIT_NOT_PROVEN",))
        else:
            handover = evaluate_handover(
                state.period, position_id=state.exit_state.position_id, product=state.product,
                contract=state.contract, at=frame.at, target=frame.upper,
                gross_floating=frame.gross_floating, observation_only=frame.observation_only,
                approval=frame.approval, earlier_exit_due=pending is not None,
            )
    if pending:
        status = "EXIT_INTENT" if result is not None and result.intent else "EXIT_PENDING"
        return DecisionStep(state, status, pending.reasons, exit=pending, handover=handover)
    if handover is not None and handover.status == "HANDOVER":
        updated = exits.change_basis(state.exit_state, handover.period.active_frequency, frame.at)
        state = replace(state, period=handover.period, exit_state=updated)
        return DecisionStep(state, "HANDOVER", handover.reasons, handover=handover)
    if result is not None and result.status == "WAIT_EVIDENCE":
        return DecisionStep(state, "WAIT_EVIDENCE", result.reasons, handover=handover)
    return DecisionStep(state, "HOLD", handover.reasons if handover else ("KEEP_HOLDING_BASIS",),
                        handover=handover)


def apply_fill(
    state: DecisionState, fill: FillReceipt, *, episode_evidence_id: str | None = None,
    exit_rule_version: str | None = None,
) -> DecisionState:
    """Consume a fill from the account. An opening is atomic and a close can fill partially."""
    _check_clock(state, fill.fill_at, advancing=False)
    if (not fill.fill_id or fill.fill_id in state.fill_ids or state.contract != fill.contract
            or type(fill.quantity) is not int or fill.quantity <= 0
            or fill.bar_end.utcoffset() is None or fill.bar_end > fill.fill_at):
        raise ValueError("ORIGINAL_DECISION_FILL_IDENTITY")
    fill_ids = state.fill_ids | {fill.fill_id}
    if fill.action == "OPEN":
        intent = state.pending_entry
        if (state.quantity or intent is None or (intent.decision_id, intent.side) != (fill.decision_id, fill.side)
                or fill.bar_end <= intent.confirmed_at):
            raise ValueError("ORIGINAL_DECISION_ENTRY_FILL_MISMATCH")
        selected = exit_rule_version if exit_rule_version is not None else exits.EXIT_VERSION
        scoped_exit = selected == exits.JM_15M_LONG_EXIT_V2
        if scoped_exit and (intent.product, intent.frequency, intent.side) != ("jm", "15m", "LONG"):
            raise ValueError("ORIGINAL_EXIT_RULE_SCOPE")
        period = HoldingPeriod(intent.frequency, intent.frequency, fill.fill_at)
        exit_state = exits.ExitState(
            intent.decision_id, intent.product, fill.contract, intent.side, intent.frequency, fill.fill_at,
            episode_evidence_id, last_bar_end=intent.bar_end if scoped_exit else None, rule_version=selected,
        )
        return replace(state, as_of=fill.fill_at, pending_entry=None, quantity=fill.quantity,
                       period=period, exit_state=exit_state, fill_ids=fill_ids,
                       continuation=ContinuationProgress(last_bar_end=intent.bar_end))
    if exit_rule_version is not None:
        raise ValueError("ORIGINAL_EXIT_RULE_BOUND_AT_OPEN")
    pending = state.exit_state.pending if state.exit_state else None
    if (pending is None or fill.action != pending.action or fill.bar_end <= pending.confirmed_at
            or fill.side != state.exit_state.side or fill.quantity > state.quantity):
        raise ValueError("ORIGINAL_DECISION_EXIT_FILL_MISMATCH")
    exit_state = exits.record_exit_fill(state.exit_state, fill.decision_id, fill.quantity, fill.fill_at)
    remaining = state.quantity - fill.quantity
    return replace(state, as_of=fill.fill_at, quantity=remaining, fill_ids=fill_ids,
                   period=state.period if remaining else None, exit_state=exit_state if remaining else None,
                   continuation=state.continuation if remaining else ContinuationProgress())


def apply_entry_cancellation(state: DecisionState, event: TerminalOrderReceipt) -> DecisionState:
    """Remove a pending opening after an independently reported terminal order event."""
    _check_clock(state, event.at, advancing=False)
    if (state.pending_entry is None or event.contract != state.contract
            or event.decision_id != state.pending_entry.decision_id
            or event.status not in {"CANCELLED", "REJECTED", "EXPIRED"}):
        raise ValueError("ORIGINAL_DECISION_ENTRY_CANCELLATION_MISMATCH")
    return replace(state, as_of=event.at, pending_entry=None)


def apply_account_protection(state: DecisionState, obligation: exits.ExitObligation) -> DecisionState:
    """Mirror an established hard account obligation before later technical decisions."""
    existing = state.exit_state.pending if state.exit_state else None
    if existing and existing.intent_id == obligation.intent_id:
        if replace(existing, remaining=obligation.remaining) != obligation:
            raise ValueError("ORIGINAL_DECISION_ACCOUNT_PROTECTION_IDENTITY_CONFLICT")
        return state
    _check_clock(state, obligation.confirmed_at, advancing=False)
    if (state.exit_state is None or (obligation.position_id, obligation.contract) !=
            (state.exit_state.position_id, state.contract) or obligation.action != "CLEAR"
            or obligation.quantity != state.quantity or obligation.remaining != obligation.quantity):
        raise ValueError("ORIGINAL_DECISION_ACCOUNT_PROTECTION_MISMATCH")
    if existing and existing.action == "CLEAR":
        return state
    return replace(state, as_of=obligation.confirmed_at, exit_state=replace(state.exit_state, pending=obligation))
