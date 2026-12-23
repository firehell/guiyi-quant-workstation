"""Apply the predeclared entry comparisons to the separate, fixed historical transfer cohort."""
import argparse
from decimal import Context, localcontext
import gc
import os
from pathlib import Path
import sys
import sysconfig

if __name__ == '__main__' and '--native' in sys.argv:
    sys.path.append(os.environ['V5_API_LIB'])

from app.backtest_center.codec import digest
from scripts.research import subing_entrylab_holding as holding, subing_entrylab_replay as replay
from scripts.research import subing_entrylab_transfer as transfer, subing_evolve_engine as engine
from scripts.research.subing_course_market import check
from scripts.research.subing_dynamic_report import unique_proof, validate_cuts
from scripts.research.subing_evolve_engine import AT, TICKS, study

ROOT = replay.ROOT
PRODUCTS = ('ps', 'lc', 'sh', 'sm', 'si')
WINDOWS = ('transfer',)
ARMS = ('rules', *replay.ARMS)
PIN = '185fdf051ed5ec29242fade769e218c1452af9b924c19a9ef920af42423f5c50'


def identity():
    fields = replay.identity()
    return dict(fields, cohort=PIN, pins=dict(fields['pins'], **engine.pins([__file__, transfer.__file__])))


def cohort():
    lock = transfer.locked(PIN)
    covered, missing = set(lock['manifests']), set(lock['missing'])
    check(PRODUCTS == transfer.PRODUCTS and not covered & missing and covered | missing == set(PRODUCTS)
          and not set(study.PRODUCTS) & set(PRODUCTS) and digest(lock) == PIN
          and (transfer.START, transfer.END, transfer.DAYS) == ('2025-01-08', '2026-04-08', 300)
          and transfer.DATA == ROOT / 'transfer' == transfer.DATA.resolve(), 'TRANSFER_LOCK')
    return lock


def derive(inputs, raw, points, labels):
    check(labels is None, 'TRANSFER_LABELS')
    control = study.rules.produce(inputs[-1], raw, points, labels)['rules']
    variants = replay.derive(inputs, raw, points, labels)
    check(tuple(variants) == replay.ARMS and 'rules' not in variants, 'TRANSFER_ARMS')
    check(all([replay.original(e) for e in rows] == control for rows in variants.values()), 'TRANSFER_PARENT')
    return dict(rules=control, **variants)


def freeze(base, arm, rows, cuts, chosen):
    fields = identity()
    frozen = dict(base, study=replay.VERSION, study_protocol=fields['study_protocol'], cohort=PIN, arm=arm,
                  prior=fields['prior'], control_filters=digest([replay.original(e) for e in rows]),
                  filters=digest(rows), prefixes=cuts, entry=['15m', '30m', '60m'],
                  holding=holding.VERSION if arm == 'trail' else study.execution.holding.VERSION,
                  add=study.execution.add.VERSION, receipt_policy=holding.settle.VERSION,
                  modules=dict(base['modules'], **fields['pins']))
    frozen['input_sha256'] = digest(frozen)
    return frozen


def snapshot(frozen, events, chosen, arm, ticks):
    check(frozen['window'] in WINDOWS and frozen['product'] in PRODUCTS and frozen['cohort'] == PIN
          and (frozen['start'], frozen['end']) == (transfer.START, transfer.END)
          and frozen['prior'] == replay.settle.dev.PRIOR
          and frozen['control_filters'] == digest([replay.original(e) for e in events])
          and frozen['study'] == replay.VERSION and frozen['study_protocol'] == replay.protocol()
          and frozen['arm'] == arm in ARMS and ticks in TICKS and frozen['filters'] == digest(events)
          and frozen['input_sha256'] == digest({k: v for k, v in frozen.items() if k != 'input_sha256'})
          and frozen['receipt_policy'] == holding.settle.VERSION and frozen['add'] == study.execution.add.VERSION
          and frozen['holding'] == (holding.VERSION if arm == 'trail' else study.execution.holding.VERSION)
          and frozen['entry'] == ['15m', '30m', '60m'] and frozen['preopen'] == digest(None)
          and all(frozen['modules'][k] == v for k, v in identity()['pins'].items()), 'TRANSFER_INPUT')
    return dict(study.old.snapshot(frozen, 'daily', ticks, chosen), decision_policy=replay.VERSION + '_' + arm,
                position_policy='conditional_one_lot_and_rebreak_v1')


def group(product):
    check(product in cohort()['manifests'], 'TRANSFER_MISSING')
    folder = transfer.DATA / product
    check(folder == folder.resolve(), 'TRANSFER_PATH')
    _, proof = unique_proof(folder, window='transfer', product=product, **identity())
    _check_count(proof['runs'])
    return proof['runs']


def _check_count(runs):
    check(len(runs) == len({r['run_id'] for r in runs}) == len(ARMS) * len(TICKS), 'TRANSFER_COUNT')


def verify(product):
    """Read frozen paired accounts in declared order. No execution or pricing."""
    runs = group(product)
    lock = cohort()
    for arm, ticks, record, stats in _checked_runs(transfer.DATA / product, product, lock['manifests'][product], runs):
        _minutes(record['snapshot'], lock['verified'][product])
        yield arm, ticks, record, stats


def _minutes(base, verified):
    check(base['risk_minutes'] == verified['minutes'] and base['interest'] == verified['interest'],
          'TRANSFER_MINUTES')


def _checked_runs(folder, product, manifest, runs):
    from scripts.research.subing_relearn_report import FIELDS, META
    _check_count(runs)
    items = iter(runs)
    anchor = force = None
    for arm in ARMS:
        for ticks in TICKS:
            record, stats = engine.read(folder, next(items))
            snap, body = record['snapshot'], record['result']['report']
            frozen = {k: v for k, v in snap.items() if k not in META - {'input_sha256'}}
            chosen = {AT(x['at']): {k: v for k, v in x.items() if k != 'status'} for x in body['applications']}
            if anchor is None:
                anchor = snap
            check(snap['product'] == product and snap['rank'] == manifest['rank'] and snap['factors'] == manifest['pins']
                  and snap['control_filters'] == anchor['filters']
                  and all(snap[k] == anchor[k] for k in (*FIELDS, 'reference_input', 'interest'))
                  and stats['audit_pins'] == study.old.audit_pins() and stats['days'] == transfer.DAYS
                  and stats['fills'] == len(body['native_fills']) and len(chosen) == len(body['applications'])
                  and snap == snapshot(frozen, body['filters'], chosen, arm, ticks), 'TRANSFER_RECEIPT')
            validate_cuts(snap['prefixes'], body['filters'], anchor['prefixes'])
            if arm == 'force':
                force = snap
            if arm == 'trail':
                check(force and all(snap[k] == force[k] for k in ('selected', 'filters')), 'TRANSFER_TRAIL')
            if ticks == 1:
                pair = snap
            else:
                check(all(snap[k] == pair[k] for k in ('input_sha256', 'selected')), 'TRANSFER_COST_PAIR')
            yield arm, ticks, record, stats


def dispatch(product, current, dry):
    """The development CLI is scoped to its original 20 products. Reuse its frame, prefix and native Run."""
    lock = cohort()
    folder = transfer.DATA / product
    check(product in lock['manifests'] and folder == folder.resolve(), 'TRANSFER_SCOPE')
    start = identity()
    with transfer.exact(product, current) as bundle:
        inputs = transfer.load(product, bundle, lock)
        base, streams, cuts, points = engine.frame('transfer', product, inputs, transfer, derive)
        manifest = lock['manifests'][product]
        _minutes(base, lock['verified'][product])
        check(tuple(streams) == ARMS and len(inputs[2]) == transfer.DAYS
              and base['rank'] == manifest['rank'] and base['factors'] == manifest['pins'], 'TRANSFER_PHYSICAL')
        if not dry:
            folder.mkdir(parents=True, exist_ok=True)
        runs = []
        for arm, rows in streams.items():
            chosen = engine.select(inputs, rows)
            frozen = freeze(base, arm, rows, cuts[arm], chosen)
            for ticks in TICKS:
                with localcontext(Context(prec=28)):
                    check(start == identity(), 'NATIVE_DRIFT')
                    snap = snapshot(frozen, rows, chosen, arm, ticks)
                    if not dry:
                        runs.append(engine.one(folder, inputs, points, snap, rows, chosen, holding.build))
                        print('VERIFIED', 'transfer', product, arm, ticks, flush=True)
                gc.collect()
        check(start == identity() and lock == cohort(), 'NATIVE_DRIFT')
        if dry:
            print('INPUT_CHECK', 'transfer', product, transfer.DAYS, flush=True)
            return
        proof = dict(start, window='transfer', product=product, runs=runs)
        study.old.original.seal(folder / ('verified-' + digest(proof) + '.json'), proof)
        check(group(product) == runs, 'TRANSFER_GROUP')
        print('GROUP', 'transfer', product, len(runs), flush=True)


def launch():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('window', choices=WINDOWS)
    parser.add_argument('products', nargs='+', choices=PRODUCTS)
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
            dispatch(p, Path(os.environ['GUIYI_BACKTEST_PLUS_BUNDLE']), args.check)
        gc.collect()


if __name__ == '__main__':
    launch()
