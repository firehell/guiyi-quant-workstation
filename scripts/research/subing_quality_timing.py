"""Final timing contrast. Only change one-lot FAR management before a completed transfer."""
import argparse
from decimal import Context, localcontext
import gc
import json
from hashlib import sha256
import os
from pathlib import Path
import sys
import sysconfig

if __name__ == '__main__' and '--native' in sys.argv:
    sys.path.append(os.environ['V5_API_LIB'])

from app.backtest_center.codec import digest
from scripts.research import subing_quality_extension as previous
from scripts.research.subing_course_market import check
from scripts.research.subing_evolve_engine import TICKS, study

source, prior, engine, lab = previous.source, previous.prior, previous.engine, previous.lab
ARMS = ('far_before',)
VERSION = 'subing_quality_timing_v1'
ROOT = source.ROOT / 'timing'
PARENT = 'fa84dab444d4fb19e469360b5ae9865562e0a7adfab9110924635be1b4811067'


class Manager(previous.Manager):
    def _protection(self, bar, gross, cross):
        if bar.frequency == '60m' and self.state.period.handover_evidence_id is None:
            return super()._protection(bar, gross, cross)
        check(bar.frequency == '1d' and self.state.period.handover_evidence_id is not None, 'TIMING_PERIOD')
        return source.policy.Manager._protection(self, bar, gross, cross)


def build(inputs, points, snap, events, chosen):
    check(snap['arm'] in ARMS, 'TIMING_ARM')
    run = prior.policy.parent.build(inputs, points, snap, events, chosen)
    paths = prior.policy.routes(events, chosen)
    for k, part in inputs[-1].items():
        policy = run.policy
        m = Manager(part, policy.book, policy.managed, 'daily', points[k])
        m.arm, m.paths, m.trials = 'far_warn', paths.get(k, {}), policy.managers[k].trials
        check(m.trials == {t for t, path in m.paths.items() if path == 'TACTICAL'}, 'TIMING_TRIAL')
        policy.managers[k] = m
    return run


def parent():
    data = json.loads((source.ROOT / f'report-{PARENT}.json').read_bytes())
    check(digest(data) == PARENT and data['identity'] == dict(main=source.identity(), extension=previous.identity()),
          'TIMING_PARENT')
    return data


def identity():
    fields = previous.identity()
    text = source.DOC.read_bytes().split('### 交接前后分拆约定'.encode(), 1)[1]
    hypothesis, _ = text.split('### 分拆结果'.encode(), 1)
    fields['pins'].update(engine.pins([__file__]))
    return dict(fields, parent=PARENT, study_protocol=sha256(hypothesis).hexdigest())


def snapshot(before, arm, rows, chosen, tick, report):
    reference = previous.snapshot(before, 'far_warn', rows, chosen, tick)
    ref = report['tables'][before['window']][str(tick)]['far_warn']['accounts'][before['product']]
    check(arm in ARMS and ref['run_id'] == digest(reference), 'TIMING_REF')
    meta = identity()
    frozen = {k: v for k, v in reference.items() if k not in prior.protocol.META}
    frozen.update(study=VERSION, arm=arm, parent=PARENT, parent_input=reference['input_sha256'],
                  study_protocol=meta['study_protocol'], modules=dict(reference['modules'], **meta['pins']),
                  holding=VERSION)
    frozen['input_sha256'] = digest(frozen)
    snap = dict(study.old.snapshot(frozen, 'daily', tick, chosen),
                decision_policy=VERSION, position_policy=before['position_policy'])
    changed = {'arm', 'study', 'modules', 'study_protocol', 'holding', 'decision_policy',
               'parent', 'parent_input', 'input_sha256'}
    check(snap.keys() == reference.keys() and {k for k in reference if reference[k] != snap[k]} == changed, 'TIMING_DIFF')
    return snap


def run(w, p, inputs, loader, parents, dry):
    folder = ROOT / w / p
    check(folder.resolve() == folder, 'PATH')
    archive, plain, locked = parents
    start = identity()
    base, streams, cuts, points = lab.prepared(w, p, inputs, loader)
    rows = streams['hour']
    hour = lab.freeze(base, 'hour', rows, cuts['hour'])
    selected = engine.select(inputs, rows)
    anchors = {}
    for tick in TICKS:
        uid = locked['tables'][w][str(tick)]['hour']['accounts'][p]['run_id']
        original = prior.reference.snapshot(hour, rows, selected, tick, uid)
        expected = plain['tables'][w][str(tick)]['accounts'][p]
        before = prior.snapshot(original, rows, selected, tick, expected['run_id'])
        ref = archive['tables'][w][str(tick)][prior.ARM]['accounts'][p]
        check(digest(before) == ref['run_id'], 'QUALITY_CONTROL')
        anchors[tick] = before
    if not dry:
        folder.mkdir(parents=True, exist_ok=True)
    runs = []
    for arm in ARMS:
        for tick in TICKS:
            with localcontext(Context(prec=28)):
                snap = snapshot(anchors[tick], arm, rows, selected, tick, archive)
                check(identity() == start, 'DRIFT')
                if not dry:
                    runs.append(engine.one(folder, inputs, points, snap, rows, selected, build))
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
    parser.add_argument('window', choices=source.WINDOWS)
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
