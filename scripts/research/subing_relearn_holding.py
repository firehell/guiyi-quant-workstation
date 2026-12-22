"""Completed-bar holding control for the offline rereading study.

The caller supplies the physical trading-day prefix high and the prior TR
average at queue time. The decision never reads the rest of that day's bars.
The 14:50 countertrend clock and the quick target are research conventions.
"""
from bisect import bisect_left
from dataclasses import dataclass, replace
from datetime import date, datetime
from decimal import Decimal as D

from guiyi_quant.subing_original import decision
from guiyi_quant.subing_original.exits import ExitObligation
from guiyi_quant.subing_original.holding import HoldingObservation
from guiyi_quant.subing_original_short_holding import DAY_HIGH_OWNER
from scripts.research import subing_course_holding as base
from scripts.research.subing_breadth_replay import CASH, favorable
from scripts.research.subing_course_market import check
from scripts.research.subing_dynamic_confirmed import ConfirmedManager

VERSION = 'subing_relearn_holding_v2'
DAY_HIGH = 'C017_R05_COMPLETED_CLOSE_ABOVE_FIXED_PRE_ENTRY_DAY_HIGH'
COUNTER = 'COUNTERTREND_CLEAR_AT_1450'
ADD_LOSS = 'ADD_LOSS_RESTORE_BASE_QUANTITY'
CHECKPOINTS = (3, 5, 8)


@dataclass(frozen=True)
class _Context:
    position_id: str
    through: datetime
    known_at: datetime
    day: date
    high: D
    counter: bool
    quick: bool
    target: D | None
    light: bool

    @classmethod
    def freeze(cls, row, intent):
        check(isinstance(row, dict) and all(type(row.get(k)) is bool for k in ('counter', 'quick', 'light'))
              and row.get('day') == intent.trading_day.isoformat() and isinstance(row.get('high'), str)
              and 'target' in row and (row['target'] is None or isinstance(row['target'], str)), 'ENTRY_CONTEXT')
        high = D(row['high'])
        target = D(row['target']) if row['target'] is not None else None
        check(high.is_finite() and high > 0 and (target is None or target.is_finite() and target > 0),
              'ENTRY_LEVELS')
        return cls(intent.decision_id, intent.bar_end, intent.confirmed_at, intent.trading_day,
                   high, row['counter'], row['quick'], target, row['light'])


class Manager(ConfirmedManager):
    def __init__(self, physical, book, log, variant, points):
        check(variant == 'daily', 'RELEARN_VARIANT')
        super().__init__(physical, book, log, variant, points)
        self.entry_context = self._context = self._checkpoint = self._addition = None
        self.basis_bars = 0

    def queue(self, intent):
        frozen = _Context.freeze(self.entry_context, intent)
        super().queue(intent)
        self.entry_context, self._context = None, frozen

    def cancel(self, event):
        super().cancel(event)
        self._context = None

    def receive(self, fill):
        first = fill.action == 'OPEN' and not self.state.quantity
        if first:
            ctx = self._context
            check(ctx and ctx.position_id == fill.decision_id and ctx.through <= ctx.known_at < fill.fill_at
                  and ctx.day == fill.trading_day, 'ENTRY_ANCHOR')
        elif fill.action == 'OPEN':
            legs = self.book.round_legs.get(self.state.contract, ())
            check(len(legs) == 2 and legs[1] == fill and self._addition is None
                  and legs[0].action == 'OPEN' and legs[0].decision_id == self._context.position_id
                  and legs[0].fill_id in self.state.fill_ids and legs[0].fill_at < fill.fill_at
                  and legs[0].trading_day == fill.trading_day == self._context.day
                  and legs[0].side == fill.side and legs[0].contract == fill.contract
                  and 0 < fill.quantity <= legs[0].quantity == self.state.quantity
                  and fill.price > 0 and fill.bar_end == fill.fill_at, 'ADD_LOT')
        super().receive(fill)
        # Any actual reduction disarms this rule, including a partial receipt.
        self._addition = fill if fill.action == 'OPEN' and not first else None
        if first or not self.state.quantity:
            self.basis_bars = 0
        if not self.state.quantity:
            self._context = None

    def _protection(self, bar, gross, cross):
        hard, soft = super()._protection(bar, gross, cross)
        ctx, held = self._context, self.state.exit_state
        check(ctx and held.position_id == ctx.position_id and ctx.known_at < held.basis_since,
              'HELD_CONTEXT')
        if hard:
            return hard, soft
        if held.side == 'SHORT' and ctx.day == bar.trading_day and bar.close > ctx.high:
            return DAY_HIGH, soft
        if ctx.quick and ctx.target is not None and not self.state.period.handover_evidence_id:
            lots = self.book.positions[bar.contract].lots
            if favorable(lots, 1 if held.side == 'LONG' else -1, bar.close, ctx.target):
                check(gross > 0, 'QUICK_GROSS')
                return CASH, soft
        return None, soft

    def minute_mark(self, minute):
        # Preserve P14's attribution and any previous full-clear obligation.
        prior = super().minute_mark(minute)
        if prior or not self.state.quantity or self.pending and self.pending.action == 'CLEAR':
            return prior
        bar, key = minute.execution.bar, self.state.contract
        if not self._context.counter or bar.bar_end.astimezone(base.timing.LOCAL).time() != base.timing.TAIL_CLOCK:
            return self._add_loss(minute)
        final = self.book._windows[key, bar.trading_day][-1]
        if not final.start < bar.bar_end < final.end:
            return self._add_loss(minute)
        check(final.known_at <= bar.bar_end and final.source_identity and bar.source_identity,
              'COUNTER_SESSION')
        gross = self._gross(minute)
        held = self.state.exit_state
        at, qty = bar.bar_end, self.state.quantity
        order = ExitObligation(f'{held.position_id}:{COUNTER}:{at.isoformat()}', held.position_id, key,
                               'CLEAR', qty, qty, at + base.p9.TICK, (COUNTER,),
                               (VERSION, bar.source_identity, final.source_identity))
        self.state = decision.apply_account_protection(self.state, order)
        self._record(at, held.basis_frequency, gross=str(gross))
        return order

    def _losing_add(self, at, close):
        add = self._addition
        if not add or self.pending or at < add.fill_at + base.p9.MINUTE:
            return False
        return close < add.price if add.side == 'LONG' else close > add.price

    def _add_loss(self, minute):
        """First adverse completed minute after the fill, using the added price.

        The two entries must be on the same exchange day. An untouched add
        does not cease to be at risk overnight. FIFO decides which lots close.
        """
        bar, held = minute.execution.bar, self.state.exit_state
        at, key = bar.bar_end, self.state.contract
        if not self._losing_add(at, bar.close):
            return None
        add = self._addition
        legs = self.book.round_legs[key]
        check(len(legs) == 2 and legs[1] == add and add.fill_id in self.state.fill_ids
              and legs[0].quantity + add.quantity == self.state.quantity
              and bar.trading_day >= add.trading_day and at == bar.confirmed_at == minute.received_at
              and bar.source_identity and self.state.as_of <= at + base.p9.TICK, 'ADD_MARK')
        gross = self._gross(minute)
        qty = add.quantity
        order = ExitObligation(f'{held.position_id}:{ADD_LOSS}:{at.isoformat()}', held.position_id, key,
                               'REDUCE', qty, qty, at + base.p9.TICK, (ADD_LOSS,),
                               (VERSION, legs[0].fill_id, add.fill_id, bar.source_identity))
        self.state = replace(self.state, as_of=order.confirmed_at, exit_state=replace(held, pending=order))
        self.safe, self._addition = 0, None
        detail = dict(add_fill=add.fill_id, add_price=str(add.price), add_quantity=qty,
                      add_gross=str(-abs(bar.close - add.price) * qty * minute.execution.facts.multiplier),
                      target_quantity=legs[0].quantity)
        if held.last_bar_end == at:
            # Technical review ran first on this clock. Keep one management event.
            row = self.log[-1]
            check(row['at'] == at.isoformat() and row['contract'] == key and row['status'] == 'HOLD',
                  'ADD_MANAGEMENT_CLOCK')
            row.update(status='REDUCE', reasons=[ADD_LOSS], safe=0, **detail)
        else:
            self._record(at, held.basis_frequency, gross=str(gross), **detail)
        return order

    def _prior_upper(self, bar):
        if bar.frequency in base.UPPER:
            return base._upper(self.physical, bar.frequency, bar.end, self.state.exit_state.side)
        if bar.frequency != '60m':
            return None
        ends = self.physical.ends.get('1d', ())
        idx = bisect_left(ends, bar.end) - 1
        pair = self.physical.pair('1d', ends[idx]) if idx >= 1 else None
        if not pair or pair[1].known_at >= bar.end:
            return None
        prev, day = pair
        sign = 1 if self.state.exit_state.side == 'LONG' else -1
        supports = all(sign * x > 0 for x in (day.close - day.ema, day.ema - prev.ema, day.dif - day.dea))
        return HoldingObservation(bar.product, bar.contract, '1d', day.end, day.known_at, supports)

    def _promote(self, bar, gross):
        # This diagnostic removes only the six-bar minimum. It cannot approve a transfer.
        number = self.basis_bars + 1
        # The minute review follows this callback. Do not hand over a due exit.
        if self._losing_add(bar.end, bar.close):
            self.safe = 0
        if number in CHECKPOINTS:
            upper = self._prior_upper(bar)
            after = upper is not None and upper.bar_end > self.state.exit_state.basis_since
            support = upper.supports_holding if after else None
            continuation = gross > 0 and self.safe > 0 and not self.pending
            self._checkpoint = dict(bar=number, continuation=continuation, upper_support=support,
                                    intent=continuation and support is True and not self._context.counter,
                                    upper_end=upper.bar_end.isoformat() if after else None,
                                    upper_known_at=upper.confirmed_at.isoformat() if after else None)
        if not self._context.counter:
            return super()._promote(bar, gross)
        return None

    def manage(self, minute):
        self._checkpoint = None
        super().manage(minute)
        self.basis_bars += 1
        row = self.log[-1]
        row['basis_bars'] = self.basis_bars
        if self.basis_bars in CHECKPOINTS:
            # P9 and prior hard exits short-circuit the technical review.
            row['checkpoint'] = self._checkpoint or dict(
                bar=self.basis_bars, continuation=False, upper_support=None,
                intent=False, upper_end=None, upper_known_at=None)
        if row['handover']:
            self.basis_bars = 0

    def _record(self, at, freq, handover=None, **detail):
        ctx = self._context
        if self.pending and DAY_HIGH in self.pending.reasons:
            detail.update(high_rule=DAY_HIGH_OWNER, entry_high=str(ctx.high), entry_day=ctx.day.isoformat(),
                          high_through=ctx.through.isoformat(), high_known_at=ctx.known_at.isoformat())
        super()._record(at, freq, handover, counter=ctx.counter, quick=ctx.quick, light=ctx.light, **detail)
