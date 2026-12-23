"""Matched offline Backtest Center accounts. Never dispatch an unverified parent or different market tape."""
import argparse
from decimal import Context, localcontext
import gc
from hashlib import sha256
import json
import os
from pathlib import Path
import sys
import sysconfig

if __name__ == '__main__' and '--native' in sys.argv:
    sys.path.append(os.environ['V5_API_LIB'])

from app.backtest_center.codec import digest
from scripts.research import subing_carry_hour as prior
from scripts.research import subing_quality_holding as policy, subing_quality_signals as signals
from scripts.research.subing_course_market import check
from scripts.research.subing_evolve_engine import TICKS, study

lab, engine, ARMS, WINDOWS = prior.lab, prior.engine, signals.ARMS, prior.WINDOWS
VERSION = 'subing_quality_v1'
PARENT = 'd29c478e853c6c7ee51d638d92588fa2b21c8a80a7ab4f5d16d8ee9039010d7e'
ROOT = study.old.ROOT / 'output/subing-quality-20261223'
DOC = study.old.ROOT / 'docs/research/subing-quality.md'


def parent():
    data = json.loads((prior.ROOT / f'summary-{PARENT}.json').read_bytes())
    check(digest(data) == PARENT and data['identity'] == prior.identity(), 'QUALITY_SUMMARY')
    return data


def identity():
    fields = prior.identity()
    header, _ = DOC.read_bytes().split('\n## 结果'.encode(), 1)
    fields['pins'].update(engine.pins([__file__, prior.__file__, policy.__file__, signals.__file__,
                                      signals.risk.__file__]))
    return dict(fields, parent=PARENT, study_protocol=sha256(header).hexdigest())


def freeze(before, arm, rows, cuts):
    meta = identity()
    check(arm in ARMS and before['study'] == prior.VERSION and before['arm'] == prior.ARM
          and before['holding'] == prior.main.VERSION + '_trend_local' and before['entry'] == ['60m']
          and before['input_sha256'] == digest({k: v for k, v in before.items() if k not in prior.protocol.META}),
          'QUALITY_BEFORE')
    f = {k: v for k, v in before.items() if k not in prior.protocol.META}
    f.update(parent=PARENT, parent_input=before['input_sha256'], study=VERSION, arm=arm,
             study_protocol=meta['study_protocol'], modules=dict(before['modules'], **meta['pins']),
             prefixes=cuts, filters=digest(rows))
    if arm in (*signals.EXIT_ONLY, 'quick'):
        f['holding'] = VERSION + '_' + arm
    f['input_sha256'] = digest(f)
    return f


def snapshot(frozen, chosen, tick, control):
    arm = frozen['arm']
    check(arm in ARMS and tick in TICKS and frozen['parent_input'] == control['input_sha256']
          and control['ticks'] == tick and all(a['frequency'] == '60m' for a in chosen.values()), 'COST_PAIR')
    pos = VERSION + '_light' if arm == 'light' else control['position_policy']
    snap = dict(study.old.snapshot(frozen, 'daily', tick, chosen), decision_policy=VERSION + '_' + arm,
                position_policy=pos)
    allowed = {'arm', 'study', 'study_protocol', 'decision_policy', 'modules', 'input_sha256', 'parent', 'parent_input'}
    if arm not in signals.EXIT_ONLY:
        allowed.update(('selected', 'filters', 'prefixes'))
    if arm in (*signals.EXIT_ONLY, 'quick'):
        allowed.add('holding')
    if arm == 'light':
        allowed.add('position_policy')
    check(control.keys() == snap.keys() and {k for k in snap if control[k] != snap[k]} <= allowed, 'QUALITY_DIFF')
    return snap


def run(w, p, inputs, loader, parents, dry):
    folder = ROOT / w / p
    check(folder.resolve() == folder, 'PATH')
    archive, plain, locked = parents
    start = identity()
    base, streams, cuts, points = lab.prepared(w, p, inputs, loader)
    rows = streams['hour']
    source = lab.freeze(base, 'hour', rows, cuts['hour'])
    selected = engine.select(inputs, rows)
    anchors = {}
    for tick in TICKS:
        uid = locked['tables'][w][str(tick)]['hour']['accounts'][p]['run_id']
        original = prior.reference.snapshot(source, rows, selected, tick, uid)
        expected = plain['tables'][w][str(tick)]['accounts'][p]
        before = prior.snapshot(original, rows, selected, tick, expected['run_id'])
        ref = archive['tables'][w][str(tick)][prior.ARM]['accounts'][p]
        check(digest(before) == ref['run_id'], 'QUALITY_CONTROL')
        anchors[tick] = before
    if not dry:
        folder.mkdir(parents=True, exist_ok=True)
    runs = []
    for arm in ARMS:
        events, proof = signals.transform(rows, arm, cuts['hour'])
        chosen = engine.select(inputs, events)
        prior.policy.routes(events, chosen)
        frozen = freeze(anchors[1], arm, events, proof)
        for tick in TICKS:
            with localcontext(Context(prec=28)):
                snap = snapshot(frozen, chosen, tick, anchors[tick])
                check(identity() == start, 'DRIFT')
                if not dry:
                    runs.append(engine.one(folder, inputs, points, snap, events, chosen, policy.build))
                    print('VERIFIED', w, p, arm, tick, flush=True)
            gc.collect()
        if dry:
            print('CHECK', w, p, arm, len(chosen), flush=True)
    check(identity() == start, 'DRIFT')
    if not dry:
        proof = dict(start, window=w, product=p, runs=runs)
        study.old.original.seal(folder / ('verified-' + digest(proof) + '.json'), proof)
        print('GROUP', w, p, len(runs), flush=True)


def launch():
    parser = argparse.ArgumentParser()
    parser.add_argument('window', choices=WINDOWS)
    parser.add_argument('products', nargs='+', choices=(*study.PRODUCTS, *lab.cross.PRODUCTS))
    parser.add_argument('--native', action='store_true')
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    check(len(set(args.products)) == len(args.products), 'DUPLICATE')
    if not args.native:
        from app.api.workstation_settings import PLUS, PROFILE, profile
        from app.runtime_handover import runtime_directory
        values, _ = profile(runtime_directory() / PROFILE)
        exe = values['GUIYI_BACKTEST_PLUS_PYTHON']
        os.execve(exe, [exe, '-B', '-u', __file__, '--native', *sys.argv[1:]],
                  {**os.environ, **{k: values[k] for k in PLUS}, 'V5_API_LIB': sysconfig.get_path('purelib')})
    import hdf5plugin  # noqa: F401
    parents = parent(), prior.parent(), prior.reference.parent()
    for p in args.products:
        with localcontext(Context(prec=28)):
            lab.dispatch(args.window, p, Path(os.environ['GUIYI_BACKTEST_PLUS_BUNDLE']),
                         lambda w, product, inputs, loader: run(w, product, inputs, loader, parents, args.check))
        gc.collect()


if __name__ == '__main__':
    launch()
