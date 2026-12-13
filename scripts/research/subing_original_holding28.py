"""Replay review 12 only on the already opened physical JM2605 training archive."""

from dataclasses import asdict, replace
from datetime import timedelta
from decimal import Decimal as D
from hashlib import sha256
import json
from pathlib import Path

from app.market_data.research_inputs import _wire, payload_hash
from guiyi_quant import subing_original_holding28 as rule
from guiyi_quant import subing_original_risk27 as p9
from guiyi_quant.subing_original.account import OpenRequest, SubmitExit, SubmitOpenings
from guiyi_quant.subing_original.decision import DecisionFrame, apply_account_protection
from guiyi_quant.subing_original.entry import EntryIntent
from scripts.research import subing_original_holding27 as prior
from scripts.research import subing_original_long24 as longs
from scripts.research import subing_original_structure28 as structure

old, ledger = prior.old, prior.ledger
CONTRACT = old.CONTRACT
JAN15 = old.DT('2026-01-15T11:30:00+08:00')
SCOPE = 'OPENED_JM2605_REVIEW12_HOLDING_RESEARCH_ONLY'
CROSS_CHARTS = (
    ('S8', '15m', old.DT('2025-12-08T21:15:00+08:00'), '30m', old.DT('2025-12-09T09:30:00+08:00')),
    ('S9', '60m', old.DT('2026-01-19T22:00:00+08:00'), '60m', old.DT('2026-01-21T22:00:00+08:00')),
)
B15_START = old.DT('2026-01-23T09:15:00+08:00')
B15_TRIGGER = old.DT('2026-01-23T10:45:00+08:00')


class Study(prior.Study):
    def __init__(self, data, scenario, lane):
        super().__init__(data, scenario)
        run = f'holding28:{lane}:{scenario.frequency}:{scenario.entry_at.isoformat()}'
        self.engine.account = p9.Account(run, self.account.policy, calendar=self.calendar)

    def _evaluate(self, minute):
        cursor, engine = self.cursor, self.engine
        bar = minute.execution.bar
        at, frequency = bar.bar_end, engine.frequency
        previous_at = self.predecessors[frequency].get(at)
        if at not in self.factors[frequency] or at <= cursor.basis[3]:
            return
        if previous_at is None or previous_at >= at or previous_at not in self.index or at not in engine.clock.management_ends:
            raise ValueError('HOLDING28_ACTIVE_MANAGEMENT_PREFIX')
        bucket = cursor.first_upper
        if bucket is not None and at < bucket.end:
            if self.account.expects_management_close(CONTRACT):
                raise ValueError('HOLDING28_STRADDLING_PERIOD_IN_P9')
            return
        if bucket is not None and (at != bucket.end or previous_at != bucket.previous_end):
            raise ValueError('HOLDING28_FIRST_UPPER_ENDPOINT')
        candles = self.factors[frequency]
        box = self.box if self.box is not None and self.box.frequency == frequency else None
        frame = old.previous._frame(cursor, box, minute, self.index[previous_at], candles[at], candles[previous_at])
        if self.account.expects_management_close(CONTRACT):
            self.account.apply(p9.ManagementClose(cursor.basis[0], CONTRACT, frequency, at,
                                                 frame.bar.confirmed_at, frame.bar.close,
                                                 payload_hash((self.sources[frequency + '.json'], candles[at],
                                                               bar.source_identity))))
        native = self.account.pending_exits.get(CONTRACT)
        held = engine.state.exit_state
        if native is not None and native != held.pending:
            decision = apply_account_protection(engine.state, native)
            # An account-native order owns the same remaining quantity and must
            # be installed before reviewing other actions at this same close.
            engine.state = decision
            engine.position = replace(engine.position, decision=decision)
            cursor = old.previous._account_clear(cursor, engine.position)
            self._checkpoint('p9_exit_pending')
            step = rule.long22.ShortStep(cursor, 'EXIT_PENDING', native.reasons, native)
        else:
            geometry = old.previous._gold(frame, candles[at], candles[previous_at])
            adverse = geometry if rule.cross_point(
                (geometry.previous_dif, geometry.previous_dea), geometry.dif, geometry.dea).cross == 'GOLDEN' else None
            step = rule.advance_short(cursor, frame, adverse_macd=adverse)
            cursor = step.state
            if rule.S5_SECOND in step.reasons:
                self._checkpoint('s5_second_pending')
            if rule.S5_THIRD in step.reasons:
                self._checkpoint('s5_third_pending')
            if step.status == 'EXIT_INTENT':
                self.account.apply(SubmitExit(step.exit))
                self._checkpoint('technical_exit_pending')
        if bucket is not None:
            if at != bucket.end or not self.transfers:
                raise ValueError('HOLDING28_FIRST_UPPER_ENDPOINT')
            self.transfers[-1]['observed'] = at
        if step.status == 'WAIT_EVIDENCE' and cursor.unresolved_high_protection:
            self._checkpoint('unresolved_high')
        owned = self.account.positions[CONTRACT]
        self.trace.append(dict(at=at, period=frequency, close=frame.bar.close, previous_high=frame.bar.previous_high,
                               ema21=frame.bar.ema21, position_id=owned.position_id, quantity=owned.quantity,
                               status=step.status, reasons=step.reasons, exit=asdict(step.exit) if step.exit else None,
                               unresolved_high=cursor.unresolved_high_protection,
                               unresolved_reductions=tuple(asdict(review) for review in cursor.unresolved_structure),
                               safe_run=cursor.safe_handover_run))
        transferred = self._transfer(cursor, frame, minute)
        cursor = rule._promote(transferred) if transferred.basis != cursor.basis else cursor
        self.cursor = cursor
        engine.position, engine.state = cursor.position, cursor.position.decision
        if (engine.state.quantity != owned.quantity or engine.state.exit_state.position_id != owned.position_id
                or engine.state.exit_state.pending != self.account.pending_exits.get(CONTRACT)):
            raise ValueError('HOLDING28_ACCOUNT_RECONCILIATION')

    def step(self, minute):
        if self.finish is not None:
            raise ValueError('HOLDING28_STEP_AFTER_TERMINAL')
        engine = self.engine
        bar = minute.execution.bar
        at, day = bar.bar_end, bar.trading_day
        self.count += 1
        self.last_at = at
        if engine.clock.trading_day != day:
            engine.clock = self.clocks[day][engine.frequency]
            engine.minutes = {}
        n = len(self.account.fills)
        engine.apply_minute(minute)
        if at == self.scenario.entry_at:
            frequency = self.scenario.frequency
            row = self.factors[frequency][at]
            if D(row['close']) != bar.close or row['trading_day'] != str(day):
                raise ValueError('HOLDING28_P6_SOURCE_IDENTITY')
            basis = p9.Basis(CONTRACT, 'SHORT', frequency, at, D(str(row['ema'])), self.sources[frequency + '.json'])
            self.plan = self.account.estimate(basis)
            if self.plan.status != 'P6_RISK_ESTIMATED':
                self.finish = 'GIVEN_ENTRY_EVIDENCE_INSUFFICIENT'
                return
            self.request = old._given_open(engine, minute, basis, self.plan)
            if engine.state.pending_entry:
                self._checkpoint('opening_pending')
        for fill in self.account.fills[n:]:
            if fill.action == 'OPEN':
                self.cursor = rule.start_short(engine.position, fill)
            else:
                self.cursor = rule.apply_short_fill(self.cursor, fill)
        if self.cursor is not None:
            if self.cursor.position.decision != engine.state:
                self.cursor = old.previous._account_clear(self.cursor, engine.position)
                self._checkpoint('account_clear_pending')
            if engine.state.quantity:
                self._evaluate(minute)
            elif not self.account.pending_exits and not self.account.pending_opens:
                self.finish = 'FLAT_AFTER_EXECUTION'
        elif self.request is not None and not self.account.pending_opens:
            self.finish = 'GIVEN_ENTRY_NOT_FILLED'


def _short(data, scenario, lane):
    study = Study(data, scenario, lane)
    study.run()
    old._reconciled(study)
    state, commands = study.snapshot(), prior._commands(study.account)
    checks = {}
    for name, count in study.checkpoints.items():
        partial = Study(data, scenario, lane)
        partial.run(study.minutes[:count])
        prefix = prior._commands(partial.account)
        restored = ledger.restore(partial.account.run_id, partial.account.policy, prefix, calendar=partial.calendar)
        if prefix != commands[:len(prefix)] or ledger.projection(restored) != ledger.projection(partial.account):
            raise ValueError('HOLDING28_PREFIX_RECONCILIATION')
        partial.engine.account = restored
        if partial.finish is None:
            partial.run(study.minutes[count:])
        if partial.snapshot() != state or prior._commands(restored) != commands:
            raise ValueError('HOLDING28_RESTART_RECONCILIATION')
        checks[name] = count
    return dict(**state, restart_checks=checks, tape_sha256=payload_hash(commands))


class GivenLong(longs.Replay):
    """One known three-bar gap on the training tape, with a post hoc given opening."""
    def __init__(self, prepared):
        super().__init__(prepared)
        self.account = p9.Account('holding28-given-long-b15', self.account.policy, calendar=self.calendar)
        self.inputs = {B15_START: None}
        self.minute_index = {minute.execution.bar.bar_end: minute for minute in self.minutes}
        self.minutes = tuple(minute for minute in self.minutes
                             if minute.execution.bar.trading_day == B15_START.date())

    def _entry(self, minute, at):
        current = self.market[at]['15m'][1]
        source = payload_hash((current, minute.execution.bar.source_identity))
        basis = p9.Basis(CONTRACT, 'LONG', '15m', at, D(str(current['ema'])), source)
        plan = self.account.estimate(basis)
        if (plan.status != 'P6_RISK_ESTIMATED' or plan.target_lots != 4
                or D(current['close']) != minute.execution.bar.close):
            raise ValueError('HOLDING28_B15_GIVEN_OPENING_PREMISE')
        stamp = minute.received_at + old.TICK
        identity = f'{self.account.run_id}:GIVEN:{at.isoformat()}'
        request = OpenRequest(identity, 'jm', CONTRACT, 'LONG', plan.target_lots, stamp, plan.formula_price,
                              source, protective_stop=True)
        self.account.apply(basis)
        self.account.apply(SubmitOpenings(stamp, (request,)))
        self.state = replace(self.state, as_of=stamp,
                             pending_entry=EntryIntent(identity, 'jm', CONTRACT, 'LONG', stamp, '15m', at,
                                                       minute.execution.bar.trading_day))

    def _manage(self, minute, frequency, at):
        if frequency != '15m' or (frequency, at) not in self.verified:
            raise ValueError('HOLDING28_B15_ACTIVE_CLOCK')
        previous, current = self.market[at][frequency]
        stamp = minute.received_at + old.TICK
        observation = longs.training.blind.technical_observation(
            tuple({**row, 'ema21': row['ema']} for row in (previous, current)), frequency, stamp,
        )
        if at != observation.bar_end or observation.close != minute.execution.bar.close:
            raise ValueError('HOLDING28_B15_MANAGEMENT_PRICE')
        position = self.account.positions[CONTRACT]
        source = payload_hash((frequency, current, minute.execution.bar.source_identity))
        self.account.apply(p9.ManagementClose(position.position_id, CONTRACT, frequency, at, stamp,
                                              observation.close, source))
        pending = self.account.pending_exits.get(CONTRACT)
        if pending is not None and self.state.exit_state.pending != pending:
            self.state = apply_account_protection(self.state, pending)
            return
        cross = rule.cross_point((previous['dif'], previous['dea']), current['dif'], current['dea'])
        adverse = rule.GoldenCross(CONTRACT, frequency, at, stamp, observation.previous_bar_end,
                                   previous['dif'], previous['dea'], current['dif'], current['dea'], source
                                   ) if cross.cross == 'DEATH' else None
        prior_at = self.minute_index[observation.previous_bar_end].received_at + old.TICK
        decision = rule.advance_jm_research(
            self.state, DecisionFrame(stamp, exit=observation),
            previous_close=D(previous['close']), structure_point=self.structures[frequency, at],
            adverse_macd=adverse, previous_confirmed_at=prior_at,
        ).decision
        if decision.status == 'EXIT_INTENT':
            self.account.apply(SubmitExit(decision.exit))
        self.state = decision.state
        self.management.append(dict(at=at, close=observation.close, previous_low=observation.previous_low,
                                    ema21=observation.ema21, quantity=self.state.quantity,
                                    **longs.training.blind.decision_view(decision)))

    def _restart(self, at):
        commands = prior._commands(self.account)
        restored = ledger.restore(self.account.run_id, self.account.policy, commands, calendar=self.calendar)
        if ledger.projection(restored) != ledger.projection(self.account):
            raise ValueError('HOLDING28_LONG_RESTORE_PREFIX')
        self.account = restored


def _long():
    prepared = longs._prepared()
    stop = B15_TRIGGER + timedelta(minutes=1)
    run = GivenLong(prepared).drive(through=stop)
    fills = prior.prior._fills(run.account)
    if (run.state.quantity != 0 or run.account.pending_exits or run.account.pending_opens
            or [(fill['action'], fill['quantity']) for fill in fills] != [('OPEN', 4), ('REDUCE', 1), ('CLEAR', 3)]
            or fills[-1]['at'] != stop or rule.B15_CLEAR not in run.management[-1]['reasons']):
        raise ValueError(f'HOLDING28_B15_CHAIN {fills}')
    clone = GivenLong(prepared).drive(through=B15_TRIGGER)
    clone._restart(B15_TRIGGER)
    clone.minutes = tuple(minute for minute in clone.minutes if minute.execution.bar.bar_end > B15_TRIGGER)
    clone.drive(through=stop)
    if (prior._commands(clone.account) != prior._commands(run.account) or clone.state != run.state
            or clone.management != run.management or ledger.projection(clone.account) != ledger.projection(run.account)):
        raise ValueError('HOLDING28_B15_RESTART_SUFFIX')
    return dict(given_long=True, post_hoc_origin=True, entry_at=B15_START, management=run.management, fills=fills,
                market_sha256=prepared[1], tape_sha256=payload_hash(prior._commands(run.account)),
                restart_at=B15_TRIGGER, terminal_quantity=run.state.quantity)


def cross_cards():
    """Local HTML calibration cards from two isolated golden crosses, with simulated holding context."""
    data, points = old.previous._load()
    cards = []
    for code, entry_frequency, origin, active, at in CROSS_CHARTS:
        scenario = old.Scenario(entry_frequency, origin, points[entry_frequency][origin].box_break, ())
        path = _short(data, scenario, code)
        management, = [row for row in path['management'] if old.DT(row['at']) == at and row['period'] == active]
        if (rule.FAR_UNKNOWN not in management['reasons']
                or management['exit']['reasons'] != [rule.short27.A20]
                or management['exit']['quantity'] != 1 or management['quantity'] < 2):
            raise ValueError('HOLDING28_CROSS_ISOLATION')
        book = [fill for fill in path['fills'] if old.DT(fill['at']) < at]
        if (book[0]['action'] != 'OPEN'
                or book[0]['quantity'] - sum(fill['quantity'] for fill in book[1:]) != management['quantity']):
            raise ValueError('HOLDING28_CROSS_GIVEN_CONTEXT')
        cards.append(structure.cross_card(code, data, origin, management, book, path['transfers']))
    return tuple(cards)


def replay(answers=None):
    if answers is None:
        from scripts.research import subing_original_owner28 as owner
        reviewed = owner.report()
        if reviewed['sources']['12'] != rule.OWNER_SHA:
            raise ValueError('HOLDING28_OWNER_IDENTITY')
        answers = reviewed['answers']
    if answers['S5'] != '再减 1 留 2，第三次全清' or not answers['B15'].startswith('三根也全清'):
        raise ValueError('HOLDING28_OWNER_SOURCE')
    data, points = old.previous._load()
    shapes, box = structure.replay(data, points, answers)
    scenarios = [
        ('S5_original_given_box', old.Scenario('30m', JAN15, points['30m'][JAN15].box_break, ())),
        ('S5_without_other_box', old.Scenario('30m', JAN15, None, ())),
        ('S6_confirmed_box', old.Scenario('30m', box.bar_end, box, ('S6_APPROVED_EXACT_BOX',))),
        ('S4_old_pullback', old.Scenario('30m', prior.S4_ORIGIN, None, ())),
    ]
    paths = {lane: _short(data, scenario, lane) for lane, scenario in scenarios}
    return _wire(dict(scope=SCOPE, shape_replay=shapes, shorts=paths, long_b15=_long(),
                      market_sha256=data[-1], autonomous_entries=0, independent_score=None,
                      code_sha256={Path(f).name: sha256(Path(f).read_bytes()).hexdigest()
                                   for f in (__file__, rule.__file__, structure.__file__)},
                      h6='MISSING_CONFIRMED_FAR_ADVERSE_CROSS_AND_EXECUTION'))


if __name__ == '__main__':
    print(json.dumps(replay(), ensure_ascii=False, sort_keys=True, allow_nan=False))
