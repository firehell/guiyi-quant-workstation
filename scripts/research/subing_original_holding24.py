"""Run seven fixed given JM2605 origins in separate P6/P7 research ledgers."""
from dataclasses import asdict, dataclass, replace
from datetime import datetime
from decimal import Decimal as D
from hashlib import sha256
import json
from pathlib import Path

from app.market_data.research_inputs import _wire, payload_hash
from guiyi_quant import subing_original_risk24 as p6
from guiyi_quant.subing_original.account import OpenRequest, ResearchPolicy, SubmitExit, SubmitOpenings
from guiyi_quant.subing_original.holding import HandoverApproval, HoldingObservation
from guiyi_quant.subing_original_discipline import SessionProof
from scripts.research import subing_original_holding23 as previous
from scripts.research import subing_original_protection23 as old_open
from scripts.research import subing_original_risk24 as ledger


DT = datetime.fromisoformat
CONTRACT = previous.CONTRACT
GIVEN = 'P6_P7_GIVEN_SHORT_SCENARIO_24'
SCOPE = 'GIVEN_SHORT_COMPLETED_JM2605_P6_P7_RESEARCH_ONLY'
TICK = previous.archive.bridge.TICK
POLICY = ResearchPolicy(('jm',))
STARTS = tuple((period, DT(at)) for period, at in (
    ('30m', '2025-12-05T21:30:00+08:00'),
    ('15m', '2025-12-08T21:15:00+08:00'),
    ('30m', '2025-12-10T15:00:00+08:00'),
    ('15m', '2025-12-25T21:15:00+08:00'),
    ('30m', '2026-01-15T11:30:00+08:00'),
    ('30m', '2026-01-19T21:30:00+08:00'),
    ('60m', '2026-01-19T22:00:00+08:00'),
))


@dataclass(frozen=True)
class Scenario:
    frequency: str
    entry_at: datetime
    box: previous.geometry.short.BoxBreak | None
    references: tuple[str, ...]
    approval_at: datetime | None = None


def _calendar(clocks):
    return tuple(p6.InstrumentDay(CONTRACT, tuple(
        SessionProof(day, start, end, day_clock.sessions[0][0] - TICK, day_clock.session_source_sha256)
        for start, end in day_clock.sessions
    )) for day, periods in sorted(clocks.items()) for day_clock in (periods['15m'],))


def _given_open(engine, minute, p6_basis, plan):
    """Attach the study's given request to actual acknowledged account ownership."""
    state = engine.state
    bar = minute.execution.bar
    at = bar.bar_end
    clock = engine.clock
    prefix = tuple(engine.minutes.values())
    if (engine.opening is not None or not minute.active_rank1 or at not in clock.management_ends
            or engine.account.last_at != at or minute.received_at != at or not prefix
            or tuple(engine.minutes) != clock.minute_ends[:len(prefix)] or prefix[-1] != minute
            or any(item.received_at > minute.received_at or not item.active_rank1 for item in prefix)):
        raise ValueError('HOLDING24_OPENING_PREFIX')
    confirm = minute.received_at + TICK
    identity = f'{engine.account.run_id}:{GIVEN}:{at.isoformat()}'
    engine.anchor = previous.rule.short.OpeningDayHigh(
        state.product, state.contract, identity, bar.trading_day, at, minute.received_at,
        max(item.execution.bar.high for item in prefix), clock.session_source_sha256, True,
    )
    request = OpenRequest(identity, 'jm', CONTRACT, 'SHORT', plan.target_lots, confirm,
                          plan.formula_price, GIVEN, protective_stop=True)
    engine.account.apply(p6_basis)
    engine.account.apply(SubmitOpenings(confirm, (request,)))
    engine.opening = request
    if CONTRACT in engine.account.pending_opens:
        intent = previous.archive.bridge.EntryIntent(identity, 'jm', CONTRACT, 'SHORT', confirm, engine.frequency,
                                                     at, bar.trading_day)
        engine.state = replace(state, as_of=confirm, pending_entry=intent)
    return request


class Study:
    def __init__(self, data, scenario, *, namespace='holding24'):
        tape, self.clocks, _, self.factors, self.sources = data
        self.index = {minute.execution.bar.bar_end: minute for minute in tape}
        self.predecessors = {freq: dict(zip(tuple(rows)[1:], tuple(rows)[:-1], strict=True))
                             for freq, rows in self.factors.items()}
        day = self.index[scenario.entry_at].execution.bar.trading_day
        initial_clock = self.clocks[day][scenario.frequency]
        self.minutes = tuple(minute for minute in tape if minute.execution.bar.bar_end >= initial_clock.minute_ends[0])
        self.scenario = scenario
        self.calendar = _calendar(self.clocks)
        lane = 'given-handover' if scenario.approval_at is not None else 'unchanged-basis'
        run = f'{namespace}:{scenario.frequency}:{scenario.entry_at.isoformat()}:{lane}'
        self.engine = previous.archive.bridge.GivenShortReplay(
            p6.Account(run, POLICY, calendar=self.calendar), 'jm', CONTRACT, initial_clock,
        )
        self.box = previous._bounds(scenario.box) if scenario.box is not None else None
        self.cursor = self.plan = self.request = self.handover = None
        self.trace = []
        self.checkpoints = {}
        self.count = 0
        self.last_at = None
        self.finish = None

    @property
    def account(self):
        return self.engine.account

    def _checkpoint(self, name):
        self.checkpoints.setdefault(name, self.count)

    def _evaluate(self, minute):
        engine = self.engine
        cursor = self.cursor
        bar = minute.execution.bar
        freq = engine.frequency
        at = bar.bar_end
        prev = self.predecessors[freq].get(at)
        if not engine.state.quantity or prev is None:
            return
        if at not in engine.clock.management_ends or prev >= at or prev not in self.index:
            raise ValueError('HOLDING24_ACTIVE_MANAGEMENT_CLOCK')
        box = self.box if self.box is not None and self.box.frequency == freq else None
        frame = previous._frame(cursor, box, minute, self.index[prev], self.factors[freq][at], self.factors[freq][prev])
        prior_run = cursor.safe_handover_run
        step = previous.rule.advance_short(cursor, frame)
        cursor = step.state
        if step.status == 'EXIT_INTENT':
            self.account.apply(SubmitExit(step.exit))
            self._checkpoint('technical_exit_pending')
        if self.scenario.approval_at == at:
            cursor, self.handover = self._check_handover(cursor, step, prior_run, minute, frame)
        self.cursor = cursor
        engine.position, engine.state = cursor.position, cursor.position.decision
        owned = self.account.positions[CONTRACT]
        if (owned.quantity != engine.state.quantity or owned.position_id != engine.state.exit_state.position_id
                or self.account.pending_exits.get(CONTRACT) != engine.state.exit_state.pending):
            raise ValueError('HOLDING24_ORDER_RECEIPT_PARITY')
        self.trace.append(dict(at=at, period=freq, trading_day=bar.trading_day, close=frame.bar.close,
                               previous_high=frame.bar.previous_high, ema21=frame.bar.ema21,
                               quantity=owned.quantity, action=step.exit.action if step.status == 'EXIT_INTENT' else None,
                               reasons=step.reasons, exit=asdict(step.exit) if step.exit else None,
                               consecutive=cursor.safe_handover_run, box_run=cursor.box_inside_run,
                               position_id=owned.position_id))

    def _check_handover(self, cursor, step, prior_run, minute, frame):
        engine = self.engine
        frequency = engine.frequency
        at = frame.bar.bar_end
        info = previous._strict_upper(self.factors, frequency, at)
        if (not previous._handover_ready(step, prior_run) or info is None or not info['supports']
                or self.account.pending_exits):
            return cursor, dict(at=at, status='BLOCKED_ON_NEW_P6_P7_PATH', given_approval=False)
        b = minute.execution.bar
        upper = info['frequency']
        schedule = previous._scheduled_upper(self.clocks, upper)
        following = next((end for end in schedule if end > at), None)
        upper_known = self.index[info['at']].received_at + TICK
        gross = sum((lot.price - b.close) * lot.quantity * minute.execution.facts.multiplier
                    for lot in self.account.positions[CONTRACT].lots)
        if (gross <= 0 or at not in schedule or following is None
                or schedule[following] < frame.bar.confirmed_at or upper_known >= frame.bar.confirmed_at):
            return cursor, dict(at=at, status='UPPER_TIMING_OR_FLOAT_UNPROVEN', given_approval=False)
        target = HoldingObservation('jm', CONTRACT, upper, info['at'], upper_known, True)
        approval = HandoverApproval('GIVEN_B23_CASE_TIMING_FOR_NEW_ACCOUNT_ONLY', cursor.basis[0], 'jm', CONTRACT,
                                    frequency, upper, target.bar_end, frame.bar.confirmed_at)
        cursor, result = previous.rule.record_short_handover(
            cursor, at=frame.bar.confirmed_at, target=target, gross_floating=gross, mark_at=at, approval=approval,
        )
        if result.status != 'HANDOVER':
            raise ValueError('HOLDING24_GIVEN_HANDOVER')
        engine.frequency = upper
        engine.clock = self.clocks[b.trading_day][upper]
        self._checkpoint('given_handover')
        return cursor, dict(at=at, status='CONDITIONAL_HANDOVER', given_approval=True, owner_signed=False,
                            old_period=frequency, new_period=upper, gross_float=gross, upper_known=upper_known,
                            required_first_upper_start=schedule[following], required_first_upper_end=following)

    def step(self, minute):
        if self.finish is not None:
            raise ValueError('HOLDING24_STEP_AFTER_TERMINAL')
        engine = self.engine
        bar = minute.execution.bar
        at, trading_day = bar.bar_end, bar.trading_day
        self.count += 1
        self.last_at = at
        if engine.clock.trading_day != trading_day:
            engine.clock = self.clocks[trading_day][engine.frequency]
            engine.minutes = {}
        n = len(self.account.fills)
        engine.apply_minute(minute)
        if at == self.scenario.entry_at:
            frequency = self.scenario.frequency
            row = self.factors[frequency][at]
            if D(row['close']) != bar.close or row['trading_day'] != str(trading_day):
                raise ValueError('HOLDING24_P6_SOURCE_IDENTITY')
            basis = p6.Basis(CONTRACT, 'SHORT', frequency, at, D(str(row['ema'])), self.sources[frequency + '.json'])
            self.plan = self.account.estimate(basis)
            if self.plan.status == 'P6_RISK_ESTIMATED':
                self.request = _given_open(engine, minute, basis, self.plan)
                if engine.state.pending_entry:
                    self._checkpoint('opening_pending')
            else:
                self.finish = 'GIVEN_ENTRY_EVIDENCE_INSUFFICIENT'
                return
        for fill in self.account.fills[n:]:
            if fill.action == 'OPEN':
                self.cursor = previous.rule.start_short(engine.position, fill)
            else:
                self.cursor = previous.rule.apply_short_fill(self.cursor, fill)
        if self.cursor is not None:
            if self.cursor.position.decision != engine.state:
                self.cursor = previous._account_clear(self.cursor, engine.position)
                self._checkpoint('account_clear_pending')
            if engine.state.quantity:
                self._evaluate(minute)
            elif not self.account.pending_exits and not self.account.pending_opens:
                self.finish = 'FLAT_AFTER_EXECUTION'
        elif self.request is not None and not self.account.pending_opens:
            self.finish = 'GIVEN_ENTRY_NOT_FILLED'

    def run(self, supplied=None):
        for minute in self.minutes if supplied is None else supplied:
            self.step(minute)
            if self.finish is not None:
                break

    def snapshot(self):
        cursor = asdict(self.cursor) if self.cursor else None
        if cursor is not None:
            cursor['position']['decision']['fill_ids'] = sorted(cursor['position']['decision']['fill_ids'])
            cursor['used_bottom_sources'] = sorted(cursor['used_bottom_sources'])
        if self.account.pending_exits:
            cutoff = 'ARCHIVE_CUTOFF_EXIT_PENDING'
        elif self.account.pending_opens:
            cutoff = 'ARCHIVE_CUTOFF_ENTRY_PENDING'
        elif not self.engine.state.quantity:
            cutoff = 'ARCHIVE_CUTOFF_NO_ENTRY'
        else:
            cutoff = 'ARCHIVE_CUTOFF_HOLDING'
        handover = dict(self.handover) if self.handover is not None else None
        if handover is not None and handover['given_approval']:
            observed = next((row for row in self.trace if row['period'] == handover['new_period']), None)
            if observed is not None and observed['at'] != handover['required_first_upper_end']:
                raise ValueError('HOLDING24_FIRST_FULL_UPPER_DRIFT')
            handover['observed_first_upper_end'] = observed['at'] if observed is not None else None
        return _wire(dict(account=ledger.projection(self.account), cursor=cursor,
                          plan=asdict(self.plan) if self.plan else None, request=asdict(self.request) if self.request else None,
                          last_at=self.last_at, management=self.trace, handover=handover,
                          count=self.count, status=self.finish or cutoff,
                          quantity=self.engine.state.quantity, checkpoints=self.checkpoints))


def _old_cases(paths):
    cases = {}
    for group in ('box_cases', 'bottom_cases'):
        for row in paths[group]:
            path = row['path']
            plan = path['plan']
            key = plan['frequency'], DT(plan['entry_at'])
            cases.setdefault(key, []).append(dict(
                identity=plan['identity'], target=plan['target'], status=row['result']['status'],
                prior_clear=row['result']['preceding_clear'], new_ledger_carries_fill=False,
            ))
    approvals = {}
    for frequency, lanes in paths['handover'].items():
        for name in ('base', 'if_independently_approved'):
            path = lanes[name]
            plan = path['plan']
            key = frequency, DT(plan['entry_at'])
            cases.setdefault(key, []).append(dict(identity=plan['identity'], target=plan['target'],
                                               old_handover=path['handover'], new_ledger_carries_fill=False))
            if name == 'if_independently_approved' and path['handover'] is not None:
                approvals[key] = DT(path['handover']['examined_at'])
    return cases, approvals


def _records(account):
    return json.loads(json.dumps([ledger.record(command) for command in account.tape], allow_nan=False))


def _reconciled(study):
    fills = study.account.fills
    opens = [fill for fill in fills if fill.action == 'OPEN']
    exits = [fill for fill in fills if fill.action != 'OPEN']
    if not opens:
        if exits or study.engine.state.quantity or study.account.positions:
            raise ValueError('HOLDING24_EXIT_WITHOUT_OPENING')
        return None
    opened, = opens
    request = study.request
    if (opened.contract != CONTRACT or opened.decision_id != request.decision_id or opened.side != 'SHORT'
            or opened.quantity != request.quantity or request.evidence_id != GIVEN
            or not request.confirmed_at < opened.bar_end <= opened.fill_at
            or any(f.contract != CONTRACT or f.side != 'SHORT' or f.fill_at <= opened.fill_at for f in exits)
            or opened.quantity - sum(f.quantity for f in exits) != study.engine.state.quantity):
        raise ValueError('HOLDING24_FILL_RECONCILIATION')
    owned = study.account.positions.get(CONTRACT)
    if owned is not None and owned.protective_stop != request.risk_stop:
        raise ValueError('HOLDING24_PROTECTIVE_STOP_DRIFT')
    if study.finish == 'FLAT_AFTER_EXECUTION':
        whole, = study.account.closed_rounds
        if (whole.fill_ids != tuple(f.fill_id for f in fills) or whole.quantity != opened.quantity
                or whole.gross != sum(f.gross for f in fills)
                or whole.fees != sum(f.fee for f in fills) or whole.closed_at != exits[-1].fill_at):
            raise ValueError('HOLDING24_ROUND_RECONCILIATION')
    minute = study.index[opened.bar_end]
    facts = minute.execution.facts
    old_exposure = ((request.risk_stop - opened.price + facts.tick_size * POLICY.slippage_ticks)
                    * facts.multiplier * opened.quantity + opened.fee)
    return dict(old_budget=POLICY.trade_risk_limit, same_open_quote_old_formula_exposure=old_exposure,
                exceeds_old_budget=old_exposure > POLICY.trade_risk_limit)


def _run(data, scenario):
    study = Study(data, scenario)
    study.run()
    probe = _reconciled(study)
    baseline = study.snapshot()
    records = _records(study.account)
    checks = {}
    for name, count in sorted(study.checkpoints.items(), key=lambda item: item[1]):
        restored = Study(data, scenario)
        restored.run(study.minutes[:count])
        archived = _records(restored.account)
        if archived != records[:len(archived)]:
            raise ValueError('HOLDING24_COMMAND_PREFIX_DRIFT')
        account = ledger.restore(restored.account.run_id, POLICY, archived, calendar=restored.calendar)
        if ledger.projection(account) != ledger.projection(restored.account):
            raise ValueError('HOLDING24_RESTORE_PREFIX')
        restored.engine.account = account
        if restored.finish is None:
            restored.run(study.minutes[count:])
        if restored.snapshot() != baseline or _records(account) != records:
            raise ValueError('HOLDING24_RESTORE_SUFFIX')
        checks[name] = dict(minute=count, commands=len(archived), at=study.minutes[count-1].execution.bar.bar_end)
    return dict(**baseline, tape_sha256=payload_hash(records), old_budget_probe=probe, restart_checks=checks)


def replay():
    baseline = previous.replay()
    if (baseline['autonomous_entries'] or baseline['independent_score'] is not None
            or baseline['scope'] != previous.SCOPE):
        raise ValueError('HOLDING24_PRIOR_SCOPE')
    data, points = previous._load()
    if data[-1] != baseline['sources']['market_sha256']:
        raise ValueError('HOLDING24_PRIOR_MARKET')
    cases, approvals = _old_cases(baseline)
    if (set(cases) != set(STARTS) or set(old_open._origins(baseline)) != set(STARTS)
            or len(approvals) != 2):
        raise ValueError('HOLDING24_ORIGIN_SCOPE')
    origins = []
    for frequency, at in STARTS:
        key = frequency, at
        box = points[frequency][at].box_break
        references = tuple(row['identity'] for row in cases[key])
        if (box is not None) != any(identity.startswith('box:') for identity in references):
            raise ValueError('HOLDING24_GIVEN_BOX_ORIGIN')
        scenario = Scenario(frequency, at, box, references)
        base = _run(data, scenario)
        alternate = _run(data, replace(scenario, approval_at=approvals[key])) if key in approvals else None
        origins.append(dict(frequency=frequency, entry_at=at, given_short=True,
                            references=cases[key], candidate_box_given=asdict(box) if box else None,
                            p6_p7=base, if_given_handover=alternate))
    sources = dict(market_sha256=data[-1], holding23_report_sha256=payload_hash(baseline),
                   account_sha256=sha256(Path(p6.__file__).read_bytes()).hexdigest(),
                   replay_sha256=sha256(Path(__file__).read_bytes()).hexdigest(),
                   management_sha256=sha256(Path(previous.rule.__file__).read_bytes()).hexdigest())
    return _wire(dict(scope=SCOPE, account_policy=p6.VERSION, origins=origins, sources=sources,
                      autonomous_entries=0, independent_score=None,
                      final_authorized_market_end=data[0][-1].execution.bar.bar_end))


if __name__ == '__main__':
    print(json.dumps(replay(), ensure_ascii=False, sort_keys=True, allow_nan=False))
