"""Post-hoc 60m accounts. Compare only to the original pure 60m, without changing its entries."""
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
from scripts.research import subing_carry_replay as main, subing_relearn_report as protocol
from scripts.research.subing_course_market import check
from scripts.research.subing_evolve_engine import study, TICKS

reference, policy, lab, engine = main.reference, main.policy, main.lab, main.engine
ROOT = main.ROOT / 'hour'
VERSION, ARM, WINDOWS = 'subing_carry_local60_v1', 'trend_local', main.WINDOWS
PARENT = '2e817b30a0df382cb0447d77753180a8e4ed1dfecb813b9ba3872111ccef6828'
OBSERVATION = '983cf53ea4ce1db4be6732322d67db2e131cf883fe886b9b2f964c463a20f69b'


def identity():
    fields = main.identity()
    text = main.DOC.read_bytes().split('### 只做 60 分钟的补验约定'.encode(), 1)[1]
    header, _ = text.split('### 主比较读回'.encode(), 1)
    fields['pins'].update(engine.pins([__file__, main.__file__]))
    return dict(fields, parent=PARENT, observation=OBSERVATION, study_protocol=sha256(header).hexdigest())


def parent():
    plain = json.loads((reference.ROOT / f'summary-{PARENT}.json').read_bytes())
    chosen = json.loads((main.ROOT / f'report-{OBSERVATION}.json').read_bytes())
    check(digest(plain) == PARENT and plain['identity'] == reference.identity()
          and digest(chosen) == OBSERVATION and chosen['identity'] == main.identity(), 'HOUR_PARENT')
    return plain


def snapshot(before, rows, chosen, tick, uid):
    fields = identity()
    check(uid == digest(before) and before['arm'] == reference.ARM and before['ticks'] == tick
          and before['holding'] == lab.VERSION + '_management' and before['entry'] == ['60m']
          and all(e['frequency'] == '60m' for e in chosen.values())
          and before['filters'] == digest(rows) and before['study'] == reference.VERSION, 'PLAIN60')
    frozen = {k: v for k, v in before.items() if k not in protocol.META}
    frozen.update(parent=PARENT, parent_input=before['input_sha256'], study=VERSION, arm=ARM,
                  study_protocol=fields['study_protocol'], modules=dict(before['modules'], **fields['pins']),
                  holding=main.VERSION + '_' + ARM)
    frozen['input_sha256'] = digest(frozen)
    snap = dict(study.old.snapshot(frozen, 'daily', tick, chosen), decision_policy=VERSION,
                position_policy=before['position_policy'])
    changed = {'arm', 'study', 'decision_policy', 'input_sha256', 'modules', 'holding', 'study_protocol',
               'parent', 'parent_input'}
    check(snap.keys() == before.keys() and {k for k in before if before[k] != snap[k]} == changed, 'HOUR_ONLY')
    return snap


def run(w, p, inputs, loader, parents, dry):
    folder = ROOT / w / p
    check(folder.resolve() == folder, 'PATH')
    plain, locked = parents
    start = identity()
    base, streams, cuts, points = lab.prepared(w, p, inputs, loader)
    rows = streams['hour']
    source = lab.freeze(base, 'hour', rows, cuts['hour'])
    chosen = engine.select(inputs, rows)
    policy.routes(rows, chosen)
    if not dry:
        folder.mkdir(parents=True, exist_ok=True)
    runs = []
    for tick in TICKS:
        with localcontext(Context(prec=28)):
            uid = locked['tables'][w][str(tick)]['hour']['accounts'][p]['run_id']
            before = reference.snapshot(source, rows, chosen, tick, uid)
            expected = plain['tables'][w][str(tick)]['accounts'][p]
            snap = snapshot(before, rows, chosen, tick, expected['run_id'])
            check(identity() == start, 'DRIFT')
            if not dry:
                runs.append(engine.one(folder, inputs, points, snap, rows, chosen, policy.build))
            print('CHECK' if dry else 'VERIFIED', w, p, ARM, tick, flush=True)
        gc.collect()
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
    parents = parent(), reference.parent()
    for p in args.products:
        with localcontext(Context(prec=28)):
            lab.dispatch(args.window, p, Path(os.environ['GUIYI_BACKTEST_PLUS_BUNDLE']),
                         lambda w, product, inputs, loader: run(w, product, inputs, loader, parents, args.check))
        gc.collect()


if __name__ == '__main__':
    launch()
