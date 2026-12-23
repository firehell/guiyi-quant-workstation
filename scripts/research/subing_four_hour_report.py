"""Reconcile the two pure 60-minute accounts, matching their input and entry schedule."""
from collections import defaultdict
from decimal import Decimal as D, localcontext
import gc

from app.backtest_center.codec import digest
from scripts.research import subing_four_hour as run, subing_four_report as report
from scripts.research.subing_course_market import check
from scripts.research.subing_evolve_engine import AT, TICKS, study

lab, audit, old = run.lab, report.audit, report.old
ARMS = ('hour', run.ARM)


def refs(spec, w, p, arm):
    folder = spec.ROOT / w / p
    _, proof = audit.unique_proof(folder, window=w, product=p, **spec.identity())
    order = lab.ARMS if spec is lab else (run.ARM,)
    check(len(proof['runs']) == len(order) * len(TICKS), 'HOUR_GROUP')
    i = len(TICKS) * order.index(arm)
    return proof['runs'][i:i + len(TICKS)]


def cohort(w, p, manifest, parent, registry):
    root = lab.cross.transfer.DATA if w == 'transfer' else (
        old.direction.forward.OUTPUT if w == 'forward' else old.direction.market.directory(p))
    bars, crosses = audit.facts(p, root, manifest)
    controls, items = refs(lab, w, p, 'hour'), refs(run, w, p, run.ARM)
    pairs = {}
    for tick, base, item in zip(TICKS, controls, items, strict=True):
        record, stats = audit.read(lab.ROOT / w / p, base)
        snap, body = record['snapshot'], record['result']['report']
        events = body['filters']
        chosen = {AT(a['at']): {k: v for k, v in a.items() if k != 'status'} for a in body['applications']}
        source = {k: v for k, v in snap.items() if k not in old.META - {'input_sha256'}}
        control = parent['tables'][w][str(tick)]['hour']['accounts'][p]
        check(control == audit.account(stats) and snap['window'] == w and snap['product'] == p
              and snap['factors'] == manifest['pins'] and snap['rank'] == manifest['rank']
              and snap == lab.snapshot(source, events, chosen, 'hour', tick), 'CONTROL')
        report.report.consistent(registry, snap)
        result, current = audit.read(run.ROOT / w / p, item)
        new, receipts = result['snapshot'], result['result']['report']
        report.report.consistent(registry, new)
        check(new == run.snapshot(source, events, chosen, tick, control['run_id'])
              and receipts['filters'] == events and current['days'] == stats['days']
              and current['fills'] == len(receipts['native_fills']) and current['audit_pins'] == study.old.audit_pins()
              and all(r['frequency'] == '60m' for r in current['rounds'])
              and [{k: v for k, v in a.items() if k != 'status'} for a in receipts['applications']]
              == list(chosen.values()), 'HOUR_RECEIPT')
        sig = new['input_sha256'], new['filters'], new['selected']
        check(pairs.setdefault(p, sig) == sig, 'HOUR_COSTS')
        audit.validate_cuts(new['prefixes'], events, snap['prefixes'])
        info = old.check_receipts(result, current, bars, crosses)
        info.update(report.holding.verify(receipts, bars, run.ARM), paths=report.paths(receipts, current),
                    residuals=audit.verify_residual(receipts, 'add'))
        check(not info['locked'], 'UNEXPECTED_LOCK')
        yield tick, stats, current, info


def collect():
    parent, fields = run.parent(), run.identity()
    lock = lab.cross.cohort()
    manifests = dict(universe=old.direction.market.evidence()[1], forward=old.direction.forward.manifests(study.PRODUCTS),
                     transfer=lock['manifests'])
    check(digest(manifests['forward']) == old.direction.forward.FACTORS_PIN, 'FORWARD')
    tables, ids, registry = {}, set(), {}
    for w in lab.WINDOWS:
        products = lab.cross.PRODUCTS if w == 'transfer' else study.PRODUCTS
        records, checks = defaultdict(dict), defaultdict(dict)
        for p in products:
            if w == 'transfer' and p in lock['missing']:
                continue
            for tick, control, fresh, info in cohort(w, p, manifests[w][p], parent, registry):
                for arm, stats in zip(ARMS, (control, fresh), strict=True):
                    check(stats['run_id'] not in ids, 'DUPLICATE_ACCOUNT')
                    ids.add(stats['run_id'])
                    records[arm, tick][p] = stats
                checks[tick][p] = info
            gc.collect()
            print('RECONCILED', w, p, flush=True)
        tables[w] = {}
        for t in TICKS:
            controls, current = (records[a, t] for a in ARMS)
            base = parent['tables'][w][str(t)]['hour']['total']
            check(base == report.report.summarize(controls, products)[0], 'CONTROL_TOTAL')
            total, accounts = report.report.summarize(current, products)
            nets = [D(r['net']) for a in current.values() for r in a['rounds'] if r['closed']]
            check(nets and sum(nets) == D(total['closed_net']), 'HOUR_NET')
            tables[w][str(t)] = dict(total=total, accounts=accounts, checks=checks[t],
                                    paths=report.combine(list(checks[t].values())),
                                    closed_without_top_trade=str(sum(nets) - max(nets)),
                                    compare=dict(report.comparison(total, base),
                                                 rounds=report.report.paired(current, controls)))
    expected = (len(study.PRODUCTS) * len(lab.first.WINDOWS) + len(lock['manifests'])) * len(TICKS)
    check(len(ids) == 2 * expected and fields == run.identity(), 'DENOMINATOR')
    stable = sorted(p for p in study.PRODUCTS if all(D(tables[w][str(t)]['accounts'][p]['closed_net']) > 0
                    for w in lab.first.WINDOWS for t in TICKS))
    return dict(identity=fields, tables=tables, closed_all=stable, common=registry, counts=dict(new=expected, all=len(ids)),
                audit=lab.engine.pins([__file__, report.__file__, report.report.__file__, old.__file__, audit.__file__]))


if __name__ == '__main__':
    with localcontext() as ctx:
        ctx.prec = 28
        result = collect()
        path = run.ROOT / ('summary-' + digest(result) + '.json')
        study.old.original.seal(path, result)
        print('SEALED', result['counts'], path.name, flush=True)
