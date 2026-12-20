"""Apply the reviewed S3, S4, T5 and current-period protections to archived given shorts."""

from dataclasses import asdict, replace
from decimal import Decimal as D
from hashlib import sha256
import json
from pathlib import Path

from app.market_data.research_inputs import _wire, payload_hash
from guiyi_quant import subing_original_holding27 as rule
from guiyi_quant import subing_original_risk27 as p9
from guiyi_quant.subing_original.account import SubmitExit
from guiyi_quant.subing_original.decision import apply_account_protection
from guiyi_quant.subing_original.holding import HoldingObservation
from scripts.research import subing_original_holding24 as old
from scripts.research import subing_original_holding25 as prior
from scripts.research import subing_original_risk27 as ledger


SCOPE = 'OPENED_JM2605_GIVEN_SHORT_S3_S4_T5_P9_A20_RESEARCH_ONLY'
CONTRACT = old.CONTRACT
S4_ORIGIN = old.DT('2026-01-20T10:00:00+08:00')


class Study(old.Study):
    def __init__(self, data, scenario):
        super().__init__(data, scenario, namespace='holding27')
        self.engine.account = p9.Account(self.account.run_id, self.account.policy, calendar=self.calendar)
        self.sessions = tuple(session for day in self.calendar if day.contract == CONTRACT for session in day.sessions)
        self.transfers = []

    def _transfer(self, cursor, frame, minute):
        frequency = frame.bar.frequency
        at = frame.bar.bar_end
        info = old.previous._strict_upper(self.factors, frequency, at) if cursor.safe_handover_run == 6 else None
        if info is None:
            return cursor
        complete = self.index[info['at']].received_at + old.TICK
        support = HoldingObservation('jm', CONTRACT, info['frequency'], info['at'], complete, info['supports'])
        gross = sum((lot.price - frame.bar.close) * lot.quantity * minute.execution.facts.multiplier
                    for lot in self.account.positions[CONTRACT].lots)
        transferred, approval, result = rule.record_short_handover(
            cursor, at=frame.bar.confirmed_at, target=support, gross_floating=gross, mark_at=at,
            sessions=self.sessions,
        )
        if result is None:
            self.trace[-1]['t5_review'] = dict(status='WAIT_HIGHER_SUPPORT_PROFIT_OR_SESSION', gross=gross, upper=info)
            return cursor
        self.account.apply(p9.ManagementHandover(approval, support))
        self.engine.frequency = result.period.active_frequency
        self.engine.clock = self.clocks[minute.execution.bar.trading_day][self.engine.frequency]
        if self.account.management_period(CONTRACT) != result.period:
            raise ValueError('HOLDING27_HANDOVER_ACCOUNT_RECONCILIATION')
        self.transfers.append(dict(at=at, confirmed_at=frame.bar.confirmed_at, previous_frequency=frequency,
                                   frequency=self.engine.frequency, given_approval=False, rule=rule.T5,
                                   proof=asdict(approval), upper=info, gross=gross,
                                   expected=asdict(transferred.first_upper), observed=None))
        self._checkpoint('t5_handover')
        return transferred

    def _evaluate(self, minute):
        cursor, engine = self.cursor, self.engine
        bar = minute.execution.bar
        at, frequency = bar.bar_end, engine.frequency
        previous_at = self.predecessors[frequency].get(at)
        if at not in self.factors[frequency] or at <= cursor.basis[3]:
            return
        if previous_at is None or previous_at >= at or previous_at not in self.index or at not in engine.clock.management_ends:
            raise ValueError('HOLDING27_ACTIVE_MANAGEMENT_PREFIX')
        bucket = cursor.first_upper
        if bucket is not None and at < bucket.end:
            if self.account.expects_management_close(CONTRACT):
                raise ValueError('HOLDING27_STRADDLING_PERIOD_IN_P9')
            return
        if bucket is not None and (at != bucket.end or previous_at != bucket.previous_end):
            raise ValueError('HOLDING27_FIRST_UPPER_ENDPOINT')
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
            step = rule.old.ShortStep(cursor, 'EXIT_PENDING', native.reasons, native)
        else:
            geometry = old.previous._gold(frame, candles[at], candles[previous_at])
            adverse = geometry if rule.old.cross_point(
                (geometry.previous_dif, geometry.previous_dea), geometry.dif, geometry.dea).cross == 'GOLDEN' else None
            step = rule.advance_short(cursor, frame, adverse_macd=adverse)
            cursor = step.state
            if step.status == 'EXIT_INTENT':
                self.account.apply(SubmitExit(step.exit))
                self._checkpoint('technical_exit_pending')
        if bucket is not None:
            if at != bucket.end or not self.transfers:
                raise ValueError('HOLDING27_FIRST_UPPER_ENDPOINT')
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
        cursor = self._transfer(cursor, frame, minute)
        self.cursor = cursor
        engine.position, engine.state = cursor.position, cursor.position.decision
        if (engine.state.quantity != owned.quantity or engine.state.exit_state.position_id != owned.position_id
                or engine.state.exit_state.pending != self.account.pending_exits.get(CONTRACT)):
            raise ValueError('HOLDING27_ACCOUNT_RECONCILIATION')

    def step(self, minute):
        if self.finish is not None:
            raise ValueError('HOLDING27_STEP_AFTER_TERMINAL')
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
                raise ValueError('HOLDING27_P6_SOURCE_IDENTITY')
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

    def snapshot(self):
        report = super().snapshot()
        return _wire(dict(report, account=ledger.projection(self.account), transfers=self.transfers,
                          fills=prior._fills(self.account)))


def _commands(account):
    return [ledger.record(command) for command in account.tape]


def _replay(data, scenario):
    study = Study(data, scenario)
    study.run()
    old._reconciled(study)
    state, commands = study.snapshot(), _commands(study.account)
    checks = {}
    for name, count in study.checkpoints.items():
        rerun = Study(data, scenario)
        rerun.run(study.minutes[:count])
        prefix = _commands(rerun.account)
        account = ledger.restore(rerun.account.run_id, rerun.account.policy, prefix, calendar=rerun.calendar)
        if prefix != commands[:len(prefix)] or ledger.projection(account) != ledger.projection(rerun.account):
            raise ValueError('HOLDING27_PREFIX_RECONCILIATION')
        rerun.engine.account = account
        if rerun.finish is None:
            rerun.run(study.minutes[count:])
        if rerun.snapshot() != state or _commands(account) != commands:
            raise ValueError('HOLDING27_RESTART_RECONCILIATION')
        checks[name] = count
    return dict(**state, restart_checks=checks, tape_sha256=payload_hash(commands))


def replay():
    owner = old.previous.ROOT / 'output/subing-original-owner-review' / (rule.OWNER_SHA + '.txt')
    if sha256(owner.read_bytes()).hexdigest() != rule.OWNER_SHA:
        raise ValueError('HOLDING27_ANSWER_IDENTITY')
    data, points = old.previous._load()
    cases = []
    for frequency, at in (*old.STARTS, ('30m', S4_ORIGIN)):
        post_hoc = at == S4_ORIGIN
        box = None if post_hoc else points[frequency][at].box_break
        scenario = old.Scenario(frequency, at, box, ())
        earlier = prior.Study(data, scenario)
        earlier.run()
        cases.append(dict(frequency=frequency, entry_at=at, given_short=True, post_hoc_origin=post_hoc,
                          given_box=asdict(box) if box is not None else None,
                          earlier_b25=prior._fills(earlier.account), p9_s3_s4_t5_a20=_replay(data, scenario)))
    return _wire(dict(scope=SCOPE, autonomous_entries=0, independent_score=None,
                      owner_sha256=rule.OWNER_SHA, market_sha256=data[-1], cases=cases,
                      policy_sha256=sha256(Path(rule.__file__).read_bytes()).hexdigest(),
                      account_sha256=sha256(Path(p9.__file__).read_bytes()).hexdigest(),
                      replay_sha256=sha256(Path(__file__).read_bytes()).hexdigest()))


if __name__ == '__main__':
    print(json.dumps(replay(), ensure_ascii=False, sort_keys=True, allow_nan=False))
