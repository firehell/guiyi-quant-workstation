"""Entry-only research on the sealed far_before Backtest Center policy."""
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
from scripts.research import subing_quality_timing as control, subing_breakout_evidence as evidence
from scripts.research import subing_breakout_signals as signals, subing_entrylab_signals as entries
from scripts.research.subing_course_market import check
from scripts.research.subing_evolve_engine import TICKS, study

prior, engine, lab = control.prior, control.engine, control.lab
BASE, = control.ARMS
ARMS, WINDOWS = signals.ARMS, control.source.WINDOWS
VERSION = 'subing_breakout_v1'
ROOT = study.old.ROOT / 'output/subing-breakout-20261223'
DOC = study.old.ROOT / 'docs/research/subing-breakout.md'
PARENT = 'd144336586e9a0a07a358f365c0464e9c39a819c12cc0bd61fde1461235564a7'


def parent():
    data = json.loads((control.source.ROOT / f'report-{PARENT}.json').read_bytes())
    check(digest(data) == PARENT and data['identity']['timing'] == control.identity(), 'BREAKOUT_PARENT')
    return data


def identity():
    fields = control.identity()
    header, _ = DOC.read_bytes().split('\n## 结果'.encode(), 1)
    fields['pins'].update(engine.pins([__file__, signals.__file__, evidence.__file__, entries.__file__]))
    return dict(fields, parent=PARENT, study_protocol=sha256(header).hexdigest())


def derive(inputs, raw, points, labels):
    streams = lab.derive(inputs, raw, points, labels)
    check(tuple(streams) == lab.ARMS and streams['probe'] == streams['trail'], 'BREAKOUT_STREAM')
    rows = streams['hour']
    proofs = []
    for e in rows:
        if e['action'] != 'OPEN':
            continue
        part = inputs[-1][e['contract']]
        key = {k: e[k] for k in ('contract', 'source', 'at', 'side', 'trading_day')}
        proofs.append(dict(key, facts=evidence.observe(part, inputs[3], e)))
    return dict(hour=rows, proofs=proofs)


def snapshot(before, arm, events, cuts, feature_pin, chosen, tick):
    fields = identity()
    frozen = {k: v for k, v in before.items() if k not in prior.protocol.META}
    check(arm in ARMS and before['arm'] == BASE and before['study'] == before['holding'] == control.VERSION
          and tick == before['ticks'] in TICKS and before['entry'] == ['60m']
          and digest(frozen) == before['input_sha256'] and all(x['frequency'] == '60m' for x in chosen.values()),
          'BREAKOUT_SOURCE')
    frozen.update(arm=arm, parent=PARENT, parent_input=before['input_sha256'], study=VERSION,
                  study_protocol=fields['study_protocol'], modules=dict(before['modules'], **fields['pins']),
                  prefixes=cuts, filters=digest(events), entry_evidence=feature_pin)
    frozen['input_sha256'] = digest(frozen)
    snap = dict(study.old.snapshot(frozen, 'daily', tick, chosen), decision_policy=VERSION + '_' + arm,
                position_policy=before['position_policy'])
    allowed = {'arm', 'study', 'modules', 'study_protocol', 'decision_policy', 'parent', 'parent_input',
               'input_sha256', 'selected', 'filters', 'prefixes'}
    check(set(snap) == set(before) | {'entry_evidence'} and {k for k in before if snap[k] != before[k]} <= allowed,
          'BREAKOUT_DIFF')
    return snap


def build(inputs, points, snap, events, chosen):
    """Preserve the real study identity, and install exactly the original manager and trial guard."""
    check(snap['arm'] in ARMS and snap['holding'] == control.VERSION, 'BREAKOUT_HOLDING')
    run = prior.policy.parent.build(inputs, points, snap, events, chosen)
    paths = prior.policy.routes(events, chosen)
    policy = run.policy
    for k, part in inputs[-1].items():
        manager = control.Manager(part, policy.book, policy.managed, 'daily', points[k])
        manager.arm, manager.paths, manager.trials = 'far_warn', paths.get(k, {}), policy.managers[k].trials
        check(manager.trials == {t for t, path in manager.paths.items() if path == 'TACTICAL'}, 'BREAKOUT_TRIAL')
        policy.managers[k] = manager
    return run


def run(w, p, inputs, loader, parents, dry):
    folder = ROOT / w / p
    check(folder.resolve() == folder, 'PATH')
    archive, first, plain, locked = parents
    start = identity()
    base, streams, cuts, points = engine.frame(w, p, inputs, loader, derive)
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
        check(digest(anchors[tick]) == ref['run_id'], 'BREAKOUT_CONTROL')
    features = dict(rows=streams['proofs'], prefixes=cuts['proofs'], product=p, window=w)
    pin = digest(features)
    if not dry:
        folder.mkdir(parents=True, exist_ok=True)
        study.old.original.seal(folder / ('entry-' + pin + '.json'), features)
    runs = []
    for arm in ARMS:
        events, prefixes = signals.transform(rows, features['rows'], cuts['hour'], arm)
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
