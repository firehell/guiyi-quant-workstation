"""Causal short-only replay on the opened Batch 33 JM2605 training tape."""

from collections import Counter
from dataclasses import asdict, replace
from datetime import datetime
from decimal import Decimal as D
from hashlib import sha256
import json
from pathlib import Path

from app.market_data.research_inputs import _wire, payload_hash
from guiyi_quant import subing_original_holding31 as holding
from guiyi_quant import subing_original_risk22 as discipline
from guiyi_quant import subing_original_risk23 as risk
from guiyi_quant import subing_original_risk29 as timing
from guiyi_quant.subing_original.account import OpenRequest, SubmitExit, SubmitOpenings
from guiyi_quant.subing_original.decision import apply_account_protection
from guiyi_quant.subing_original.entry import EntryIntent
from scripts.research import subing_original_center33 as center
from scripts.research import subing_original_combined33 as admissions
from scripts.research import subing_original_holding28 as archive
from scripts.research import subing_original_replay33 as prior
from scripts.research import subing_original_risk27 as ledger
from scripts.research.subing_original_risk31 import OpeningRangeReplay


POLICY = 'subing_original_replay34_short_from_33_p17_confirmed_recovery_v2'
CONTRACT, TICK = ledger.CONTRACT, ledger.TICK
SHORT_RULE = archive.rule
p9 = ledger.account
OUTPUT = Path(__file__).resolve().parents[2] / 'output/subing-original-evidence-34/holding'


class ShortReplay(archive.Study):
    """Run every physical minute through one continuous research account per policy."""

    def __init__(self, data, actions, *, label, opening_range=None):
        self.actions = {row['at']: row for row in actions}
        first = min(data[3]['15m'])
        super().__init__(data, archive.old.Scenario('15m', first, None, ()), label)
        identity = f'{POLICY}:{label}:{payload_hash(actions)}'
        self.engine.account = p9.Account(identity, self.account.policy, calendar=self.calendar)
        self.by_day = {day.sessions[0].trading_day: day.sessions for day in self.calendar}
        self.opening_range = OpeningRangeReplay(data=data) if opening_range is None else opening_range
        if self.opening_range.data is not data:
            raise ValueError('REPLAY34_OPENING_MARKET_IDENTITY')
        self.candidates = []
        self.timing = []
        self.hours = 0
        self.peak = self.account.policy.initial_cash
        self.drawdown = D(0)

    def _open(self, minute, row):
        engine, book = self.engine, self.account
        bar = minute.execution.bar
        at, day = bar.bar_end, bar.trading_day
        record = dict(row, result='NO_SHORT_ADMISSION')
        self.candidates.append(record)
        if row['action'] != 'OPEN_SHORT':
            return
        range_proof = self.opening_range.review(at, side='SHORT', frequency='15m')
        if (range_proof.reason != row['range_reason'] or range_proof.reason != 'P17_RANGE_EXIT_CONFIRMED'
                or range_proof.first_exit_at is None or range_proof.first_exit_at > at):
            raise ValueError('REPLAY34_OPEN_P17_UNPROVEN')
        record['p17_first_exit_at'] = range_proof.first_exit_at
        if engine.state.quantity or book.pending_exits or book.pending_opens:
            record['result'] = 'EXISTING_POSITION_OR_OBLIGATION'
            return
        if book.closed_rounds and book.closed_rounds[-1].closed_at == at:
            record['result'] = 'SAME_CLOCK_REENTRY_UNCONFIRMED'
            return
        market = self.factors['15m'][at]
        clock = engine.clock
        if ((book.last_at, book.day, minute.received_at) != (at, day, at)
                or (bar.physical_contract, market['trading_day'], D(market['close'])) != (
                    CONTRACT, str(day), bar.close)
                or at not in clock.management_ends or tuple(engine.minutes) != clock.minute_ends[:len(engine.minutes)]):
            raise ValueError('REPLAY34_OPEN_CAUSAL_PROOF')
        source = payload_hash((POLICY, row, market, bar.source_identity, asdict(range_proof)))
        stamp = minute.received_at + TICK
        basis = p9.Basis(CONTRACT, 'SHORT', '15m', at, D(str(market['ema'])), source)
        plan = book.estimate(basis)
        record['plan'] = asdict(plan)
        if plan.status != 'P6_RISK_ESTIMATED':
            record['result'] = plan.status
            return
        # The existing P7 evidence requires the actual, independently qualified opportunity.
        if 'jm' in dict(book.risk.halted_products):
            recovery_status = self._recover(at, stamp, day, source)
            record['recovery_rechecked'] = recovery_status == 'P7_REVIEW_RECOVERED'
            if not record['recovery_rechecked']:
                record['result'] = recovery_status
                return
            record['recovery_confirmed_at'] = stamp
        identity = f'{book.run_id}:SIGNAL:{at.isoformat()}'
        request = OpenRequest(identity, 'jm', CONTRACT, 'SHORT', plan.target_lots,
                              stamp, plan.formula_price, source, protective_stop=True)
        book.apply(basis)
        book.apply(SubmitOpenings(stamp, (request,)))
        record['request_id'] = identity
        if book.pending_opens.get(CONTRACT) != request:
            record['result'] = book.order_events[-1].reason
            return
        record['result'] = 'RESEARCH_OPEN_QUEUED'
        engine.opening = request
        engine.anchor = archive.old.previous.rule.short.OpeningDayHigh(
            'jm', CONTRACT, identity, day, at, at,
            max(item.execution.bar.high for item in engine.minutes.values()), clock.session_source_sha256, True,
        )
        engine.state = replace(
            engine.state, as_of=stamp, pending_entry=EntryIntent(identity, 'jm', CONTRACT, 'SHORT', stamp, '15m', at, day),
        )

    def _recover(self, at, confirmed_at, day, source):
        book = self.account
        if day <= dict(book.risk.halted_products)['jm']:
            return risk.STREAK
        session, = [item for item in self.by_day[day] if item.start < at <= item.end]
        # P7's completed-session witness cannot be observed beyond the session end.
        if not at < confirmed_at <= session.end:
            return 'P7_RECOVERY_SESSION_END_UNPROVEN'
        completion = discipline.Completion(CONTRACT, '15m', at, confirmed_at, session)
        opportunity = discipline.Opportunity(CONTRACT, day, at, confirmed_at, source, True, completion)
        book.apply(risk.ReviewOpportunity(opportunity))
        if book.last_command_at != confirmed_at or book.pending_opens or not isinstance(book.tape[-1], risk.ReviewOpportunity):
            raise ValueError('REPLAY34_P7_REVIEW_PRECEDES_SUBMISSION')
        return risk.STREAK if 'jm' in dict(book.risk.halted_products) else 'P7_REVIEW_RECOVERED'

    def _synchronize_clear(self, pending):
        engine = self.engine
        engine.state = apply_account_protection(engine.state, pending)
        engine.position = replace(engine.position, decision=engine.state)
        self.cursor = archive.old.previous._account_clear(self.cursor, engine.position)

    def _time_clear(self, minute, *, managed=False):
        bar, book = minute.execution.bar, self.account
        position = book.positions[CONTRACT]
        period = book.management_period(CONTRACT)
        active = period.active_frequency
        last = self.by_day[bar.trading_day][-1]
        at = bar.bar_end
        gross = sum((lot.price - bar.close) * lot.quantity * minute.execution.facts.multiplier
                    for lot in position.lots)
        reason = None
        if active in ('15m', '30m') and last.start < at <= last.end:
            reason = timing.tail_reason(active, observed_at=at, final_session_open=last.start,
                                        day_close=last.end, remaining_gross=gross)
        elif managed and active == '60m':
            active_session = next(s for s in self.by_day[bar.trading_day] if s.start < at <= s.end)
            if timing.full_hour_after_handover(bar_end=at, session_open=active_session.start,
                                               session_close=active_session.end, handover_at=period.active_since):
                self.hours += 1
                reason = timing.handover_duration_reason(completed_hours=self.hours, remaining_gross=gross)
        pending = book.pending_exits.get(CONTRACT)
        if reason is None or pending is not None and pending.action == 'CLEAR':
            return
        obligation = timing.clear_obligation(position_id=position.position_id, contract=CONTRACT,
                                              quantity=position.quantity, bar_end=at, reason=reason,
                                              evidence_ids=(bar.source_identity, last.source_identity))
        book.apply(SubmitExit(obligation))
        self._synchronize_clear(obligation)
        self.timing.append(dict(at=at, frequency=active, gross=gross, obligation=asdict(obligation)))

    def _manage(self, minute):
        engine, book = self.engine, self.account
        cursor = self.cursor
        at, frequency = minute.execution.bar.bar_end, engine.frequency
        if at not in self.factors[frequency] or at <= cursor.basis[3]:
            return
        previous_at = self.predecessors[frequency].get(at)
        if previous_at not in self.index or previous_at >= at or at not in engine.clock.management_ends:
            raise ValueError('REPLAY34_MANAGING_PREFIX')
        bucket = cursor.first_upper
        if bucket is not None and at < bucket.end:
            if book.expects_management_close(CONTRACT):
                raise ValueError('REPLAY34_HANDOVER_STRADDLE')
            return
        if bucket is not None and (at, previous_at) != (bucket.end, bucket.previous_end):
            raise ValueError('REPLAY34_HANDOVER_FIRST_COMPLETE')
        candles = self.factors[frequency]
        previous, current = candles[previous_at], candles[at]
        source = payload_hash((frequency, current, minute.execution.bar.source_identity))
        frame = archive.old.previous._frame(cursor, None, minute, self.index[previous_at], current, previous)
        bar = frame.bar
        owned = book.positions[CONTRACT]
        if book.expects_management_close(CONTRACT):
            book.apply(p9.ManagementClose(owned.position_id, CONTRACT, frequency, at,
                                          bar.confirmed_at, bar.close, source))
        native = book.pending_exits.get(CONTRACT)
        if native is not None and native != engine.state.exit_state.pending:
            self._synchronize_clear(native)
            step = SHORT_RULE.long22.ShortStep(self.cursor, 'EXIT_PENDING', native.reasons, native)
        else:
            point = archive.old.previous._gold(frame, current, previous)
            cross = SHORT_RULE.cross_point((point.previous_dif, point.previous_dea), point.dif, point.dea)
            step = holding.advance_short(cursor, frame, adverse_macd=point if cross.cross == 'GOLDEN' else None)
            if step.status == 'EXIT_INTENT':
                book.apply(SubmitExit(step.exit))
        if bucket is not None:
            self.transfers[-1]['observed'] = at
        self.trace.append(dict(at=at, period=frequency, close=bar.close, ema21=bar.ema21,
                               previous_high=bar.previous_high, position_id=owned.position_id, quantity=owned.quantity,
                               status=step.status, reasons=step.reasons,
                               exit=asdict(step.exit) if step.exit else None))
        self.cursor = step.state
        engine.position, engine.state = self.cursor.position, self.cursor.position.decision
        self._time_clear(minute, managed=True)
        transferred = self._transfer(self.cursor, frame, minute)
        if transferred.basis != self.cursor.basis:
            self.cursor = SHORT_RULE._promote(transferred)
            self.hours = 0
        engine.position, engine.state = self.cursor.position, self.cursor.position.decision
        if (engine.state.quantity != owned.quantity or engine.state.exit_state.position_id != owned.position_id
                or engine.state.exit_state.pending != book.pending_exits.get(CONTRACT)):
            raise ValueError('REPLAY34_MANAGEMENT_ACCOUNT_RECONCILIATION')

    def step(self, minute):
        engine, book = self.engine, self.account
        bar = minute.execution.bar
        day, at = bar.trading_day, bar.bar_end
        self.count += 1
        if engine.clock.trading_day != day:
            engine.clock = self.clocks[day][engine.frequency]
            engine.minutes = {}
        before = len(book.fills)
        engine.apply_minute(minute)
        for fill in book.fills[before:]:
            self.cursor = (SHORT_RULE.start_short(engine.position, fill) if fill.action == 'OPEN'
                           else holding.apply_short_fill(self.cursor, fill))
        if engine.state.quantity:
            if self.cursor.position.decision != engine.state:
                self.cursor = archive.old.previous._account_clear(self.cursor, engine.position)
            at_manager = at in self.factors[engine.frequency]
            self._manage(minute)
            if not at_manager:
                self._time_clear(minute)
        elif engine.frequency != '15m':
            engine.frequency = '15m'
            engine.clock = self.clocks[day]['15m']
        if at in self.actions:
            self._open(minute, self.actions[at])
        if book.unproven_marks:
            raise ValueError('REPLAY34_UNPROVEN_MARK')
        equity = book.equity()
        self.peak = max(self.peak, equity)
        self.drawdown = max(self.drawdown, self.peak - equity)


def _report(data, actions, label):
    replay = ShortReplay(data, actions, label=label)
    replay.run()
    book = replay.account
    submission_order = {
        request.decision_id: (index, request.confirmed_at)
        for index, command in enumerate(book.tape) if isinstance(command, SubmitOpenings)
        for request in command.requests
    }
    recoveries = {
        command.evidence.bar_end: (index, command.evidence.known_at, command.evidence.completion.observed_at)
        for index, command in enumerate(book.tape) if isinstance(command, risk.ReviewOpportunity)
    }
    for row in replay.candidates:
        if row.get('recovery_rechecked'):
            review_index, known_at, observed_at = recoveries[row['at']]
            submit_index, submit_at = submission_order[row['request_id']]
            if not (review_index < submit_index and row['at'] < known_at == observed_at == submit_at):
                raise ValueError('REPLAY34_P7_REVIEW_SUBMISSION_SEQUENCE')
    commands = tuple(ledger.record(value) for value in book.tape)
    journal = ledger.projection(book)
    restored = ledger.restore(book.run_id, book.policy, commands, calendar=book.calendar)
    selected = {item['request_id']: item for item in replay.candidates if 'request_id' in item}
    for fill in book.fills:
        if fill.action == 'OPEN':
            row = selected.get(fill.decision_id)
            if row is None or row['result'] != 'RESEARCH_OPEN_QUEUED' or fill.fill_at <= row['at'] + TICK:
                raise ValueError('REPLAY34_OPEN_STRICT_BEFORE')
    fees = sum((fill.fee for fill in book.fills), D(0))
    starting = book.policy.initial_cash
    if (ledger.projection(restored) != journal or len(replay.candidates) != len(actions)
            or book.last_at != replay.minutes[-1].received_at
            or book.cash != starting + sum((f.gross for f in book.fills), D(0)) - fees):
        raise ValueError('REPLAY34_RESTART_CASH_OR_COVERAGE')
    return _wire(dict(
        policy=POLICY, market_sha256=data[-1], action_sha256=payload_hash(actions), run_id=book.run_id,
        study_only=True, independent_score=None, restart_reconciled=True,
        candidates=replay.candidates, management=replay.trace, transfers=replay.transfers, time_exits=replay.timing,
        fills=list(map(asdict, book.fills)), rounds=list(map(asdict, book.closed_rounds)),
        account=journal, journal_sha256=payload_hash(commands),
        summary=dict(
            trading_days=len(replay.calendar), physical_minutes=replay.count,
            candidate_actions=Counter(row['action'] for row in actions), requests=len(selected),
            autonomous_entries=sum(f.action == 'OPEN' for f in book.fills), fills=len(book.fills),
            rounds=len(book.closed_rounds), fees=fees, initial_equity=starting, final_cash=book.cash,
            final_equity=book.equity(), max_drawdown=replay.drawdown,
            final_equity_change=book.equity()-starting, terminal_quantity=replay.engine.state.quantity,
            terminal_pending_open=bool(book.pending_opens), terminal_pending_exit=bool(book.pending_exits),
        ),
    ))


def reconcile(report, market, tape):
    """Reprice each short leg at the independent minute close plus directional slippage."""
    summary, fills = report['summary'], report['fills']
    account = report['account']['account']
    valuations = account['valuation_days']
    pending = {event['decision_id']: datetime.fromisoformat(event['at']) for event in account['order_events']
               if event['status'] == 'PENDING' and event['contract'] == CONTRACT}
    if report['market_sha256'] != market['source'] or set(valuations) != set(market['days']):
        raise ValueError('REPLAY34_REFERENCE_SCOPE')
    for item in tape:
        bar, facts = item.execution.bar, item.execution.facts
        terms = market['days'][str(bar.trading_day)]['terms']
        if facts.short_margin_ratio != D(terms['short_margin_ratio']):
            raise ValueError('REPLAY34_SHORT_MARGIN_TERMS')
    tick, multiplier = D(market['tick']), D(market['multiplier'])
    starting = cash = D(summary['initial_equity'])
    costs = slippage = D(0)
    quantity = 0
    entry_price = entry_day = previous_settlement = previous_at = None
    legs, days, ids = [], [], set()
    for day, terms in sorted(market['days'].items()):
        settlement = D(terms['settle'])
        if quantity and previous_settlement != D(terms['prev']):
            raise ValueError('REPLAY34_SETTLEMENT_CARRY_GAP')
        opened = 0
        for fill in (item for item in fills if item['trading_day'] == day):
            action, size = fill['action'], fill['quantity']
            at = datetime.fromisoformat(fill['bar_end'])
            row = market['minutes'][at]
            opening = action == 'OPEN'
            if (fill['side'] != 'SHORT' or fill['contract'] != CONTRACT or row[1] != day
                    or fill['fill_id'] in ids or at != datetime.fromisoformat(fill['fill_at'])
                    or previous_at is not None and at < previous_at
                    or fill['decision_id'] not in pending or pending[fill['decision_id']] >= at
                    or action not in ('OPEN', 'REDUCE', 'CLEAR') or type(size) is not int or size < 1
                    or opening and quantity or not opening and size > quantity):
                raise ValueError('REPLAY34_REFERENCE_FILL_IDENTITY')
            ids.add(fill['fill_id'])
            previous_at = at
            effect = 'OPEN' if opening else 'CLOSE_TODAY' if entry_day == day else 'CLOSE'
            rate_key = {'OPEN': 'open_commission', 'CLOSE': 'close_commission',
                        'CLOSE_TODAY': 'close_commission_today'}[effect]
            price = D(row[5]) + (-tick if opening else tick)
            fee = price * multiplier * size * D(terms['terms'][rate_key])
            gross = D(0) if opening else (entry_price - price) * multiplier * size
            minimum, maximum, cap = terms['quantity']
            if opening:
                opened += size
            if (not minimum <= size <= maximum or cap is not None and opened > cap
                    or effect != fill['fee_kind'].upper() or row[6] <= 0
                    or not D(row[4]) <= price <= D(row[3]) or not D(terms['lower']) <= price <= D(terms['upper'])
                    or opening and D(row[3]) == D(terms['lower']) or not opening and D(row[4]) == D(terms['upper'])
                    or (price, fee, gross) != tuple(D(fill[key]) for key in ('price', 'fee', 'gross'))):
                raise ValueError('REPLAY34_REFERENCE_PRICE_COST_OR_LIMIT')
            legs.append(dict(at=at, size=size, effect=effect, price=price, gross=gross, fee=fee))
            if opening:
                entry_price, entry_day = price, day
            quantity += size if opening else -size
            cash += gross - fee
            costs += fee
            slippage += size * tick * multiplier
        valuation = valuations[day]
        close_row = market['minutes'][datetime.fromisoformat(valuation['at'])]
        close = D(close_row[5])
        close_equity = cash + ((entry_price - close) * multiplier * quantity if quantity else D(0))
        close_margin = max(close, D(terms['prev'])) * multiplier * quantity * D(terms['terms']['short_margin_ratio'])
        if (valuation['valuation_unproven'] or close_row[1] != day
                or (cash, close_equity, close_margin) != tuple(D(valuation[k]) for k in ('cash', 'equity', 'margin'))):
            raise ValueError(f'REPLAY34_REFERENCE_DAILY_VALUATION:{day}')
        settlement_equity = cash + ((entry_price - settlement) * multiplier * quantity if quantity else D(0))
        days.append(dict(day=day, quantity=quantity, close_equity=close_equity, close_margin=close_margin,
                         settlement=settlement, settlement_equity=settlement_equity,
                         settlement_short_margin_status='UNPROVEN' if quantity else 'FLAT'))
        previous_settlement = settlement
    if (len(ids) != len(fills) or quantity != summary['terminal_quantity'] or D(summary['fees']) != costs
            or D(summary['final_cash']) != cash
            or D(summary['final_equity']) != days[-1]['close_equity']):
        raise ValueError('REPLAY34_REFERENCE_TERMINAL')
    return _wire(dict(
        days=days, legs=legs, fees=costs, embedded_slippage=slippage, realized_net=cash-starting,
        gross_at_unslipped_realized_marks=None if quantity else cash-starting+costs+slippage, reconciled=True,
    ))


def run(actions, *, label='candidate', data=None):
    """Replay one decision per opened 15m death cross and reconcile offline."""
    if data is None:
        data = archive.old.previous.archive._archive()
    actions = sorted(actions, key=lambda row: row['at'])
    signals = prior._signal_tape(prior.ledger.longs._prepared())
    if (len(actions) != 36 or {row['at'] for row in actions} != {at for at, side in signals.items() if side == 'DEATH'}
            or any(row['action'] not in ('OPEN_SHORT', 'WAIT_EVIDENCE', 'DO_NOT_OPEN', 'WAIT_OPENING_RANGE')
                   for row in actions)):
        raise ValueError('REPLAY34_TRAINING_SHORT_SIGNAL_MISMATCH')
    output = _report(data, actions, label)
    output['reference'] = dict(run=center.REFERENCE, center_sha256=center.REFERENCE_SHA, plus_sha256=center.NATIVE_SHA)
    output['reconciliation'] = reconcile(output, center.checked_market(), data[0])
    return output


def replay():
    data = archive.old.previous.archive._archive()
    rows, source = admissions.admissions()
    if payload_hash(data[-1]) != source['archive']:
        raise ValueError('REPLAY34_ADMISSION_MARKET_MISMATCH')
    actions = [dict(at=row['at'], action=row['entry33'], range_reason=row['range_reason'])
               for row in rows if row['side'] == 'SHORT']
    return run(actions, label='entry33', data=data)


def store(report):
    body = json.dumps(report, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()
    digest = sha256(body).hexdigest()
    OUTPUT.mkdir(parents=True, exist_ok=True)
    target = OUTPUT / (digest + '.json')
    if not target.exists():
        with target.open('xb') as handle:
            handle.write(body)
    if target.read_bytes() != body:
        raise ValueError('REPLAY34_EVIDENCE_DRIFT')
    return target


if __name__ == '__main__':
    report = replay()
    print(store(report), json.dumps(report['summary'], ensure_ascii=False))
