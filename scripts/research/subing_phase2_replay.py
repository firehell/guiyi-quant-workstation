"""Offline shared-capital S05 replay. Inputs are completed, physical 1m facts."""

from collections import Counter
from dataclasses import asdict, dataclass, replace
from datetime import date, datetime
from decimal import Decimal
from heapq import merge
from itertools import groupby
from typing import Any

from guiyi_quant.subing_decision import direction_sign
from guiyi_quant.subing_inputs import ExecutionFacts, StrategyBar
from guiyi_quant.subing_one_lot import PORTFOLIO_POLICY, planned_loss
from guiyi_quant.subing_one_lot.portfolio import required_margin

D = Decimal
INITIAL_CASH = D(PORTFOLIO_POLICY['initial_cash'])
TRADE_BUDGET = D(PORTFOLIO_POLICY['trade_loss_budget'])
DAILY_BUDGET = D(PORTFOLIO_POLICY['daily_loss_budget'])
MARGIN_FRACTION = D(PORTFOLIO_POLICY['margin_fraction'])
ORDER_SIZE = 2
STOP_ATR_MULTIPLE = D('1')
REPLAY_VERSION = 'subing_s05_shared_two_lot_strict_completed_close_v2'


@dataclass(frozen=True, slots=True)
class CostTier:
    name: str
    fee_factor: Decimal
    slippage_ticks: int


COST_TIERS = (
    CostTier('baseline', D(1), 1),
    CostTier('stress_1', D('1.5'), 2),
    CostTier('stress_2', D(2), 3),
)


@dataclass(frozen=True, slots=True)
class Terms:
    facts: ExecutionFacts
    settlement: Decimal
    minimum_qty: int
    maximum_qty: int | None
    terms_source_id: str


@dataclass(frozen=True, slots=True)
class Minute:
    bar: StrategyBar
    terms: Terms | None
    rank1: bool = True

    @property
    def at(self):
        return self.bar.bar_end


@dataclass(frozen=True, slots=True)
class Entry:
    event_id: str
    contract: str
    side: str
    at: datetime
    atr: Decimal | None
    reference_close: Decimal
    frequency: str = '30m'


@dataclass(slots=True)
class Position:
    identity: str
    product: str
    contract: str
    side: str
    quantity: int
    opened_at: datetime
    opened_day: date
    entry_price: Decimal
    basis: Decimal
    open_fee_unit: Decimal
    stop: Decimal
    multiplier: Decimal
    round_net: Decimal = D(0)


@dataclass(frozen=True, slots=True)
class Intent:
    id: str
    product: str
    contract: str
    side: str
    at: datetime
    action: str
    quantity: int
    reasons: tuple[str, ...]
    stop: Decimal | None = None
    exit_intent: Any | None = None
    valid_session: datetime | None = None


def scale_terms(terms, tier):
    if tier.fee_factor == 1:
        return terms
    source = terms.facts.fees
    cost = replace(source, **{
        field: value * tier.fee_factor for field, value in asdict(source).items()
        if field != 'source_id'
    }, source_id=f'{source.source_id}:{tier.name}')
    return replace(terms, facts=replace(terms.facts, fees=cost))


def quotes(b, f, side, opening, ticks):
    """Same next completed-close price, adverse ticks and tradeability as v3."""
    if not b.observation_eligible or b.confirmed_at != b.bar_end or b.session_open_at is None:
        return None, 'COMPLETED_MINUTE_UNPROVEN'
    if b.volume != b.volume.to_integral_value():
        return None, 'VOLUME_INTEGRALITY_UNPROVEN'
    if any(p % f.tick_size != 0 or not f.limit_down <= p <= f.limit_up
           for p in (b.open, b.high, b.low, b.close)):
        return None, 'PRICE_FACT_CONFLICT'
    buying = opening == (side == 'LONG')
    price = b.close + (1 if buying else -1) * f.tick_size * ticks
    if b.volume <= 0:
        return None, 'ZERO_VOLUME'
    if not b.low <= price <= b.high:
        return None, 'SLIPPAGE_OUTSIDE_BAR'
    if not f.limit_down <= price <= f.limit_up:
        return None, 'EXCHANGE_LIMIT'
    if (buying and b.low == f.limit_up) or (not buying and b.high == f.limit_down):
        return None, 'LOCKED_LIMIT'
    return price, None


def order_bounds(terms, qty, *, opening):
    if opening and qty < terms.minimum_qty:
        return 'BELOW_MIN_OPEN_QTY'
    if terms.maximum_qty is None:
        return 'ORDER_BOUNDS_UNPROVEN'
    if qty > terms.maximum_qty:
        return 'ABOVE_MAX_ORDER_QTY'
    return None


def minute_batches(tapes):
    rows = merge(*tapes, key=lambda row: row.at)
    return ((at, tuple(batch)) for at, batch in groupby(rows, key=lambda row: row.at))


class SharedReplay:
    def __init__(self, products, tier, choose_exit, enabled, schedules):
        self.products = products
        self.product_order = {product: index for index, product in enumerate(products)}
        self.tier = tier
        self.choose_exit = choose_exit
        self.enabled = enabled
        self.schedules = schedules
        self.cash = INITIAL_CASH
        self.day_start = INITIAL_CASH
        self.day = None
        self.halted = False
        self.positions = {}
        self.pending = {}
        self.marks = {}
        self.settlement_marks = {}
        self.owners = {}
        self.fills = []
        self.settlements = []
        self.orders = []
        self.transitions = []
        self.rounds = []
        self.rejections = Counter()
        self.product_rejections = Counter()
        self.daily = {}
        self.last_trusted_at = None
        self.last_seen_at = None
        self.peak_equity = INITIAL_CASH
        self.max_drawdown = D(0)
        self.max_margin = D(0)
        self.intraday_max_margin = D(0)
        self.status = 'COMPLETE'
        self.interruption = None
        self.competing_open_batches = 0
        self.competing_open_orders = 0
        self.max_open_positions = 0
        self.times_1m = 0
        self.entry_candidates = 0
        self.total_fees = D(0)
        self.total_slippage = D(0)

    def price(self, contract):
        return self.settlement_marks.get(contract, self.marks[contract].bar.close)

    def equity(self):
        return self.cash + sum((direction_sign(p.side) * (self.price(p.contract) - p.basis)
                                * p.multiplier * p.quantity for p in self.positions.values()), D(0))

    def margin(self, *, excluding=None):
        return sum((p.quantity * required_margin(self.price(p.contract),
                    self.marks[p.contract].terms.facts, p.side) for product, p in self.positions.items()
                    if product != excluding), D(0))

    def reject(self, intent, at, reason, status='REJECTED'):
        self.rejections[reason] += 1
        self.product_rejections[(intent.product, reason)] += 1
        self.transitions.append(dict(id=intent.id, product=intent.product, contract=intent.contract,
                                     at=at, action=intent.action, reason=reason, status=status))

    def submit(self, intent):
        self.pending[intent.product] = intent
        self.orders.append({key: value for key, value in asdict(intent).items() if key != 'exit_intent'})

    def interrupt(self, at, product, reason):
        self.status = 'VALUATION_OR_EXIT_UNVERIFIED'
        self.interruption = dict(at=at, product=product, reason=reason,
                                 last_trusted_at=self.last_trusted_at)

    def _fee(self, f, side, price, position, day, qty):
        kind = ('open' if position is None else
                'close_today' if position.opened_day == day else 'close')
        return f.fees.amount(kind, price, f.multiplier) * qty, kind

    def _try_fill(self, intent, minute):
        b, terms = minute.bar, minute.terms
        if b.bar_end <= intent.at:
            return
        opening = intent.action == 'OPEN'
        position = self.positions.get(intent.product)
        if opening and intent.valid_session != b.session_open_at:
            reason = 'SESSION_ENTRY_EXPIRED'
        elif terms is None:
            reason = 'EXECUTION_FACTS_MISSING'
        else:
            reason = order_bounds(terms, intent.quantity, opening=opening)
        if reason is None:
            f = terms.facts
            price, reason = quotes(b, f, intent.side, opening, self.tier.slippage_ticks)
        if opening and reason is None:
            risk = planned_loss(price, intent.stop, intent.side, f, self.tier.slippage_ticks)
            fee, _ = self._fee(f, intent.side, price, None, b.trading_day, intent.quantity)
            prospective = self.equity() - (abs(price - b.close) * f.multiplier * intent.quantity + fee)
            if self.halted or prospective - self.day_start <= -DAILY_BUDGET:
                reason = 'PORTFOLIO_DAILY_LOSS'
            elif any(self.marks[p.contract].bar.trading_day != self.day for p in self.positions.values()):
                reason = 'PORTFOLIO_VALUATION_NOT_FRESH'
            elif risk is None or risk * intent.quantity > TRADE_BUDGET:
                reason = 'TRADE_PLANNED_RISK_BUDGET'
            elif b.volume < intent.quantity:
                reason = 'INSUFFICIENT_VOLUME'
            elif prospective <= 0 or self.margin() + intent.quantity * required_margin(price, f, intent.side) > prospective * MARGIN_FRACTION:
                reason = 'PORTFOLIO_MARGIN_LIMIT'
        if reason:
            self.reject(intent, b.bar_end, reason, 'REJECTED' if opening else 'UNFILLED')
            if opening:
                self.pending.pop(intent.product)
            elif reason in ('ORDER_BOUNDS_UNPROVEN', 'EXECUTION_FACTS_MISSING', 'PRICE_FACT_CONFLICT'):
                self.interrupt(b.bar_end, intent.product, reason)
            return
        qty = min(intent.quantity, int(b.volume))
        if qty <= 0:
            raise ValueError('FILL_QUANTITY_INVALID')
        fee, fee_kind = self._fee(f, intent.side, price, position, b.trading_day, qty)
        sign = direction_sign(intent.side)
        if opening:
            if position is not None:
                raise ValueError('POSITION_ALREADY_OPEN')
            self.positions[intent.product] = Position(
                intent.id, intent.product, intent.contract, intent.side, qty, b.bar_end, b.trading_day,
                price, price, fee / qty, intent.stop, f.multiplier,
            )
            cash_profit, trade_profit = D(0), None
        else:
            if position is None or position.contract != b.physical_contract or qty > position.quantity:
                raise ValueError('CLOSE_POSITION_IDENTITY_INVALID')
            cash_profit = sign * (price - position.basis) * position.multiplier * qty
            trade_profit = sign * (price - position.entry_price) * position.multiplier * qty - fee - position.open_fee_unit * qty
            position.round_net += trade_profit
            position.quantity -= qty
            if position.quantity == 0:
                self.rounds.append(dict(id=position.identity, contract=position.contract, product=position.product,
                                        opened_at=position.opened_at, closed_at=b.bar_end, net=position.round_net))
                del self.positions[intent.product]
        self.cash += cash_profit - fee
        slip = abs(price - b.close) * f.multiplier * qty
        self.total_fees += fee
        self.total_slippage += slip
        self.fills.append(dict(
            id=f'{intent.id}:{b.bar_end.isoformat()}', decision_id=intent.id, decision_at=intent.at,
            position_id=intent.id if opening else position.identity,
            fill_at=b.bar_end, trading_day=b.trading_day, product=intent.product, contract=intent.contract,
            side=intent.side, action=intent.action, quantity=qty, price=price, mark=b.close,
            cash_realized=cash_profit, trade_closed_net=trade_profit, fee=fee, fee_kind=fee_kind,
            slip=slip, notional=qty * f.multiplier * price, reasons=intent.reasons, bar_source=b.source_identity,
            cost_source=f.fees.source_id, execution_source=f.source_id, order_terms=terms.terms_source_id,
        ))
        if qty == intent.quantity:
            del self.pending[intent.product]
        else:
            self.pending[intent.product] = replace(intent, quantity=intent.quantity - qty)

    def _force_clear(self, position, at, reason, *, price_known=True):
        prior = self.pending.get(position.product)
        if prior and prior.action == 'CLEAR':
            return
        self.submit(Intent(f'{position.identity}:{reason}:{at.isoformat()}', position.product,
                           position.contract, position.side, at, 'CLEAR', position.quantity, (reason,)))
        if not price_known:
            self.interrupt(at, position.product, reason)

    def _new_entry(self, product, entry, minute):
        self.entry_candidates += 1
        b = minute.bar
        stop = (entry.reference_close - direction_sign(entry.side) * entry.atr * STOP_ATR_MULTIPLE
                if entry.atr is not None and entry.atr > 0 else None)
        session = b.session_open_at
        if entry.frequency == '1d':
            if b.session_close_at != b.bar_end:
                raise ValueError('DAILY_ENTRY_NONCLOSE_SIGNAL')
            session = datetime.fromisoformat(self.schedules[product][str(b.trading_day)]['next_open'])
        intent = Intent(entry.event_id, product, entry.contract, entry.side, entry.at, 'OPEN', ORDER_SIZE,
                        ('QUALIFIED_ENTRY_TAPE',), stop=stop, valid_session=session)
        if b.confirmed_at != entry.at or b.close != entry.reference_close:
            self.reject(intent, entry.at, 'SIGNAL_MINUTE_CLOSE_CONFLICT')
        elif product in self.positions or product in self.pending:
            self.reject(intent, entry.at, 'POSITION_OR_INTENT_ACTIVE')
        elif stop is None or stop <= 0:
            self.reject(intent, entry.at, 'HARD_STOP_FACT_UNAVAILABLE')
        elif self.halted:
            self.reject(intent, entry.at, 'PORTFOLIO_DAILY_LOSS')
        else:
            self.submit(intent)

    def _strategy_exit(self, position, frame, at):
        from scripts.research.subing_phase2_exits import ExitPosition

        if frame.contract != position.contract or frame.confirmed_at != at:
            raise ValueError('EXIT_FRAME_OWNER_OR_CONFIRMATION_INVALID')
        pending = self.pending.get(position.product)
        if pending and pending.action == 'CLEAR':
            return
        order = self.choose_exit(frame, ExitPosition(position.identity, position.contract, position.side,
                                                    position.quantity, position.opened_at),
                                 enabled=self.enabled, pending=pending.exit_intent if pending else None)
        if order:
            self.submit(Intent(order.intent_id, position.product, position.contract, position.side,
                               order.at, order.action, order.quantity, order.triggers, exit_intent=order))

    def step(self, at, rows, entries, frames, outgoing_covered):
        self.last_seen_at = at
        self.times_1m += 1
        ranks = {m.bar.product: m for m in rows if m.rank1}
        by_contract = {m.bar.physical_contract: m for m in rows}
        if len(by_contract) != len(rows) or len({m.bar.trading_day for m in rows}) != 1:
            raise ValueError('MINUTE_BATCH_IDENTITY_CONFLICT')
        day = rows[0].bar.trading_day
        if self.day != day:
            if self.day is not None:
                self.settle_day()
                if self.interruption:
                    return
            self.day, self.day_start, self.halted = day, self.equity(), False
        # Discover a switch only when the first new-owner completed minute is seen.
        for product, new in ranks.items():
            c = new.bar.physical_contract
            old = self.owners.get(product)
            self.owners[product] = c
            if old is not None and old != c:
                prior = self.pending.get(product)
                if prior and prior.action == 'OPEN':
                    self.reject(prior, at, 'RANK1_SWITCH_CANCEL')
                    del self.pending[product]
                position = self.positions.get(product)
                if position:
                    available = (old, day) in outgoing_covered and old in by_contract
                    if not available:
                        self._force_clear(position, at, 'OUTGOING_PHYSICAL_1M_UNAVAILABLE', price_known=False)
                        if self.interruption is None:
                            self.interrupt(at, product, 'OUTGOING_PHYSICAL_1M_UNAVAILABLE')
                        return
                    self._force_clear(position, at, 'RANK1_SWITCH_PROTECTIVE_EXIT')
        for position in self.positions.values():
            minute = by_contract.get(position.contract)
            if minute and minute.terms is None:
                self._force_clear(position, at, 'HELD_EXECUTION_FACTS_MISSING', price_known=False)
                if self.interruption is None:
                    self.interrupt(at, position.product, 'HELD_EXECUTION_FACTS_MISSING')
                return
        for c, m in by_contract.items():
            self.marks[c] = m
            self.settlement_marks.pop(c, None)
        if self.equity() - self.day_start <= -DAILY_BUDGET:
            self.halted = True
        if self.halted:
            for position in self.positions.values():
                self._force_clear(position, at, 'PORTFOLIO_DAILY_LOSS')
        active = sorted(self.pending.values(), key=lambda o: (o.action == 'OPEN', self.product_order[o.product]))
        opening = [o for o in active if o.action == 'OPEN' and o.at < at and o.contract in by_contract]
        if len(opening) > 1:
            self.competing_open_batches += 1
            self.competing_open_orders += len(opening)
        for intent in active:
            if minute := by_contract.get(intent.contract):
                self._try_fill(intent, minute)
                if self.interruption:
                    return
        for product, position in tuple(self.positions.items()):
            minute = by_contract.get(position.contract)
            if minute and direction_sign(position.side) * (minute.bar.close - position.stop) <= 0:
                self._force_clear(position, at, 'INITIAL_ATR_STOP')
            elif frame := frames.get(position.contract):
                self._strategy_exit(position, frame, at)
        for product in self.products:
            if (entry := entries.get(product)) and entry.contract == self.owners.get(product):
                if product not in ranks:
                    raise ValueError('ENTRY_PHYSICAL_1M_MISSING')
                self._new_entry(product, entry, ranks[product])
        self.max_open_positions = max(self.max_open_positions, len(self.positions))
        self._mark(at)

    def _valuation(self):
        equity, margin = self.equity(), self.margin()
        self.peak_equity = max(self.peak_equity, equity)
        self.max_drawdown = max(self.max_drawdown, self.peak_equity - equity)
        self.max_margin = max(self.max_margin, margin)
        return equity, margin

    def _mark(self, at):
        equity, margin = self._valuation()
        self.intraday_max_margin = max(self.intraday_max_margin, margin)
        self.last_trusted_at = at
        self.daily[str(self.day)] = dict(at=at, equity=equity, settlement_equity=None, cash=self.cash,
                                        margin=margin, halted=self.halted, settlement_status='INTRADAY_ONLY')

    def settle_day(self):
        day = str(self.day)
        expected = [datetime.fromisoformat(self.schedules[p][day]['day_end'])
                    for p in self.products if day in self.schedules.get(p, {})]
        if expected and self.last_trusted_at != max(expected):
            self.interrupt(self.last_seen_at, None, 'PORTFOLIO_SESSION_END_UNPROVEN')
            return
        for product, position in self.positions.items():
            minute = self.marks.get(position.contract)
            if (minute is None or minute.terms is None or minute.bar.trading_day != self.day
                    or minute.bar.session_close_at != minute.at):
                self.interrupt(self.last_seen_at, product, 'POSITION_SETTLEMENT_UNPROVEN')
                return
            if not minute.rank1:
                self.interrupt(self.last_seen_at, product, 'OUTGOING_POSITION_UNCLOSED_AT_SESSION_END')
                return
        for position in self.positions.values():
            minute = self.marks[position.contract]
            settlement = minute.terms.settlement
            variation = (direction_sign(position.side) * (settlement - position.basis)
                         * position.multiplier * position.quantity)
            self.settlements.append(dict(day=self.day, contract=position.contract, side=position.side,
                qty=position.quantity, multiplier=position.multiplier, basis=position.basis, settlement=settlement,
                variation=variation, valuation_at=self.last_trusted_at, session_end=minute.at,
                source=minute.terms.facts.source_id, knowledge='ARCHIVED_SETTLEMENT_TIME_UNPROVEN'))
            self.cash += variation
            position.basis = settlement
            self.settlement_marks[position.contract] = settlement
        equity, margin = self._valuation()
        self.daily[day].update(equity=equity, settlement_equity=equity, cash=self.cash, margin=margin,
                               settlement_status='ARCHIVED_END_OF_TRADING_DAY')

    def result(self):
        equity = self.equity()
        return dict(
            replay_version=REPLAY_VERSION, status=self.status, products=self.products, tier=asdict(self.tier),
            last_trusted_at=self.last_trusted_at, last_seen_at=self.last_seen_at, interruption=self.interruption,
            initial=INITIAL_CASH, equity=equity if not self.interruption else None,
            last_trusted_equity=list(self.daily.values())[-1]['equity'] if self.daily else None,
            cash=self.cash if not self.interruption else None, net=equity - INITIAL_CASH if not self.interruption else None,
            max_drawdown=self.max_drawdown, max_margin=self.max_margin, peak_positions=self.max_open_positions,
            intraday_max_margin=self.intraday_max_margin,
            entries=self.entry_candidates, fills=self.fills, settlements=self.settlements, orders=self.orders, transitions=self.transitions,
            closed_rounds=self.rounds, daily=self.daily, remaining=[asdict(p) for p in self.positions.values()],
            pending=[dict(id=p.id, product=p.product, contract=p.contract, action=p.action, quantity=p.quantity,
                          at=p.at, reasons=p.reasons) for p in self.pending.values()],
            net_expectancy=sum((r['net'] for r in self.rounds), D(0)) / len(self.rounds) if self.rounds else None,
            fees=self.total_fees, slippage=self.total_slippage,
            competing_open_batches=self.competing_open_batches, competing_open_orders=self.competing_open_orders,
            rejections=dict(self.rejections), product_rejections=[dict(product=p, reason=r, count=n)
                for (p, r), n in sorted(self.product_rejections.items())],
        )


def replay(tapes, *, products, entries, frames, outgoing_covered, tier, choose_exit, enabled, schedules=None):
    account = SharedReplay(products, tier, choose_exit, enabled, schedules or {})
    cost_cache = {}
    for at, raw_rows in minute_batches(tapes):
        rows = raw_rows
        if tier.fee_factor != 1:
            adjusted = []
            for minute in raw_rows:
                if minute.terms is not None:
                    source = minute.terms.facts.source_id
                    if source not in cost_cache:
                        cost_cache[source] = scale_terms(minute.terms, tier)
                    minute = replace(minute, terms=cost_cache[source])
                adjusted.append(minute)
            rows = tuple(adjusted)
        account.step(at, rows, entries.get(at, {}), frames.get(at, {}), outgoing_covered)
        if account.interruption:
            break
    if account.day is not None and not account.interruption:
        account.settle_day()
    return account.result()
