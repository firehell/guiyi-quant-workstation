"""Course research decisions only. All orders and fills belong to the native account.

Symmetric hypotheses: one prior-extreme reduction per managing period, subsequent
breaches interrupt the safe sequence. After six safe closes require positive open
PnL and price, EMA slope and DIF/DEA agreement on the strictly earlier upper bar.
No daily promotion. Direct 60m uses P11, promoted 60m counts only full hours (T6).
"""
from bisect import bisect_left
from dataclasses import replace

from guiyi_quant import subing_original_holding31 as b19
from guiyi_quant import subing_original_risk27 as p9
from guiyi_quant import subing_original_risk28 as duration
from guiyi_quant import subing_original_risk29 as timing
from guiyi_quant.indicators.subing_macd import cross_point
from guiyi_quant.subing_original import decision, exits
from guiyi_quant.subing_original.account import SubmitExit
from guiyi_quant.subing_original.holding import HandoverApproval, HoldingObservation
from guiyi_quant.subing_original_entry27 import management_reverse_action
from guiyi_quant.subing_original_position_v3 import first_reduction_quantity

VERSION = 'course_holding_v1'
UPPER = {'15m': '30m', '30m': '60m'}


def _check(ok, reason):
    if not ok:
        raise ValueError('COURSE_HOLD_' + reason)


def _upper(physical, frequency, at, side):
    target = UPPER[frequency]
    ends = physical.ends[target]
    i = bisect_left(ends, at) - 1
    pair = physical.pair(target, ends[i], owned=False) if i >= 1 else None
    if not pair:
        return None
    previous, bar = pair
    if bar.known_at >= at:
        return None
    sign = 1 if side == 'LONG' else -1
    supported = all(sign * x > 0 for x in (bar.close - bar.ema, bar.ema - previous.ema, bar.dif - bar.dea))
    return HoldingObservation(bar.product, bar.contract, target, bar.end, bar.known_at, supported)


class _Manager:
    def __init__(self, physical, book, log):
        self.physical, self.book, self.log = physical, book, log
        self.state = decision.DecisionState(physical.product, physical.contract)
        self.safe = self.completed = 0

    @property
    def pending(self):
        return self.state.exit_state.pending if self.state.exit_state else None

    def queue(self, intent):
        s = self.state
        _check(not s.quantity and not s.pending_entry and intent.frequency in ('15m', '30m', '60m')
               and (intent.product, intent.contract) == (s.product, s.contract)
               and intent.side in ('LONG', 'SHORT') and intent.bar_end <= intent.confirmed_at
               and (s.as_of is None or s.as_of < intent.confirmed_at), 'INTENT')
        self.state = replace(s, pending_entry=intent, as_of=intent.confirmed_at)

    def cancel(self, event):
        self.state = decision.apply_entry_cancellation(self.state, event)

    def receive(self, fill):
        windows = self.book._windows.get((fill.contract, fill.trading_day), ())
        _check(fill.bar_source and fill.execution_source and fill.fee_source and fill.price > 0
               and fill.fill_at == fill.bar_end and any(w.start < fill.fill_at <= w.end for w in windows),
               'RECEIPT')
        self.state = decision.apply_fill(self.state, fill)
        if fill.action == 'OPEN':
            self.safe = self.completed = 0

    def sync(self):
        requested = self.book.pending_exits.get(self.state.contract)
        if requested != self.pending:
            _check(requested and requested.action == 'CLEAR', 'ACCOUNT_EXIT')
            self.state = decision.apply_account_protection(self.state, requested)
            _check(self.pending == requested, 'ACCOUNT_CLEAR')

    def _gross(self, minute):
        bar = minute.execution.bar
        s = self.state
        pos = self.book.positions[s.contract]
        _check((bar.product, bar.physical_contract, pos.position_id, pos.side, pos.quantity)
               == (s.product, s.contract, s.exit_state.position_id, s.exit_state.side, s.quantity)
               and bar.frequency == '1m' and bar.observation_eligible and minute.active_rank1
               and minute.facts_known_at < bar.bar_end == minute.received_at, 'MARK')
        sign = 1 if pos.side == 'LONG' else -1
        return sum(sign * (bar.close - lot.price) * lot.quantity * minute.execution.facts.multiplier
                   for lot in pos.lots)

    def minute_mark(self, minute):
        if not self.state.quantity or (self.pending and self.pending.action == 'CLEAR'):
            return None
        bar = minute.execution.bar
        freq = self.state.period.active_frequency
        if freq not in UPPER or bar.bar_end.astimezone(timing.LOCAL).time() != timing.TAIL_CLOCK:
            return None
        final = self.book._windows[self.state.contract, bar.trading_day][-1]
        if not final.start < bar.bar_end < final.end:
            return None
        reason = timing.tail_reason(freq, observed_at=bar.bar_end, final_session_open=final.start,
                                    day_close=final.end, remaining_gross=self._gross(minute))
        if not reason:
            return None
        order = timing.clear_obligation(position_id=self.state.exit_state.position_id,
                                        contract=self.state.contract, quantity=self.state.quantity,
                                        bar_end=bar.bar_end, reason=reason,
                                        evidence_ids=(bar.source_identity, final.source_identity))
        self.state = decision.apply_account_protection(self.state, order)
        self._record(bar.bar_end, freq)
        return order

    def _record(self, at, freq, handover=None, **detail):
        self.log.append(dict(at=at.isoformat(), contract=self.state.contract, frequency=freq,
                             side=self.state.exit_state.side, quantity=self.state.quantity,
                             status=self.pending.action if self.pending else ('HANDOVER' if handover else 'HOLD'),
                             reasons=list(self.pending.reasons) if self.pending else [],
                             handover=handover, **detail))

    def _time_exit(self, bar, gross):
        if bar.frequency != '60m':
            return None
        period = self.state.period
        if period.handover_evidence_id is None:
            self.completed += 1
            return duration.duration_reason('60m', completed=self.completed, remaining_gross=gross)
        session = next(s for s in self.book._windows[bar.contract, bar.trading_day] if s.start < bar.end <= s.end)
        if timing.full_hour_after_handover(bar_end=bar.end, session_open=session.start,
                                           session_close=session.end, handover_at=period.active_since):
            self.completed += 1
            return timing.handover_duration_reason(completed_hours=self.completed, remaining_gross=gross)
        return None

    def _promote(self, bar, gross):
        freq = bar.frequency
        if self.safe < 6 or freq not in UPPER or gross <= 0 or self.pending:
            return None
        held = self.state.exit_state
        target = _upper(self.physical, freq, bar.end, held.side)
        if not target or not target.supports_holding or target.bar_end <= held.basis_since:
            return None
        approval = HandoverApproval(f'{VERSION}:{bar.source}', held.position_id, bar.product, bar.contract,
                                    freq, target.frequency, target.bar_end, bar.known_at)
        self.book.apply(p9.ManagementHandover(approval, target))
        period = self.book.management_period(bar.contract)
        _check(period.handover_evidence_id == approval.evidence_id, 'HANDOVER')
        self.state = replace(self.state, period=period,
                             exit_state=exits.change_basis(held, target.frequency, period.active_since))
        self.safe = self.completed = 0
        return dict(active_frequency=target.frequency, active_since=period.active_since.isoformat(),
                    evidence=approval.evidence_id, upper_end=target.bar_end.isoformat())

    def manage(self, minute):
        mark = minute.execution.bar
        at, key = mark.bar_end, self.state.contract
        s, held = self.state, self.state.exit_state
        freq = s.period.active_frequency
        pair = self.physical.pair(freq, at)
        _check(pair and s.period == self.book.management_period(key), 'PERIOD')
        prev, bar = pair
        _check(bar.end == at and s.as_of < bar.known_at and bar.close == mark.close
               and bar.trading_day == mark.trading_day and prev.known_at < at
               and (held.last_bar_end is None or held.last_bar_end == prev.end)
               and all((b.product, b.contract, b.frequency) == (s.product, key, freq) for b in pair),
               'PREFIX')
        gross = self._gross(minute)
        self.book.apply(p9.ManagementClose(held.position_id, key, freq, at, bar.known_at, bar.close, bar.source))
        self.sync()
        if self.pending and self.pending.action == 'CLEAR':
            self._record(at, freq)
            return
        obs = exits.ExitObservation(s.product, key, freq, at, bar.known_at, bar.close, prev.end,
                                    prev.low, prev.high, bar.ema)
        breached = bar.close < prev.low if held.side == 'LONG' else bar.close > prev.high
        cross = cross_point((prev.dif, prev.dea), bar.dif, bar.dea).cross
        reverse = management_reverse_action(quantity=s.quantity, position_side=held.side, active_frequency=freq,
                                            completed_frequency=freq, cross_side={'GOLDEN': 'LONG',
                                                                                  'DEATH': 'SHORT'}.get(cross))
        first = breached and held.first_break_at is None
        held = replace(held, last_bar_end=at, last_confirmed_at=bar.known_at,
                       first_break_at=at if first else held.first_break_at)
        time_exit = self._time_exit(bar, gross)
        clear = b19.B19 if b19.strict_ema_breach(held.side, obs) else time_exit
        quarter = first_reduction_quantity(s.quantity) if first else 0
        qty = max(quarter, int(reverse == 'REDUCE_ONE'))
        if clear or qty:
            reason = clear or ('FIRST_PREVIOUS_EXTREME' if quarter else 'A20_REVERSE_CROSS')
            proposal = exits._proposal(held, obs, 'CLEAR' if clear else 'REDUCE',
                                       s.quantity if clear else qty, (reason,), (VERSION, prev.source, bar.source))
            if proposal.intent:
                self.book.apply(SubmitExit(proposal.intent))
            held = proposal.state
        self.state = replace(s, exit_state=held, as_of=bar.known_at)
        self.safe = 0 if self.pending or breached or reverse != 'NO_REVERSE_ACTION' else self.safe + 1
        safe = self.safe
        handover = self._promote(bar, gross)
        self._record(at, freq, handover, safe=safe, previous_breach=breached, cross=cross, gross=str(gross))


class HoldingPolicy:
    """Mixin for the research runner. SubingLeg owns native timing, execution and day risk."""

    def init_holding(self):
        self.managers = {}
        for contract, physical in self.physical.items():
            _check(contract == physical.contract, 'PHYSICAL')
            self.managers[contract] = _Manager(physical, self.book, self.managed)

    def sync_exit(self, contract):
        self.managers[contract].sync()

    def manage(self, minute):
        self.managers[minute.execution.bar.physical_contract].manage(minute)
