"""Post-hoc concentration test. Ineligible products remain in the original daily ranking."""
from dataclasses import replace
from decimal import Context, Decimal as D, localcontext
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
from app.backtest_center.plus_bundle_access import bundle_access
from app.backtest_center.plus_reconcile import MONEY_CONTEXT
from scripts.research import subing_breadth_portfolio as trial
from scripts.research import subing_breadth_replay as study
from scripts.research.subing_course_market import check
from scripts.research.subing_course_replay import seal

ARMS = ('baseline', 'width', 'adaptive')
EXCLUDED = ('jm', 'pp', 'ta')
ROOT = study.ROOT / 'stress'
WINDOW, VARIANT = trial.WINDOW, trial.VARIANT


def identity(arm):
    check(arm in ARMS, 'STRESS_ARM')
    protocol, = [r for r in (study.old.ROOT / 'docs/research/subing-breadth.md').read_text().splitlines()
                 if r.startswith('**固定排除试验**')]
    tag = trial.identity(arm)
    modules = dict(tag['modules'], **study.pins())
    for path in (Path(__file__), Path(trial.__file__)):
        modules[path.name] = sha256(path.read_bytes()).hexdigest()
    return dict(tag, arm=arm, modules=modules, stress=digest([study.protocol(), protocol]), excluded=list(EXCLUDED))


def prepare(product, bundle):
    inputs = trial.loader.load(product, bundle)
    ctx = study.old.context(WINDOW, product, inputs)
    base = study.old.prepare(WINDOW, product, inputs, trial.loader, VARIANT, ctx)
    variants = study.prepare(WINDOW, product, inputs, trial.loader, ctx, VARIANT)
    check(base[0]['input_sha256'] == variants['cash'][0]['parent_input'], 'BASE_INPUT')
    specs, segments, rank, minutes, physical = inputs
    for part in physical.values():
        del part.item
    compact = specs, segments, rank, trial.original.RiskMinutes(specs, minutes), physical
    return compact, ctx[-1], dict(baseline=base, width=variants['width'], adaptive=variants['adaptive'])


def sleeve(product, prepared, arm, ticks):
    inputs, points, variants = prepared
    frozen, events = variants[arm]
    cls = trial.shared.SharedSleeve
    if product not in EXCLUDED:
        if arm == 'baseline':
            return study.old.build(product, WINDOW, inputs, frozen, events, VARIANT, ticks, cls, points)
        return study.build(inputs, points, frozen, events, arm, ticks, VARIANT, cls)
    # Preserve the entire signal tape and assign an explicitly empty eligible schedule.
    if arm == 'baseline':
        parent = study.old.snapshot(frozen, VARIANT, ticks, study.signals.schedule(events, VARIANT))
    else:
        parent, _ = study.snapshot(frozen, events, arm, ticks, VARIANT)
    snap = dict(parent, parent_selected=parent['selected'], selected=digest([]),
                decision_policy=parent['decision_policy'] + '_no_entry')
    uid = digest(snap)
    specs, segments, rank, minutes, physical = inputs
    legs = [(replace(c, initial_capital=D('1000000'), slippage_ticks=ticks,
                     strategy_id=snap['decision_policy']), p, cost) for c, p, cost in specs]
    config = replace(legs[0][0], end=legs[-1][0].end)
    run = cls(config, uid, legs, {c.contract: fee for c, _, fee in legs}, segments, rank, snap, lambda _: None)
    run.schedule, run.filters, run.minutes, run.applications = {}, events, minutes, []
    run.policy = study.management.Policy(uid, legs, physical, run.schedule, ticks, VARIANT, points)
    return run


def one(prepared, labels, tag, ticks, folder):
    arm = tag['arm']
    books = {p: sleeve(p, data, arm, ticks) for p, data in prepared.items()}
    snap = trial.original.snapshot(books, labels, tag['modules'], ticks, VARIANT)
    snap.update(tag)
    uid = digest(snap)
    path = folder / (uid + '.json')
    check(path.resolve() == path and tag == identity(arm), 'STRESS_ID')
    print('START', arm, ticks, uid, flush=True)
    if not path.exists():
        result = trial.shared.run_shared(books, snap)
        check(tag == identity(arm) and digest(snap) == uid, 'STRESS_CHANGED')
        seal(path, dict(run_id=uid, snapshot=snap, result=result, result_sha256=digest(result)))
        del result
    rec = json.loads(path.read_bytes())
    check(rec['run_id'] == uid == digest(rec['snapshot']) and digest(rec['result']) == rec['result_sha256'],
          'STRESS_RESULT')
    with localcontext(MONEY_CONTEXT):
        stats = trial.original.verify(rec['result'], books, snap)
    check(all(not rec['result']['applications'][p] and D(stats['by_product'][p]['net']) == 0
              for p in EXCLUDED), 'BLOCKED_OPEN')
    proof = dict(run_id=uid, result_sha256=rec['result_sha256'], **stats)
    seal(folder / (uid + '.audit'), proof)
    print('VERIFIED', arm, ticks, stats['wins'], stats['closed'], stats['net'], stats['drawdown_pct'], flush=True)
    return dict(run_id=uid, ticks=ticks, audit_sha256=digest(proof), result_sha256=rec['result_sha256'])


def main():
    if sys.argv[1:] != ['--native']:
        check(not sys.argv[1:], 'STRESS_NO_ARGUMENTS')
        from app.api.workstation_settings import PLUS, PROFILE, profile
        from app.runtime_handover import runtime_directory
        settings, _ = profile(runtime_directory() / PROFILE)
        exe = settings['GUIYI_BACKTEST_PLUS_PYTHON']
        os.execve(exe, [exe, '-B', '-u', __file__, '--native'],
                  {**os.environ, **{k: settings[k] for k in PLUS}, 'V5_API_LIB': sysconfig.get_path('purelib')})
    import hdf5plugin  # noqa: F401
    current = Path(os.environ['GUIYI_BACKTEST_PLUS_BUNDLE'])
    bundle, = {trial.loader.bundle_for(p, current) for p in study.PRODUCTS}
    tags = {a: identity(a) for a in ARMS}
    labels = trial.focus(WINDOW)
    with bundle_access(bundle):
        prepared = {}
        for product in study.PRODUCTS:
            with localcontext(Context(prec=28)):
                prepared[product] = prepare(product, bundle)
            gc.collect()
            print('INPUT', product, len(prepared), flush=True)
        for arm, tag in tags.items():
            folder = ROOT / arm
            check(folder.resolve() == folder, 'STRESS_FOLDER')
            folder.mkdir(parents=True, exist_ok=True)
            runs = []
            for ticks in (1, 2):
                with localcontext(Context(prec=28)):
                    runs.append(one(prepared, labels, tag, ticks, folder))
                gc.collect()
            check(tag == identity(arm), 'STRESS_MODULES')
            group = dict(tag, runs=runs)
            seal(folder / ('verified-' + digest(group) + '.json'), group)


if __name__ == '__main__':
    main()
