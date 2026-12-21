"""Replay the opened 43-day JM2605 long study with the confirmed P6/P7 and entry vetoes."""

from collections import Counter
from dataclasses import asdict, replace
from datetime import datetime, timedelta
from decimal import Decimal as D
from hashlib import sha256
import json
from pathlib import Path

from app.market_data.research_inputs import _wire, payload_hash
from guiyi_quant import subing_original_holding22 as holding
from guiyi_quant import subing_original_learned_entry as learned
from guiyi_quant import subing_original_risk22 as discipline
from guiyi_quant import subing_original_risk23 as p7
from guiyi_quant import subing_original_risk24 as p6
from guiyi_quant.subing_original.account import MinuteBatch, OpenRequest, SubmitExit, SubmitOpenings
from guiyi_quant.subing_original.decision import DecisionFrame, DecisionState, apply_account_protection, apply_entry_cancellation
from guiyi_quant.subing_original.entry import EntryIntent
from guiyi_quant.subing_original_discipline import SessionProof
from scripts.research import subing_original_entry22 as screening
from scripts.research import subing_original_risk17 as baseline
from scripts.research import subing_original_risk22 as confirmations
from scripts.research import subing_original_risk24 as ledger
from scripts.research import subing_original_training_chain as training


POLICY = 'OPENED_CONDITIONAL_FROZEN_ENTRY_WITH_P6_P7_A16_J2_V1'
RUN = 'jm2605-conditional-long24'
DT = datetime.fromisoformat
TICK = timedelta(microseconds=1)
CONTRACT = 'JM2605'
SCOPE = ('2025-12-05', '2026-02-05')


def _prepared():
    old, _, commands = baseline._loads()
    model, rows, since, hashes = training.load_inputs()
    by_day, good_days, sessions = training._scope(rows, since, training.THROUGH, old['minute_days'])
    if (str(since), str(training.THROUGH)) != SCOPE or set(by_day) != good_days or len(by_day) != 43:
        raise ValueError('LONG24_MARKET_SCOPE')
    minutes = tuple(row for command in commands if isinstance(command, MinuteBatch) for row in command.rows)
    if len(minutes) != 14715:
        raise ValueError('LONG24_MINUTE_SCOPE')
    market, signals, structures = training._decision_rows(rows, since, hashes)
    verified = training._validate_overlapping_bars(market, minutes, sessions)
    old_rows = {DT(row['bar_end']): row for row in old['candidates']}
    selective, proof = screening._sample('training', signals.keys())
    if (signals.keys() != selective.keys() or selective.keys() != old_rows.keys() or len(selective) != 35
            or proof['market_sha256'] != hashes):
        raise ValueError('LONG24_SIGNAL_SCOPE')
    inputs = {}
    for at, (facts, upper, prefix, evidence) in selective.items():
        forecast = learned.evaluate_learned_entry(model, facts, as_of=at)
        if (_wire(asdict(forecast)) != old_rows[at]['signal']
                or facts.cross.bar_end != at or any(point.bar.confirmed_at >= at for point in upper)):
            raise ValueError('LONG24_FROZEN_FIT_OR_CLOCK_DRIFT')
        screen = screening._checks(facts, upper, {'actual': facts.actual_volume})['actual']
        if screen['intent'] is not None or screen['counterfactual'] or forecast.intent is not None:
            raise ValueError('LONG24_INPUT_ACTION_OR_COUNTERFACTUAL')
        inputs[at] = (facts, forecast, screen, prefix, evidence)
    calendar = tuple(p6.InstrumentDay(CONTRACT, tuple(
        SessionProof(day, window.start, window.end, windows[0].start - TICK, by_day[day]['source_sha256'])
        for window in windows)) for day, windows in sorted(sessions.items()))
    return old, hashes, minutes, market, structures, verified, calendar, inputs


def _conditional_gate(forecast, screen):
    if screen['status'] == 'DO_NOT_OPEN':
        return 'A16_OR_J2_BLOCKED'
    if forecast.status != 'OPEN':
        return 'FROZEN_ENTRY_' + forecast.status
    if any(reason in ('LOCAL_EMA21_SLOPE_UNPROVEN', 'A16_STRICT_PRIOR_30M_AND_60M_SLOPES_UNPROVEN',
                      'VOLUME_COMPARISON_UNPROVEN') for reason in screen['reasons']):
        return 'HARD_SCREEN_EVIDENCE_MISSING'
    return 'CONDITIONAL_ENTRY'


class Replay:
    def __init__(self, inputs, *, restore_checks=()):
        old, _, self.minutes, self.market, self.structures, self.verified, self.calendar, self.inputs = inputs
        self.sessions = {item.sessions[0].trading_day: item.sessions for item in self.calendar}
        self.account = p6.Account(RUN, baseline.sizing._policy(old), calendar=self.calendar)
        self.state = DecisionState('jm', CONTRACT)
        self.candidates = []
        self.management = []
        self.checkpoints = {}
        self.pauses = []
        self.restarts = []
        self.restore_checks = frozenset(restore_checks)

    def _minute(self, minute):
        book, state = self.account, self.state
        fills, orders = len(book.fills), len(book.order_events)
        paused = dict(book.risk.halted_products)
        book.apply(MinuteBatch((minute,)))
        for product, day in book.risk.halted_products:
            if product not in paused:
                settled = book.closed_rounds[-1]
                if settled.trading_day != day or settled.closed_at != minute.received_at:
                    raise ValueError('LONG24_PAUSE_WITHOUT_CURRENT_CLOSURE')
                self.pauses.append(dict(product=product, day=day, at=settled.closed_at,
                                        round_id=settled.round_id, net=settled.gross-settled.fees))
        for event in book.order_events[orders:]:
            if (state.pending_entry and event.decision_id == state.pending_entry.decision_id
                    and event.status in ('REJECTED', 'CANCELLED', 'EXPIRED')):
                state = apply_entry_cancellation(state, event)
        for fill in book.fills[fills:]:
            state = holding.apply_jm_research_fill(state, fill)
        pending = book.pending_exits.get(CONTRACT)
        if pending is not None and (state.exit_state is None or state.exit_state.pending != pending):
            state = apply_account_protection(state, pending)
        owned = book.positions.get(CONTRACT)
        if (state.quantity != (owned.quantity if owned else 0)
                or (state.exit_state.pending if state.exit_state else None) != pending
                or (state.pending_entry.decision_id if state.pending_entry else None)
                != (book.pending_opens[CONTRACT].decision_id if CONTRACT in book.pending_opens else None)):
            raise ValueError('LONG24_STRATEGY_ACCOUNT_RECONCILIATION')
        self.state = state

    def _manage(self, minute, frequency, at):
        if (frequency, at) not in self.verified:
            raise ValueError('LONG24_MANAGEMENT_PREFIX')
        pair = self.market[at][frequency]
        previous, current = pair
        bar = training.blind.technical_observation(tuple({**row, 'ema21': row['ema']} for row in pair),
                                                  frequency, minute.received_at + TICK)
        if bar.bar_end != at or bar.close != minute.execution.bar.close:
            raise ValueError('LONG24_CURRENT_MARK_IDENTITY')
        options = dict(previous_close=D(previous['close']), structure_point=self.structures[frequency, at])
        gross = mark = None
        if frequency == '30m':
            options['active_bar_started_at'] = max(training.end(previous), minute.execution.bar.session_open_at)
            if CONTRACT not in self.account.unproven_marks:
                gross = sum((bar.close - lot.price) * lot.quantity * minute.execution.facts.multiplier
                            for lot in self.account.positions[CONTRACT].lots)
                mark = minute.received_at
        frame = DecisionFrame(bar.confirmed_at, exit=bar, gross_floating=gross, mark_at=mark)
        decision = holding.advance_jm_research(self.state, frame, **options).decision
        if decision.status == 'EXIT_INTENT':
            self.account.apply(SubmitExit(decision.exit))
        self.state = decision.state
        self.management.append(dict(at=at, frequency=frequency, position_quantity=decision.state.quantity,
                                    **training.blind.decision_view(decision)))

    def _recover(self, at, day, evidence):
        book = self.account
        stopped = dict(book.risk.halted_products).get('jm')
        if stopped is None or day <= stopped:
            return False
        sessions = self.sessions[day]
        session, = [s for s in sessions if s.start < at <= s.end]
        completion = discipline.Completion(CONTRACT, '15m', at, at, session)
        opportunity = discipline.Opportunity(CONTRACT, day, at, at, evidence, True, completion)
        book.apply(p7.ReviewOpportunity(opportunity))
        return 'jm' not in dict(book.risk.halted_products)

    def _entry(self, minute, at):
        book, state = self.account, self.state
        facts, forecast, screen, prefix, evidence = self.inputs[at]
        day = minute.execution.bar.trading_day
        market = self.market[at]['15m'][1]
        if ((facts.cross.contract, facts.cross.bar_end, facts.trading_day, facts.cross.close)
                != (CONTRACT, at, str(day), minute.execution.bar.close) or (book.last_at, book.day) != (at, day)
                or (D(market['close']), str(market['trading_day'])) != (facts.cross.close, str(day))):
            raise ValueError('LONG24_SAME_CLOCK_ENTRY')
        gate = _conditional_gate(forecast, screen)
        settled = book.closed_rounds[-1] if book.closed_rounds else None
        closed_on_clock = settled is not None and settled.contract == CONTRACT and settled.closed_at == minute.received_at
        row = dict(at=at, day=day, physical_contract=CONTRACT, screen=screen,
                   strict_latest=dict(status=screen['status'], reasons=screen['reasons'], order=None),
                   frozen_actual=asdict(forecast), volume_ratio=facts.cross.volume_ratio,
                   prefix_sha256=prefix, upper=evidence, historical_fit_used=True,
                   quantity=state.quantity, previous_risk_pause=dict(book.risk.halted_products).get('jm'),
                   result=gate, recovery_rechecked=False, closed_round_on_clock=closed_on_clock)
        self.candidates.append(row)
        if gate != 'CONDITIONAL_ENTRY':
            return
        if state.quantity or state.pending_entry or book.pending_exits:
            row['result'] = 'EXISTING_POSITION_OR_EXIT_OBLIGATION'
            return
        if closed_on_clock:
            row['result'] = 'SAME_CLOCK_REENTRY_UNCONFIRMED'
            return
        if state.as_of is not None and state.as_of >= at + TICK:
            row['result'] = 'SAME_CLOCK_OWNED_ACCOUNT_EVENT'
            return
        basis = p6.Basis(CONTRACT, 'LONG', '15m', at, D(str(market['ema'])), prefix)
        plan = book.estimate(basis)
        row['p6'] = asdict(plan)
        if plan.status != 'P6_RISK_ESTIMATED':
            row['result'] = plan.status
            return
        row['recovery_rechecked'] = self._recover(at, day, prefix)
        if 'jm' in dict(book.risk.halted_products):
            row['result'] = p7.STREAK
            return
        stamp = at + TICK
        identity = f'{book.run_id}:CONDITIONAL:{at.isoformat()}'
        request = OpenRequest(identity, 'jm', CONTRACT, 'LONG', plan.target_lots, stamp, plan.formula_price,
                              prefix, protective_stop=True)
        book.apply(basis)
        book.apply(SubmitOpenings(stamp, (request,)))
        row['request_id'] = identity
        if book.pending_opens.get(CONTRACT) == request:
            row['result'] = 'RESEARCH_OPEN_QUEUED'
            intent = EntryIntent(identity, 'jm', CONTRACT, 'LONG', stamp, '15m', at, day)
            self.state = replace(state, pending_entry=intent, as_of=stamp)
        else:
            row['result'] = book.order_events[-1].reason

    def _restart(self, at):
        book = self.account
        current = ledger.projection(book)
        restored = ledger.restore(book.run_id, book.policy, (ledger.record(cmd) for cmd in book.tape),
                                  calendar=self.calendar)
        if ledger.projection(restored) != current:
            raise ValueError('LONG24_ACCOUNT_RESTART')
        self.account = restored
        self.restarts.append(dict(at=at, projection=payload_hash(current)))

    def drive(self, *, through=None):
        for minute in self.minutes:
            at = minute.execution.bar.bar_end
            if through is not None and at > through:
                break
            self._minute(minute)
            active = self.state.period.active_frequency if self.state.period else None
            if active in self.market.get(at, {}):
                self._manage(minute, active, at)
            if at in self.inputs:
                self._entry(minute, at)
            if self.account.pending_opens:
                self.checkpoints.setdefault('open_pending', at)
            if self.account.pending_exits:
                self.checkpoints.setdefault('exit_pending', at)
            if self.account.risk.halted_products:
                self.checkpoints.setdefault('product_paused', at)
            if at in self.restore_checks:
                self._restart(at)
        return self


def replay(*, verify_restart=True):
    inputs = _prepared()
    old, hashes, minutes, *_, signals = inputs
    run = Replay(inputs).drive()
    if len(run.candidates) != len(signals) or run.account.last_at != minutes[-1].execution.bar.bar_end:
        raise ValueError('LONG24_INCOMPLETE_REPLAY')
    book = run.account
    account = ledger.projection(book)
    checkpoints = tuple(sorted(set(run.checkpoints.values())))
    restarts = []
    if verify_restart:
        restarted = Replay(inputs, restore_checks=checkpoints).drive()
        if (ledger.projection(restarted.account) != account or restarted.state != run.state
                or restarted.candidates != run.candidates or restarted.management != run.management
                or restarted.pauses != run.pauses or len(restarted.restarts) != len(checkpoints)):
            raise ValueError('LONG24_RESTART_TRACE_DRIFT')
        restarts = restarted.restarts
    raw_fills = [asdict(f) for f in book.fills]
    reasons = {r['request_id']: [asdict(e) for e in book.order_events if e.decision_id == r['request_id']]
               for r in run.candidates if 'request_id' in r}
    if (book.cash != book.policy.initial_cash + sum((f.gross - f.fee for f in book.fills), D(0))
            or {f.decision_id for f in book.fills if f.action == 'OPEN'} - reasons.keys()):
        raise ValueError('LONG24_CASH_OR_ORDER_IDENTITY')
    return _wire(dict(policy=POLICY, run=RUN, window=SCOPE, market_sources=hashes,
                      signed_answers=dict(a22=screening.rules.ANSWER_SHA256, followup=screening._clarification(),
                                          p6_p7=confirmations._answer_sources()),
                      code_sha256={Path(path).name: sha256(Path(path).read_bytes()).hexdigest()
                                   for path in (__file__, p6.__file__, ledger.__file__, holding.__file__,
                                                screening.__file__, screening.rules.__file__)}, minutes=len(minutes),
                      old=dict(archive=baseline.sizing.PINNED['report.json'], fills=len(old['fills']),
                               closed_rounds=sum(t['status'] == 'CLOSED' for t in training.trade_chains(old['fills'])),
                               account_sha256=old['account_projection_sha256'], signal_counts=old['signal_counts']),
                      strict_latest=dict(entries=0, statuses=Counter(r['strict_latest']['status'] for r in run.candidates),
                                         independent_score=None),
                      conditional=dict(counts=Counter(r['result'] for r in run.candidates), signals=run.candidates,
                                       order_receipts=reasons, management=run.management, account=account,
                                       fills=raw_fills, trades=training.trade_chains(raw_fills),
                                       p7_pauses=run.pauses, checkpoints=run.checkpoints, restarts=restarts,
                                       terminal_open_receipts=Counter(events[-1]['status'] for events in reasons.values()),
                                       recoveries_from='CURRENT_ACTUAL_VOLUME_FROZEN_CLASSIFIER_WITH_LATEST_VETOES'),
                      automatic_protection_scope='RESEARCH_COMPLETED_PHYSICAL_1M_CLOSE_TOUCH',
                      independent_score=None))


if __name__ == '__main__':
    print(json.dumps(replay(), ensure_ascii=False, allow_nan=False, sort_keys=True))
