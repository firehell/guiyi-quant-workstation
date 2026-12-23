"""Post-hoc surge comparisons on the archived study. Entry choices only."""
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
from scripts.research import subing_breakout_replay as source
from scripts.research.subing_course_market import check
from scripts.research.subing_evolve_engine import TICKS, study

prior, engine, lab, control = source.prior, source.engine, source.lab, source.control
BASE, WINDOWS = source.BASE, source.WINDOWS
ARMS = ('skip_surge', 'brief_surge', 'unbacked')
VERSION = 'subing_surge_diagnostic_v1'
ROOT = source.ROOT / 'surge'
PARENT = 'dafddb0db242eb9ea6bf2ef52994483c8f2f41361dde8e727c10ed4b3788dbb8'


def parent():
    data = json.loads((source.ROOT / f'report-{PARENT}.json').read_bytes())
    check(digest(data) == PARENT and data['identity'] == source.identity(), 'SURGE_PARENT')
    return data


def identity():
    fields = source.identity()
    body = source.DOC.read_bytes().split('### 事后补验约定'.encode(), 1)[1]
    header, _ = body.split('### 事后补验结果'.encode(), 1)
    fields['pins'].update(engine.pins([__file__]))
    return dict(fields, parent=PARENT, study_protocol=sha256(header).hexdigest())


def change(rows, proofs, arm):
    check(arm in ARMS, 'SURGE_ARM')
    # Reuse the original joins, parent eligibility and exact volume checks, without imposing its filter.
    checked = source.signals.change(rows, proofs, 'triple')
    it = iter(proofs)
    revised = []
    for e, tested in zip(rows, checked, strict=True):
        if e['action'] != 'OPEN':
            revised.append(e)
            continue
        facts = next(it)['facts']
        active = facts['interest'] is False if arm == 'unbacked' else e['path'] == 'TREND'
        if not active or tested['action'] != 'OPEN':
            revised.append(e)
        elif arm == 'brief_surge' and source.signals.short_eligible(e):
            revised.append(dict(e, light=True, path='TACTICAL'))
        else:
            why = 'SURGE_NOT_BACKED' if arm == 'unbacked' else 'TREND_SURGE'
            revised.append(dict(e, path='BLOCK', action='SKIP', reason=why, rejected=[why], light=False))
    return revised


def transform(rows, proofs, prefixes, arm):
    events, cuts = change(rows, proofs, arm), []
    check(prefixes, 'SURGE_PREFIXES')
    for cut in prefixes:
        def clip(items):
            return [r for r in items if r['contract'] == cut['contract'] and r['trading_day'] <= cut['through']]
        before = clip(rows)
        check(len(before) == cut['events'] and digest(before) == cut['sha256'], 'SURGE_CUT')
        early = change(before, clip(proofs), arm)
        check(early == clip(events), 'SURGE_PREFIX')
        cuts.append(dict(cut, sha256=digest(early)))
    return events, cuts


def snapshot(before, arm, events, cuts, feature_pin, chosen, tick):
    fields = identity()
    frozen = {k: v for k, v in before.items() if k not in prior.protocol.META}
    check(arm in ARMS and before['arm'] == BASE and before['study'] == before['holding'] == control.VERSION
          and tick == before['ticks'] in TICKS and before['entry'] == ['60m']
          and digest(frozen) == before['input_sha256'] and all(x['frequency'] == '60m' for x in chosen.values()),
          'SURGE_SOURCE')
    frozen.update(arm=arm, parent=PARENT, parent_input=before['input_sha256'], study=VERSION,
                  study_protocol=fields['study_protocol'], modules=dict(before['modules'], **fields['pins']),
                  prefixes=cuts, filters=digest(events), entry_evidence=feature_pin)
    frozen['input_sha256'] = digest(frozen)
    snap = dict(study.old.snapshot(frozen, 'daily', tick, chosen), decision_policy=VERSION + '_' + arm,
                position_policy=before['position_policy'])
    allowed = {'arm', 'study', 'modules', 'study_protocol', 'decision_policy', 'parent', 'parent_input',
               'input_sha256', 'selected', 'filters', 'prefixes'}
    check(set(snap) == set(before) | {'entry_evidence'} and {k for k in before if snap[k] != before[k]} <= allowed,
          'SURGE_DIFF')
    return snap


def build(inputs, points, snap, events, chosen):
    """Preserve the real study identity, and install exactly the original manager and trial guard."""
    check(snap['arm'] in ARMS and snap['holding'] == control.VERSION, 'SURGE_HOLDING')
    run = prior.policy.parent.build(inputs, points, snap, events, chosen)
    paths = prior.policy.routes(events, chosen)
    policy = run.policy
    for k, part in inputs[-1].items():
        manager = control.Manager(part, policy.book, policy.managed, 'daily', points[k])
        manager.arm, manager.paths, manager.trials = 'far_warn', paths.get(k, {}), policy.managers[k].trials
        check(manager.trials == {t for t, path in manager.paths.items() if path == 'TACTICAL'}, 'SURGE_TRIAL')
        policy.managers[k] = manager
    return run


def run(w, p, inputs, loader, parents, dry):
    folder = ROOT / w / p
    check(folder.resolve() == folder, 'PATH')
    archive, first, plain, locked = parents
    start = identity()
    base, streams, cuts, points = engine.frame(w, p, inputs, loader, source.derive)
    if w == 'transfer':
        lock = lab.cross.cohort()
        lab.cross._minutes(base, lock['verified'][p])
        check(len(inputs[2]) == lab.cross.transfer.DAYS and base['rank'] == lock['manifests'][p]['rank']
              and base['factors'] == lock['manifests'][p]['pins'], 'TRANSFER_MATCH')
    rows = streams['hour']
    hour = lab.freeze(base, 'hour', rows, cuts['hour'])
    selected = engine.select(inputs, rows)
    anchors = {}
    for tick in TICKS:
        uid = locked['tables'][w][str(tick)]['hour']['accounts'][p]['run_id']
        original = prior.reference.snapshot(hour, rows, selected, tick, uid)
        expected = plain['tables'][w][str(tick)]['accounts'][p]
        before = prior.snapshot(original, rows, selected, tick, expected['run_id'])
        ref = archive['tables'][w][str(tick)][BASE]['accounts'][p]
        anchors[tick] = control.snapshot(before, BASE, rows, selected, tick, first)
        check(digest(anchors[tick]) == ref['run_id'], 'SURGE_CONTROL')
    features = dict(rows=streams['proofs'], prefixes=cuts['proofs'], product=p, window=w)
    pin = digest(features)
    if not dry:
        folder.mkdir(parents=True, exist_ok=True)
    check(all(archive['tables'][w][str(t)][BASE]['checks'][p]['evidence'] == pin for t in TICKS),
          'SURGE_ORIGINAL_EVIDENCE')
    runs = []
    for arm in ARMS:
        events, prefixes = transform(rows, features['rows'], cuts['hour'], arm)
        chosen = engine.select(inputs, events)
        prior.policy.routes(events, chosen)
        for tick in TICKS:
            with localcontext(Context(prec=28)):
                snap = snapshot(anchors[tick], arm, events, prefixes, pin, chosen, tick)
                check(identity() == start, 'DRIFT')
                if not dry:
                    runs.append(engine.one(folder, inputs, points, snap, events, chosen, build))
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
    parents = parent(), control.parent(), prior.parent(), prior.reference.parent()
    for p in args.products:
        with localcontext(Context(prec=28)):
            lab.dispatch(args.window, p, Path(os.environ['GUIYI_BACKTEST_PLUS_BUNDLE']),
                         lambda w, product, inputs, loader: run(w, product, inputs, loader, parents, args.check))
        gc.collect()


if __name__ == '__main__':
    launch()
