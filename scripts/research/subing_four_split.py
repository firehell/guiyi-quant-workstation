"""Post-hoc isolation of high-volume extensions, using native accounts only."""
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
from scripts.research import subing_four_holding as holding, subing_four_replay as lab
from scripts.research.subing_course_market import check
from scripts.research.subing_evolve_engine import AT, TICKS, study

ARMS = ('only', 'split')
PARENT = '64bd2beb900d3b0dfed2f2d35702088060999ed01959f0a32c8fab7db3dc21af'
ROOT = lab.ROOT / 'split'
VERSION = 'subing_four_split_v1'
WINDOWS, engine = lab.WINDOWS, lab.engine


def identity():
    fields = lab.identity()
    header, _ = lab.PLAN.read_bytes().split('\n### 主比较结果'.encode(), 1)
    fields['pins'].update(engine.pins([__file__]))
    return dict(fields, parent=PARENT, study_protocol=sha256(header).hexdigest())


def restrict(rows):
    """Pure subset before arbitration. A previously blocked event never turns into an entry."""
    result = []
    for row in rows:
        if row['action'] == 'OPEN' and row['path'] == 'FAR':
            check(row['light'] and row['kind'] == 'CROSS', 'EXTENSION_SIZE')
        if row['action'] != 'OPEN' or row['path'] == 'FAR':
            result.append(row)
        else:
            result.append(dict(row, action='SKIP', path='BLOCK', reason='EXTENSION_ONLY',
                               rejected=['EXTENSION_ONLY'], light=False))
    return result


class Split(holding.Trail):
    extensions = frozenset()

    def _protection(self, bar, gross, cross):
        if self._context.through in self.extensions:
            return holding.holding.Manager._protection(self, bar, gross, cross)
        return super()._protection(bar, gross, cross)


def build(inputs, points, snap, events, chosen):
    run = holding.build(inputs, points, snap, events, chosen)
    paths = {(e['contract'], AT(e['at']), e['source'], e['frequency']): e['path']
             for e in events if e['action'] == 'OPEN'}
    extended = {(row['contract'], at) for at, row in chosen.items()
                if paths[row['contract'], at, row['source'], row['frequency']] == 'FAR'}
    if snap['arm'] == 'only':
        check(len(extended) == len(chosen) and all(x['light'] for x in chosen.values()), 'EXTENSION_ONLY')
        return run
    check(snap['arm'] == 'split', 'SPLIT_ARM')
    policy = run.policy
    for key, physical in inputs[-1].items():
        manager = Split(physical, policy.book, policy.managed, 'daily', points[key])
        manager.trials = policy.managers[key].trials
        manager.extensions = frozenset(at for contract, at in extended if contract == key)
        check(not manager.trials & manager.extensions, 'TRIAL_CONFLICT')
        policy.managers[key] = manager
    return run


def prefix(rows, cuts):
    result = []
    for c in cuts:
        subset = [e for e in rows if e['contract'] == c['contract'] and e['trading_day'] <= c['through']]
        check(c['events'] == len(subset) and c['sha256'] == digest(subset), 'PARENT_PREFIX')
        result.append(dict(c, sha256=digest(restrict(subset))))
    return result


def freeze(source, rows, cuts, arm):
    fields = identity()
    frozen = dict(source, study=VERSION, arm=arm, parent=PARENT, parent_input=source['input_sha256'],
                  study_protocol=fields['study_protocol'], prefixes=cuts, filters=digest(rows),
                  modules=dict(source['modules'], **fields['pins']), holding=VERSION + '_' + arm)
    frozen.pop('input_sha256')
    frozen['input_sha256'] = digest(frozen)
    return frozen


def snapshot(frozen, rows, chosen, arm, ticks):
    fields = identity()
    check(frozen['arm'] == arm in ARMS and frozen['window'] in WINDOWS and ticks in TICKS
          and frozen['study'] == VERSION and frozen['parent'] == PARENT and frozen['filters'] == digest(rows)
          and frozen['study_protocol'] == fields['study_protocol'] and frozen['holding'] == VERSION + '_' + arm
          and frozen['receipt_policy'] == lab.first.settle.VERSION and frozen['add'] == study.execution.add.VERSION
          and frozen['entry'] == ['15m', '30m', '60m']
          and all(frozen['modules'][k] == v for k, v in fields['pins'].items())
          and frozen['input_sha256'] == digest({k: v for k, v in frozen.items() if k != 'input_sha256'}), 'SPLIT')
    return dict(study.old.snapshot(frozen, 'daily', ticks, chosen), decision_policy=VERSION + '_' + arm,
                position_policy=lab.VERSION + '_light_or_original')


def run(w, p, inputs, loader, parent):
    folder = ROOT / w / p
    check(folder == folder.resolve(), 'SPLIT_DIRECTORY')
    folder.mkdir(parents=True, exist_ok=True)
    start = identity()
    base, streams, cuts, points = lab.prepared(w, p, inputs, loader)
    original = streams['probe']
    source = lab.freeze(base, 'probe', original, cuts['probe'])
    selected = engine.select(inputs, original)
    for tick in TICKS:
        expected = parent['tables'][w][str(tick)]['probe']['accounts'][p]['run_id']
        check(digest(lab.snapshot(source, original, selected, 'probe', tick)) == expected, 'PARENT_RUN')
    runs = []
    for arm in ARMS:
        rows = restrict(original) if arm == 'only' else original
        chosen = engine.select(inputs, rows)
        frozen = freeze(source, rows, prefix(original, cuts['probe']) if arm == 'only' else cuts['probe'], arm)
        for tick in TICKS:
            with localcontext(Context(prec=28)):
                check(identity() == start and (arm != 'split' or selected == chosen), 'SPLIT_DRIFT')
                snap = snapshot(frozen, rows, chosen, arm, tick)
                runs.append(engine.one(folder, inputs, points, snap, rows, chosen, build))
                print('VERIFIED', w, p, arm, tick, flush=True)
            gc.collect()
    check(identity() == start, 'DRIFT')
    proof = dict(start, window=w, product=p, runs=runs)
    study.old.original.seal(folder / ('verified-' + digest(proof) + '.json'), proof)
    print('GROUP', w, p, len(runs), flush=True)


def launch():
    parser = argparse.ArgumentParser()
    parser.add_argument('window', choices=WINDOWS)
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
    parent = json.loads((lab.ROOT / ('report-' + PARENT + '.json')).read_bytes())
    check(digest(parent) == PARENT and parent['identity'] == lab.identity(), 'PARENT_REPORT')
    for p in args.products:
        with localcontext(Context(prec=28)):
            lab.dispatch(args.window, p, Path(os.environ['GUIYI_BACKTEST_PLUS_BUNDLE']),
                         lambda w, product, inputs, loader: run(w, product, inputs, loader, parent))
        gc.collect()


if __name__ == '__main__':
    launch()
