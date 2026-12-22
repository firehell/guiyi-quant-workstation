"""Post-review attribution only. Same Plus engine, three cumulative controls on previously seen inputs."""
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
from scripts.research import subing_dynamic_replay as replay, subing_dynamic_signals as signals
from scripts.research.subing_course_market import check
from scripts.research.subing_dynamic_management import DynamicRun, Policy

ROOT = replay.OUTPUT / 'diagnosis'
SCOPE = (('development', 'jm'), ('holdout', 'jm'), ('universe', 'sa'))
STEPS = ('background', 'largest', 'confirmed')
AT = replay.AT


def sources():
    files = [Path(__file__), Path(__file__).with_name('subing_dynamic_confirmed.py')]
    return dict(replay.pins(), **{p.name: sha256(p.read_bytes()).hexdigest() for p in files})


def proposal():
    paragraphs = [s for s in replay.PROTOCOL.read_text().split('\n') if s.startswith('**已答图归因后的补证对照**')]
    check(len(paragraphs) == 1, 'PROPOSAL')
    return digest([replay.protocol(), paragraphs[0]])


def background(physical, rank, points, labels):
    # Remove only the general box veto. Re-derive watches from the beginning.
    # Downstream decisions still see the true box, including false breaks.
    views = {k: {freq: {at: dict(row, in_box=False) if row['in_box'] else row for at, row in series.items()}
                 for freq, series in group.items()} for k, group in points.items()}
    events = signals.observations(physical, rank, views, labels, 'daily')
    for e in events:
        e['structure'] = points[e['contract']][e['frequency']][AT(e['at'])]
    return events


def select(events, step):
    check(step in STEPS, 'CONTROL')
    # The earlier schedule shares the same collision and clock rules,
    # with frequency alone as the priority for passing events.
    return signals.schedule(events, 'daily' if step == 'background' else 'wait')


def prefixes(physical, groups, labels, events, samples):
    proofs = []
    for sample in samples:
        key, day = sample['contract'], sample['through']
        rank = [d for d in groups[key] if d['trading_day'] <= day]
        stop = AT(groups[key][len(rank)]['first_session_open'])
        raw = physical[key].item

        def clip(rows):
            return [r for r in rows if r['trading_day'] <= day and AT(r['bar_end']) < stop
                    and AT(r['confirmed_at']) < stop]

        data = {f: clip(v['bars']) for f, v in raw['frequencies'].items()}
        item = dict(product=raw['product'], physical_contract=key,
                    frequencies={f: dict(bars=rows) for f, rows in data.items()},
                    crossings={f: clip(rows) for f, rows in raw['crossings'].items()})
        subset = {key: SimpleNamespace(contract=key, item=item, data=data)}
        early = background(subset, rank, signals.structures(subset), labels)
        full = [e for e in events if e['contract'] == key and e['trading_day'] <= day]
        check(early == full and early, 'CONTROL_PREFIX')
        proofs.append(dict(contract=key, through=day, events=len(early), sha256=digest(early)))
    return proofs


def snapshot(frozen, events, step, ticks):
    chosen = select(events, step)
    if step == 'confirmed':
        frozen = dict(frozen, holding=replay.VERSION + '_owner_exits_v1')
        del frozen['input_sha256']
        frozen['input_sha256'] = digest(frozen)
    snap = replay.snapshot(frozen, 'daily', ticks, chosen)
    snap.update(control=step, decision_policy=replay.STUDY + '_diagnosis_' + step)
    return snap, chosen


def build(inputs, points, snap, events, chosen):
    from scripts.research.subing_dynamic_confirmed import ConfirmedManager

    specs, segments, rank, minutes, physical = inputs
    uid, ticks = digest(snap), snap['ticks']
    legs = [(replace(c, initial_capital=D('1000000'), slippage_ticks=ticks,
                     strategy_id=snap['decision_policy']), p, cost) for c, p, cost in specs]
    config = replace(legs[0][0], end=legs[-1][0].end)
    run = DynamicRun(config, uid, legs, {c.contract: cost for c, _, cost in legs}, segments, rank, snap, lambda _: None)
    policy = Policy(uid, legs, physical, chosen, ticks, 'daily', points)
    if snap['control'] == 'confirmed':
        policy.managers = {k: ConfirmedManager(p, policy.book, policy.managed, 'daily', points[k])
                           for k, p in physical.items()}
    run.policy, run.schedule, run.filters, run.minutes, run.applications = policy, chosen, events, minutes, []
    return run


def one(folder, inputs, points, events, snap, chosen):
    from app.backtest_center.native_plus import run_engine
    from scripts.research.subing_dynamic_audit import audit

    uid = digest(snap)
    path = folder / (uid + '.json')
    check(path.resolve() == path, 'CONTROL_PATH')
    print('START', snap['window'], snap['control'], snap['ticks'], uid[:12], flush=True)
    if not path.exists():
        result = run_engine(build(inputs, points, snap, events, chosen))
        replay.original.seal(path, dict(snapshot=snap, result=result, result_sha256=digest(result), run_id=uid))
        del result
        gc.collect()
    record = json.loads(path.read_bytes())
    report = record['result']['report']
    check(record['run_id'] == digest(record['snapshot']) == uid
          and digest(record['result']) == record['result_sha256'] and report['filters'] == events
          and all(report[k] == snap[k] for k in ('decision_policy', 'availability_policy', 'money_policy'))
          and record['result']['summary']['physical_contracts'] == list(inputs[-1])
          and report['evaluation_initial_position'] == 'FLAT' and D(report['evaluation_initial_equity']) == D('1000000')
          and AT(report['evaluation_start_at']) == AT(inputs[2][0]['first_session_open'])
          and report['input_minute_count'] == sum(len(p.minutes) for _, p, _ in inputs[0])
          and digest(report['dated_cost_profiles']) == digest({c.contract: t.snapshot() for c, _, t in inputs[0]})
          and [{k: v for k, v in a.items() if k != 'status'} for a in report['applications']] == list(chosen.values()),
          'CONTROL_RESULT')
    stats = audit(record['result'], inputs[0], inputs[2], snap['ticks'])
    proof = dict(run_id=uid, result_sha256=record['result_sha256'], audit_pins=replay.audit_pins(), **stats)
    replay.original.seal(folder / (uid + '-' + digest(proof) + '.audit'), proof)
    print('VERIFIED', snap['control'], stats['closed'], stats['wins'], stats['net'], flush=True)
    return dict(run_id=uid, audit_sha256=digest(proof), result_sha256=record['result_sha256'])


def execute(window, product, inputs, labels, loader):
    check((window, product) in SCOPE, 'CONTROL_SCOPE')
    folder = ROOT / window / product
    check(folder.resolve() == folder, 'CONTROL_FOLDER')
    folder.mkdir(parents=True, exist_ok=True)
    pins, history, audit = sources(), proposal(), replay.audit_pins()
    ctx = replay.context(window, product, inputs)
    frozen, _ = replay.prepare(window, product, inputs, loader, 'daily', ctx)
    events = background(inputs[-1], inputs[2], ctx[-1], ctx[0])
    cuts = prefixes(inputs[-1], ctx[1], ctx[0], events, frozen['prefixes'])
    frozen['modules'].update(pins)
    frozen.update(filters=digest(events), prefixes=cuts, post_review=history, reference_input=frozen.pop('input_sha256'))
    frozen['input_sha256'] = digest(frozen)
    runs = []
    for step in STEPS:
        for ticks in (1, 2):
            with localcontext(Context(prec=28)):
                snap, chosen = snapshot(frozen, events, step, ticks)
                check(pins == sources() and history == proposal() and audit == replay.audit_pins(), 'CONTROL_SOURCE')
                runs.append(one(folder, inputs, ctx[-1], events, snap, chosen))
            gc.collect()
    check(pins == sources() and history == proposal() and audit == replay.audit_pins(), 'CONTROL_SOURCE')
    proof = dict(window=window, product=product, post_review=history, runs=runs, pins=pins, audit=audit)
    replay.original.seal(folder / ('verified-' + digest(proof) + '.json'), proof)
    print('GROUP', window, product, len(runs), flush=True)


if __name__ == '__main__':
    replay.original.main(execute, __file__)
