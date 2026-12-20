"""Read-only, receipt-driven management for one physical JM position."""
from bisect import bisect_left, bisect_right
from collections import Counter
from dataclasses import asdict, dataclass, replace
from datetime import date, datetime, timedelta
from decimal import Decimal
from hashlib import sha256
import json

from app.market_data.research_inputs import _wire, payload_hash
from guiyi_quant import subing_original_holding22 as original_long
from guiyi_quant import subing_original_holding28 as short_policy
from guiyi_quant import subing_original_holding31 as rules
from guiyi_quant import subing_original_risk27 as management_clock
from guiyi_quant import subing_original_risk28 as duration
from guiyi_quant import subing_original_risk29 as timing
from guiyi_quant.indicators.subing_macd import cross_point
from guiyi_quant.subing_original.account import MinuteBatch, SubmitExit, SubmitOpenings
from guiyi_quant.subing_original.decision import (
    DecisionFrame, DecisionState, apply_account_protection, apply_entry_cancellation, apply_fill,
)
from guiyi_quant.subing_original.entry import EntryIntent
from guiyi_quant.subing_original.exits import ExitObservation, ExitObligation
from guiyi_quant.subing_original.holding import HoldingObservation
from guiyi_quant.subing_original_entry27 import management_reverse_action
from guiyi_quant.subing_original_short_holding import ShortHoldingFrame, ShortPosition
from scripts.research import subing_adaptive_learning41 as historical
from scripts.research import subing_original_holding23 as short_frame


ROOT = historical.ROOT
OUTPUT = ROOT / 'output/subing-adaptive-47/management'
PLAN = '2700b9b9ded9924fc422ca7d63cb83e45fbbc8ff7558150ec83832a35167eeb6'
POLICY = 'subing_adaptive47_physical_jm_management_v1'
P9_GATE_POLICY = 'subing_adaptive47_physical_jm_management_p9_handover_gate_v1'
D, AT = Decimal, datetime.fromisoformat
FREQUENCIES = ('15m', '30m', '60m', '1d')


def _require(ok, reason):
    if not ok:
        raise ValueError('MANAGEMENT47_' + reason)


def check_plan():
    path = ROOT / 'docs/research/subing-adaptive-management47.md'
    raw = path.read_bytes().split(b'\n## Results\n', 1)[0].split('\n## 结果\n'.encode(), 1)[0]
    _require(sha256(raw).hexdigest() == PLAN, 'PROTOCOL')


@dataclass(frozen=True)
class CompletedBar:
    product: str
    contract: str
    frequency: str
    trading_day: date
    end: datetime
    known_at: datetime
    close: Decimal
    low: Decimal
    high: Decimal
    ema: Decimal
    dif: Decimal
    dea: Decimal
    source: str

    @classmethod
    def read(cls, product, contract, frequency, row, *, known_at=None, source=None):
        at = AT(row['bar_end'])
        return cls(product, contract, frequency, date.fromisoformat(row['trading_day']), at,
                   known_at if known_at is not None else AT(row['confirmed_at']),
                   *(D(str(row[k])) for k in ('close', 'low', 'high', 'ema', 'dif', 'dea')),
                   source if source is not None else row['source'])

    def __post_init__(self):
        _require(self.frequency in FREQUENCIES and self.end.utcoffset() is not None and
                 self.known_at.utcoffset() is not None and self.end <= self.known_at and self.source
                 and all(value.is_finite() for value in (self.close, self.low, self.high, self.ema, self.dif, self.dea))
                 and 0 < self.low <= self.close <= self.high and self.ema > 0, 'COMPLETED_BAR')


class ManagementReplay:
    """Manage one actual receipt stream. The interface issues obligations only."""

    def __init__(self, product, contract, sessions, *, require_p9_handover=False):
        from scripts.research.subing_v5_holding import jm_holding_rules
        _require(jm_holding_rules(product, contract) and contract.startswith(product.upper())
                 and contract[len(product):].isdigit(), 'OWNER_POLICY_SCOPE')
        _require(type(require_p9_handover) is bool, 'P9_HANDOVER_OPTION')
        self.product, self.contract = product, contract
        self.require_p9_handover = require_p9_handover
        self.policy = P9_GATE_POLICY if require_p9_handover else POLICY
        self.sessions = tuple(sorted(sessions, key=lambda row: row.start))
        _require(self.sessions and all(row.source_identity and row.known_at <= row.start < row.end
                                      for row in self.sessions) and
                 all(a.end <= b.start for a, b in zip(self.sessions, self.sessions[1:])), 'SESSION_PROOF')
        self.days = {row.trading_day: tuple(s for s in self.sessions if s.trading_day == row.trading_day)
                     for row in self.sessions}
        self.endpoints = {}
        for frequency in FREQUENCIES:
            if frequency == '1d':
                self.endpoints[frequency] = tuple(windows[-1].end for windows in self.days.values())
                continue
            width = timedelta(minutes=int(frequency[:-1]))
            ends = []
            for session in self.sessions:
                cursor = session.start
                while cursor < session.end:
                    cursor = min(cursor + width, session.end)
                    ends.append(cursor)
            self.endpoints[frequency] = tuple(ends)
        self.state = DecisionState(product, contract)
        self.cursor = None
        self.last_endpoint = None
        self.interrupted = None
        self.opening_fill = None
        self.managed = None
        self.completed_count = 0

    @property
    def pending(self):
        return self.state.exit_state.pending if self.state.exit_state else None

    def expects(self, at, trading_day):
        return (self.interrupted is None and self.state.period is not None and
                not (self.pending and self.pending.action == 'CLEAR') and
                management_clock._eligible_endpoint(self.state.period, self.days.get(trading_day, ()), at))

    def queue(self, intent):
        _require(self.interrupted is None and not self.state.quantity and self.state.pending_entry is None
                 and (intent.product, intent.contract) == (self.product, self.contract)
                 and intent.side in ('LONG', 'SHORT') and intent.frequency in FREQUENCIES
                 and intent.bar_end <= intent.confirmed_at
                 and (self.state.as_of is None or self.state.as_of < intent.confirmed_at), 'OPEN_INTENT')
        self.state = replace(self.state, pending_entry=intent, as_of=intent.confirmed_at)

    def cancel(self, receipt):
        self.state = apply_entry_cancellation(self.state, receipt)

    _apply_long_fill = staticmethod(original_long.apply_jm_research_fill)
    _start_short = staticmethod(short_policy.start_short)

    def receive(self, fill):
        _require(self.interrupted is None and fill.contract == self.contract and fill.bar_source and
                 fill.execution_source and fill.fee_source and fill.price.is_finite() and fill.price > 0 and
                 fill.fill_at == fill.bar_end and fill.trading_day in self.days and
                 any(s.start < fill.bar_end <= s.end for s in self.days[fill.trading_day]), 'FILL_PROVENANCE')
        if fill.fill_id in self.state.fill_ids:
            raise ValueError('MANAGEMENT47_DUPLICATE_RECEIPT')
        if fill.action == 'OPEN':
            if self.state.pending_entry is not None and self.state.pending_entry.frequency == '1d':
                self.state = apply_fill(self.state, fill)
            elif fill.side == 'SHORT':
                self.state = apply_fill(self.state, fill)
                self.cursor = self._start_short(ShortPosition(self.state, fill.fill_at, fill.trading_day), fill)
            else:
                self.state = self._apply_long_fill(self.state, fill)
            self.opening_fill = fill
            self.last_endpoint = self.managed = None
            self.completed_count = 0
        elif self.cursor is not None:
            self.cursor = rules.apply_short_fill(self.cursor, fill)
            self.state = self.cursor.position.decision
            if not self.state.quantity:
                self.cursor = None
        elif self.state.period is not None and self.state.period.entry_frequency == '1d':
            self.state = apply_fill(self.state, fill)
        else:
            self.state = self._apply_long_fill(self.state, fill)

    def protect(self, obligation):
        self.state = apply_account_protection(self.state, obligation)
        if self.cursor is not None:
            self.cursor = replace(self.cursor, position=replace(self.cursor.position, decision=self.state))

    def minute_mark(self, minute):
        """Evaluate P14, direct 60m/1d P11 or post-handover T6 after technical decisions."""
        if not self.state.quantity:
            return None
        bar, facts = minute.execution.bar, minute.execution.facts
        at = bar.bar_end
        _require(self.interrupted is None and (bar.product, bar.physical_contract, bar.frequency) ==
                 (self.product, self.contract, '1m') and minute.received_at == at and minute.active_rank1 and
                 bar.observation_eligible and minute.facts_known_at < at and at >= self.opening_fill.fill_at and
                 bar.trading_day in self.days, 'PHYSICAL_MINUTE_MARK')
        windows = self.days[bar.trading_day]
        period = self.state.period
        frequency = period.active_frequency
        sign = 1 if self.state.exit_state.side == 'LONG' else -1
        gross = sign * (bar.close-self.opening_fill.price) * self.state.quantity * facts.multiplier
        law = timing
        reason = None
        if frequency in ('15m', '30m') and at.astimezone(timing.LOCAL).time() == timing.TAIL_CLOCK:
            last = windows[-1]
            if last.start < at < last.end:
                reason = timing.tail_reason(frequency, observed_at=at, final_session_open=last.start,
                                           day_close=last.end, remaining_gross=gross)
                source = last.source_identity
        elif frequency in ('60m', '1d') and self.managed is not None and self.managed.end == at:
            source = self.managed.source
            if frequency == '60m' and period.handover_evidence_id:
                reason = timing.handover_duration_reason(completed_hours=self.completed_count, remaining_gross=gross)
            else:
                law = duration
                reason = duration.duration_reason(frequency, completed=self.completed_count, remaining_gross=gross,
                                                  handed_over=period.handover_evidence_id is not None)
        if reason is None or self.pending and self.pending.action == 'CLEAR':
            return None
        intent = law.clear_obligation(position_id=self.state.exit_state.position_id, contract=self.contract,
                                     quantity=self.state.quantity, bar_end=at, reason=reason,
                                     evidence_ids=(bar.source_identity, source))
        self.protect(intent)
        return intent

    def rollover(self, new_contract, at, source):
        _require(self.interrupted is None and new_contract != self.contract and at.utcoffset() is not None and
                 source and (self.state.as_of is None or at >= self.state.as_of), 'ROLLOVER_PROOF')
        self.interrupted = dict(status='ROLLOVER_INTERRUPTED', old_contract=self.contract, new_contract=new_contract,
                                at=at, quantity=self.state.quantity, pending=self.pending,
                                pending_open=self.state.pending_entry, source=source)
        return self.interrupted

    def _active(self, current, previous):
        _require(self.interrupted is None and self.state.quantity and all(
            (row.product, row.contract, row.frequency) == (self.product, self.contract, current.frequency)
            for row in (current, previous)) and previous.end <= previous.known_at < current.end
            and self.state.as_of < current.known_at and current.frequency == self.state.period.active_frequency,
            'ACTIVE_BAR_IDENTITY_OR_CLOCK')
        windows = self.days.get(current.trading_day, ())
        _require(windows and all(s.known_at <= current.known_at for s in windows) and
                 management_clock._eligible_endpoint(self.state.period, windows, current.end), 'ACTIVE_ENDPOINT')
        ends = self.endpoints[current.frequency]
        idx = bisect_left(ends, current.end)
        _require(idx < len(ends) and ends[idx] == current.end and (idx == 0 or previous.end == ends[idx - 1]),
                 'ADJACENT_PREDECESSOR')
        after = self.last_endpoint or self.state.period.active_since
        for end in ends[bisect_right(ends, after):idx]:
            day_windows = next(items for items in self.days.values() if items[0].start < end <= items[-1].end)
            _require(not management_clock._eligible_endpoint(self.state.period, day_windows, end), 'MISSING_ACTIVE_BAR')
        return next(s for s in windows if s.start < current.end <= s.end)

    def _long(self, frame, cross, previous, current, session, structure, *, suppress_handover=False):
        bar = frame.exit
        options = dict(previous_close=previous.close, structure_point=structure)
        if bar.frequency == '30m':
            options['active_bar_started_at'] = max(previous.end, session.start)
        state = self.state
        held = state.exit_state
        if state.period.handover_evidence_id and held.last_bar_end is None and previous.end > state.period.active_since:
            _require(not management_clock._eligible_endpoint(state.period, self.days.get(previous.trading_day, ()),
                                                            previous.end), 'HANDOVER_PREDECESSOR_NOT_STRADDLING')
            tracked = {name: replace(sequence, last_bar_end=previous.end)
                       for name in ('previous_low_sequence', 'sixty_sequence')
                       if (sequence := getattr(state, name, None)) is not None and sequence.frequency == bar.frequency}
            state = replace(state, exit_state=replace(held, last_bar_end=previous.end,
                                                      last_confirmed_at=previous.known_at), **tracked)
        return self._decide_long(state, frame, cross, previous, current, options, suppress_handover)

    def _decide_long(self, state, frame, cross, previous, current, options, suppress_handover):
        bar = frame.exit
        if rules.strict_ema_breach('LONG', bar):
            return rules.advance_jm_research(state, replace(frame, gross_floating=None, mark_at=None),
                                            previous_confirmed_at=previous.known_at,
                                            adverse_macd=cross, **options).decision
        if cross is not None:
            state = replace(state, holding_progress=replace(state.holding_progress, qualified_run=0))
        if suppress_handover:
            # A blocked run cannot increment, but a prior count >= 6 would still
            # transfer. Mask it for this projection only. completed() keeps the real run.
            state = replace(state, holding_progress=replace(state.holding_progress,
                                                           qualified_run=0, handover_blocked=True))
        step = original_long.advance_jm_research(state, frame, **options).decision
        if cross is None or step.handover is not None and step.handover.status == 'HANDOVER':
            return step
        action = management_reverse_action(quantity=step.state.quantity, position_side='LONG',
                                           active_frequency=bar.frequency, completed_frequency=bar.frequency,
                                           cross_side='SHORT', existing_exit=step.state.exit_state.pending is not None)
        if action != 'REDUCE_ONE':
            return step
        reason = 'A20_ACTIVE_MACD_REVERSE_REDUCE_ONE'
        endpoint = bar.bar_end.astimezone(bar.confirmed_at.tzinfo)
        exit_ = ExitObligation(f'{state.exit_state.position_id}:A20_ACTIVE_MACD_REVERSE:{endpoint.isoformat()}',
                               state.exit_state.position_id, self.contract, 'REDUCE', 1, 1, bar.confirmed_at,
                               (reason,), (rules.shorts.prior.short27.OWNER_SHA, cross.source_identity))
        progress = replace(step.state.holding_progress, qualified_run=0, handover_blocked=True)
        return replace(step, state=replace(step.state, holding_progress=progress,
                                          exit_state=replace(step.state.exit_state, pending=exit_)),
                       status='EXIT_INTENT', reasons=exit_.reasons, exit=exit_)

    def _p9_wait(self, current, target_frequency, upper, gross_floating):
        if gross_floating is None:
            return 'P9_HANDOVER_FLOATING_UNPROVEN'
        if gross_floating <= 0:
            return 'P9_HANDOVER_NONPOSITIVE_FLOATING'
        if upper is None or upper.supports_holding is None:
            return 'P9_HANDOVER_UPPER_UNPROVEN'
        if not upper.supports_holding:
            return 'P9_HANDOVER_UPPER_UNSUPPORTIVE'
        ends = self.endpoints[target_frequency]
        index = bisect_left(ends, current.end)-1
        if index < 0 or upper.bar_end != ends[index] or upper.bar_end <= self.state.period.active_since:
            return 'P9_HANDOVER_UPPER_ENDPOINT_UNPROVEN'
        return None

    def _short(self, frame, adverse):
        return rules.advance_short(self.cursor, frame, adverse_macd=adverse)

    def completed(self, previous, current, *, gross_floating=None, upper=None, structure=None):
        """Consume a verified active close and optional strictly-prior upper-period support."""
        session = self._active(current, previous)
        if self.pending and self.pending.action == 'CLEAR':
            return dict(status='EXIT_PENDING', reasons=self.pending.reasons, exit=self.pending, handover=None)
        before = self.state.period
        side = self.state.exit_state.side
        point = cross_point((float(previous.dif), float(previous.dea)), float(current.dif), float(current.dea))
        bar = ExitObservation(self.product, self.contract, current.frequency, current.end, current.known_at,
                              current.close, previous.end, previous.low, previous.high, current.ema,
                              raw_macd_cross=point.cross == 'DEATH' and side == 'LONG')
        if upper is not None:
            _require((upper.product, upper.contract, upper.frequency) ==
                     (self.product, self.contract, short_policy.short27.HIGHER.get(current.frequency)) and
                     upper.confirmed_at < current.end, 'UPPER_PREFIX')
        adverse = None
        if point.cross == ('DEATH' if side == 'LONG' else 'GOLDEN'):
            adverse = original_long.GoldenCross(self.contract, current.frequency, current.end, current.known_at,
                                                previous.end, float(previous.dif), float(previous.dea),
                                                float(current.dif), float(current.dea), current.source)
        if current.frequency == '1d':
            # Direct daily protection is verified for EMA and the P11 clock only.
            exit_ = None
            base = replace(self.state.exit_state, last_bar_end=current.end, last_confirmed_at=current.known_at)
            self.state = replace(self.state, exit_state=base, as_of=current.known_at)
            if rules.strict_ema_breach(side, bar):
                exit_ = rules._clear(self.state, bar, None, rules.LONG_EMA if side == 'LONG' else rules.SHORT_EMA)
                self.protect(exit_)
            self.last_endpoint = current.end
            self.managed = current
            self.completed_count += 1
            return dict(status='EXIT_INTENT' if exit_ else 'WAIT_EVIDENCE', exit=exit_, handover=None,
                        reasons=exit_.reasons if exit_ else ('DAILY_ADDITIONAL_STRUCTURE_UNPROVEN',))
        if side == 'SHORT':
            frame = ShortHoldingFrame(bar, current.trading_day, True, previous.known_at)
            step = self._short(frame, adverse)
            candidate = step.state
            if upper is not None and gross_floating is not None:
                candidate, _, _ = short_policy.record_short_handover(
                    candidate, at=current.known_at, target=upper, gross_floating=gross_floating,
                    mark_at=current.end, sessions=self.sessions,
                )
            self.cursor = candidate
            self.state = candidate.position.decision
        else:
            frame = DecisionFrame(current.known_at, exit=bar, gross_floating=gross_floating,
                                  mark_at=current.end if gross_floating is not None else None)
            step = self._long(frame, adverse, previous, current, session, structure)
            if step.state.period != before:
                why = self._p9_wait(current, step.state.period.active_frequency, upper, gross_floating) if (
                    self.require_p9_handover) else None
                if why is not None:
                    waiting = self._long(frame, adverse, previous, current, session, structure, suppress_handover=True)
                    _require(waiting.state.period == before and waiting.exit is None and
                             waiting.state.exit_state.last_bar_end == current.end, 'P9_SUPPRESSED_HANDOVER')
                    progress = replace(waiting.state.holding_progress,
                                       qualified_run=self.state.holding_progress.qualified_run+1,
                                       handover_blocked=self.state.holding_progress.handover_blocked)
                    step = replace(waiting, state=replace(waiting.state, holding_progress=progress),
                                   status='WAIT_EVIDENCE', reasons=(why,))
                else:
                    _require(upper is not None and upper.supports_holding is True and
                             upper.frequency == step.state.period.active_frequency and upper.bar_end > before.active_since,
                             'HANDOVER_UPPER_UNPROVEN')
            self.state = step.state
        self.last_endpoint = current.end
        if self.state.period != before:
            self.completed_count = 0
            self.managed = None
        else:
            self.managed = current
            full = (current.frequency != '60m' or before.handover_evidence_id is None or
                    timing.full_hour_after_handover(bar_end=current.end, session_open=session.start,
                                                    session_close=session.end, handover_at=before.active_since))
            self.completed_count += int(full)
        return dict(status=step.status, reasons=step.reasons, exit=step.exit,
                    handover=self.state.period if self.state.period != before else None)


def _upper(engine, manager, command):
    target = short_policy.short27.HIGHER.get(command.frequency)
    if target is None:
        return None
    at = command.bar_end
    if manager.cursor is not None:
        info = short_frame._strict_upper(engine.short.factors, command.frequency, at)
        if info is None:
            return None
        end = info['at']
        minute = engine.short.index[end]
        return HoldingObservation(manager.product, manager.contract, target, end,
                                  minute.received_at + management_clock.TICK, info['supports'])
    ends = manager.endpoints[target]
    idx = bisect_left(ends, at) - 1
    if idx < 0:
        return None
    end = ends[idx]
    pairs = engine.long.market.get(end, {})
    if target not in pairs:
        return None
    _, row = pairs[target]
    return HoldingObservation(manager.product, manager.contract, target, end, end + management_clock.TICK,
                              D(row['close']) > D(str(row['ema'])))


def verify_window(batch):
    """Observe a native timed journal with an independent receipt-driven manager."""
    from scripts.research import subing_candidate38 as timed
    _require(batch in (36, 37, 40), 'OPENED_WINDOW')
    prepared, gate, _, reference, _, _, _, causal, *_ = historical._window(batch)
    actions = historical._actions(causal, 'action')
    engine = timed._Timed(prepared, gate, actions, 'timed').drive()
    native = engine.account
    _require(_wire([asdict(fill) for fill in native.fills]) == reference['fills'], 'ORIGINAL_FILL_PARITY')
    book = type(native)(native.run_id, native.policy, calendar=native.calendar)
    manager = ManagementReplay('jm', 'JM2605', (s for day in native.calendar for s in day.sessions))
    checked, planned, transfers = [], {}, []
    counts = Counter()

    for command in native.tape:
        if isinstance(command, MinuteBatch):
            old_fills, old_events = len(book.fills), len(book.order_events)
            book.apply(command)
            for event in book.order_events[old_events:]:
                if (manager.state.pending_entry and event.decision_id == manager.state.pending_entry.decision_id
                        and event.status in ('REJECTED', 'CANCELLED', 'EXPIRED')):
                    manager.cancel(event)
            for fill in book.fills[old_fills:]:
                manager.receive(fill)
                counts[fill.action] += 1
            minute, = command.rows
            external = book.pending_exits.get(manager.contract)
            if external and external != manager.pending:
                manager.protect(external)
            intent = manager.minute_mark(minute)
            if intent:
                planned[intent.intent_id] = intent
        elif isinstance(command, SubmitOpenings):
            book.apply(command)
            order, = command.requests
            if order.contract in book.pending_opens:
                basis = book.plans[order.decision_id][0]
                manager.queue(EntryIntent(order.decision_id, order.product, order.contract, order.side,
                                          order.confirmed_at, basis.frequency, basis.bar_end, book.day))
        elif isinstance(command, management_clock.ManagementClose):
            book.apply(command)
            if (external := book.pending_exits.get(manager.contract)) is not None and external != manager.pending:
                manager.protect(external)
                checked.append(dict(at=command.bar_end, side=manager.state.exit_state.side, status='EARLIER_ACCOUNT_CLEAR'))
                continue
            freq, at = command.frequency, command.bar_end
            pair = engine.long.market[at][freq]
            side = manager.state.exit_state.side
            rows = [CompletedBar.read(manager.product, manager.contract, freq, raw,
                                      known_at=AT(raw['bar_end']).astimezone(at.tzinfo) + management_clock.TICK,
                                      source=command.source_identity) for raw in pair]
            if side == 'SHORT':
                rows = [replace(row, end=row.end.astimezone(at.tzinfo)) for row in rows]
            position = book.positions[manager.contract]
            source = book.marks[manager.contract]
            gross = sum(((command.close-lot.price)*(1 if side == 'LONG' else -1)*
                         lot.quantity*source.execution.facts.multiplier for lot in position.lots), D(0))
            result = manager.completed(*rows, gross_floating=gross, upper=_upper(engine, manager, command),
                                       structure=engine.long.structures.get((freq, at)))
            if result['status'] == 'EXIT_INTENT':
                obligation = result['exit']
                planned[obligation.intent_id] = obligation
            intent = manager.minute_mark(source)
            if intent:
                planned[intent.intent_id] = intent
            saved = {**result, 'exit': asdict(result['exit']) if result['exit'] else None,
                     'handover': asdict(result['handover']) if result['handover'] else None}
            checked.append(dict(at=at, side=side, frequency=freq, quantity=manager.state.quantity, **saved))
        elif isinstance(command, SubmitExit):
            expected = planned.pop(command.obligation.intent_id, None)
            _require(expected is not None and (
                expected.position_id, expected.contract, expected.action, expected.quantity, expected.confirmed_at,
                expected.reasons) == (
                command.obligation.position_id, command.obligation.contract, command.obligation.action,
                command.obligation.quantity, command.obligation.confirmed_at, command.obligation.reasons),
                     'NATIVE_EXIT_PARITY_' + str((command.obligation.confirmed_at, command.obligation.reasons,
                                                  expected.reasons if expected else None,
                                                  checked[-1]['status'] if checked else None,
                                                  checked[-1].get('reasons') if checked else None)))
            book.apply(command)
        elif isinstance(command, management_clock.ManagementHandover):
            book.apply(command)
            _require(book.management_period(manager.contract) == manager.state.period, 'NATIVE_HANDOVER_PARITY')
            transfers.append(asdict(command.approval))
        else:
            book.apply(command)
        position = book.positions.get(manager.contract)
        _require(manager.state.quantity == (position.quantity if position else 0), 'NATIVE_QUANTITY_PARITY')

    _require(not planned and book.fills == native.fills and book.pending_exits == native.pending_exits
             and book.closed_rounds == native.closed_rounds and book.cash == native.cash
             and manager.pending == book.pending_exits.get(manager.contract), 'NATIVE_ACCOUNT_PARITY')
    return dict(batch=batch, account_sha256=payload_hash(reference), decisions=checked, transfers=transfers,
                executions=dict(counts), terminal_quantity=manager.state.quantity)


def store(report):
    raw = json.dumps(_wire(report), ensure_ascii=False, allow_nan=False, sort_keys=True,
                     separators=(',', ':')).encode()
    path = OUTPUT / (sha256(raw).hexdigest() + '.json')
    path.parent.mkdir(exist_ok=True, parents=True)
    if not path.exists():
        with path.open('xb') as stream:
            stream.write(raw)
    _require(path.read_bytes() == raw, 'EVIDENCE_DIGEST')
    return path


class PhysicalEvidence:
    """An authenticated 47A segment. A successful load alone proves no held position."""

    def __init__(self, receipt_path):
        from pathlib import Path
        from scripts.research import subing_adaptive_universe47 as universe

        root = (ROOT / 'output/subing-adaptive-47/universe').resolve()
        path = Path(receipt_path).resolve()
        relative = path.relative_to(root)
        _require(len(relative.parts) == 4 and relative.parts[0] in ('2023', '2024q1')
                 and path.name == 'receipt.json', 'OPENED_SEGMENT')
        receipt = json.loads(path.read_bytes())
        item = universe.load_segment(path)
        _require(item['window'] == relative.parts[0] and item['product'] == relative.parts[1],
                 'SEGMENT_PATH_IDENTITY')
        self._index(item, receipt['sha256'], receipt['coverage'])

    def _index(self, item, identity, coverage):
        self.identity = identity
        self.item = item
        self.product, self.contract = item['product'], item['physical_contract']
        self.data, self.ends, self.missing = {}, {}, {}
        for frequency in FREQUENCIES:
            stream = item['frequencies'][frequency]
            if coverage[frequency]['owned_status'] != 'VERIFIED':
                self.missing[frequency] = coverage[frequency]
                continue
            source = stream['bars']
            ends = [AT(row['bar_end']) for row in source]
            _require(all(a < b for a, b in zip(ends, ends[1:])) and all(
                row['completed'] is True and AT(row['bar_end']) <= AT(row['confirmed_at'])
                for row in source
            ), 'SEGMENT_COMPLETED_ORDER')
            self.data[frequency], self.ends[frequency] = source, ends

    def pair(self, frequency, at, *, owned=True):
        if frequency not in self.data:
            return None
        rows, ends = self.data[frequency], self.ends[frequency]
        idx = bisect_left(ends, at)
        if not 0 < idx < len(rows) or ends[idx] != at:
            return None
        previous, current = rows[idx-1:idx+1]
        if (owned and current['phase'] != 'OWNED' or not all(
                row['quality'] == 'VERIFIED' and row['factor_ready'] for row in (previous, current))
                or previous['epoch'] != current['epoch'] or not AT(previous['confirmed_at']) < at):
            return None
        return tuple(CompletedBar.read(self.product, self.contract, frequency, row) for row in (previous, current))

    def upper(self, active, at, side):
        _require(side in ('LONG', 'SHORT'), 'UPPER_SIDE')
        target = short_policy.short27.HIGHER.get(active)
        if target not in self.data:
            return None
        idx = bisect_left(self.ends[target], at) - 1
        pair = self.pair(target, self.ends[target][idx], owned=False) if idx >= 1 else None
        if pair is None:
            return None
        prior, bar = pair
        if bar.known_at >= at:
            return None
        supports = bar.close > bar.ema if side == 'LONG' else bar.close < bar.ema < prior.ema and bar.dif < bar.dea
        return HoldingObservation(self.product, self.contract, target, bar.end, bar.known_at, supports)

    def coverage(self):
        counts = {frequency: sum(self.pair(frequency, at) is not None for at in ends)
                  for frequency, ends in self.ends.items()}
        return dict(sha256=self.identity, product=self.product, physical_contract=self.contract,
                    owned_since=self.item['owned_since'], owned_through=self.item['owned_through'],
                    manager_pairs=counts, missing_periods=self.missing, position_status='LEDGER_RECEIPTS_REQUIRED',
                    original_scope='JM_PHYSICAL_CONTRACT' if self.product == 'jm' else 'OWNER_POLICY_UNPROVEN')
