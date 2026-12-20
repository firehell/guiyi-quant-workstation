"""Replay supplied JM2605 15m long admissions on one opened training archive."""

from collections import Counter
from collections.abc import Mapping
from dataclasses import asdict, replace
from datetime import datetime
from decimal import Decimal as D

from app.market_data.research_inputs import _wire, payload_hash
from guiyi_quant.indicators.subing_macd import cross_point
from guiyi_quant.subing_original.account import OpenRequest, SubmitOpenings
from guiyi_quant.subing_original.entry import EntryIntent
from scripts.research import subing_original_discipline32 as discipline


POLICY = 'subing_original_replay33_given_15m_long'
CONTRACT, TICK = discipline.CONTRACT, discipline.TICK
ledger = discipline.ledger


def _signal_tape(prepared):
    signals = _physical_crosses(prepared)
    if len(signals) != 71 or len(prepared[-1]) != 35:
        raise ValueError('REPLAY33_OPENED_SIGNAL_TAPE')
    return signals


def _physical_crosses(prepared):
    _, _, _, market, _, verified, _, original = prepared
    signals = {}
    for at, periods in sorted(market.items()):
        if '15m' not in periods or ('15m', at) not in verified:
            continue
        previous, current = periods['15m']
        cross = cross_point((previous['dif'], previous['dea']), current['dif'], current['dea'])
        if cross.cross in ('GOLDEN', 'DEATH'):
            signals[at] = cross.cross
    if {at for at, side in signals.items() if side == 'GOLDEN'} != set(original):
        raise ValueError('REPLAY33_OPENED_SIGNAL_TAPE')
    return signals


class _Replay(discipline.ReviewedLongReplay):
    def __init__(self, prepared, actions, signals, run_id):
        super().__init__(prepared)
        self.account = ledger.account.Account(run_id, self.account.policy, calendar=self.calendar)
        self.inputs = actions
        self.signals = signals
        self.peak_equity = self.account.policy.initial_cash
        self.max_drawdown = D(0)
        self.max_drawdown_ratio = D(0)
        self.handover_predecessors = []

    def _minute(self, minute):
        super()._minute(minute)
        if self.account.unproven_marks:
            raise ValueError('REPLAY33_EQUITY_MARK_UNPROVEN')
        value = self.account.equity()
        self.peak_equity = max(value, self.peak_equity)
        self.max_drawdown = max(self.max_drawdown, self.peak_equity - value)
        if self.peak_equity > 0:
            self.max_drawdown_ratio = max(self.max_drawdown_ratio, (self.peak_equity - value) / self.peak_equity)

    def _manage(self, minute, frequency, at):
        state, book = self.state, self.account
        period, held = state.period, state.exit_state
        if (period.handover_evidence_id is not None and held.last_bar_end is None
                and book.expects_management_close(CONTRACT)):
            previous, _ = self.market[at][frequency]
            end = ledger.DT(previous['bar_end'])
            if end > period.active_since:
                proof = self.minute_index[end]
                physical = proof.execution.bar
                windows = self.sessions[physical.trading_day]
                if (book.management_period(CONTRACT) != period or (frequency, end) not in self.verified
                        or physical.physical_contract != CONTRACT or not proof.active_rank1
                        or D(previous['close']) != physical.close or not proof.received_at + TICK < at
                        or ledger.account._eligible_endpoint(period, windows, end)):
                    raise ValueError('REPLAY33_FIRST_COMPLETE_UPPER_PREDECESSOR')
                held = replace(held, last_bar_end=end, last_confirmed_at=proof.received_at + TICK)
                tracked = {}
                for key in ('previous_low_sequence', 'sixty_sequence'):
                    sequence = getattr(state, key, None)
                    if sequence is not None and sequence.frequency == frequency:
                        if sequence.last_bar_end is not None or sequence.observed_breaks:
                            raise ValueError('REPLAY33_HANDOVER_BREAK_COUNTER')
                        tracked[key] = replace(sequence, last_bar_end=end)
                self.state = replace(state, exit_state=held, **tracked)
                self.handover_predecessors.append(dict(
                    position_id=held.position_id, frequency=frequency, handover_at=period.active_since,
                    previous_end=end, previous_known_at=proof.received_at + TICK, first_managed_end=at,
                    preceding_price_source=physical.source_identity,
                ))
        return super()._manage(minute, frequency, at)

    def _entry(self, minute, at):
        book, state = self.account, self.state
        action = self.inputs[at]
        day = minute.execution.bar.trading_day
        record = dict(at=at, trading_day=day, signal=self.signals[at], input_action=action,
                      holding_quantity=state.quantity, result='NO_LONG_ADMISSION', recovery_rechecked=False)
        self.candidates.append(record)
        if action != 'OPEN_LONG':
            return
        physical = minute.execution.bar
        _, market = self.market[at]['15m']
        if ((book.last_at, book.day) != (at, day) or not minute.active_rank1 or minute.received_at != at
                or physical.physical_contract != CONTRACT or market['trading_day'] != str(day)
                or D(market['close']) != physical.close):
            raise ValueError('REPLAY33_OPENING_MARK_PROVENANCE')
        if state.quantity or state.pending_entry or book.pending_exits:
            record['result'] = 'EXISTING_POSITION_OR_EXIT_OBLIGATION'
            return
        if book.closed_rounds and book.closed_rounds[-1].closed_at == minute.received_at:
            record['result'] = 'SAME_CLOCK_REENTRY_UNCONFIRMED'
            return
        stamp = minute.received_at + TICK
        if state.as_of is not None and state.as_of >= stamp:
            record['result'] = 'SAME_CLOCK_OWNED_ACCOUNT_EVENT'
            return
        source = payload_hash((POLICY, at, action, market, physical.source_identity))
        basis = ledger.account.Basis(CONTRACT, 'LONG', '15m', at, D(str(market['ema'])), source)
        plan = book.estimate(basis)
        record['opening_plan'] = asdict(plan)
        if plan.status != 'P6_RISK_ESTIMATED':
            record['result'] = plan.status
            return
        record['recovery_rechecked'] = self._recover(at, day, source)
        if 'jm' in dict(book.risk.halted_products):
            record['result'] = discipline.p7.STREAK
            return
        identity = f'{book.run_id}:GIVEN:{at.isoformat()}'
        request = OpenRequest(identity, 'jm', CONTRACT, 'LONG', plan.target_lots, stamp, plan.formula_price,
                              source, protective_stop=True)
        book.apply(basis)
        book.apply(SubmitOpenings(stamp, (request,)))
        record['request_id'] = identity
        if book.pending_opens.get(CONTRACT) != request:
            record['result'] = book.order_events[-1].reason
            return
        record['result'] = 'RESEARCH_OPEN_QUEUED'
        intent = EntryIntent(identity, 'jm', CONTRACT, 'LONG', stamp, '15m', at, day)
        self.state = replace(state, pending_entry=intent, as_of=stamp)


class _ConfirmedReplay(_Replay):
    """Keep historical batch 33 immutable. From batch 34, P7 consumes the confirmed signal clock."""

    def _recover(self, at, day, evidence):
        stopped = dict(self.account.risk.halted_products).get('jm')
        if stopped is None or day <= stopped:
            return False
        session, = [s for s in self.sessions[day] if s.start < at <= s.end]
        stamp = at + TICK
        if stamp > session.end:
            return False
        rules = ledger.longs.discipline
        completed = rules.Completion(CONTRACT, '15m', at, stamp, session)
        opportunity = rules.Opportunity(CONTRACT, day, at, stamp, evidence, True, completed)
        self.account.apply(discipline.p7.ReviewOpportunity(opportunity))
        if self.account.last_command_at != stamp or self.account.pending_opens:
            raise ValueError('REPLAY34_LONG_P7_CLOCK')
        return 'jm' not in dict(self.account.risk.halted_products)


def run(actions: Mapping[datetime, str], *, run_label: str = 'comparison', confirmed_recovery=False):
    """Use only supplied OPEN_LONG decisions and account-owned simulated execution."""
    if not isinstance(actions, Mapping) or not isinstance(run_label, str) or not run_label.strip():
        raise ValueError('REPLAY33_RUN_INPUT')
    given = dict(actions)
    if any(not isinstance(at, datetime) or at.utcoffset() is None
           or not isinstance(action, str) or not action.strip() for at, action in given.items()):
        raise ValueError('REPLAY33_ACTION_TYPE')
    prepared = ledger.longs._prepared()
    signals = _signal_tape(prepared)
    if any(at not in signals for at in given) or any(signals[at] != 'GOLDEN' for at, action in given.items()
                                                   if action == 'OPEN_LONG'):
        raise ValueError('REPLAY33_OUTSIDE_OPENED_LONG_SIGNAL')
    action_rows = tuple((at, given[at]) for at in signals if at in given)
    action_hash = payload_hash(action_rows)
    policy = POLICY + '_confirmed_recovery34' if confirmed_recovery else POLICY
    run_id = f'{policy}:{run_label}:{action_hash}'
    engine = _ConfirmedReplay if confirmed_recovery else _Replay
    replayed = engine(prepared, given, signals, run_id).drive()
    book = replayed.account
    expected = [at for at in signals if at in given]
    if [row['at'] for row in replayed.candidates] != expected or book.last_at != replayed.minutes[-1].received_at:
        raise ValueError('REPLAY33_INCOMPLETE_CAPTURE')
    requests = {row['request_id']: row for row in replayed.candidates if 'request_id' in row}
    events = {key: [] for key in requests}
    for event in book.order_events:
        if event.decision_id in events:
            events[event.decision_id].append(asdict(event))
    for fill in book.fills:
        if fill.action == 'OPEN':
            signal = requests.get(fill.decision_id)
            if signal is None or signal['result'] != 'RESEARCH_OPEN_QUEUED' or not signal['at'] + TICK < fill.fill_at:
                raise ValueError('REPLAY33_FUTURE_OR_UNOWNED_OPEN')
    commands = discipline._commands(book)
    projection = ledger.projection(book)
    restored = ledger.restore(book.run_id, book.policy, commands, calendar=book.calendar)
    if ledger.projection(restored) != projection:
        raise ValueError('REPLAY33_RESTART_PROJECTION')
    equity = book.equity()
    start = book.policy.initial_cash
    all_fees = sum((fill.fee for fill in book.fills), D(0))
    rounds = list(map(asdict, book.closed_rounds))
    if book.cash != start + sum((fill.gross for fill in book.fills), D(0)) - all_fees:
        raise ValueError('REPLAY33_CASH_RECONCILIATION')
    return _wire(dict(
        policy=policy, scope='OPENED_JM2605_43_DAY_GIVEN_15M_ACTUAL_VOLUME_LONG_ONLY',
        market_sha256=prepared[1], inputs_sha256=action_hash, run_id=run_id, run_label=run_label,
        summary=dict(trading_days=len(replayed.calendar), physical_minutes=len(replayed.minutes),
                     eligible_golden_crosses=35, input_actions=len(given),
                     given_open_long=sum(action == 'OPEN_LONG' for action in given.values()),
                     queued=sum(row['result'] == 'RESEARCH_OPEN_QUEUED' for row in replayed.candidates),
                     request_outcomes=Counter(row['result'] for row in replayed.candidates if row['input_action'] == 'OPEN_LONG'),
                     opening_fills=sum(fill.action == 'OPEN' for fill in book.fills), fills=len(book.fills),
                     opening_order_terminal_statuses=Counter(value[-1]['status'] for value in events.values() if value),
                     closed_rounds=len(rounds), closed_round_net=sum((row['gross'] - row['fees'] for row in rounds), D(0)),
                     fees=all_fees, initial_equity=start, final_cash=book.cash, final_equity=equity,
                     final_equity_change=equity-start, return_on_initial_equity=(equity-start)/start,
                     max_drawdown=replayed.max_drawdown, max_drawdown_ratio=replayed.max_drawdown_ratio,
                     terminal_quantity=replayed.state.quantity, terminal_pending_open=bool(book.pending_opens),
                     terminal_pending_exit=bool(book.pending_exits)),
        candidates=replayed.candidates, fills=list(map(asdict, book.fills)), rounds=rounds,
        opening_order_events=events, handover_predecessors=replayed.handover_predecessors,
        account=projection, account_tape_sha256=payload_hash(commands),
        restart_reconciled=True, study_only=True, independent_score=None, autonomous_entries=0,
    ))
