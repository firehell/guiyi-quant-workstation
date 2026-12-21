"""Bind Original discipline to verified, point-in-time research ledger evidence."""

from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal

from . import subing_original_short_holding as original


POLICY = "subing_original_ledger_discipline_v2"
EQUITY_NET = "RESEARCH_DAY_START_EQUITY_NET_OF_FEES"


@dataclass(frozen=True)
class SessionProof:
    trading_day: date
    start: datetime
    end: datetime
    known_at: datetime
    source_identity: str


@dataclass(frozen=True)
class DailyBudget:
    account_id: str
    amount: Decimal
    basis: str
    approved_at: datetime
    source_identity: str


@dataclass(frozen=True)
class LedgerReading:
    """Current account facts with journal-verified filled or replaced exit identities."""

    account_id: str
    trading_day: date
    known_at: datetime
    source_identity: str
    basis: str
    start_equity: Decimal | None
    equity: Decimal | None
    quantity: int | None
    pending_exits: tuple[str, ...] | None
    resolved_exits: tuple[str, ...] = ()


@dataclass(frozen=True)
class StreakReading:
    product: str
    trading_day: date
    known_at: datetime
    source_identity: str
    triggered: bool


@dataclass(frozen=True)
class FreshEntry:
    product: str
    trading_day: date
    known_at: datetime
    source_identity: str
    contract: str
    frequency: str
    side: str
    regime: str | None
    direction_supported: bool | None
    independently_qualified: bool | None
    stop_plan: original.InitialStopPlan | None = None


@dataclass(frozen=True)
class DisciplineEvent:
    account_id: str
    product: str
    at: datetime
    event_id: str
    session: SessionProof | None = None
    ledger: LedgerReading | None = None
    budget: DailyBudget | None = None
    streak: StreakReading | None = None
    entry: FreshEntry | None = None


@dataclass(frozen=True)
class DisciplineState:
    rules: original.DisciplineState
    pending_exits: tuple[str, ...] = ()
    last_event: DisciplineEvent | None = None
    last_outcome: tuple[str, tuple[str, ...], Decimal | None, Decimal | None] | None = None


@dataclass(frozen=True)
class DisciplineResult:
    state: DisciplineState
    status: str
    reasons: tuple[str, ...]
    daily_loss: Decimal | None
    approved_budget: Decimal | None


def initial_state(account_id: str) -> DisciplineState:
    if not account_id.strip():
        raise ValueError("ORIGINAL_LEDGER_DISCIPLINE_ACCOUNT")
    return DisciplineState(original.DisciplineState(account_id))


def _usable_fact(at, source, cutoff):
    return original._aware(at) and at <= cutoff and isinstance(source, str) and bool(source.strip())


def _session(event: DisciplineEvent) -> SessionProof | None:
    proof = event.session
    if proof is None or not _usable_fact(proof.known_at, proof.source_identity, event.at):
        return None
    if (type(proof.trading_day) is not date or not original._aware(proof.start)
            or not original._aware(proof.end) or proof.start >= proof.end):
        raise ValueError("ORIGINAL_LEDGER_DISCIPLINE_SESSION_IDENTITY")
    return proof


def _ledger(event: DisciplineEvent) -> LedgerReading | None:
    reading = event.ledger
    if reading is None or reading.known_at != event.at or not _usable_fact(reading.known_at, reading.source_identity, event.at):
        return None
    if (reading.account_id != event.account_id or type(reading.trading_day) is not date
            or reading.quantity is not None and (type(reading.quantity) is not int or reading.quantity < 0)
            or reading.pending_exits is not None and (len(set(reading.pending_exits)) != len(reading.pending_exits)
                                                     or not all(key.strip() for key in reading.pending_exits))
            or len(set(reading.resolved_exits)) != len(reading.resolved_exits)
            or not all(key.strip() for key in reading.resolved_exits)
            or bool(set(reading.pending_exits or ()).intersection(reading.resolved_exits))
            or reading.quantity == 0 and reading.pending_exits):
        raise ValueError("ORIGINAL_LEDGER_DISCIPLINE_READING_IDENTITY")
    return reading


def _daily_loss(event: DisciplineEvent, reading: LedgerReading | None):
    budget = event.budget
    if budget is None or budget.account_id != event.account_id or budget.basis != EQUITY_NET or (
        not _usable_fact(budget.approved_at, budget.source_identity, event.at) or budget.approved_at == event.at
        or not original._decimal(budget.amount, positive=True)
    ):
        return None, None
    if reading is None or reading.basis != budget.basis or not all(
        original._decimal(value) for value in (reading.start_equity, reading.equity)
    ):
        return None, budget.amount
    return max(Decimal(0), reading.start_equity - reading.equity), budget.amount


def advance(state: DisciplineState, event: DisciplineEvent) -> DisciplineResult:
    """Consume a verified ledger checkpoint; a green result only permits entry review."""
    if (
        event.account_id != state.rules.account_id or not event.product.strip() or not event.event_id.strip()
        or not original._aware(event.at) or state.last_event is not None and (
            event.at < state.last_event.at or event != state.last_event and (
                event.at == state.last_event.at or event.event_id == state.last_event.event_id
            )
        )
    ):
        raise ValueError("ORIGINAL_LEDGER_DISCIPLINE_EVENT_IDENTITY")
    if event == state.last_event:
        if state.last_outcome is None:
            raise ValueError("ORIGINAL_LEDGER_DISCIPLINE_RECEIPT_MISSING")
        return DisciplineResult(state, *state.last_outcome)
    session, reading = _session(event), _ledger(event)
    if session is not None and reading is not None and session.trading_day != reading.trading_day:
        raise ValueError("ORIGINAL_LEDGER_DISCIPLINE_DAY_CONFLICT")
    day = reading.trading_day if reading is not None else session.trading_day if session is not None else None
    pending = state.pending_exits
    if reading is not None:
        pending = tuple(sorted((set(pending) | set(reading.pending_exits or ())) - set(reading.resolved_exits)))
    loss, approved = _daily_loss(event, reading)
    in_session = session is not None and session.start < event.at < session.end
    entry = event.entry
    if not (
        in_session and entry is not None and (entry.product, entry.trading_day) == (event.product, day)
        and entry.known_at == event.at and _usable_fact(entry.known_at, entry.source_identity, event.at)
    ):
        entry = None
    streak = event.streak
    streak_trigger = (streak.triggered if streak is not None and type(streak.triggered) is bool
                      and (streak.product, streak.trading_day) == (event.product, day)
                      and _usable_fact(streak.known_at, streak.source_identity, event.at) and streak.known_at == event.at else None)
    rules = state.rules
    status, reasons = "WAIT_SESSION_CLOCK", ("AUTHORITATIVE_SESSION_OR_DAY_UNPROVEN",)
    if day is not None:
        flat = reading is not None and reading.quantity == 0 and reading.pending_exits == () and not pending
        facts = original.DisciplineFrame(
            event.account_id, event.product, event.at, day, event.event_id, loss, approved, streak_trigger,
            fresh_clear_trend=(entry.regime == "TREND" and entry.direction_supported is True) if entry else None,
            fresh_entry_qualified=entry.independently_qualified if entry else None,
            account_flat_confirmed=True if flat else None, stop_plan=entry.stop_plan if entry else None,
            standard_regime=entry.regime if entry else None, direction_supported=entry.direction_supported if entry else None,
            candidate_contract=entry.contract if entry else None, candidate_frequency=entry.frequency if entry else None,
            candidate_side=entry.side if entry else None,
        )
        step = original.evaluate_discipline(rules, facts)
        rules = step.state
        status, reasons = step.status, step.source_evidence
    if pending:
        status, reasons = "EXIT_OBLIGATION_FIRST", (*reasons, "EXISTING_EXIT_REQUIRES_RECONCILIATION")
    elif rules.account_clear_pending:
        status, reasons = "ACCOUNT_CLEAR_PENDING", (original.DAY_LOSS_OWNER,)
    elif status not in ("DAILY_NEW_ENTRY_BLOCKED", "PRODUCT_NEW_ENTRY_BLOCKED_AFTER_LOSS_STREAK") and not in_session:
        status = "SESSION_CLOSED_OR_AT_BOUNDARY" if session is not None else "WAIT_SESSION_CLOCK"
        reasons = ("ENTRY_REVIEW_REQUIRES_CONFIRMED_OPEN_SESSION",)
    elif status == "ENTRY_RECHECK_ALLOWED" and (
        reading is None or reading.quantity is None or reading.pending_exits is None
    ):
        status, reasons = "WAIT_LEDGER_RECONCILIATION", ("CURRENT_HOLDINGS_OR_ORDERS_UNPROVEN",)
    outcome = (status, reasons, loss, approved)
    return DisciplineResult(DisciplineState(rules, pending, event, outcome), *outcome)
