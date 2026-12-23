"""Offline native Backtest Center accounts. The parent is rederived, never repriced."""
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
from scripts.research import subing_four_hour as reference, subing_carry_holding as policy
from scripts.research.subing_course_market import check
from scripts.research.subing_evolve_engine import study, TICKS

lab, engine = reference.lab, reference.engine
ROOT = study.old.ROOT / 'output/subing-carry-20261223'
DOC = study.old.ROOT / 'docs/research/subing-carry.md'
VERSION = 'subing_carry_v1'
ARMS, WINDOWS = policy.ARMS, lab.WINDOWS
PARENT = reference.split.PARENT


def identity():
    fields = lab.identity()
    header, _ = DOC.read_bytes().split('\n## 结果'.encode(), 1)
    fields['pins'].update(engine.pins([__file__, policy.__file__, policy.existing.__file__,
                                      reference.__file__, reference.split.__file__]))
    return dict(fields, parent=PARENT, study_protocol=sha256(header).hexdigest())


def freeze(source, rows, arm):
    meta = identity()
    check(arm in ARMS and source['arm'] == 'probe' and source['entry'] == ['15m', '30m', '60m']
          and source['filters'] == digest(rows) and source['holding'] == lab.VERSION + '_management', 'ARM')
    result = dict(source, study=VERSION, arm=arm, parent=PARENT, parent_input=source['input_sha256'],
                  study_protocol=meta['study_protocol'], modules=dict(source['modules'], **meta['pins']),
                  holding=VERSION + '_' + arm)
    result.pop('input_sha256')
    result['input_sha256'] = digest(result)
    return result


def snapshot(frozen, rows, chosen, arm, tick):
    meta = identity()
    check(frozen['study'] == VERSION and frozen['arm'] == arm in ARMS and tick in TICKS
          and frozen['study_protocol'] == meta['study_protocol'] and frozen['window'] in WINDOWS
          and frozen['filters'] == digest(rows) and frozen['parent'] == PARENT
          and frozen['holding'] == VERSION + '_' + arm
          and frozen['receipt_policy'] == lab.first.settle.VERSION and frozen['add'] == study.execution.add.VERSION
          and frozen['entry'] == ['15m', '30m', '60m']
          and all(frozen['modules'][k] == v for k, v in meta['pins'].items())
          and frozen['input_sha256'] == digest({k: v for k, v in frozen.items() if k != 'input_sha256'}), 'INPUT')
    return dict(study.old.snapshot(frozen, 'daily', tick, chosen), decision_policy=VERSION + '_' + arm,
                position_policy=lab.VERSION + '_light_or_original')


def run(w, p, inputs, loader, parent, dry):
    folder = ROOT / w / p
    check(folder.resolve() == folder, 'PATH')
    start = identity()
    base, streams, cuts, points = lab.prepared(w, p, inputs, loader)
    initial = streams.pop('probe')
    source = lab.freeze(base, 'probe', initial, cuts['probe'])
    selected = engine.select(inputs, initial)
    anchors = {}
    for tick in TICKS:
        expected = parent['tables'][w][str(tick)]['probe']['accounts'][p]
        anchors[tick] = lab.snapshot(source, initial, selected, 'probe', tick)
        check(digest(anchors[tick]) == expected['run_id'], 'PARENT_RUN')
    policy.routes(initial, selected)
    if not dry:
        folder.mkdir(parents=True, exist_ok=True)
    runs = []
    for arm in ARMS:
        frozen = freeze(source, initial, arm)
        for tick in TICKS:
            with localcontext(Context(prec=28)):
                check(identity() == start, 'DRIFT')
                snap = snapshot(frozen, initial, selected, arm, tick)
                before = anchors[tick]
                changed = {'arm', 'study', 'modules', 'study_protocol', 'holding', 'decision_policy', 'input_sha256'}
                check({k for k in before if before[k] != snap[k]} == changed
                      and set(snap) - set(before) == {'parent', 'parent_input'}, 'CARRY_DIFF')
                if not dry:
                    runs.append(engine.one(folder, inputs, points, snap, initial, selected, policy.build))
                    print('VERIFIED', w, p, arm, tick, flush=True)
            gc.collect()
        if dry:
            print('CHECK', w, p, arm, len(selected), flush=True)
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
    parent = reference.parent()
    for p in args.products:
        with localcontext(Context(prec=28)):
            lab.dispatch(args.window, p, Path(os.environ['GUIYI_BACKTEST_PLUS_BUNDLE']),
                         lambda w, product, inputs, loader: run(w, product, inputs, loader, parent, args.check))
        gc.collect()


if __name__ == '__main__':
    launch()
