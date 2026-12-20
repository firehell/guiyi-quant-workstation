"""Compose evidence-bound stop, capital and discipline reviews from a verified account prefix."""

from dataclasses import dataclass, replace
from datetime import date, datetime
from decimal import Decimal

from . import subing_original_capital16 as capital
from . import subing_original_discipline as discipline
from . import subing_original_risk14 as scoped
from . import subing_original_short_holding as rules
from .subing_original_sizing import RiskBudget, TechnicalStop, _PHYSICAL_CONTRACT


POLICY = 'subing_original_risk17_point_in_time_v1'
NOV08 = 'OWNER_20261108_A_D04_JM30_ONE_LOT'
ORIGINAL_STOP = 'APPROVED_ORIGINAL_INITIAL_TECHNICAL_PROTECTION'
NOV08_STOP = 'NOV08_ONE_LOT_RESEARCH_INITIAL_TECHNICAL_PROTECTION'


@dataclass(frozen=True, slots=True)
class ClosedRound:
    """Whole-position settlement certified by the caller's account journal."""

    round_id: str
    contract: str
    frequency: str
    quantity: int
    fill_ids: tuple[str, ...]
    closed_at: datetime
    trading_day: date
    gross: Decimal
    fees: Decimal


@dataclass(frozen=True, slots=True)
class StreakScope:
    """This counter has only the separately approved JM 30m one-lot contract."""

    source_identity: str
    known_at: datetime
    prior_count: int = 0


@dataclass(frozen=True, slots=True)
class InitialProtection:
    stop: TechnicalStop
    role: str
    trading_day: date
    known_at: datetime
    source_identity: str


@dataclass(frozen=True, slots=True)
class ReconciledFunding:
    account_id: str
    ledger_source_identity: str
    room: capital.MarginRoom


@dataclass(frozen=True, slots=True)
class Candidate:
    decision_id: str
    account_id: str
    source_identity: str
    bar_end: datetime
    signal_at: datetime
    regime: str | None
    direction_supported: bool | None
    independently_qualified: bool | None
    entry: capital.EntryPrice
    requested_lots: int
    protection: InitialProtection | None = None
    budget: RiskBudget | None = None
    execution: capital.ExecutionReceipt | None = None
    costs: capital.KnownCosts | None = None
    funding: ReconciledFunding | None = None
    completed_bars_after_signal: int | None = None


@dataclass(frozen=True, slots=True)
class DailyRecheck:
    halted_day: date
    trading_day: date
    known_at: datetime
    source_identity: str


@dataclass(frozen=True, slots=True)
class OpenReceipt:
    decision_id: str
    fill_id: str
    contract: str
    side: str
    trading_day: date
    fill_at: datetime
    quantity: int


@dataclass(frozen=True, slots=True)
class Checkpoint:
    event: discipline.DisciplineEvent
    # The adapter supplies these from current holdings and terminal order receipts.
    product_quantity: int | None = None
    pending_opens: tuple[str, ...] | None = None
    resolved_opens: tuple[str, ...] = ()
    closed_rounds: tuple[ClosedRound, ...] = ()
    candidate: Candidate | None = None
    daily_recheck: DailyRecheck | None = None
    open_receipt: OpenReceipt | None = None
    # Certifies that any newly settled round in this prefix is present.
    closed_rounds_complete: bool = False


@dataclass(frozen=True, slots=True)
class RecoveryReview:
    decision_id: str
    contract: str
    side: str
    requested_lots: int
    day: date
    at: datetime


@dataclass(frozen=True, slots=True)
class State:
    discipline: discipline.DisciplineState
    product: str
    streak_scope: StreakScope | None
    streak_count: int | None = None
    streak_halted_at: datetime | None = None
    daily_halted_at: datetime | None = None
    fixed_day_start: tuple[date, Decimal] | None = None
    fixed_day_budget: tuple[date, Decimal] | None = None
    last_round_at: datetime | None = None
    round_ids: tuple[str, ...] = ()
    used_fill_ids: tuple[str, ...] = ()
    recovery_fill_ids: tuple[str, ...] = ()
    pending_opens: tuple[str, ...] = ()
    recovery: RecoveryReview | None = None
    last: Checkpoint | None = None
    outcome: 'Outcome | None' = None


@dataclass(frozen=True, slots=True)
class Outcome:
    status: str
    discipline: str
    reasons: tuple[str, ...]
    daily_loss: Decimal | None
    nominal: capital.CapitalPlan | None
    admissible_lot_ceiling: int | None = None
    recheck_open_fill: str | None = None


def initial_state(account_id: str, product: str, *, streak_scope: StreakScope | None = None) -> State:
    if (not product or product != product.lower() or streak_scope is not None and (
        product != 'jm' or streak_scope.source_identity != NOV08 or not rules._aware(streak_scope.known_at)
        or type(streak_scope.prior_count) is not int or not 0 <= streak_scope.prior_count < scoped.STREAK_TRIGGER
    )):
        raise ValueError('RISK17_STREAK_SCOPE_OR_PRODUCT')
    initial_count = None if streak_scope is None else streak_scope.prior_count
    return State(discipline.initial_state(account_id), product, streak_scope, streak_count=initial_count)


def _visible(at, source, cutoff):
    return discipline._usable_fact(at, source, cutoff)


def _id_set(current, resolved):
    if any(len(set(items)) != len(items) or any(not isinstance(x, str) or not x.strip() for x in items)
           for items in (current, resolved)) or set(current).intersection(resolved):
        raise ValueError('RISK17_ORDER_RECEIPT_CONFLICT')


def _closed(state, checkpoint, reading):
    count, halted, last = state.streak_count, state.streak_halted_at, state.last_round_at
    round_ids, fills = state.round_ids, state.used_fill_ids
    scope = state.streak_scope
    triggered = None
    if scope is not None and scope.known_at < checkpoint.event.at and checkpoint.closed_rounds_complete is True and count is not None:
        triggered = False
    if scope is not None and triggered is None and checkpoint.event.at > scope.known_at:
        # A later complete incremental report cannot fill an earlier hole.
        count = None
    for row in checkpoint.closed_rounds:
        if (reading is None or row.trading_day != reading.trading_day or row.round_id in round_ids
                or not row.round_id.strip() or type(row.quantity) is not int or row.quantity < 1
                or len(row.fill_ids) < 2 or len(set(row.fill_ids)) != len(row.fill_ids)
                or any(not item.strip() or item in fills for item in row.fill_ids)
                or _PHYSICAL_CONTRACT.fullmatch(row.contract) is None
                or row.contract.rstrip('0123456789').lower() != state.product
                or not rules._aware(row.closed_at) or row.closed_at > reading.known_at
                or last is not None and row.closed_at <= last
                or state.last is not None and row.closed_at <= state.last.event.at
                or not rules._decimal(row.gross) or not rules._decimal(row.fees) or row.fees < 0):
            raise ValueError('RISK17_CLOSED_ROUND_IDENTITY')
        last, round_ids, fills = row.closed_at, (*round_ids, row.round_id), (*fills, *row.fill_ids)
        if triggered is not None:
            if row.quantity != 1 or row.frequency != '30m' or row.contract[:-4] != 'JM':
                raise ValueError('RISK17_ONE_LOT_EVIDENCE_SCOPE')
            count = scoped.updated_streak(count, row.gross - row.fees)
            if halted is None and count == scoped.STREAK_TRIGGER:
                halted, triggered = row.closed_at, True
    view = None if triggered is None or reading is None else discipline.StreakReading(
        state.product, reading.trading_day, checkpoint.event.at, NOV08, triggered,
    )
    return replace(state, streak_count=count, streak_halted_at=halted, last_round_at=last,
                   round_ids=round_ids, used_fill_ids=fills), view


def _match_receipt(state, checkpoint, reading):
    receipt, review = checkpoint.open_receipt, state.recovery
    if receipt is None or review is None or reading is None:
        return False
    return (state.streak_count is not None and receipt.decision_id in state.pending_opens
            and receipt.decision_id in checkpoint.resolved_opens
            and bool(receipt.fill_id.strip()) and receipt.fill_id not in state.used_fill_ids
            and receipt.fill_id not in state.recovery_fill_ids
            and checkpoint.product_quantity is not None
            and checkpoint.product_quantity >= receipt.quantity
            and not state.discipline.pending_exits and not reading.pending_exits
            and (receipt.decision_id, receipt.contract, receipt.side, receipt.trading_day, receipt.quantity)
            == (review.decision_id, review.contract, review.side, review.day, review.requested_lots)
            and rules._aware(receipt.fill_at) and review.at < receipt.fill_at <= checkpoint.event.at
            and (state.last is None or receipt.fill_at > state.last.event.at)
            and receipt.trading_day == reading.trading_day)


def _fixed_daily_basis(state, event, reading):
    if reading is None or reading.basis != discipline.EQUITY_NET:
        return state
    day = reading.trading_day
    start, budget = state.fixed_day_start, state.fixed_day_budget
    if rules._decimal(reading.start_equity):
        if start is not None and start[0] == day and start[1] != reading.start_equity:
            raise ValueError('RISK17_FIXED_DAILY_START_CONFLICT')
        start = day, reading.start_equity
    _, amount = discipline._daily_loss(event, reading)
    if amount is not None:
        if budget is not None and budget[0] == day and budget[1] != amount:
            raise ValueError('RISK17_FIXED_DAILY_BUDGET_CONFLICT')
        budget = day, amount
    return replace(state, fixed_day_start=start, fixed_day_budget=budget)


def _candidate(checkpoint, reading, state):
    """Validate the decision clock, then delegate the actual sizing arithmetic."""
    candidate, at = checkpoint.candidate, checkpoint.event.at
    if candidate is None:
        return None, None, ()
    p = candidate.entry
    if (reading is None or candidate.account_id != reading.account_id or p.trading_day != reading.trading_day
            or _PHYSICAL_CONTRACT.fullmatch(p.contract) is None or p.contract.rstrip('0123456789').lower() != state.product
            or not candidate.decision_id.strip() or type(candidate.requested_lots) is not int or candidate.requested_lots < 1
            or not _visible(candidate.signal_at, candidate.source_identity, at)
            or not _visible(p.known_at, p.source_identity, at) or p.known_at != at
            or not rules._aware(candidate.bar_end) or not candidate.bar_end <= candidate.signal_at <= p.known_at):
        return None, None, ('WAIT_CANDIDATE_CLOCK_OR_IDENTITY',)
    protection = candidate.protection
    stop = None
    role = ORIGINAL_STOP if state.streak_scope is None else NOV08_STOP
    if (protection is not None and protection.role == role and protection.trading_day == p.trading_day
            and _visible(protection.known_at, protection.source_identity, at) and protection.known_at < at
            and rules._aware(protection.stop.confirmed_at) and protection.stop.confirmed_at <= protection.known_at):
        stop = protection.stop
    funding = candidate.funding
    room = None
    if (funding is not None and (funding.account_id, funding.ledger_source_identity) == (reading.account_id, reading.source_identity)
            and funding.room.known_at == at):
        room = funding.room
    budget = candidate.budget if candidate.budget is not None and rules._aware(candidate.budget.confirmed_at) and candidate.budget.confirmed_at < at else None
    if state.streak_scope is not None and (candidate.requested_lots != 1 or p.frequency != '30m'
                                          or budget is not None and budget.amount != scoped.TRADE_BUDGET):
        return None, None, ('WAIT_CANDIDATE_ONE_LOT_SCOPE',)
    plan = capital.review_capital(decision_at=at, entry=p, stop=stop, budget=budget, execution=candidate.execution,
                                  costs=candidate.costs, funding=room)
    stop_plan = None
    if plan.status == 'PRETRADE_CEILING_REVIEWED':
        stop_plan = rules.plan_initial_stop(contract=p.contract, frequency=p.frequency, side=p.side,
            entry_reference=p.price, stop_price=stop.price, risk_budget=budget.amount, multiplier=candidate.execution.facts.multiplier,
            confirmed_at=stop.confirmed_at, opening_at=at, source_identity=stop.source_identity)
    fresh = candidate.independently_qualified
    if state.streak_halted_at is None:
        fresh = fresh if candidate.signal_at == at else None
    else:
        # Avoid resetting the pause merely because a candidate was evaluated.
        day_halt = dict(state.discipline.rules.product_halts).get(state.product)
        bars = candidate.completed_bars_after_signal
        if not (day_halt is not None and day_halt < p.trading_day and state.streak_halted_at < candidate.signal_at
                and candidate.regime == 'TREND' and candidate.direction_supported is True
                and type(bars) is int and 0 <= bars <= 5 and reading.quantity == 0 and reading.pending_exits == ()):
            fresh = None
    return discipline.FreshEntry(state.product, p.trading_day, at, candidate.source_identity, p.contract, p.frequency,
        p.side, candidate.regime, candidate.direction_supported, fresh, stop_plan), plan, (plan.status,)


def advance(state: State, checkpoint: Checkpoint) -> tuple[State, Outcome]:
    """Reconcile obligations and review an opening without submitting or sizing down an order."""
    event = checkpoint.event
    if (event.product != state.product or event.streak is not None or event.entry is not None
            or not rules._aware(event.at) or state.last is not None and (
                event.at < state.last.event.at or checkpoint != state.last and (
                    event.at == state.last.event.at or event.event_id == state.last.event.event_id))):
        raise ValueError('RISK17_CHECKPOINT_IDENTITY')
    if checkpoint == state.last:
        return state, state.outcome
    reading = discipline._ledger(event)
    state = _fixed_daily_basis(state, event, reading)
    _id_set(checkpoint.pending_opens or (), checkpoint.resolved_opens)
    if (checkpoint.product_quantity is not None and (type(checkpoint.product_quantity) is not int
            or checkpoint.product_quantity < 0 or reading is None or reading.quantity is None
            or checkpoint.product_quantity > reading.quantity)
            or (checkpoint.pending_opens or checkpoint.resolved_opens) and reading is None):
        raise ValueError('RISK17_POSITION_OR_ORDER_PREFIX')
    if reading is not None and set((reading.pending_exits or ()) + reading.resolved_exits).intersection(
            (checkpoint.pending_opens or ()) + checkpoint.resolved_opens):
        raise ValueError('RISK17_ORDER_KIND_CONFLICT')
    opens = tuple(sorted((set(state.pending_opens) | set(checkpoint.pending_opens or ())) - set(checkpoint.resolved_opens)))
    state, streak = _closed(state, checkpoint, reading)
    fresh, plan, diagnostics = _candidate(checkpoint, reading, state)
    if state.streak_scope is not None and event.budget is not None and event.budget.amount != scoped.DAY_BUDGET:
        raise ValueError('RISK17_ONE_LOT_BUDGET_SCOPE')
    step = discipline.advance(state.discipline, replace(event, streak=streak, entry=fresh))
    reasons = (*step.reasons, *diagnostics)
    # An actual accepted simulated fill may clear a prior scoped streak, even if
    # new trading is restricted now. It cannot remove daily or exit obligations.
    halt = step.state.rules.daily_halt_on
    if halt != state.discipline.rules.daily_halt_on:
        state = replace(state, daily_halted_at=event.at)
    resumed = (not step.state.rules.account_clear_pending and (reading is None or halt != reading.trading_day)
               and _match_receipt(state, checkpoint, reading))
    recovery = state.recovery
    if resumed:
        holds = tuple(h for h in step.state.rules.product_halts if h[0] != state.product)
        step = replace(step, state=replace(step.state, rules=replace(step.state.rules, product_halts=holds)))
        state = replace(state, streak_count=0, streak_halted_at=None,
                        recovery_fill_ids=(*state.recovery_fill_ids, checkpoint.open_receipt.fill_id))
    if recovery is not None and recovery.decision_id in checkpoint.resolved_opens:
        recovery = None
    prior = checkpoint.daily_recheck
    status = step.status
    ceiling = None
    if status == 'ENTRY_RECHECK_ALLOWED':
        if opens or checkpoint.pending_opens is None or checkpoint.product_quantity is None:
            status = 'WAIT_OPEN_ORDER_RECONCILIATION'
        elif checkpoint.product_quantity:
            status = 'EXISTING_POSITION_FIRST'
        elif halt is not None and not (prior is not None and reading is not None and state.daily_halted_at is not None
                and (prior.halted_day, prior.trading_day) == (halt, reading.trading_day)
                and halt < prior.trading_day and _visible(prior.known_at, prior.source_identity, event.at)
                and state.daily_halted_at < prior.known_at):
            status = 'WAIT_POST_DAILY_HALT_AUTHORITY'
        elif checkpoint.candidate.requested_lots > plan.lots:
            status = 'REQUEST_EXCEEDS_PRETRADE_CEILING'
        else:
            status = 'ELIGIBLE_FOR_ACCOUNT_RECHECK'
            ceiling = min(1, plan.lots) if state.streak_scope is not None else plan.lots
            if state.streak_halted_at is not None:
                p = fresh
                recovery = RecoveryReview(checkpoint.candidate.decision_id, p.contract, p.side,
                    checkpoint.candidate.requested_lots, p.trading_day, event.at)
    elif status in ('WAIT_RISK_FACTS', 'WAIT_PROTECTIVE_STOP_PLAN', 'WAIT_ENTRY_FACTS') and opens:
        status = 'WAIT_OPEN_ORDER_RECONCILIATION'
    elif status == 'WAIT_PROTECTIVE_STOP_PLAN' and plan is not None:
        status = plan.status
    result = Outcome(status, step.status, reasons, step.daily_loss, plan, ceiling,
                     checkpoint.open_receipt.fill_id if resumed else None)
    return replace(state, discipline=step.state, pending_opens=opens, recovery=recovery,
                   last=checkpoint, outcome=result), result
