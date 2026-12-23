"""Post-hoc extension tests for one-lot breakouts. Only the 60m control supplies signals."""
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
from scripts.research import subing_quality_replay as source
from scripts.research.subing_course_market import check
from scripts.research.subing_evolve_engine import TICKS, study

prior, lab, engine = source.prior, source.lab, source.engine
ARMS = ('far_warn', 'far_local')
VERSION, WARN = 'subing_quality_far_v1', 'QUALITY_FAR_FIRST_ADVERSE_CLOSE'
ROOT = source.ROOT / 'extension'


class Manager(source.policy.Manager):
    def _promote(self, bar, gross):
        if self.arm == 'far_local' and self._route() == 'FAR':
            return None
        return super()._promote(bar, gross)

    def _protection(self, bar, gross, cross):
        hard, soft = super()._protection(bar, gross, cross)
        if (hard or self.pending or self.arm != 'far_warn' or self._route() != 'FAR' or self.episode.breaks):
            return hard, soft
        prev, cur = self.physical.pair(bar.frequency, bar.end)
        check(self.state.quantity == 1 and prev.known_at < bar.end and bar.source == cur.source
              and bar.frequency in ('60m', '1d'), 'FAR_PREFIX')
        breached = bar.close < prev.low if self.state.exit_state.side == 'LONG' else bar.close > prev.high
        return WARN if breached else None, soft


def build(inputs, points, snap, events, chosen):
    paths = prior.policy.routes(events, chosen)
    run = prior.policy.parent.build(inputs, points, snap, events, chosen)
    policy = run.policy
    for k, part in inputs[-1].items():
        manager = Manager(part, policy.book, policy.managed, 'daily', points[k])
        manager.arm, manager.paths = snap['arm'], paths.get(k, {})
        manager.trials = policy.managers[k].trials
        check(manager.trials == {at for at, path in manager.paths.items() if path == 'TACTICAL'}, 'FAR_TRIAL')
        policy.managers[k] = manager
    return run


def identity():
    fields = source.identity()
    text = source.DOC.read_bytes().split('### 延伸试仓补验约定'.encode(), 1)[1]
    hypothesis, _ = text.split('### 核验读回'.encode(), 1)
    fields['pins'].update(engine.pins([__file__]))
    return dict(fields, study_protocol=sha256(hypothesis).hexdigest())


def snapshot(before, arm, rows, chosen, tick):
    meta = identity()
    check(arm in ARMS and before['study'] == prior.VERSION and before['arm'] == prior.ARM
          and before['holding'] == prior.main.VERSION + '_trend_local' and before['entry'] == ['60m']
          and before['filters'] == digest(rows) and before['ticks'] == tick in TICKS, 'FAR_BEFORE')
    frozen = {k: v for k, v in before.items() if k not in prior.protocol.META}
    check(digest(frozen) == before['input_sha256'], 'FAR_SOURCE')
    frozen.update(parent=source.PARENT, parent_input=before['input_sha256'], study=VERSION, arm=arm,
                  study_protocol=meta['study_protocol'], modules=dict(before['modules'], **meta['pins']),
                  holding=VERSION + '_' + arm)
    frozen['input_sha256'] = digest(frozen)
    snap = dict(study.old.snapshot(frozen, 'daily', tick, chosen),
                decision_policy=VERSION + '_' + arm, position_policy=before['position_policy'])
    changed = {'arm', 'study', 'modules', 'study_protocol', 'holding', 'decision_policy',
               'parent', 'parent_input', 'input_sha256'}
    check(snap.keys() == before.keys() and {k for k in before if before[k] != snap[k]} == changed, 'FAR_DIFF')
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
                snap = snapshot(anchors[tick], arm, rows, selected, tick)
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
    parents = source.parent(), prior.parent(), prior.reference.parent()
    for p in args.products:
        with localcontext(Context(prec=28)):
            lab.dispatch(args.window, p, Path(os.environ['GUIYI_BACKTEST_PLUS_BUNDLE']),
                         lambda w, product, inputs, loader: run(w, product, inputs, loader, parents, args.check))
        gc.collect()


if __name__ == '__main__':
    launch()
