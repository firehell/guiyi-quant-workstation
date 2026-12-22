"""Offline, post-review holding control. Never imports charts, answers or trade outcomes.

JM examples: holding22 (B14/S1/S2), holding27–30 (S3–S6, B15–B20).
Whole-candle EMA clearance is only a B16 proxy (see protection83). The
platform detector, its long mirror and every transfer outside JM are research
assumptions. A new manager starts flat. No reconstruction from position size.
"""
from dataclasses import dataclass, replace
from datetime import datetime
from decimal import Decimal as D

from guiyi_quant import subing_original_holding22 as h22
from guiyi_quant import subing_original_holding27 as h27
from guiyi_quant import subing_original_holding28 as h28
from guiyi_quant import subing_original_holding29 as h29
from guiyi_quant import subing_original_holding30 as h30
from guiyi_quant.subing_original.account import SubmitExit
from guiyi_quant.subing_original.exits import ExitObservation, _proposal
from scripts.research import subing_course_holding as base
from scripts.research import subing_dynamic_management as dynamic
from scripts.research.subing_course_market import check

VERSION = dynamic.VERSION + '_owner_exits_v1'
FIRST = 'FIRST_PREVIOUS_EXTREME'
B16 = h29.B16 + '_WHOLE_BAR_PROXY'
B20 = h30.B20_CLEAR + '_AFTER_PROXY'
BOX = 'S6_THREE_INSIDE_ENTRY_PLATFORM_PROXY'


@dataclass
class _Episode:
    """One position and managing period. Observations advance even while an exit waits."""
    breaks: int = 0
    gap: int = 0
    pulled_back: bool = False
    second_at: datetime | None = None
    first_fill: str | None = None
    second_fill: str | None = None
    second_reason: str | None = None
    bounds: tuple[D, D] | None = None
    inside: int = 0
    returned: bool = False
    spent: bool = False

    def platform(self, side, close):
        if not self.bounds:
            return None, None
        low, high = self.bounds
        if low < close < high:
            self.returned = True
            self.inside += 1
            if self.inside == 3 and not self.spent:
                self.spent = True
                return None, BOX
        else:
            self.inside = 0
            if self.returned and (close > high if side == 'SHORT' else close < low):
                return ('S2_OPPOSITE_EDGE_AFTER_REENTRY_PROXY', None)
            if (side == 'SHORT' and close <= low) or (side == 'LONG' and close >= high):
                self.returned = False
        return None, None

    def extreme(self, state, prev, bar, breached):
        """Return (clear reason, reduction reason, requested reduction)."""
        side, freq, qty = state.exit_state.side, bar.frequency, state.quantity
        if not breached:
            if self.breaks == 1:
                self.gap += 1
                self.pulled_back |= bar.close < prev.close
            return None, None, 0
        self.breaks += 1
        if self.breaks == 1:
            return None, FIRST, base.first_reduction_quantity(qty)
        if self.breaks == 2:
            self.second_at = bar.end
        if state.exit_state.pending or self.first_fill not in state.fill_ids:
            return None, None, 0
        if self.breaks == 2 and qty == 3:
            if side == 'LONG' and bar.close > bar.ema:
                if freq == '15m' and self.gap == 3:
                    return h28.B15_CLEAR, None, 0
                if freq == '15m' and self.gap == 1 and bar.low > bar.ema:
                    return None, B16, 1
                if freq in ('15m', '30m') and self.gap >= 4:
                    return None, h22.LONG_GAP, 1
            if side == 'SHORT' and bar.close < bar.ema:
                if self.pulled_back and freq in ('15m', '30m', '60m'):
                    return None, h22.SHORT_SECOND, 2
                if not self.gap and freq in ('30m', '60m'):
                    return None, h28.S5_SECOND if freq == '30m' else h27.S3, 1
        if self.breaks == 3 and self.second_fill in state.fill_ids:
            if self.second_reason == B16 and self.second_at == prev.end and qty == 2 and bar.close > bar.ema:
                return B20, None, 0
            if freq == '30m' and self.second_reason == h28.S5_SECOND and qty == 2:
                return h28.S5_THIRD, None, 0
            if freq == '30m' and self.second_reason == h22.SHORT_SECOND and qty == 1:
                return h27.S4, None, 0
        return None, None, 0


class ConfirmedManager(dynamic.Manager):
    """Keep the native book, management clock, risk, sizing and transfer policy."""

    def __init__(self, physical, book, log, variant, points):
        super().__init__(physical, book, log, variant, points)
        self.episode = _Episode()

    def receive(self, fill):
        before, order = self.state, self.pending
        super().receive(fill)  # validates the actual native receipt before granting any credit
        if not self.state.quantity:
            self.episode, self.box = _Episode(), None
        elif fill.action == 'OPEN' and not before.quantity:
            self.episode = _Episode()
            if self.box is not None:
                entry = before.pending_entry
                point = self.points[entry.frequency][entry.bar_end]
                low, high = D(point['box_low']), D(point['box_high'])
                check(0 < low < high and point['ready'] and point['break_side'] == fill.side
                      and self.box == (high if fill.side == 'LONG' else low)
                      and dynamic.AT(point['box_known_at']) < dynamic.AT(point['break_at']) <= entry.bar_end
                      and dynamic.AT(point['confirmed_at']) <= entry.confirmed_at, 'OPENING_PLATFORM')
                self.episode.bounds = low, high
        elif fill.action == 'REDUCE' and self.pending is None:
            if (order.reasons == (FIRST,) and order.quantity == 1 and before.quantity == 4
                    and sum(f.quantity for f in self.book.round_legs[fill.contract] if f.action == 'OPEN') == 4):
                self.episode.first_fill = fill.fill_id
            if order.reasons[0] in (B16, h28.S5_SECOND, h22.SHORT_SECOND):
                self.episode.second_reason, self.episode.second_fill = order.reasons[0], fill.fill_id

    def _protection(self, bar, gross, cross):
        # Preserve duration exits even when a weaker platform or divergence overlaps.
        timed = base._Manager._time_exit(self, bar, gross)
        if not dynamic.enabled(self.variant, 'protect'):
            return timed, None
        point = self.points[bar.frequency][bar.end]
        check(point['source'] == bar.source and point['ready']
              and dynamic.AT(point['confirmed_at']) == bar.known_at, 'MANAGEMENT_SOURCE')
        pos = self.book.positions[bar.contract]
        entry = self.book.round_legs[bar.contract][0].price
        reason = dynamic.protect(pos.side, bar.close, self.trail, None, point)
        self.trail = dynamic.tighten(pos.side, entry, pos.protective_stop, self.trail, bar.close, point)
        if bar.frequency == '1d':
            self.completed += 1
            if self.completed >= 3 and gross <= 0:
                timed = 'DAILY_NO_PROFIT'
        clear, reduce = self.episode.platform(pos.side, bar.close)
        if reason == 'DIVERGENCE_CROSS':
            check(cross == ('DEATH' if pos.side == 'LONG' else 'GOLDEN'), 'DIVERGENCE_CONFIRMATION')
            reduce, reason = 'DIVERGENCE_CROSS_REDUCE_ONE', None
        return reason or timed or clear, reduce

    def manage(self, minute):
        # The base loop submits immediately. Resolve all overlapping actions here
        # before its single SubmitExit, leaving pending work and quantities intact.
        mark = minute.execution.bar
        state, held = self.state, self.state.exit_state
        at, key, freq = mark.bar_end, state.contract, state.period.active_frequency
        pair = self.physical.pair(freq, at)
        check(pair and state.period == self.book.management_period(key), 'PERIOD')
        prev, bar = pair
        check(bar.end == at and state.as_of < bar.known_at and bar.close == mark.close
              and bar.trading_day == mark.trading_day and prev.known_at < at
              and (held.last_bar_end is None or held.last_bar_end == prev.end)
              and all((b.product, b.contract, b.frequency) == (state.product, key, freq) for b in pair), 'PREFIX')
        gross = self._gross(minute)
        self.book.apply(base.p9.ManagementClose(held.position_id, key, freq, at, bar.known_at, bar.close, bar.source))
        self.sync()
        if self.pending and self.pending.action == 'CLEAR':
            self._record(at, freq)
            return
        obs = ExitObservation(state.product, key, freq, at, bar.known_at, bar.close, prev.end,
                              prev.low, prev.high, bar.ema)
        breached = bar.close < prev.low if held.side == 'LONG' else bar.close > prev.high
        cross = base.cross_point((prev.dif, prev.dea), bar.dif, bar.dea).cross
        reverse = base.management_reverse_action(quantity=state.quantity, position_side=held.side,
                                                  active_frequency=freq, completed_frequency=freq,
                                                  cross_side={'GOLDEN': 'LONG', 'DEATH': 'SHORT'}.get(cross))
        ep = self.episode
        hard, soft = self._protection(bar, gross, cross)
        clear, reason, qty = ep.extreme(state, prev, bar, breached)
        clear = base.b19.B19 if base.b19.strict_ema_breach(held.side, obs) else hard or clear
        if not qty and state.quantity > 1 and (soft or reverse == 'REDUCE_ONE'):
            reason, qty = soft or 'A20_REVERSE_CROSS', 1
        held = replace(held, last_bar_end=at, last_confirmed_at=bar.known_at,
                       first_break_at=held.first_break_at or (at if breached else None))
        scope = 'JM_CASE_RESEARCH' if state.product == 'jm' else 'CROSS_PRODUCT_PROXY'
        if clear or qty:
            refs = tuple(x for x in (ep.first_fill, ep.second_fill) if x)
            proposal = _proposal(held, obs, 'CLEAR' if clear else 'REDUCE', state.quantity if clear else qty,
                                 (clear or reason,), (VERSION, scope, prev.source, bar.source, *refs))
            if proposal.intent:
                self.book.apply(SubmitExit(proposal.intent))
            held = proposal.state
        self.state = replace(state, exit_state=held, as_of=bar.known_at)
        self.safe = 0 if self.pending or breached or soft or reverse != 'NO_REVERSE_ACTION' else self.safe + 1
        safe = self.safe
        handover = self._promote(bar, gross)
        self._record(at, freq, handover, safe=safe, previous_breach=breached, cross=cross, gross=str(gross),
                     evidence_scope=scope, breaks=ep.breaks, gap=ep.gap, box_run=ep.inside)
        if handover:
            self.episode, self.box = _Episode(), None
