"""Fixed JM2605 development window with a timed control and an independent account audit."""
from bisect import bisect_left
from collections import defaultdict
from dataclasses import asdict, replace
from datetime import date
from decimal import Decimal
from hashlib import sha256
import json
import os
import subprocess
import sys

from scripts.research import subing_original_center33 as center

PREVIOUS, START, END = date(2026, 3, 16), date(2026, 3, 17), date(2026, 4, 10)
PLAN = 'dd60b2282c2e7e50a5b3a03811997437b27a9a67344ead97d7973dde79d8bd41'


def check_plan(path=center.ROOT / 'docs/research/subing-adaptive-window40.md'):
    protocol, separator, _ = path.read_bytes().partition('\n## 核验结果\n'.encode())
    if not separator or sha256(protocol).hexdigest() != PLAN:
        raise ValueError('WINDOW40_PROTOCOL')


def _native_worker():
    check_plan()
    try:
        print(json.dumps(center._native(previous=PREVIOUS, since=START, through=END)))
    except (ValueError, OSError) as error:
        print(type(error).__name__, str(error) if isinstance(error, ValueError) else '')
        return 1
    return 0


if __name__ == '__main__' and sys.argv[1:] == ['plus-worker']:
    sys.exit(_native_worker())

from app.market_data.domain import BarFrequency
from app.market_data.research_inputs import _wire, payload_hash, safe_diagnostic
from scripts.research import subing_candidate38 as timed
from scripts.research import subing_joint37 as followup
from scripts.research import subing_joint_audit36 as audit
from scripts.research import subing_original_blind as bars
from scripts.research import subing_original_prefix35 as prefix
from guiyi_quant.subing_original_risk32 import qualify_entry

training = followup.training
ROOT = training.archive.ROOT
OUTPUT = ROOT / 'output/subing-adaptive-40/window'
CONTRACT = 'JM2605'
SCOPE = 'JM2605_DEVELOPMENT_20260317_20260410'
FREQUENCIES = (*training.FREQS, '1d')


def store(value, folder):
    raw = json.dumps(_wire(value), ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(',', ':')).encode()
    path = OUTPUT / folder / (sha256(raw).hexdigest() + '.json')
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        with path.open('xb') as stream:
            stream.write(raw)
    if path.read_bytes() != raw:
        raise ValueError('WINDOW40_OUTPUT_DRIFT')
    return path


def load(folder, digest):
    if len(digest) != 64 or not set(digest) <= set('0123456789abcdef'):
        raise ValueError('WINDOW40_ARTIFACT_IDENTITY')
    path = OUTPUT / folder / (digest + '.json')
    raw = path.read_bytes()
    if sha256(raw).hexdigest() != digest:
        raise ValueError('WINDOW40_ARTIFACT_DRIFT')
    return json.loads(raw)


def session_days(calendar):
    if (tuple(str(day) for day, _ in calendar) != tuple(map(str, training._date_range(START, END)))
            or any(type(opened) is not bool for _, opened in calendar)):
        raise ValueError('WINDOW40_CALENDAR')
    days = tuple(day for day, opened in calendar if opened)
    if not days or (str(days[0]), str(days[-1])) != (str(START), str(END)):
        raise ValueError('WINDOW40_BOUNDS')
    return days


def _frames(source, end):
    result, original = {}, {}
    old = followup._load()['frames']
    for name in FREQUENCIES:
        frequency = BarFrequency(name)
        full = bars.history(source.market, frequency, source.fact.listed_date, END, end)
        original[name] = payload_hash([bar.as_record() for bar in full])
        rows = []
        for bar, factor in bars.run_factors(frequency, full):
            if not factor.ready or not factor.valid:
                if rows or bar.trading_day >= START:
                    raise ValueError(f'WINDOW40_FACTOR_UNREADY {name} {bar.trading_day}')
                continue
            row = _wire(bars.factors_row(bar, factor))
            row['ema'] = row.pop('ema21')
            rows.append(row)
        if [row for row in rows if row['trading_day'] <= str(PREVIOUS)] != old[name]:
            raise ValueError('WINDOW40_PREVIOUS_PREFIX_DRIFT ' + name)
        result[name] = rows
    return result, original


def capture():
    """Return all daily proofs and an explicit block when any required day is absent."""
    check_plan()
    blind = training.blind
    with blind.readonly_source(blind.ARCHIVE) as source:
        calendar = tuple((day, opened) for day, opened in
                         source.market.calendar_day_facts(symbol='jm', since=START, through=END))
        days = session_days(calendar)
        owners, terms, parameters = training.minutes.archive_days(source.archive, ('jm',), days)
        daily, turnover, gaps = [], [], []
        buckets = defaultdict(list)
        for day in days:
            stage = 'session_and_rank1'
            try:
                windows, owner = source.schedule(day)
                if not windows or owner != CONTRACT or owners.get(('jm', day)) != owner:
                    raise ValueError('WINDOW40_RANK1')
                stage = 'dated_execution_terms'
                if (owner, day) not in terms or None in terms[owner, day][1:]:
                    raise ValueError('WINDOW40_DAILY_TERMS')
                stage = 'physical_1m'
                training.minutes._contract_day(source.market, buckets, daily, terms, 'jm', owner, day, rank1=True)
                daily[-1]['sessions'] = tuple(asdict(window) for window in windows)
                stage = 'accepted_turnover'
                freq = BarFrequency.M1
                source_bars, request = source.query(freq, windows[0].start, windows[-1].end,
                                                    source.endpoints(freq, day))
                if len(source_bars) != daily[-1]['count'] or any(bar.turnover is None for bar in source_bars):
                    raise ValueError('WINDOW40_TURNOVER')
                turnover.append(dict(day=day, query=payload_hash(request),
                                     amounts=[str(bar.turnover) for bar in source_bars],
                                     physical=payload_hash([bar.as_record() for bar in source_bars])))
            except (ValueError, LookupError) as error:
                diagnostic = safe_diagnostic(error, product='jm', stage=stage)
                gaps.append(dict(day=day, stage=stage, diagnostic=diagnostic,
                                 detail=str(error) if str(error).startswith('WINDOW40_') else None))
        evidence = dict(plan=PLAN, calendar=calendar, proofs=daily, terms=parameters)
        if gaps:
            return _wire(dict(evidence, status='BLOCKED', gaps=gaps))
        frames, originals = _frames(source, windows[-1].end)
        training._scope(frames, START, END, _wire(daily))
        tape = []
        for _, group in sorted(buckets.items()):
            minute, = group
            tape.append(blind.minute_record(minute))
        return _wire(dict(evidence, status='COMPLETE', frames=frames, physical=originals,
                          commands=tape, turnover=turnover, gaps=[]))


def prepare(frozen, input_sha256):
    """Build audited replay inputs for policies using candidate rows from this window."""
    check_plan()
    if frozen['plan'] != PLAN or frozen['status'] != 'COMPLETE' or frozen['gaps']:
        raise ValueError('WINDOW40_INCOMPLETE')
    if payload_hash(frozen) != input_sha256:
        raise ValueError('WINDOW40_INPUT_IDENTITY')
    days = session_days(frozen['calendar'])
    proofs, rows = frozen['proofs'], frozen['frames']
    if ([proof['day'] for proof in proofs] != list(days) or
            [item['day'] for item in frozen['turnover']] != list(days) or
            len(frozen['commands']) != sum(p['count'] for p in proofs) or
            any(p['status'] != 'VERIFIED' or p['rank1'] is not True or p['contract'] != CONTRACT
                or not p['order_bounds'] or None in p['order_bounds'] for p in proofs)):
        raise ValueError('WINDOW40_DAY_PROOF')
    _, good, sessions = training._scope(rows, START, END, proofs)
    if set(map(str, good)) != set(days):
        raise ValueError('WINDOW40_MISSING_DAY')
    hashes = {name + '.json': payload_hash(items) for name, items in rows.items()}
    hashes['window40'] = input_sha256
    data = followup.physical._physical_archive(rows, START, END, hashes, frozen['commands'], proofs)
    minutes, clocks, _, _, _ = data
    by_day = {item['day']: item for item in proofs}
    for minute in minutes:
        bar, facts = minute.execution.bar, minute.execution.facts
        if (not minute.active_rank1 or bar.physical_contract != CONTRACT or facts.physical_contract != CONTRACT
                or bar.trading_day != facts.trading_day
                or bar.source_identity != by_day[str(bar.trading_day)]['source_sha256'] + ':' + bar.bar_end.isoformat()):
            raise ValueError('WINDOW40_EXECUTION_IDENTITY')
    events, golden, structures = training._decision_rows(rows, START, hashes)
    verified = training._validate_overlapping_bars(events, minutes, sessions)
    setup = dict(research_account_policy=_wire(asdict(followup.calendar.POLICY)))
    prepared = (setup, hashes, minutes, events, structures, verified, followup.calendar._calendar(clocks), golden)
    gate = followup._Gate(data, frozen['turnover'])
    return prepared, gate, decisions(frozen, gate)


def decisions(frozen, gate):
    source = gate.data[-1]['15m.json']
    points = tuple(prefix.entry._crosses(frozen['frames']['15m'], CONTRACT, source))
    ends = [point.market.bar_end for point in points]
    inputs = followup.entries._market_inputs(gate.work, frozen['frames'], START, gate.data[-1])
    result = []
    for facts, adjacent in inputs:
        m = facts.market
        pos = bisect_left(ends, m.bar_end)
        history = replace(prefix.prefix_for(facts, points[:pos + 1], ends[:pos + 1]), source_sha256=source)
        evidence, finding = prefix.evaluate_background_prefix(facts, history, as_of=m.confirmed_at, adjacent=adjacent)
        if evidence.count != 20 or evidence.last_reference >= m.bar_end or not evidence.ratio:
            raise ValueError('WINDOW40_CROSS_WARMUP')
        opening = gate.review(m.bar_end, side=facts.side, frequency=m.frequency)
        result.append(dict(at=m.bar_end, side=facts.side, action=qualify_entry(finding.action, opening),
            range_reason=opening.reason, source=m.source,
            last_reference=evidence.last_reference.astimezone(m.bar_end.tzinfo), crossing=m.height,
            ratio=evidence.ratio, base_reason=finding.reason, warmup_source=source,
            trading_day=m.trading_day, known_at=m.confirmed_at))
    return tuple(result)


def _read_native():
    from app.api.workstation_settings import PROFILE, profile
    from app.runtime_handover import runtime_directory

    check_plan()
    values, _ = profile(runtime_directory() / PROFILE)
    paths = (ROOT, ROOT / 'services/quant-api', ROOT / 'packages/quant-core')
    env = dict(os.environ, PYTHONPATH=os.pathsep.join(map(str, paths)), PYTHONDONTWRITEBYTECODE='1',
               GUIYI_BACKTEST_PLUS_BUNDLE=values['GUIYI_BACKTEST_PLUS_BUNDLE'])
    args = [values['GUIYI_BACKTEST_PLUS_PYTHON'], '-B', '-m', 'scripts.research.subing_adaptive_window40', 'plus-worker']
    proc = subprocess.run(args, cwd=ROOT, env=env, capture_output=True, check=False, timeout=180)
    if proc.returncode:
        raise ValueError('WINDOW40_PLUS_READER:' + proc.stdout.decode().strip()[:180])
    return json.loads(proc.stdout)


def market(data, native):
    minutes, clocks, _, _, hashes = data
    if (native['contract'] != CONTRACT or set(native['days']) != set(map(str, clocks))
            or (min(clocks), max(clocks)) != (START, END)
            or any(row['terms']['contract'] != CONTRACT or Decimal(row['settle']) <= 0
                   for row in native['days'].values())):
        raise ValueError('WINDOW40_PLUS_SCOPE')
    for minute in minutes:
        bar, facts = minute.execution.bar, minute.execution.facts
        day = str(bar.trading_day)
        row = native['days'][day]['terms']
        if (row['trading_date'] != day or Decimal(row['short_margin_ratio']) != facts.short_margin_ratio
                or Decimal(row['min_order_quantity']) != minute.minimum_order
                or Decimal(row['max_order_quantity']) != minute.maximum_order):
            raise ValueError('WINDOW40_PLUS_DATED_TERMS ' + day)
    return center._verify_minutes(dict(native), minutes, hashes)


def run_actions(prepared, gate, actions, *, key, signal_hash, market, entry_policy=None):
    """Return the unchanged report and audit shapes used in batch 38."""
    if (key == 'timed') != (entry_policy is None):
        raise ValueError('WINDOW40_ENTRY_POLICY_IDENTITY')
    engine = timed._Timed(prepared, gate, actions, key).drive()
    report = timed.joint._account_report(engine, policy=timed.POLICY, scope=SCOPE, input_hash=signal_hash,
                                        applied_hash=engine.digest, long_policy=timed.timing.POLICY,
                                        entry_policy=entry_policy or timed.joint.REFERENCE_POLICY)
    report.update(listing_archive_sha256=gate.data[-1]['15m.json'], long_b19=_wire(engine.long.b19),
                  long_timing=_wire(engine.long.timing), long_checks=_wire(engine.long.timing_checks))
    proof = audit._reconcile(report, market, *audit._physical_witnesses(market, gate.data))
    return report, proof


def replay(frozen, input_sha256, native):
    prepared, gate, signals = prepare(frozen, input_sha256)
    keys = ('at', 'side', 'action', 'range_reason', 'source', 'last_reference')
    actions = tuple({key: row[key] for key in keys} for row in signals)
    run, proof = run_actions(prepared, gate, actions, key='timed', signal_hash=payload_hash(signals),
                             market=market(gate.data, native))
    return _wire(dict(plan=PLAN, input_sha256=input_sha256, run=run, proof=proof, signals=signals,
                      native_sha256=payload_hash(native), development_only=True, independent_score=None))


def main(args):
    check_plan()
    if args == ['capture']:
        frozen = capture()
        print(store(frozen, 'inputs'), frozen['status'])
        return int(frozen['status'] != 'COMPLETE')
    elif args == ['plus']:
        print(store(_read_native(), 'plus'))
    elif len(args) == 3 and args[0] == 'replay':
        result = replay(load('inputs', args[1]), args[1], load('plus', args[2]))
        print(store(result, 'replay'), result['run']['summary'])
    else:
        raise SystemExit('usage: capture | plus | replay INPUT_SHA PLUS_SHA')
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
