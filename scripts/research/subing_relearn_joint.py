"""Incremental five-factor control on the existing physical minutes, through Backtest Center only."""
from bisect import bisect_left
from decimal import Context, Decimal as D, localcontext
import gc
from hashlib import sha256
import json
import os
from pathlib import Path
import sys

if __name__ == '__main__' and '--native' in sys.argv:
    sys.path.append(os.environ['V5_API_LIB'])

from app.backtest_center.codec import digest
from scripts.research import subing_relearn_fast as fast
from scripts.research import subing_relearn_replay as primary, subing_relearn_vwap as vwap
from scripts.research.subing_course_market import check

AT = primary.AT
ARMS = ('line', 'bounds', 'joint', 'discretion', 'fast')
VERSION = 'subing_joint_v2'
ROOT = primary.ROOT / 'joint'


def pins():
    paths = [Path(__file__), Path(vwap.__file__), Path(fast.__file__),
             Path(__file__).with_name('subing_original_intraday29.py')]
    return dict(primary.pins(), **{p.name: sha256(p.read_bytes()).hexdigest() for p in paths})


def protocol():
    doc = primary.old.ROOT / 'docs/research/subing-relearn.md'
    raw, _ = doc.read_bytes().split('\n## 补充结果'.encode(), 1)
    return digest([primary.protocol(), sha256(raw.split('\n## 五项补充'.encode())[1]).hexdigest()])


def crossed(part, e):
    freq, at = e['frequency'], AT(e['at'])
    i = bisect_left(part.ends[freq], at)
    source = part.data[freq]
    current = e['facts']['supports']['midpoint']
    if current is None or i < 21 or source[i-1]['epoch'] != source[i]['epoch']:
        return None
    previous = primary.rules.middle(source[i-21:i], e['side'])
    return current and not previous if previous is not None else None


def exception(event, votes):
    point = event['structure']
    return (event['kind'] == 'CROSS' and event['aligned'] and event['rank_near'] != 'UNPROVEN'
            and event['opening'] == 'P17_RANGE_EXIT_CONFIRMED' and point['ready']
            and not point['false_break'] and point['break_status'] not in ('OPPOSITE', 'INVALID')
            and all(event['facts']['upper'].values())
            and event['reason'] in ('LATE_TREND', 'SPACE', 'RANGE', 'UPPER_EMA', 'FAR', 'PASS')
            and (event['impulse'] or (event['near'] == 'NEAR' and votes['volume']
                                      and sum(v is True for v in votes.values()) >= 3)))


def admission(event, evidence, votes, arm):
    trial = arm == 'discretion' and exception(event, votes)
    if not trial and event['reason'] != 'PASS':
        return event['reason'], False
    if not evidence['available']:
        return 'UNAVAILABLE_VWAP', False
    if not evidence['same_side']:
        return 'VWAP_DIRECTION', False
    opening = evidence['opening']
    if not opening or not opening['available'] or opening['vwap_aligned'] is None:
        return 'UNKNOWN_OPENING', False
    sign = 1 if event['side'] == 'LONG' else -1
    chase = sign * D(opening['deviation']) >= D('0.01') and not opening['vwap_aligned']
    if chase and (evidence['minutes'] < 20 or abs(D(evidence['deviation'])) >= D('0.01')):
        return 'WAIT_STABLE', False
    return size_and_support(event, votes, arm, trial, chase)


def size_and_support(event, votes, arm, trial, chase):
    if arm == 'joint':
        if not all(x and x['trend'] for x in event['facts']['upper'].values()):
            return 'TIMEFRAME_DISAGREEMENT', False
        if sum(v is True for v in votes.values()) < 3:
            return 'FEWER_THAN_THREE', False
    return 'PASS', chase or (trial and (event['reason'] != 'PASS'
                                       or event['rank_near'] == 'FAR' and event['impulse']))


def conservative(line):
    """Separate OHLCV arm, never an inferred replacement for an invalid turnover or its average."""
    side = line['bounds']['same_side']
    prior = line['previous']
    crossing = None if not prior or side is None or prior['bounds']['same_side'] is None else (
        side and not prior['bounds']['same_side'])
    first = line['opening']
    status = first['bounds'] if first else {}
    no_chase = status.get('extended') is False or status.get('slope') is True
    chase = status.get('extended') is True and status.get('slope') is False
    return dict(side=side, cross=crossing, opening_known=no_chase or chase, chase=chase,
                stable=line['bounds']['stable'], minutes=line['minutes'])


def bounded_admission(event, proof, votes, arm):
    trial = arm == 'discretion' and exception(event, votes)
    if not trial and event['reason'] != 'PASS':
        return event['reason'], False
    if proof['side'] is not True:
        return ('DIRECTION_UNKNOWN' if proof['side'] is None else 'DIRECTION_AGAINST'), False
    if not proof['opening_known']:
        return 'OPENING_UNKNOWN', False
    if proof['chase'] and (proof['minutes'] < 20 or not proof['stable']):
        return 'WAIT_STABLE', False
    return size_and_support(event, votes, arm, trial, proof['chase'])


def assess(inputs, base):
    streams = {a: [] for a in ARMS}
    attempted = set()
    for e, line, short in zip(base, vwap.observe(inputs, base), fast.observe(inputs, base), strict=True):
        detail = e['facts']
        proof = conservative(line)
        midpoint = crossed(inputs[-1][e['contract']], e)
        for arm in ARMS:
            key = arm, e['contract'], e['frequency'], e['cross_at']
            if key in attempted:
                continue
            votes = dict(detail['supports'], midpoint=midpoint, vwap=(line if arm == 'line' else proof)['cross'])
            why, light = (admission(e, line, votes, arm) if arm == 'line'
                          else bounded_admission(e, proof, votes, arm))
            if arm == 'fast' and e['frequency'] == '15m' and why == 'PASS':
                if not short['available']:
                    why, light = 'FAST_UNKNOWN', False
                elif not short['aligned']:
                    why, light = 'FAST_AGAINST', False
            if why == 'PASS':
                attempted.add(key)
            streams[arm].append(dict(e, line=line, bound=proof, votes=votes, short=short, reason=why, light=light,
                                     action='OPEN' if why == 'PASS' else 'SKIP'
                                     if e['reason'] == 'PASS' else e['action']))
    return streams


def prepare(window, product, inputs, loader, ctx):
    labels, _, _, points = ctx
    base, raw = primary.old.prepare(window, product, inputs, loader, 'daily', ctx)
    events = primary.rules.produce(inputs[-1], raw, points, labels)['price']
    streams = assess(inputs, events)
    # Read the price proof for this exact market history. Remove later contract-days and reconstruct
    # current and prior VWAP, first-quarter slope and votes from the retained minutes.
    from scripts.research.subing_dynamic_report import unique_proof, read
    path = primary.ROOT / window / product
    _, group = unique_proof(path, window=window, product=product, pins=primary.pins(),
                            study_protocol=primary.protocol(), audit=primary.old.audit_pins())
    check(len(group['runs']) == 2 * len(primary.ARMS), 'PRICE_PROOF')
    record, _ = read(path, group['runs'][2 * primary.ARMS.index('price')])
    parent = record['snapshot']
    check(parent['arm'] == 'price' and parent['ticks'] == 1 and parent['reference_input'] == base['input_sha256']
          and parent['filters'] == digest(events)
          and record['result']['report']['filters'] == events, 'PRICE_ID')
    proof = {arm: [] for arm in ARMS}
    for sample in parent['prefixes']:
        key, day = sample['contract'], sample['through']
        scoped = [r for r in events if r['contract'] == key and r['trading_day'] <= day]
        check(digest(scoped) == sample['sha256'], 'PRICE_PREFIX')
        keep = {k: v for k, v in inputs[3].items() if k[0] == key and str(v.execution.bar.trading_day) <= day}
        early = assess((*inputs[:3], keep, inputs[4]), scoped)
        for arm in ARMS:
            full = [r for r in streams[arm] if r['contract'] == key and r['trading_day'] <= day]
            check(full == early[arm], 'VWAP_PREFIX')
            proof[arm].append(dict(sample, events=len(full), sha256=digest(full)))
    prepared = {}
    base['modules'].update(pins())
    oi = primary.validate_oi(inputs)
    for arm, rows in streams.items():
        chosen = primary.execution.anchor(primary.rules.select(rows), inputs[3])
        frozen = dict(base, study=VERSION, holding=primary.execution.holding.VERSION, price=parent['input_sha256'],
                      reference_input=base['input_sha256'], study_protocol=protocol(), arm=arm,
                      filters=digest(rows), prefixes=proof[arm], interest=oi, vwap=vwap.VERSION,
                      add=primary.execution.add.VERSION, receipt_policy=parent['receipt_policy'])
        del frozen['input_sha256']
        frozen['input_sha256'] = digest(frozen)
        prepared[arm] = frozen, rows, chosen
    return prepared


def snapshot(frozen, events, chosen, arm, ticks):
    check(frozen['arm'] == arm in ARMS and ticks in (1, 2) and frozen['filters'] == digest(events)
          and frozen['study_protocol'] == protocol()
          and frozen['input_sha256'] == digest({k: v for k, v in frozen.items() if k != 'input_sha256'}),
          'RELEARN_INPUT')
    snap = primary.old.snapshot(frozen, 'daily', ticks, chosen)
    snap.update(decision_policy=VERSION + '_' + arm, position_policy='conditional_one_lot_and_rebreak_v1')
    return snap


def one(folder, inputs, points, frozen, events, selected, arm, ticks):
    from app.backtest_center.native_plus import run_engine
    from scripts.research.subing_dynamic_audit import audit

    snap = snapshot(frozen, events, selected, arm, ticks)
    uid = digest(snap)
    path = folder / (uid + '.json')
    check(path.resolve() == path, 'EVIDENCE_PATH')
    if not path.exists():
        run = primary.build(inputs, points, snap, events, selected)
        check(run.snapshot == snap, 'RUN_SNAPSHOT')
        print('START', snap['window'], snap['product'], arm, ticks, len(selected), uid[:12], flush=True)
        result = run_engine(run)
        primary.old.original.seal(path, dict(run_id=uid, result=result, snapshot=snap, result_sha256=digest(result)))
        del run, result
        gc.collect()
    record = json.loads(path.read_bytes())
    result = record['result']
    report = result['report']
    check(record['run_id'] == uid == digest(record['snapshot']) and record['result_sha256'] == digest(result)
          and report['filters'] == events and D(report['evaluation_initial_equity']) == D('1000000')
          and report['evaluation_initial_position'] == 'FLAT'
          and AT(report['evaluation_start_at']) == AT(inputs[2][0]['first_session_open'])
          and report['input_minute_count'] == sum(len(p.minutes) for _, p, _ in inputs[0])
          and result['summary']['physical_contracts'] == list(inputs[-1])
          and digest(report['dated_cost_profiles']) == digest({c.contract: t.snapshot() for c, _, t in inputs[0]})
          and all(report[k] == snap[k] for k in ('decision_policy', 'availability_policy', 'money_policy'))
          and [{k: v for k, v in a.items() if k != 'status'} for a in report['applications']] == list(selected.values()),
          'RUN_READBACK')
    stats = audit(result, inputs[0], inputs[2], ticks)
    proof = dict(run_id=uid, result_sha256=record['result_sha256'], audit_pins=primary.old.audit_pins(), **stats)
    primary.old.original.seal(folder / (uid + '-' + digest(proof) + '.audit'), proof)
    print('VERIFIED', snap['window'], snap['product'], arm, ticks, stats['wins'], stats['closed'], stats['net'],
          flush=True)
    return dict(run_id=uid, audit_sha256=digest(proof), result_sha256=record['result_sha256'])


def execute(window, product, inputs, labels, loader):
    folder = ROOT / window / product
    check(folder.resolve() == folder and product in primary.PRODUCTS and window in primary.WINDOWS, 'DIRECTORY')
    folder.mkdir(parents=True, exist_ok=True)
    start, history, audit = pins(), protocol(), primary.old.audit_pins()
    ctx = primary.old.context(window, product, inputs)
    prepared = prepare(window, product, inputs, loader, ctx)
    runs = []
    for arm, (frozen, events, selected) in prepared.items():
        for ticks in (1, 2):
            with localcontext(Context(prec=28)):
                check((start, history, audit) == (pins(), protocol(), primary.old.audit_pins()), 'SOURCE_DRIFT')
                runs.append(one(folder, inputs, ctx[-1], frozen, events, selected, arm, ticks))
            gc.collect()
    check((start, history, audit) == (pins(), protocol(), primary.old.audit_pins()), 'SOURCE_DRIFT')
    proof = dict(window=window, product=product, runs=runs, pins=start, study_protocol=history, audit=audit)
    primary.old.original.seal(folder / ('verified-' + digest(proof) + '.json'), proof)
    print('GROUP', window, product, len(runs), flush=True)


if __name__ == '__main__':
    primary.old.original.main(execute, __file__)
