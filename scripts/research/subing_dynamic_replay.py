"""Single offline SuBing research path. Only the native Backtest Center executes orders."""
from dataclasses import replace
from decimal import Context, Decimal as D, localcontext
import gc
from hashlib import sha256
import json
import os
from pathlib import Path
import sys
from types import SimpleNamespace

# The Plus interpreter lacks the API dependencies until the launcher hands
# off the development environment's purelib. Import the strategy after that.
if __name__ == '__main__' and '--native' in sys.argv:
    sys.path.append(os.environ['V5_API_LIB'])

from app.backtest_center.codec import digest
from scripts.research import subing_course_replay as original, subing_course_verify as verify
from scripts.research import subing_dynamic_signals as signals
from scripts.research.subing_course_market import check
from scripts.research.subing_dynamic_management import DynamicRun, Policy, VERSION
from scripts.research.subing_focus import focus

ROOT = Path(__file__).resolve().parents[2]
OUTPUT = ROOT / 'output/subing-dynamic-20261222'
STUDY = 'subing_dynamic_v1'
PROTOCOL = ROOT / 'docs/research/subing-dynamic.md'
AT = signals.AT


def pins():
    repo = ROOT / 'packages/quant-core/guiyi_quant'
    files = [repo / name for name in ('subing_recent_structure.py', 'indicators/subing_macd.py',
                                      'subing_one_lot/__init__.py', 'subing_one_lot/portfolio.py')]
    files += [Path(__file__).parent / f'subing_{name}.py' for name in (
        'dynamic_signals', 'dynamic_management', 'dynamic_replay', 'structure', 'focus',
        'adaptive_merge64', 'adaptive_range63', 'course_replay', 'course_verify')]
    return {f.relative_to(ROOT).as_posix() if f.parent != Path(__file__).parent else f.name:
            sha256(f.read_bytes()).hexdigest() for f in files}


def protocol():
    return sha256(PROTOCOL.read_bytes().split('\n## 结果'.encode(), 1)[0]).hexdigest()


def variants(window):
    return signals.STAGES[:6] if window in ('development', 'holdout') else ('daily', 'focus')


def cut(physical, groups, points, labels, events, variant):
    """Keep warm-up, recompute after dropping every row not yet confirmed before the next session."""
    proofs = []
    for key, days in sorted(groups.items(), key=lambda x: -len(x[1])):
        if len(days) < 2:
            continue
        n = len(days) // 2
        stop, day = AT(days[n]['first_session_open']), days[n-1]['trading_day']
        raw = physical[key].item

        def clip(rows):
            return [r for r in rows if r['trading_day'] <= day and AT(r['bar_end']) < stop
                    and AT(r['confirmed_at']) < stop]

        data = {f: clip(v['bars']) for f, v in raw['frequencies'].items()}
        item = dict(product=raw['product'], physical_contract=key,
                    frequencies={f: dict(bars=rows) for f, rows in data.items()},
                    crossings={f: clip(rows) for f, rows in raw['crossings'].items()})
        subset = {key: SimpleNamespace(contract=key, item=item, data=data)}
        subpoints = signals.structures(subset)
        for freq, series in subpoints[key].items():
            expected = {at: x for at, x in points[key][freq].items()
                        if at < stop and AT(x['confirmed_at']) < stop}
            check(series.keys() == expected.keys(), 'STRUCTURE_PREFIX_KEYS')
            for at, current in series.items():
                if current != expected[at]:
                    fields = [k for k in current if current[k] != expected[at][k]]
                    raise ValueError(f'STRUCTURE_PREFIX {key} {freq} {at} {fields}')
        early = signals.observations(subset, days[:n], subpoints, labels, variant)
        prefix = [e for e in events if e['contract'] == key and e['trading_day'] <= day]
        check(early == prefix, 'DECISION_PREFIX')
        if early:
            proofs.append(dict(contract=key, through=day, events=len(early), sha256=digest(early)))
        if len(proofs) == 2:
            break
    check(proofs, 'NO_PREFIX')
    return proofs


def context(window, product, inputs):
    specs, segments, rank, minutes, physical = inputs
    labels = focus(window)[product] if window in ('universe', 'forward') else None
    owners, opens, groups = verify.calendar(product, specs, segments, rank, None)
    if labels:
        check(list(labels) == list(opens) and all(
            AT(x['known_at']) < opens[d] if x['known_at'] else x['active'] is None for d, x in labels.items()),
            'PREOPEN')
    proof = verify.minute_proof(product, specs, owners, opens, minutes)
    return labels, groups, proof, signals.structures(physical)


def prepare(window, product, inputs, loader, variant, ctx=None):
    labels, groups, proof, points = ctx or context(window, product, inputs)
    rank, physical = inputs[2], inputs[-1]
    events = signals.observations(physical, rank, points, labels, variant)
    prefixes = cut(physical, groups, points, labels, events, variant)
    frozen = original.fingerprint(window, product, inputs, events, labels, loader, proof=proof)
    frozen.pop('input_sha256')
    frozen['modules'].update(pins())
    frozen.update(study=STUDY, holding=VERSION, protocol=protocol(), prefixes=prefixes,
                  receipt_policy='actual_fill_same_day_staged_v1' if variant in ('stage', 'daily', 'focus')
                  else frozen['receipt_policy'])
    frozen['input_sha256'] = digest(frozen)
    return frozen, events


def snapshot(frozen, variant, ticks, selected):
    return dict(original.snapshot(frozen, variant, ticks, list(selected.values())),
                decision_policy=f'{STUDY}_{variant}', position_policy='same_day_probe_v1'
                if variant in ('stage', 'daily', 'focus') else 'p6_minimum_four')


def build(product, window, inputs, frozen, events, variant, ticks, run_type=DynamicRun, points=None):
    specs, segments, rank, minutes, physical = inputs
    selected = signals.schedule(events, variant)
    snap = snapshot(frozen, variant, ticks, selected)
    check((product, window) == (snap['product'], snap['window']) and digest(events) == snap['filters']
          and ticks in (1, 2), 'RUN_SCOPE')
    uid = digest(snap)
    legs = [(replace(c, initial_capital=D('1000000'), slippage_ticks=ticks,
                     strategy_id=snap['decision_policy']), p, cost) for c, p, cost in specs]
    cfg = replace(legs[0][0], end=legs[-1][0].end)
    run = run_type(cfg, uid, legs, {c.contract: cost for c, _, cost in legs}, segments, rank, snap, lambda _: None)
    run.policy = Policy(uid, legs, physical, selected, ticks, variant, points or signals.structures(physical))
    run.schedule, run.filters, run.minutes, run.applications = selected, events, minutes, []
    return run


def audit_pins():
    return {f: sha256((Path(__file__).parent / f).read_bytes()).hexdigest()
            for f in ('subing_dynamic_audit.py', 'subing_course_audit.py')}


def one(folder, window, product, inputs, frozen, events, variant, ticks, points):
    from app.backtest_center.native_plus import run_engine
    from scripts.research.subing_dynamic_audit import audit

    selected = signals.schedule(events, variant)
    snap = snapshot(frozen, variant, ticks, selected)
    uid = digest(snap)
    print('START', window, product, variant, ticks, len(selected), uid[:12], flush=True)
    path = folder / (uid + '.json')
    check(path.resolve() == path, 'RUN_PATH')
    if not path.exists():
        run = build(product, window, inputs, frozen, events, variant, ticks, points=points)
        result = run_engine(run)
        original.seal(path, dict(run_id=uid, snapshot=snap, result=result, result_sha256=digest(result)))
        del run, result
        gc.collect()
    record = json.loads(path.read_bytes())
    result = record['result']
    r = result['report']
    check(digest(record['snapshot']) == record['run_id'] == uid
          and digest(result) == record['result_sha256'] and r['filters'] == events
          and all(r[k] == snap[k] for k in ('decision_policy', 'availability_policy', 'money_policy'))
          and result['summary']['physical_contracts'] == list(inputs[-1])
          and r['evaluation_initial_position'] == 'FLAT' and D(r['evaluation_initial_equity']) == D('1000000')
          and AT(r['evaluation_start_at']) == AT(inputs[2][0]['first_session_open'])
          and r['input_minute_count'] == sum(len(p.minutes) for _, p, _ in inputs[0])
          and digest(r['dated_cost_profiles']) == digest({c.contract: t.snapshot() for c, _, t in inputs[0]})
          and [{k: v for k, v in a.items() if k != 'status'} for a in r['applications']] == list(selected.values()),
          'RUN_RECORD')
    stats = audit(result, inputs[0], inputs[2], ticks)
    proof = dict(run_id=uid, result_sha256=record['result_sha256'], audit_pins=audit_pins(), **stats)
    original.seal(folder / (uid + '-' + digest(proof) + '.audit'), proof)
    print('VERIFIED', product, variant, ticks, stats['closed'], stats['wins'], stats['net'], stats['additions'],
          flush=True)
    return dict(run_id=uid, audit_sha256=digest(proof), result_sha256=record['result_sha256'])


def execute(window, product, inputs, labels, loader):
    folder = OUTPUT / window / product
    check(folder.resolve() == folder, 'OUTPUT')
    folder.mkdir(parents=True, exist_ok=True)
    ctx = context(window, product, inputs)
    runs = []
    start = pins()
    for variant in variants(window):
        check(start == pins(), 'SOURCE_DRIFT')
        frozen, events = prepare(window, product, inputs, loader, variant, ctx)
        for ticks in (1, 2):
            # Plus may adjust the embedding thread's decimal context. Never
            # let one run's precision/rounding affect later indicator prefixes.
            with localcontext(Context(prec=28)):
                runs.append(one(folder, window, product, inputs, frozen, events, variant, ticks, ctx[-1]))
            gc.collect()
    check(start == pins(), 'SOURCE_DRIFT')
    proof = dict(window=window, product=product, runs=runs, pins=start, protocol=protocol(), audit=audit_pins())
    original.seal(folder / ('verified-' + digest(proof) + '.json'), proof)
    print('GROUP', window, product, len(runs), flush=True)


if __name__ == '__main__':
    original.main(execute, __file__)
