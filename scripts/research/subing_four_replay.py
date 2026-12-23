"""One fixed family across the two used windows and the earlier transfer panel."""
import argparse
from decimal import Context, localcontext
import gc
from hashlib import sha256
import os
from pathlib import Path
import sys
import sysconfig

if __name__ == '__main__' and '--native' in sys.argv:
    sys.path.append(os.environ['V5_API_LIB'])

from app.backtest_center.codec import digest
from scripts.research import subing_entrylab_external as cross, subing_four_signals as signals
from scripts.research.subing_course_market import check
from scripts.research.subing_evolve_engine import study, TICKS

first, engine = cross.replay, cross.engine
ROOT = study.old.ROOT / 'output/subing-four-20261223'
PLAN = study.old.ROOT / 'docs/research/subing-four.md'
ARMS, derive = signals.ARMS, signals.derive
WINDOWS = (*first.WINDOWS, *cross.WINDOWS)
VERSION = 'subing_four_v1'


def identity():
    from scripts.research import subing_four_holding as holding
    fields = cross.identity()
    fields['pins'].update(engine.pins([__file__, signals.__file__, holding.__file__]))
    header, _ = PLAN.read_bytes().split('\n## 结果'.encode(), 1)
    return dict(fields, study_protocol=sha256(header).hexdigest())


def parent(event):
    e = {k: v for k, v in event.items() if k not in ('path', 'evidence', 'rejected') and not k.startswith('parent_')}
    for name in ('scale', 'reason', 'near', 'action'):
        e[name] = event['parent_' + name]
    return dict(e, light=False)


def freeze(base, arm, rows, cuts):
    w, p = base['window'], base['product']
    fields = identity()
    original = digest([parent(e) for e in rows])
    if w != 'transfer':
        reference = first.settle.dev.parent(w, p, 'price')
        check(reference['reference_input'] == base['reference_input'] and reference['filters'] == original
              and reference['interest'] == base['interest'], 'DEV_MATCH')
    frozen = dict(base, study=VERSION, study_protocol=fields['study_protocol'], arm=arm, parent_filters=original,
                  cohort=fields['cohort'] if w == 'transfer' else fields['prior'], filters=digest(rows),
                  modules=dict(base['modules'], **fields['pins']), prefixes=cuts,
                  entry=['60m'] if arm == 'hour' else ['15m', '30m', '60m'],
                  receipt_policy=first.settle.VERSION, add=study.execution.add.VERSION,
                  holding=VERSION + ('_lock' if arm in ('trail', 'hour') else '_management'))
    frozen['input_sha256'] = digest(frozen)
    return frozen


def snapshot(frozen, rows, chosen, arm, ticks):
    fields = identity()
    w = frozen['window']
    check(frozen['arm'] == arm in ARMS and w in WINDOWS and ticks in TICKS and frozen['study'] == VERSION
          and frozen['cohort'] == (fields['cohort'] if w == 'transfer' else fields['prior'])
          and frozen['filters'] == digest(rows) and frozen['study_protocol'] == fields['study_protocol']
          and frozen['entry'] == (['60m'] if arm == 'hour' else ['15m', '30m', '60m'])
          and all(x['frequency'] in frozen['entry'] for x in chosen.values())
          and frozen['add'] == study.execution.add.VERSION and frozen['receipt_policy'] == first.settle.VERSION
          and frozen['holding'] == VERSION + ('_lock' if arm in ('trail', 'hour') else '_management')
          and all(frozen['modules'][k] == v for k, v in fields['pins'].items())
          and frozen['input_sha256'] == digest({k: v for k, v in frozen.items() if k != 'input_sha256'}),
          'FOUR_INPUT')
    return dict(study.old.snapshot(frozen, 'daily', ticks, chosen), decision_policy=VERSION + '_' + arm,
                position_policy=VERSION + '_light_or_original')


def prepared(w, p, inputs, loader):
    base, streams, cuts, points = engine.frame(w, p, inputs, loader, derive)
    if w == 'transfer':
        lock = cross.cohort()
        manifest = lock['manifests'][p]
        cross._minutes(base, lock['verified'][p])
        check(len(inputs[2]) == cross.transfer.DAYS and base['rank'] == manifest['rank']
              and base['factors'] == manifest['pins'], 'TRANSFER_MATCH')
    check(tuple(streams) == ARMS and streams['probe'] == streams['trail'], 'ARMS')
    return base, streams, cuts, points


def run(w, p, inputs, loader, check_only):
    folder = ROOT / w / p
    check(folder == folder.resolve(), 'RUN_FOLDER')
    if not check_only:
        folder.mkdir(parents=True, exist_ok=True)
    start = identity()
    base, streams, cuts, points = prepared(w, p, inputs, loader)
    from scripts.research import subing_four_holding as holding
    runs = []
    for arm, rows in streams.items():
        chosen = engine.select(inputs, rows)
        frozen = freeze(base, arm, rows, cuts[arm])
        for tick in TICKS:
            with localcontext(Context(prec=28)):
                check(identity() == start, 'DRIFT')
                snap = snapshot(frozen, rows, chosen, arm, tick)
                if not check_only:
                    runs.append(engine.one(folder, inputs, points, snap, rows, chosen, holding.build))
                    print('VERIFIED', w, p, arm, tick, flush=True)
            gc.collect()
    check(identity() == start, 'DRIFT')
    if check_only:
        print('INPUT_CHECK', w, p, flush=True)
        return
    proof = dict(start, window=w, product=p, runs=runs)
    study.old.original.seal(folder / ('verified-' + digest(proof) + '.json'), proof)
    print('GROUP', w, p, len(runs), flush=True)


def dispatch(w, p, current, fn):
    if w == 'transfer':
        lock = cross.cohort()
        check(p in lock['manifests'], 'UNSUPPORTED_TRANSFER')
        with cross.transfer.exact(p, current) as bundle:
            fn(w, p, cross.transfer.load(p, bundle, lock), cross.transfer)
    else:
        check(w in first.WINDOWS and p in study.PRODUCTS, 'SCOPE')
        study.old.original.dispatch(w, p, current, lambda w, p, inputs, labels, loader: fn(w, p, inputs, loader))


def launch():
    parser = argparse.ArgumentParser()
    parser.add_argument('window', choices=WINDOWS)
    parser.add_argument('products', nargs='+', choices=(*study.PRODUCTS, *cross.PRODUCTS))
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
    for p in args.products:
        with localcontext(Context(prec=28)):
            dispatch(args.window, p, Path(os.environ['GUIYI_BACKTEST_PLUS_BUNDLE']),
                     lambda w, product, inputs, loader: run(w, product, inputs, loader, args.check))
        gc.collect()


if __name__ == '__main__':
    launch()
