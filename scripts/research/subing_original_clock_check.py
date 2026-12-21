"""Replay only completed inputs through the JM research pipeline and restore from raw prefixes."""
from __future__ import annotations

from collections import deque
from dataclasses import asdict
from datetime import datetime
from decimal import Decimal
import gzip
import json
import subprocess
import sys

from guiyi_quant.indicators.subing_ths import SubingThs15mKernel
from scripts.research import subing_original_clock_inputs as inputs
from scripts.research import subing_original_training_chain as c

SOURCE = 'd9641a3ed0f0d622fdce17b4e3995cfd802ceed8945c362b532ce26402051568'
FREQUENCIES = (*c.FREQS, '1d')
FIELDS = ('bar_end', 'trading_day', 'open', 'high', 'low', 'close', 'volume')
KERNEL = c.structures.structure
DIGEST = c.blind.payload_hash


def training_report():
    base = inputs.old.BASE
    index = json.loads(inputs.old.read(base / 'chains.json', inputs.old.INDEX))
    return index, json.loads(inputs.old.read(base / 'report.json', index['report_sha256']))


def data(sample):
    if sample not in ('training', 'development'):
        raise ValueError('CLOCK_UNREGISTERED_SAMPLE')
    if sample == 'training':
        base = inputs.old.BASE
        index, report = training_report()
        raw = inputs.old.read(base / 'account-tape.jsonl.gz', index['account_tape_sha256'])
        tape = tuple(v for v in map(json.loads, gzip.decompress(raw).splitlines()) if v['kind'] == 'MinuteBatch')
        model, rows, since, hashes = c.load_inputs()
        if (hashes, model.model_sha256, str(since), str(c.THROUGH)) != (
                report['source_sha256'], report['model_sha256'], report['since'], report['through']):
            raise ValueError('CLOCK_TRAINING_IDENTITY')
        return model, rows, since, c.THROUGH, hashes, tape, report['minute_days']
    inputs.old.read(inputs.old.ROOT / 'docs/research/subing-original-clock-protocol.md', inputs.PROTOCOL)
    doc = json.loads(gzip.decompress(inputs.old.read(inputs.PATH, SOURCE)))
    if (doc['protocol'], doc['model'], doc['start'], doc['end']) != (
            inputs.PROTOCOL, c.MODEL_SHA, str(inputs.START), str(inputs.END)):
        raise ValueError('CLOCK_DATA_IDENTITY')
    model = c.entry.load_entry_model(json.loads(c.MODEL.read_bytes()), expected_sha256=c.MODEL_SHA)
    return model, doc['series'], inputs.START, inputs.END, doc['series_sha256'], doc['minutes'], doc['days']


def _raw(row):
    return {key: row[key] for key in FIELDS}


def frames(rows, since, tape, days):
    warm = {f: [_raw(r) for r in rows[f] if r['trading_day'] < str(since)] for f in FREQUENCIES}
    if not all(len(items) >= 35 for items in warm.values()):
        raise ValueError('CLOCK_SHORT_WARMUP')
    frames_by_end = {}
    for f in FREQUENCIES:
        for row in rows[f][len(warm[f]):]:
            at = c.end(row)
            item = frames_by_end.setdefault(at, {})
            if f in item:
                raise ValueError('CLOCK_DUPLICATE_FRAME')
            item[f] = _raw(row)
    events = []
    for day in days:
        if day['status'] != 'VERIFIED' or day['contract'] != 'JM2605' or day['rank1'] is not True:
            raise ValueError('CLOCK_INVALID_EXECUTION_DAY')
        sessions = tuple(c.SessionWindow(datetime.fromisoformat(x['start']), datetime.fromisoformat(x['end']))
                         for x in day['sessions'])
        ends = {f: set(c.expected_intraday_ends(sessions, f)) for f in c.FREQS}
        ends['1d'] = {sessions[-1].end}
        minutes = c.expected_intraday_ends(sessions, '1m')
        if len(minutes) != day['count']:
            raise ValueError('CLOCK_DAY_SIZE')
        for at in minutes:
            bars = frames_by_end.pop(at, {})
            if (set(bars) != {f for f in FREQUENCIES if at in ends[f]}
                    or any(r['trading_day'] != day['day'] for r in bars.values())):
                raise ValueError('CLOCK_FRAME_COVERAGE')
            if len(events) >= len(tape):
                raise ValueError('CLOCK_MISSING_MINUTE')
            events.append((at.isoformat(), day['day'], tape[len(events)], bars))
    if frames_by_end or len(tape) != len(events):
        raise ValueError('CLOCK_UNUSED_DATA')
    return warm, events


class Series:
    def __init__(self, frequency):
        self.frequency = frequency
        self.kernel = SubingThs15mKernel(frequency=frequency)
        self.indicator = self.kernel.initial_state()
        self.structure = (KERNEL.initial_state('jm', 'JM2605', frequency, c.structures.SEGMENT)
                          if frequency != '1d' else None)
        self.bars = deque(maxlen=3 if frequency == '1d' else 28)
        self.source = '0' * 64

    def step(self, raw):
        at = c.end(raw)
        pred = c.end(self.bars[-1]) if self.bars else None
        if at.utcoffset() is None or pred is not None and at <= pred:
            raise ValueError('CLOCK_SERIES_ORDER')
        self.indicator, out = self.kernel.step(self.indicator, float(raw['close']), bar_end=raw['bar_end'])
        self.source = DIGEST((self.source, raw))
        self.bars.append(dict(raw, ema=out.ema21, dif=out.dif, dea=out.dea, hist=out.macd))
        if self.structure is not None:
            bar = KERNEL.ReviewBar('jm', 'JM2605', self.frequency, c.structures.SEGMENT, at, at + c.blind.TIME_TICK,
                                   pred, *(c.structures.dec(self.bars[-1], k) for k in ('high', 'low', 'close', 'dif', 'dea')))
            self.structure, point = KERNEL.step(self.structure, bar)
            return point


class ResearchStream:
    def __init__(self, settings):
        self.model = c.entry.load_entry_model(settings['model'], expected_sha256=c.MODEL_SHA)
        self.series = {f: Series(f) for f in FREQUENCIES}
        self.since = settings['since']
        self.through = settings['through']
        self.last = None
        if set(settings['warm']) != set(FREQUENCIES):
            raise ValueError('CLOCK_WARMUP_SCOPE')
        for f, values in settings['warm'].items():
            if len(values) < 35:
                raise ValueError('CLOCK_SHORT_WARMUP')
            for row in values:
                if row['trading_day'] >= self.since:
                    raise ValueError('CLOCK_WARMUP_OVERLAP')
                self.series[f].step(row)
        self.state = c.DecisionState('jm', 'JM2605')
        self.account = c.OriginalAccount(settings['run_id'], policy(settings['scenario']))
        self.candidates, self.trace, self.first = [], [], {}
        self.count = 0
        self.path = '0' * 64

    def step(self, event):
        clock, day, raw, released = event
        minute = c.blind.recorded_minute(raw)
        bar = minute.execution.bar
        at = datetime.fromisoformat(clock)
        if (not minute.active_rank1 or bar.physical_contract != 'JM2605' or bar.product != 'jm'
                or day != str(bar.trading_day) or bar.bar_end != at or minute.received_at != at
                or minute.facts_known_at > at or not self.since <= day <= self.through
                or (self.last is not None and self.last >= at)
                or (self.last is None and any(c.end(s.bars[-1]) > bar.session_open_at for s in self.series.values()))
                or not released.keys() <= self.series.keys()
                or any(c.end(r) != at or r['trading_day'] != day for r in released.values())):
            raise ValueError('CLOCK_SOURCE_TIMING')
        self.last = at
        old_orders = len(self.account.order_events)
        self.state = c._minute(self.account, self.state, minute)
        active = self.state.period.active_frequency if self.state.period else None
        for f in c.FREQS:
            if f not in released:
                continue
            current = self.series[f]
            point = current.step(released[f])
            if f == '15m' and c.golden(current.bars[-2], current.bars[-1]):
                upper = self.series['1d']
                daily = list(upper.bars)
                if len(daily) != 3 or c.end(daily[-1]) >= at or daily[-1]['trading_day'] >= day:
                    raise ValueError('CLOCK_HIGHER_FREQUENCY_NOT_PRIOR')
                facts = c._to_market(dict(context=list(current.bars), daily_context=daily,
                                          cutoff=current.bars[-1]['bar_end']),
                                     {'15m.json': current.source, '1d.json': upper.source})
                self.state, candidate = c.apply_signal(self.account, self.state, self.model, facts, at, bar.trading_day)
                self.candidates.append(candidate)
            if f == active:
                self.state, item = c._manage(self.account, self.state, minute, f, list(current.bars)[-2:], point)
                self.trace.append(item)
        if '1d' in released:
            self.series['1d'].step(released['1d'])
        self.count += 1
        self.path = DIGEST((self.path, clock, self.state.quantity, self.account.valuation(),
                            self.account.day_start, len(self.account.fills), len(self.account.order_events)))
        tags = []
        if self.state.pending_entry:
            tags.append('OPEN_PENDING')
        if self.state.quantity:
            tags.append('HOLD_' + str(self.state.quantity))
            if self.state.exit_state.pending:
                tags.append(self.state.exit_state.pending.action + '_PENDING')
            if self.state.period.active_frequency != '15m':
                tags.append('BASIS_' + self.state.period.active_frequency)
        for command in self.account.order_events[old_orders:]:
            if command.status == 'REJECTED':
                tags.append('REJECT_' + command.reason)
        if self.account.day_halted:
            tags.append('DAILY_HALT')
        for tag in tags:
            if tag not in self.first:
                self.first[tag] = (self.count, clock, self.fingerprint())

    def fingerprint(self):
        technical = {f: (s.source, asdict(s.indicator), asdict(s.structure) if s.structure else None)
                     for f, s in self.series.items()}
        # Fill identities are a set. Their Python repr has process-randomized ordering.
        state = {**asdict(self.state), 'fill_ids': sorted(self.state.fill_ids)}
        return DIGEST(c._wire([self.model.model_sha256, asdict(self.account.policy), self.path,
                               technical, state, self.candidates, self.trace,
                               c.journal.projection(self.account), self.account.day_start]))


def policy(scenario):
    if scenario == 'base':
        return c.ResearchPolicy(('jm',))
    if scenario == 'trade_cap':
        return c.ResearchPolicy(('jm',), trade_risk_limit=Decimal(1))
    if scenario == 'daily_cap':
        return c.ResearchPolicy(('jm',), day_loss_limit=Decimal(500))
    raise ValueError('CLOCK_SCENARIO')


def _worker():
    # Read only the supplied prefix. The parent sends no later values before verifying this checkpoint.
    stream = ResearchStream(json.loads(sys.stdin.buffer.readline()))
    for line in sys.stdin.buffer:
        for event in json.loads(line):
            stream.step(event)
        print(stream.fingerprint(), flush=True)


def restart(settings, events, cut, expected, final):
    with subprocess.Popen([sys.executable, '-B', '-m', 'scripts.research.subing_original_clock_check', '--worker'],
                          cwd=inputs.old.ROOT, stdin=subprocess.PIPE, stdout=subprocess.PIPE) as child:
        try:
            child.stdin.write(json.dumps(settings).encode() + b'\n')
            for batch, digest in ((events[:cut], expected), (events[cut:], final)):
                child.stdin.write(json.dumps(batch).encode() + b'\n')
                child.stdin.flush()
                if child.stdout.readline().decode().strip() != digest:
                    raise ValueError('CLOCK_RESTART_MISMATCH')
        finally:
            child.stdin.close()
        if child.wait() != 0:
            raise ValueError('CLOCK_RESTART_INCOMPLETE')


def run(sample, scenario='base', *, restore=True):
    model, rows, since, end, hashes, records, days = data(sample)
    tape = [c.blind.recorded_minute(row) for row in records]
    run_id = c.RUN_ID if (sample, scenario) == ('training', 'base') else 'jm2605-clock-08-' + sample + '-' + scenario
    account, report = c.replay(model, rows, since, hashes, tape, days, run_id=run_id, policy=policy(scenario), through=end)
    if sample == 'training' and scenario == 'base':
        _, historical = training_report()
        historical.pop('execution_parameter_sources')
        if c._wire(report) != historical:
            raise ValueError('CLOCK_TRAINING_REPLAY_DRIFT')
    warm, events = frames(rows, since, records, days)
    settings = dict(model=c.entry.entry_model_payload(model), warm=warm, since=str(since), through=str(end),
                    run_id=run_id, scenario=scenario)
    stream = ResearchStream(settings)
    for event in events:
        stream.step(event)
    if stream.candidates != list(report['candidates']) or stream.trace != report['holding_trace']:
        raise ValueError('CLOCK_DECISIONS_DIVERGED')
    if stream.account.tape != account.tape or c.journal.projection(stream.account) != report['final']:
        raise ValueError('CLOCK_ACCOUNT_DIVERGED')
    final = stream.fingerprint()
    cuts = {v[0]: v[-1] for v in stream.first.values()}
    if restore:
        for count, digest in sorted(cuts.items()):
            restart(settings, events, count, digest, final)
    return dict(sample=sample, scenario=scenario, verified_restarts=len(cuts) if restore else 0,
                states=stream.first, final_hash=final, report=report, minute_path=stream.path,
                technical_unknown=[r for r in stream.trace if r['status'] == 'WAIT_EVIDENCE'],
                research_only=True, blind_score=None, input_sha256=SOURCE if sample == 'development' else inputs.old.INDEX)


if __name__ == '__main__':
    if sys.argv[1:] == ['--worker']:
        _worker()
    elif sys.argv[1:] in ([], ['--verify']):
        target = inputs.OUT / 'verified-v2'
        if not sys.argv[1:]:
            target.mkdir(exist_ok=True)
        for sample, scenario in (('training', 'base'), ('development', 'base'), ('development', 'trade_cap'),
                                 ('development', 'daily_cap')):
            item = run(sample, scenario)
            raw = c.blind.encoded(c._wire(item))
            path = target / f'{sample}-{scenario}.json'
            if not sys.argv[1:] and not path.exists():
                c.blind.publish(path, raw)
            if path.read_bytes() != raw:
                raise ValueError('CLOCK_VERIFIED_REPLAY_CHANGED')
            print(sample, scenario, item['verified_restarts'], list(item['states']), c.blind.digest(raw), flush=True)
    else:
        raise SystemExit('expected --verify or no arguments')
