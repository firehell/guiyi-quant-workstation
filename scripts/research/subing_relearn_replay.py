"""Course rereading study. All fills and accounting are handled by Backtest Center Plus."""
from dataclasses import replace
from decimal import Context, Decimal as D, localcontext
import gc
from hashlib import sha256
import json
import os
from pathlib import Path
import sys
from types import SimpleNamespace

if __name__ == '__main__' and '--native' in sys.argv:
    sys.path.append(os.environ['V5_API_LIB'])

from app.backtest_center.codec import digest
from scripts.research import subing_dynamic_replay as old
from scripts.research import subing_dynamic_signals as signals
from scripts.research import subing_relearn_signals as rules, subing_relearn_execution as execution
from scripts.research.subing_atr_breadth import PRODUCTS
from scripts.research.subing_course_market import check
from scripts.research.subing_relearn_add import validate_oi

AT = signals.AT
ROOT = old.ROOT / 'output/subing-relearn-20261222'
WINDOWS = ('universe', 'forward')
ARMS = (*rules.ARMS, 'active', 'tempo')
VERSION = 'subing_relearn_v1'


def protocol():
    doc = old.ROOT / 'docs/research/subing-relearn.md'
    raw, _ = doc.read_bytes().split('\n## 结果'.encode(), 1)
    return sha256(raw).hexdigest()


def pins():
    paths = [Path(__file__).with_name('subing_' + name + '.py') for name in (
        'relearn_replay', 'relearn_holding', 'relearn_add', 'relearn_signals', 'relearn_execution',
        'dynamic_confirmed', 'breadth_replay', 'direction', 'atr_breadth')]
    return dict(old.pins(), **{p.name: sha256(p.read_bytes()).hexdigest() for p in paths})


def derive(physical, raw, points, labels, attention):
    streams = rules.produce(physical, raw, points, labels)
    events = streams['active'] = []
    for event in streams['price']:
        info = attention[event['trading_day']]
        check((info['active'] is None or info['known_at']) and
              (not info['known_at'] or AT(info['known_at']) < AT(event['at'])), 'PREOPEN_ACTIVE')
        row = dict(event, shortlist=info)
        if row['action'] == 'OPEN' and info['active'] is not True:
            row.update(reason='NOT_FREQUENT', action='SKIP')
        events.append(row)
    streams['tempo'] = streams['price']
    return streams


def cuts(physical, groups, labels, attention, streams, samples):
    proofs = {a: [] for a in ARMS}
    for sample in samples:
        key, day = sample['contract'], sample['through']
        rank = [r for r in groups[key] if r['trading_day'] <= day]
        stop = AT(groups[key][len(rank)]['first_session_open'])
        raw = physical[key].item

        def clip(rows):
            return [r for r in rows if r['trading_day'] <= day and AT(r['bar_end']) < stop
                    and AT(r['confirmed_at']) < stop]

        data = {f: clip(v['bars']) for f, v in raw['frequencies'].items()}
        item = dict(product=raw['product'], physical_contract=key,
                    frequencies={f: dict(bars=rows) for f, rows in data.items()},
                    crossings={f: clip(rows) for f, rows in raw['crossings'].items()})
        subset = {key: SimpleNamespace(contract=key, product=physical[key].product, item=item, data=data,
                                       ends={f: [AT(r['bar_end']) for r in v] for f, v in data.items()})}
        points = signals.structures(subset)
        early_labels = {d: label for d, label in labels.items() if d <= day}
        plain = signals.observations(subset, rank, points, early_labels, 'daily')
        past = {d: info for d, info in attention.items() if d <= day}
        for arm, early in derive(subset, plain, points, early_labels, past).items():
            full = [e for e in streams[arm] if e['contract'] == key and e['trading_day'] <= day]
            check(early and early == full, 'COURSE_CUTOFF')
            proofs[arm].append(dict(contract=key, through=day, events=len(early), sha256=digest(early)))
    return proofs


def prepare(window, product, inputs, loader, ctx, attention):
    labels, groups, _, points = ctx
    base, raw = old.prepare(window, product, inputs, loader, 'daily', ctx)
    oi = validate_oi(inputs)
    streams = derive(inputs[-1], raw, points, labels, attention)
    proof = cuts(inputs[-1], groups, labels, attention, streams, base['prefixes'])
    prepared = {}
    original = base.pop('input_sha256')
    base['modules'].update(pins())
    for arm, events in streams.items():
        chosen = execution.anchor(rules.select(events), inputs[3])
        frozen = dict(base, study=VERSION, holding=execution.holding.VERSION, reference_input=original,
                      study_protocol=protocol(), arm=arm, filters=digest(events), prefixes=proof[arm],
                      interest=oi, attention=digest(attention), add=execution.add.VERSION,
                      receipt_policy='native_staged_completed_ema_guard_v1')
        frozen['input_sha256'] = digest(frozen)
        prepared[arm] = frozen, events, chosen
    return prepared


def snapshot(frozen, events, chosen, arm, ticks):
    check(frozen['arm'] == arm in ARMS and ticks in (1, 2) and frozen['filters'] == digest(events)
          and frozen['study_protocol'] == protocol()
          and frozen['input_sha256'] == digest({k: v for k, v in frozen.items() if k != 'input_sha256'}),
          'RELEARN_INPUT')
    snap = old.snapshot(frozen, 'daily', ticks, chosen)
    snap.update(decision_policy=VERSION + '_' + arm, position_policy='conditional_one_lot_and_rebreak_v1')
    return snap


def build(inputs, points, snap, events, selected):
    specs, segments, rank, minutes, physical = inputs
    uid, ticks = digest(snap), snap['ticks']
    legs = [(replace(c, initial_capital=D('1000000'), slippage_ticks=ticks,
                     strategy_id=snap['decision_policy']), p, cost) for c, p, cost in specs]
    cfg = replace(legs[0][0], end=legs[-1][0].end)
    run = execution.Run(cfg, uid, legs, {c.contract: cost for c, _, cost in legs}, segments, rank, snap, lambda _: None)
    run.policy = execution.Policy(uid, legs, physical, selected, ticks, points, snap['arm'])
    run.schedule, run.filters, run.minutes, run.applications = selected, events, minutes, []
    return run


def one(folder, inputs, points, frozen, events, selected, arm, ticks):
    from app.backtest_center.native_plus import run_engine
    from scripts.research.subing_dynamic_audit import audit

    snap = snapshot(frozen, events, selected, arm, ticks)
    uid = digest(snap)
    path = folder / (uid + '.json')
    check(path.resolve() == path, 'EVIDENCE_PATH')
    if not path.exists():
        run = build(inputs, points, snap, events, selected)
        check(run.snapshot == snap, 'RUN_SNAPSHOT')
        print('START', snap['window'], snap['product'], arm, ticks, len(selected), uid[:12], flush=True)
        result = run_engine(run)
        old.original.seal(path, dict(run_id=uid, result=result, snapshot=snap, result_sha256=digest(result)))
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
    proof = dict(run_id=uid, result_sha256=record['result_sha256'], audit_pins=old.audit_pins(), **stats)
    old.original.seal(folder / (uid + '-' + digest(proof) + '.audit'), proof)
    print('VERIFIED', snap['window'], snap['product'], arm, ticks, stats['wins'], stats['closed'], stats['net'],
          flush=True)
    return dict(run_id=uid, audit_sha256=digest(proof), result_sha256=record['result_sha256'])


def execute(window, product, inputs, labels, loader):
    folder = ROOT / window / product
    check(folder.resolve() == folder and product in PRODUCTS and window in WINDOWS, 'DIRECTORY')
    folder.mkdir(parents=True, exist_ok=True)
    start, history, audit = pins(), protocol(), old.audit_pins()
    ctx = old.context(window, product, inputs)
    prepared = prepare(window, product, inputs, loader, ctx, labels)
    runs = []
    for arm, (frozen, events, selected) in prepared.items():
        for ticks in (1, 2):
            with localcontext(Context(prec=28)):
                check((start, history, audit) == (pins(), protocol(), old.audit_pins()), 'SOURCE_DRIFT')
                runs.append(one(folder, inputs, ctx[-1], frozen, events, selected, arm, ticks))
            gc.collect()
    check((start, history, audit) == (pins(), protocol(), old.audit_pins()), 'SOURCE_DRIFT')
    proof = dict(window=window, product=product, runs=runs, pins=start, study_protocol=history, audit=audit)
    old.original.seal(folder / ('verified-' + digest(proof) + '.json'), proof)
    print('GROUP', window, product, len(runs), flush=True)


if __name__ == '__main__':
    old.original.main(execute, __file__)
