"""Common Backtest Center dispatch, immutable receipts and cutoffs for the two research stages."""
import argparse
from decimal import Context, Decimal as D, localcontext
import gc
from hashlib import sha256
import json
import os
from pathlib import Path
import sys
import sysconfig
from types import SimpleNamespace

from app.backtest_center.codec import digest
from scripts.research import subing_relearn_replay as study
from scripts.research.subing_course_market import check
from scripts.research.subing_dynamic_audit import audit
from scripts.research.subing_dynamic_report import read, validate_cuts

AT = study.AT
TICKS = (1, 2)


def pins(paths):
    return {Path(f).name: sha256(Path(f).read_bytes()).hexdigest() for f in (Path(__file__), *paths)}


def prefix(inputs, ctx, samples, streams, derive):
    """Rebuild the indicators' consumer from a strict prefix with no future minutes or later segments."""
    labels, groups, _, _ = ctx
    proofs = {a: [] for a in streams}
    for cut in samples:
        key, day = cut['contract'], cut['through']
        rank = [row for row in groups[key] if row['trading_day'] <= day]
        stop = AT(groups[key][len(rank)]['first_session_open'])
        part = inputs[-1][key]

        def clip(rows):
            return [r for r in rows if r['trading_day'] <= day and AT(r['bar_end']) < stop
                    and AT(r['confirmed_at']) < stop]

        data = {f: clip(v) for f, v in part.data.items()}
        item = dict(product=part.product, physical_contract=key, frequencies={f: dict(bars=v) for f, v in data.items()},
                    crossings={f: clip(rows) for f, rows in part.item['crossings'].items()})
        physical = {key: SimpleNamespace(contract=key, product=part.product, data=data, item=item,
                                         ends={f: [AT(r['bar_end']) for r in rows] for f, rows in data.items()})}
        past = {d: v for d, v in labels.items() if d <= day} if labels else None
        points = study.signals.structures(physical)
        raw = study.signals.observations(physical, rank, points, past, 'daily')
        check(digest(raw) == cut['sha256'], 'DYNAMIC_PREFIX')
        minutes = {k: mark for k, mark in inputs[3].items() if k[0] == key and k[1] < stop
                   and str(mark.execution.bar.trading_day) <= day}
        early = derive((inputs[0], inputs[1], rank, minutes, physical), raw, points, past)
        check(early.keys() == streams.keys(), 'PREFIX_GROUP')
        for arm, rows in early.items():
            full = [r for r in streams[arm] if r['contract'] == key and r['trading_day'] <= day]
            check(full == rows, 'DECISION_PREFIX')
            proofs[arm].append(dict(cut, events=len(rows), sha256=digest(rows)))
    check(samples, 'NO_CUTS')
    return proofs


def frame(window, product, inputs, loader, derive):
    ctx = study.old.context(window, product, inputs)
    base, raw = study.old.prepare(window, product, inputs, loader, 'daily', ctx)
    original = base.pop('input_sha256')
    streams = derive(inputs, raw, ctx[-1], ctx[0])
    cuts = prefix(inputs, ctx, base['prefixes'], streams, derive)
    base.update(reference_input=original, interest=study.validate_oi(inputs))
    return base, streams, cuts, ctx[-1]


def select(inputs, rows):
    return study.execution.anchor(study.rules.select(rows), inputs[3])


def one(folder, inputs, points, snap, events, chosen, build):
    from app.backtest_center.native_plus import run_engine
    uid = digest(snap)
    path = folder / (uid + '.json')
    check(folder.resolve() == folder and path.resolve() == path, 'NATIVE_PATH')
    if not path.exists():
        run = build(inputs, points, snap, events, chosen)
        check(digest(run.snapshot) == uid, 'NATIVE_ID')
        result = run_engine(run)
        study.old.original.seal(path, dict(run_id=uid, snapshot=snap, result=result, result_sha256=digest(result)))
        del run, result
        gc.collect()
    record = json.loads(path.read_bytes())
    result, report = record['result'], record['result']['report']
    specs = inputs[0]
    check(record['snapshot'] == snap and record['run_id'] == uid == digest(snap)
          and record['result_sha256'] == digest(result) and report['filters'] == events
          and report['evaluation_initial_position'] == 'FLAT' and D(report['evaluation_initial_equity']) == 1000000
          and AT(report['evaluation_start_at']) == AT(inputs[2][0]['first_session_open'])
          and report['input_minute_count'] == sum(len(packet.minutes) for _, packet, _ in specs)
          and result['summary']['physical_contracts'] == list(inputs[-1])
          and digest(report['dated_cost_profiles']) == digest({c.contract: t.snapshot() for c, _, t in specs})
          and all(report[k] == snap[k] for k in ('decision_policy', 'availability_policy', 'money_policy'))
          and [{k: v for k, v in row.items() if k != 'status'} for row in report['applications']]
          == list(chosen.values()), 'NATIVE_RECEIPT')
    validate_cuts(snap['prefixes'], events, snap['prefixes'])
    stats = audit(result, specs, inputs[2], snap['ticks'])
    check(all(r['frequency'] in snap['entry'] for r in stats['rounds']), 'PERIOD')
    item = dict(run_id=uid, result_sha256=record['result_sha256'])
    proof = dict(item, audit_pins=study.old.audit_pins(), **stats)
    item['audit_sha256'] = digest(proof)
    study.old.original.seal(folder / (uid + '-' + digest(proof) + '.audit'), proof)
    read(folder, item)
    return item


def execute(spec, window, product, inputs, loader, build=study.build):
    folder = spec.ROOT / window / product
    check(folder.resolve() == folder and product in study.PRODUCTS and window in spec.WINDOWS, 'NATIVE_SCOPE')
    folder.mkdir(parents=True, exist_ok=True)
    start = spec.identity()
    base, streams, cuts, points = frame(window, product, inputs, loader, spec.derive)
    check(tuple(streams) == spec.ARMS, 'ARMS')
    runs = []
    for arm, rows in streams.items():
        chosen = select(inputs, rows)
        frozen = spec.freeze(base, arm, rows, cuts[arm], chosen)
        for ticks in TICKS:
            with localcontext(Context(prec=28)):
                check(start == spec.identity(), 'NATIVE_DRIFT')
                snap = spec.snapshot(frozen, rows, chosen, arm, ticks)
                runs.append(one(folder, inputs, points, snap, rows, chosen, build))
                print('VERIFIED', window, product, arm, ticks, flush=True)
            gc.collect()
    check(start == spec.identity(), 'NATIVE_DRIFT')
    proof = dict(start, window=window, product=product, runs=runs)
    study.old.original.seal(folder / ('verified-' + digest(proof) + '.json'), proof)
    print('GROUP', window, product, len(runs), flush=True)


def launch(spec):
    parser = argparse.ArgumentParser()
    parser.add_argument('window', choices=spec.WINDOWS)
    parser.add_argument('products', nargs='+', choices=study.PRODUCTS)
    parser.add_argument('--native', action='store_true')
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    check(len(set(args.products)) == len(args.products), 'DUPLICATE')
    if not args.native:
        from app.api.workstation_settings import PLUS, PROFILE, profile
        from app.runtime_handover import runtime_directory
        values, _ = profile(runtime_directory() / PROFILE)
        exe = values['GUIYI_BACKTEST_PLUS_PYTHON']
        os.execve(exe, [exe, '-B', '-u', spec.__file__, '--native', *sys.argv[1:]],
                  {**os.environ, **{k: values[k] for k in PLUS}, 'V5_API_LIB': sysconfig.get_path('purelib')})
    import hdf5plugin  # noqa: F401
    for p in args.products:
        with localcontext(Context(prec=28)):
            spec.dispatch(args.window, p, Path(os.environ['GUIYI_BACKTEST_PLUS_BUNDLE']), args.check)
        gc.collect()
