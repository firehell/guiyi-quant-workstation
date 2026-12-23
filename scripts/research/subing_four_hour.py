"""Supply the remaining matched 60-minute cell. No parameter search, no independent holdout."""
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
from scripts.research import subing_four_split as split
from scripts.research.subing_course_market import check
from scripts.research.subing_evolve_engine import TICKS, study

lab, engine = split.lab, split.engine
ROOT = lab.ROOT / 'hour'
ARM = 'plain60'
VERSION = 'subing_four_plain60_v1'


def identity():
    fields = lab.identity()
    header, _ = lab.PLAN.read_bytes().split('\n### 周期与退出拆分结果'.encode(), 1)
    fields['pins'].update(engine.pins([__file__, split.__file__]))
    return dict(fields, parent=split.PARENT, study_protocol=sha256(header).hexdigest())


def parent():
    report = json.loads((lab.ROOT / ('report-' + split.PARENT + '.json')).read_bytes())
    check(digest(report) == split.PARENT and report['identity'] == lab.identity(), 'PARENT')
    return report


def snapshot(source, rows, chosen, tick, uid):
    # Reconstruct the locked account first. The only change to business semantics is protection.
    before = lab.snapshot(source, rows, chosen, 'hour', tick)
    check(uid == digest(before), 'HOUR_INPUT')
    fields = identity()
    frozen = dict(source, parent=split.PARENT, parent_input=source['input_sha256'], study=VERSION, arm=ARM,
                  study_protocol=fields['study_protocol'], modules=dict(source['modules'], **fields['pins']),
                  holding=lab.VERSION + '_management')
    frozen.pop('input_sha256')
    frozen['input_sha256'] = digest(frozen)
    now = dict(study.old.snapshot(frozen, 'daily', tick, chosen), decision_policy=VERSION,
               position_policy=before['position_policy'])
    changed = {'arm', 'decision_policy', 'input_sha256', 'modules', 'holding', 'study', 'study_protocol'}
    check({k for k in before if before[k] != now[k]} == changed
          and set(now) - set(before) == {'parent', 'parent_input'}
          and now['entry'] == ['60m'] and ARM not in split.holding.TRAIL_ARMS, 'HOUR_DIFF')
    return now


def run(w, p, inputs, loader, report):
    folder = ROOT / w / p
    check(folder.resolve() == folder, 'HOUR_DIRECTORY')
    folder.mkdir(parents=True, exist_ok=True)
    start = identity()
    base, streams, cuts, points = lab.prepared(w, p, inputs, loader)
    rows = streams['hour']
    source = lab.freeze(base, 'hour', rows, cuts['hour'])
    chosen = engine.select(inputs, rows)
    runs = []
    for tick in TICKS:
        with localcontext(Context(prec=28)):
            uid = report['tables'][w][str(tick)]['hour']['accounts'][p]['run_id']
            snap = snapshot(source, rows, chosen, tick, uid)
            check(identity() == start, 'DRIFT')
            runs.append(engine.one(folder, inputs, points, snap, rows, chosen, split.holding.build))
            print('VERIFIED', w, p, ARM, tick, flush=True)
        gc.collect()
    check(identity() == start, 'DRIFT')
    proof = dict(start, window=w, product=p, runs=runs)
    study.old.original.seal(folder / ('verified-' + digest(proof) + '.json'), proof)
    print('GROUP', w, p, len(runs), flush=True)


def launch():
    parser = argparse.ArgumentParser()
    parser.add_argument('window', choices=lab.WINDOWS)
    parser.add_argument('products', nargs='+', choices=(*study.PRODUCTS, *lab.cross.PRODUCTS))
    parser.add_argument('--native', action='store_true')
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
    report = parent()
    for p in args.products:
        with localcontext(Context(prec=28)):
            lab.dispatch(args.window, p, Path(os.environ['GUIYI_BACKTEST_PLUS_BUNDLE']),
                         lambda w, product, inputs, loader: run(w, product, inputs, loader, report))
        gc.collect()


if __name__ == '__main__':
    launch()
