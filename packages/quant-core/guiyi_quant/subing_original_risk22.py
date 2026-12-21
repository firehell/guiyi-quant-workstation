"""Point-in-time research implementation of the confirmed P6 and P7 fragments."""

from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta
from decimal import Decimal, localcontext

from . import subing_original_capital16 as capital
from .subing_original_discipline import SessionProof
from .subing_one_lot import planned_loss
from .subing_one_lot.portfolio import required_margin
from .subing_original_risk17 import ClosedRound, ReconciledFunding
from .subing_original_sizing import RiskBudget, TechnicalStop, _PHYSICAL_CONTRACT


POLICY = 'subing_original_risk22_p6_p7_v2'
OFFSET = Decimal(15)
MINIMUM_MULTIPLE = 4
STREAK = 3
FLOATING = 'FLOATING_LOSS_ONLY'
EQUITY = 'DAY_START_EQUITY_LOSS_INCLUDING_FLOATING'
GROSS = 'WHOLE_ROUND_GROSS'
NET = 'WHOLE_ROUND_NET_OF_FEES'


def _product(contract):
    return (contract.rstrip('0123456789').lower()
            if isinstance(contract, str) and _PHYSICAL_CONTRACT.fullmatch(contract) else None)


@dataclass(frozen=True, slots=True)
class Average:
    contract: str
    frequency: str
    trading_day: date
    bar_end: datetime
    known_at: datetime
    price: Decimal
    source_identity: str
    formula: str


@dataclass(frozen=True, slots=True)
class Completion:
    """Current timeframe endpoint selected by the caller's reconciled session clock."""

    contract: str
    frequency: str
    expected_end: datetime
    observed_at: datetime
    session: SessionProof
    final_session: bool = False


@dataclass(frozen=True, slots=True)
class SizingReview:
    status: str
    target_lots: int | None = None
    formula_price: Decimal | None = None
    loss_per_lot: Decimal | None = None
    target_loss: Decimal | None = None
    capital_check: capital.CapitalPlan | None = None
    execution_protection: Decimal | None = None
    exit_with_slippage: Decimal | None = None
    required_margin: Decimal | None = None


def _current_completion(completion, *, contract, frequency, day, endpoint, at):
    if completion is None or (completion.contract, completion.frequency, completion.expected_end,
                              completion.observed_at) != (contract, frequency, endpoint, at):
        return False
    session = completion.session
    if (session.trading_day != day or not capital._visible(session.known_at, session.source_identity, at)
            or not all(capital._aware(t) for t in (session.start, session.end, endpoint))
            or not session.start < endpoint <= at <= session.end):
        return False
    if frequency == '1d':
        return completion.final_session is True and endpoint == session.end
    minutes = {'1m': 1, '5m': 5, '15m': 15, '30m': 30, '60m': 60}.get(frequency)
    if minutes is None:
        return False
    step = timedelta(minutes=minutes)
    if at == session.end:
        return endpoint == session.end
    return (endpoint - session.start) % step == timedelta(0) and at - endpoint < step


def _adverse_tick(price, tick, side):
    price_n, price_d = price.as_integer_ratio()
    tick_n, tick_d = tick.as_integer_ratio()
    numerator, denominator = price_n * tick_d, price_d * tick_n
    units = numerator // denominator if side == 'LONG' else -(-numerator // denominator)
    with localcontext() as ctx:
        ctx.prec = max(ctx.prec, len(str(abs(units))) + len(tick.as_tuple().digits))
        return units * tick


def review_sizing(*, at: datetime, entry: capital.EntryPrice, average: Average | None,
                  execution: capital.ExecutionReceipt | None, costs: capital.KnownCosts | None,
                  account_id: str = '', ledger_source: str = '', budget: RiskBudget | None = None,
                  funding: ReconciledFunding | None = None, completion: Completion | None = None) -> SizingReview:
    """Apply the confirmed initial protection on the opening period, without issuing an order."""
    visible = capital._visible
    if (not capital._aware(at) or entry.known_at != at or not visible(entry.known_at, entry.source_identity, at)
            or not _product(entry.contract) or entry.side not in ('LONG', 'SHORT')
            or not capital._decimal(entry.price) or entry.price <= 0):
        return SizingReview('WAIT_ENTRY_REFERENCE')
    if (average is None or average.formula != 'EMA21' or (entry.contract, entry.frequency, entry.trading_day) !=
            (average.contract, average.frequency, average.trading_day)
            or not visible(average.known_at, average.source_identity, at)
            or not capital._aware(average.bar_end) or average.bar_end > average.known_at
            or not _current_completion(completion, contract=entry.contract, frequency=entry.frequency,
                                       day=entry.trading_day, endpoint=average.bar_end, at=at)
            or not capital._decimal(average.price) or average.price <= 0):
        return SizingReview('WAIT_CURRENT_AVERAGE')
    side = entry.side
    sign = 1 if side == 'LONG' else -1
    stop = average.price - sign * OFFSET
    if (execution is None or
            (execution.facts.physical_contract, execution.facts.trading_day) != (entry.contract, entry.trading_day)
            or not visible(execution.known_at, execution.facts.source_id, at)
            or not execution.order_bounds_source or not execution.order_bounds_source.strip()
            or type(execution.minimum_order) is not int or execution.minimum_order < 1):
        return SizingReview('WAIT_VERIFIED_MINIMUM_ORDER', formula_price=stop)
    target = execution.minimum_order * MINIMUM_MULTIPLE
    result = SizingReview('WAIT_COST_POLICY', target, stop)
    facts = execution.facts
    if type(execution.maximum_order) is not int or execution.maximum_order < execution.minimum_order:
        return replace(result, status='WAIT_VERIFIED_MAXIMUM_ORDER')
    if target > execution.maximum_order:
        return replace(result, status='REJECT_TARGET_ABOVE_MAXIMUM')
    if stop <= 0 or sign * (entry.price - stop) <= 0:
        return replace(result, status='WAIT_PROTECTION_SIDE')
    if (costs is None or not visible(costs.known_at, costs.source_identity, at)
            or not all(type(ticks) is int and ticks >= 0 for ticks in
                       (costs.adverse_entry_ticks, costs.adverse_exit_ticks))):
        return result
    quote = entry.price + sign * facts.tick_size * costs.adverse_entry_ticks
    reference = _adverse_tick(stop, facts.tick_size, side)
    exit_quote = reference - sign * facts.tick_size * costs.adverse_exit_ticks
    result = replace(result, execution_protection=reference, exit_with_slippage=exit_quote)
    if (entry.price % facts.tick_size or
            not all(facts.limit_down <= price <= facts.limit_up
                    for price in (entry.price, quote, stop, reference, exit_quote))):
        return replace(result, status='WAIT_TICK_OR_DAILY_LIMIT_EVIDENCE')
    loss = planned_loss(quote, reference, side, facts, costs.adverse_exit_ticks)
    margin = required_margin(quote, facts, side) * target
    result = replace(result, status='P6_RISK_ESTIMATED', loss_per_lot=loss, target_loss=loss * target,
                     required_margin=margin)
    room = None
    if (funding is not None and account_id and ledger_source
            and (funding.account_id, funding.ledger_source_identity) == (account_id, ledger_source)
            and funding.room.known_at == at and funding.room.trading_day == entry.trading_day
            and visible(funding.room.known_at, funding.room.source_identity, at)
            and capital._decimal(funding.room.available) and funding.room.available >= 0):
        room = funding.room
    if budget is None:
        if funding is not None and room is None:
            return replace(result, status='WAIT_AVAILABLE_MARGIN')
        if room is None:
            return result
        status = 'P6_RISK_AND_MARGIN_REVIEWED' if room.available >= margin else 'REJECT_P6_TARGET_EXCEEDS_FUNDS'
        return replace(result, status=status)
    protection = TechnicalStop(entry.contract, entry.frequency, side, reference, average.bar_end,
                              average.known_at, average.source_identity)
    plan = capital.review_capital(decision_at=at, entry=entry, stop=protection, budget=budget,
                                  execution=execution, costs=costs, funding=room)
    if plan.lots is None:
        return replace(result, status=plan.status, capital_check=plan)
    status = 'P6_RISK_AND_MARGIN_REVIEWED' if plan.lots >= target else 'REJECT_P6_TARGET_EXCEEDS_P1_OR_FUNDS'
    return replace(result, status=status, capital_check=plan)


@dataclass(frozen=True, slots=True)
class DailyLimit:
    """Fixed-amount fixture used for explicitly identified historical comparisons."""

    account_id: str
    day: date
    amount: Decimal
    basis: str
    known_at: datetime
    source_identity: str


@dataclass(frozen=True, slots=True)
class DayStartEquity:
    """The account's reconciled start-of-day equity, before the first mark."""

    account_id: str
    day: date
    equity: Decimal
    known_at: datetime
    source_identity: str


@dataclass(frozen=True, slots=True)
class Opportunity:
    contract: str
    day: date
    bar_end: datetime
    known_at: datetime
    source_identity: str
    independently_qualified: bool
    completion: Completion


@dataclass(frozen=True, slots=True)
class Frame:
    account_id: str
    ledger_source: str
    at: datetime
    day: date
    positions: tuple[tuple[str, str, int], ...] | None
    pending_opens: tuple[tuple[str, str], ...] | None
    pending_exits: tuple[tuple[str, str], ...] | None
    floating: Decimal | None
    day_start: Decimal | None
    equity: Decimal | None
    limit: DailyLimit | DayStartEquity | None = None
    closed_rounds: tuple[ClosedRound, ...] = ()
    rounds_complete: bool = False
    opportunity: Opportunity | None = None


@dataclass(frozen=True, slots=True)
class State:
    account_id: str
    ledger_source: str
    round_basis: str | None = NET
    counters: tuple[tuple[str, int], ...] = ()
    halted_products: tuple[tuple[str, date], ...] = ()
    round_ids: frozenset[str] = frozenset()
    fill_ids: frozenset[str] = frozenset()
    rounds_known: bool = True
    daily_halt: date | None = None
    clear_required: bool = False
    day_basis: tuple[date, Decimal | None, str, Decimal | None] | None = None
    last: Frame | None = None
    outcome: 'Outcome | None' = None


@dataclass(frozen=True, slots=True)
class Outcome:
    daily: str
    daily_loss: Decimal | None
    product: str
    recovery_product: str | None = None
    clear_positions: tuple[tuple[str, str, int], ...] = ()
    pending_open_ids: tuple[str, ...] = ()


def _day_policy(state, frame):
    limit = frame.limit
    if limit is None:
        return state.day_basis, None, None
    if isinstance(limit, DayStartEquity):
        if (limit.account_id != frame.account_id or limit.day != frame.day
                or not capital._visible(limit.known_at, limit.source_identity, frame.at)
                or not capital._decimal(limit.equity) or limit.equity <= 0
                or limit.equity != frame.day_start):
            raise ValueError('RISK22_DAY_START_EQUITY_IDENTITY')
        with localcontext() as ctx:
            ctx.prec = max(ctx.prec, len(limit.equity.as_tuple().digits) + 2)
            threshold = limit.equity / 20
        basis = (frame.day, threshold, 'P7_FLOATING_5_PERCENT_OF_DAY_START_EQUITY', limit.equity)
        if state.day_basis is not None and state.day_basis[0] == frame.day and state.day_basis != basis:
            raise ValueError('RISK22_DAILY_BASIS_DRIFT')
        loss = max(Decimal(0), -frame.floating) if capital._decimal(frame.floating) else None
        return basis, loss, threshold
    if (limit.account_id != frame.account_id or limit.day != frame.day or limit.basis not in (FLOATING, EQUITY)
            or not capital._decimal(limit.amount) or limit.amount <= 0
            or not capital._visible(limit.known_at, limit.source_identity, frame.at)):
        raise ValueError('RISK22_DAILY_LIMIT_IDENTITY')
    start = frame.day_start if limit.basis == EQUITY and capital._decimal(frame.day_start) else None
    prior = state.day_basis
    if prior is not None and prior[0] == frame.day:
        if (prior[1:3] != (limit.amount, limit.basis) or
                prior[3] is not None and start is not None and prior[3] != start):
            raise ValueError('RISK22_DAILY_BASIS_DRIFT')
        start = prior[3] if prior[3] is not None else start
    loss = None
    if limit.basis == FLOATING and capital._decimal(frame.floating):
        loss = max(Decimal(0), -frame.floating)
    elif limit.basis == EQUITY and start is not None and frame.day_start == start and capital._decimal(frame.equity):
        loss = max(Decimal(0), start - frame.equity)
    return (frame.day, limit.amount, limit.basis, start), loss, limit.amount


def _rounds(state, frame):
    counts = dict(state.counters)
    halted = dict(state.halted_products)
    rounds, fills = set(state.round_ids), set(state.fill_ids)
    known = state.rounds_known and frame.rounds_complete is True
    last = state.last.at if state.last else None
    for row in frame.closed_rounds:
        product = _product(row.contract)
        if (not product or row.trading_day != frame.day or not row.round_id.strip() or row.round_id in rounds
                or type(row.quantity) is not int or row.quantity <= 0 or len(row.fill_ids) < 2
                or len(set(row.fill_ids)) != len(row.fill_ids) or any(not f.strip() or f in fills for f in row.fill_ids)
                or not capital._aware(row.closed_at) or row.closed_at > frame.at
                or state.last is not None and row.closed_at <= state.last.at or last and row.closed_at < last
                or not capital._decimal(row.gross) or not capital._decimal(row.fees) or row.fees < 0):
            raise ValueError('RISK22_ROUND_IDENTITY_OR_CLOCK')
        rounds.add(row.round_id)
        fills.update(row.fill_ids)
        last = row.closed_at
        if known and state.round_basis is not None and product not in halted:
            pnl = row.gross - row.fees if state.round_basis == NET else row.gross
            counts[product] = counts.get(product, 0) + 1 if pnl < 0 else 0
            if counts[product] == STREAK:
                halted[product] = row.trading_day
    return counts, halted, frozenset(rounds), frozenset(fills), known


def _fresh(opportunity, frame):
    return (opportunity.independently_qualified is True and opportunity.day == frame.day
            and opportunity.known_at == frame.at
            and capital._visible(opportunity.known_at, opportunity.source_identity, frame.at)
            and _current_completion(opportunity.completion, contract=opportunity.contract,
                                    frequency=opportunity.completion.frequency, day=frame.day,
                                    endpoint=opportunity.bar_end, at=frame.at))


def advance(state: State, frame: Frame) -> tuple[State, Outcome]:
    """Advance a reconciled ledger prefix. An opportunity only permits another review."""
    if (not state.account_id.strip() or not state.ledger_source.strip() or state.round_basis not in (None, NET, GROSS)
            or (frame.account_id, frame.ledger_source) != (state.account_id, state.ledger_source)
            or not capital._aware(frame.at) or type(frame.day) is not date):
        raise ValueError('RISK22_ACCOUNT_OR_CLOCK')
    if state.last is not None and (frame.at <= state.last.at or frame.day < state.last.day):
        if frame == state.last and state.outcome is not None:
            return state, state.outcome
        raise ValueError('RISK22_ACCOUNT_SEQUENCE')
    order_ids = tuple(i for orders in (frame.pending_opens or (), frame.pending_exits or ()) for i, _ in orders)
    if (frame.positions is not None and (len({c for c, _, _ in frame.positions}) != len(frame.positions)
            or any(not _product(c) or side not in ('LONG', 'SHORT') or type(qty) is not int or qty <= 0
                   for c, side, qty in frame.positions))
            or len(set(order_ids)) != len(order_ids)
            or any(not i.strip() or not _product(c) for orders in
                   (frame.pending_opens or (), frame.pending_exits or ()) for i, c in orders)):
        raise ValueError('RISK22_ACCOUNT_POSITION_OR_ORDER_IDENTITY')
    daily_basis, loss, amount = _day_policy(state, frame)
    triggered = loss is not None and amount is not None and loss >= amount
    daily_halt = frame.day if triggered else state.daily_halt
    clear = (triggered or state.clear_required) and not (
        frame.positions == () and frame.pending_opens == () and frame.pending_exits == ())
    daily = ('ACCOUNT_CLEAR_REQUIRED' if clear else 'DAILY_NEW_OPEN_BLOCKED' if daily_halt == frame.day
             else 'WAIT_DAILY_LOSS_EVIDENCE' if loss is None else 'RECHECK_DAILY_RISK')
    counts, halted, rounds, fills, known = _rounds(state, frame)
    opportunity = frame.opportunity
    product = _product(opportunity.contract) if opportunity is not None else None
    recovery = None
    position_clear = (frame.positions is not None and frame.pending_opens is not None and frame.pending_exits is not None
                      and all(_product(contract) != product for contract, _, _ in frame.positions)
                      and all(_product(contract) != product for orders in (frame.pending_opens, frame.pending_exits)
                              for _, contract in orders))
    if (product in halted and frame.day > halted[product] and daily == 'RECHECK_DAILY_RISK' and position_clear
            and known and _fresh(opportunity, frame)):
        recovery = product
        counts[product] = 0
        del halted[product]
    product_status = ('PRODUCT_PAUSED' if product in halted else 'REVIEW_RECOVERY_OPPORTUNITY' if recovery
                      else 'WAIT_ROUND_LOSS_BASIS' if state.round_basis is None or not known else 'RECHECK_PRODUCT_RISK')
    result = Outcome(daily, loss, product_status, recovery, (frame.positions or ()) if clear else (),
                     tuple(i for i, _ in frame.pending_opens or ()) if clear else ())
    return replace(state, counters=tuple(sorted(counts.items())), halted_products=tuple(sorted(halted.items())),
                   round_ids=rounds, fill_ids=fills, rounds_known=known, daily_halt=daily_halt, clear_required=clear,
                   day_basis=daily_basis, last=frame, outcome=result), result
