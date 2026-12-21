"""Pretrade Original sizing from supplied same-contract facts, without selecting a technical anchor."""
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal

from .subing_inputs import ExecutionFacts
from .subing_one_lot import planned_loss
from .subing_one_lot.portfolio import required_margin
from .subing_original_sizing import RiskBudget, TechnicalStop, plan_position


POLICY = 'subing_original_initial_protection_and_capital16_v1'


@dataclass(frozen=True, slots=True)
class EntryPrice:
    contract: str
    trading_day: date
    frequency: str
    side: str
    price: Decimal
    known_at: datetime
    source_identity: str


@dataclass(frozen=True, slots=True)
class ExecutionReceipt:
    facts: ExecutionFacts
    known_at: datetime | None
    minimum_order: int | None
    maximum_order: int | None
    order_bounds_source: str | None


@dataclass(frozen=True, slots=True)
class KnownCosts:
    adverse_entry_ticks: int
    adverse_exit_ticks: int
    known_at: datetime
    source_identity: str


@dataclass(frozen=True, slots=True)
class MarginRoom:
    """Funds already reconciled for margin after fees and other outstanding reserves."""

    available: Decimal
    trading_day: date
    known_at: datetime
    source_identity: str


@dataclass(frozen=True, slots=True)
class CapitalPlan:
    status: str
    nominal_ceiling: int | None = None
    risk_ceiling: int | None = None
    room_ceiling: int | None = None
    lots: int | None = None
    stop: Decimal | None = None
    entry_with_slippage: Decimal | None = None
    estimated_loss_per_lot: Decimal | None = None
    margin_per_lot: Decimal | None = None
    evidence: tuple[str, ...] = ()


def _aware(value):
    return isinstance(value, datetime) and value.utcoffset() is not None


def _decimal(value):
    return isinstance(value, Decimal) and value.is_finite()


def _visible(at, source, cutoff):
    return _aware(at) and isinstance(source, str) and bool(source.strip()) and at <= cutoff


def _floor(budget, per_lot):
    capital_num, capital_den = budget.as_integer_ratio()
    lot_num, lot_den = per_lot.as_integer_ratio()
    return (capital_num * lot_den) // (capital_den * lot_num)


def range_midpoint(low: Decimal, high: Decimal) -> Decimal:
    """Preserve the exact range geometry. Exchange ticks do not select a rounding rule."""
    if not _decimal(low) or not _decimal(high) or not 0 < low < high:
        raise ValueError('CAPITAL16_RANGE_UNPROVEN')
    return (low + high) / 2


def occupied_margin_fraction(occupied: Decimal, capital: Decimal) -> Decimal:
    """Calculate a stated position-to-capital ratio with the supplied denominator."""
    if not _decimal(occupied) or not _decimal(capital) or occupied < 0 or capital <= 0:
        raise ValueError('CAPITAL16_MARGIN_DENOMINATOR_UNPROVEN')
    return occupied / capital


def fee_only_bound(entry: Decimal, stop: Decimal, side: str, facts: ExecutionFacts, budget: Decimal) -> tuple[Decimal, int]:
    """Arithmetic at the depicted prices using dated fees and zero slippage. No funding proof."""
    if side not in ('LONG', 'SHORT') or not _decimal(budget) or budget <= 0:
        raise ValueError('CAPITAL16_FEE_BOUND_SCOPE')
    if not all(_decimal(price) and facts.limit_down <= price <= facts.limit_up for price in (entry, stop)):
        raise ValueError('CAPITAL16_FEE_BOUND_DAILY_LIMIT')
    cost = planned_loss(entry, stop, side, facts, 0)
    if cost is None:
        raise ValueError('CAPITAL16_FEE_BOUND_STOP_SIDE')
    return cost, _floor(budget, cost)


def review_capital(*, decision_at: datetime, entry: EntryPrice | None, stop: TechnicalStop | None,
                   budget: RiskBudget | None, execution: ExecutionReceipt | None,
                   costs: KnownCosts | None, funding: MarginRoom | None) -> CapitalPlan:
    """Return a research sizing ceiling only when the supplied pretrade evidence is complete."""
    if not _aware(decision_at) or entry is None or not _visible(entry.known_at, entry.source_identity, decision_at):
        return CapitalPlan('WAIT_ENTRY_REFERENCE')
    if stop is None or not _visible(stop.confirmed_at, stop.source_identity, decision_at):
        return CapitalPlan('WAIT_TECHNICAL_STOP')
    if budget is None or not _visible(budget.confirmed_at, budget.source_identity, decision_at):
        return CapitalPlan('WAIT_APPROVED_LOSS_BUDGET')
    if execution is None or (entry.contract, entry.trading_day) != (
            execution.facts.physical_contract, execution.facts.trading_day):
        return CapitalPlan('WAIT_SAME_CONTRACT_EXECUTION_FACTS')
    facts = execution.facts
    try:
        nominal = plan_position(contract=entry.contract, frequency=entry.frequency, side=entry.side,
                                trading_day=entry.trading_day, decision_at=decision_at, entry_reference=entry.price,
                                multiplier=facts.multiplier, budget=budget, stop=stop).nominal_size.quantity
    except ValueError:
        return CapitalPlan('WAIT_TECHNICAL_PLAN_IDENTITY')
    if not _visible(execution.known_at, facts.source_id, decision_at):
        return CapitalPlan('WAIT_EXECUTION_RECEIPT_TIME')
    amounts = execution.minimum_order, execution.maximum_order
    if (not all(type(lots) is int and lots > 0 for lots in amounts) or amounts[0] > amounts[1]
            or not execution.order_bounds_source or not execution.order_bounds_source.strip()):
        return CapitalPlan('WAIT_ORDER_BOUNDS', nominal, stop=stop.price)
    if (costs is None or not _visible(costs.known_at, costs.source_identity, decision_at)
            or not all(type(ticks) is int and ticks >= 0 for ticks in (costs.adverse_entry_ticks, costs.adverse_exit_ticks))):
        return CapitalPlan('WAIT_COST_POLICY', nominal, stop=stop.price)
    sign = 1 if entry.side == 'LONG' else -1
    quote = entry.price + sign * costs.adverse_entry_ticks * facts.tick_size
    if (any(price % facts.tick_size for price in (entry.price, stop.price))
            or not facts.limit_down <= quote <= facts.limit_up):
        return CapitalPlan('WAIT_PRICE_OR_TICK_EVIDENCE', nominal, stop=stop.price)
    exit_quote = stop.price - sign * costs.adverse_exit_ticks * facts.tick_size
    if not all(facts.limit_down <= price <= facts.limit_up for price in (stop.price, exit_quote)):
        return CapitalPlan('WAIT_EXIT_QUOTE_WITHIN_DAILY_LIMITS', nominal, stop=stop.price, entry_with_slippage=quote)
    risk_per_lot = planned_loss(quote, stop.price, entry.side, facts, costs.adverse_exit_ticks)
    if risk_per_lot is None:
        return CapitalPlan('WAIT_STOP_COST_ESTIMATE', nominal, stop=stop.price)
    margin_per_lot = required_margin(quote, facts, entry.side)
    risk_ceiling = _floor(budget.amount, risk_per_lot)
    proof = dict(nominal_ceiling=nominal, risk_ceiling=risk_ceiling, stop=stop.price, entry_with_slippage=quote,
                 estimated_loss_per_lot=risk_per_lot, margin_per_lot=margin_per_lot)
    if (funding is None or funding.trading_day != entry.trading_day
            or not _visible(funding.known_at, funding.source_identity, decision_at)
            or not _decimal(funding.available) or funding.available < 0):
        return CapitalPlan('WAIT_AVAILABLE_MARGIN', **proof)
    room = _floor(funding.available, margin_per_lot)
    lots = min(nominal, risk_ceiling, room, execution.maximum_order)
    status = 'REJECT_BELOW_MINIMUM_ORDER' if lots < execution.minimum_order else 'PRETRADE_CEILING_REVIEWED'
    return CapitalPlan(status, room_ceiling=room, lots=0 if lots < execution.minimum_order else lots,
                       evidence=(entry.source_identity, stop.source_identity, budget.source_identity, facts.source_id,
                                 execution.order_bounds_source, costs.source_identity, funding.source_identity), **proof)
