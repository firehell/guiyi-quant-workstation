"""Reconcile original and local-only trend management on identical 60-minute signals."""
from collections import defaultdict
from decimal import Decimal as D, localcontext
import gc

from app.backtest_center.codec import digest
from scripts.research import subing_carry_hour as run, subing_carry_report as main
from scripts.research.subing_course_market import check
from scripts.research.subing_evolve_engine import AT, TICKS, study

audit, old, base, lab = main.audit, main.old, main.base, main.lab
ARMS = (run.reference.ARM, run.ARM)


def cohort(w, p, manifest, parent, registry, lock):
    root = lab.cross.transfer.DATA if w == 'transfer' else (
        old.direction.forward.OUTPUT if w == 'forward' else old.direction.market.directory(p))
    bars, crosses = audit.facts(p, root, manifest)
    shared = {}
    for spec, arm in zip((run.reference, run), ARMS, strict=True):
        folder = spec.ROOT / w / p
        _, proof = audit.unique_proof(folder, window=w, product=p, **spec.identity())
        check(len(proof['runs']) == len(TICKS), 'HOUR_GROUP')
        for tick, item in zip(TICKS, proof['runs'], strict=True):
            record, stats = audit.read(folder, item)
            snap, body = record['snapshot'], record['result']['report']
            events = body['filters']
            chosen = {AT(a['at']): {k: v for k, v in a.items() if k != 'status'} for a in body['applications']}
            uid = parent['tables'][w][str(tick)]['accounts'][p]['run_id']
            base.consistent(registry, snap)
            check(snap['window'] == w and snap['product'] == p and snap['arm'] == arm and snap['ticks'] == tick
                  and snap['rank'] == manifest['rank'] and snap['factors'] == manifest['pins']
                  and snap['entry'] == ['60m'] and all(r['frequency'] == '60m' for r in stats['rounds'])
                  and stats['fills'] == len(body['native_fills']) and stats['audit_pins'] == study.old.audit_pins()
                  and len(chosen) == len(body['applications']) and snap['selected'] == digest(list(chosen.values()))
                  and snap['filters'] == digest(events), 'HOUR_INPUT')
            if w == 'transfer':
                lab.cross._minutes(snap, lock['verified'][p])
                check(stats['days'] == lab.cross.transfer.DAYS, 'TRANSFER_DAYS')
            if arm == ARMS[0]:
                check(audit.account(stats) == parent['tables'][w][str(tick)]['accounts'][p], 'PLAIN_ACCOUNT')
                shared[tick] = snap
                if tick == 1:
                    original, selected, days = events, chosen, stats['days']
            else:
                check(snap == run.snapshot(shared[tick], events, chosen, tick, uid), 'LOCAL_ACCOUNT')
            check(original == events and selected == chosen and stats['days'] == days
                  and shared[tick]['input_sha256'] == shared[1]['input_sha256'], 'COST_PAIR')
            audit.validate_cuts(snap['prefixes'], events, shared[1]['prefixes'])
            counts = main.review(body, arm, bars, p)
            check(main.receipts._early(body, bars) == 0, 'UNEXPECTED_EARLY')
            info = old.check_receipts(record, stats, bars, crosses)
            info.update(main.prior.holding.verify(body, bars, arm), paths=main.prior.paths(body, stats),
                        residuals=audit.verify_residual(body, 'add'), counts=counts,
                        input=snap['input_sha256'], result_sha256=record['result_sha256'], audit_sha256=digest(stats))
            check(not info['locked'] and not (counts.keys() & {'early', 'floor', 'exit_signal'}), 'HOUR_PROTECTION')
            keys = set()
            info['causes'] = main.causes.measure(bars, record, stats, keys=keys)
            observed = main.index(body, stats, keys)
            if arm == ARMS[0]:
                shared['anchor', tick] = observed
            info['matched'] = main.paired(shared['anchor', tick], observed)
            yield arm, tick, stats, info


def collect():
    parent, fields, lock = run.parent(), run.identity(), lab.cross.cohort()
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
            for arm, tick, stats, info in cohort(w, p, manifests[w][p], parent, registry, lock):
                check(stats['run_id'] not in ids, 'DUPLICATE_ACCOUNT')
                ids.add(stats['run_id'])
                records[arm, tick][p], checks[arm, tick][p] = stats, info
            gc.collect()
            print('RECONCILED', w, p, flush=True)
        tables[w] = {}
        for t in TICKS:
            table = tables[w][str(t)] = {}
            for arm in ARMS:
                results, details = records[arm, t], checks[arm, t]
                total, accounts = base.summarize(results, products)
                nets = [D(r['net']) for a in results.values() for r in a['rounds'] if r['closed']]
                paths = main.prior.combine(list(details.values()))
                check(nets and sum(nets) == D(total['closed_net']) == sum(D(r['net']) for r in paths.values())
                      and sum(r['count'] for r in paths.values()) == total['closed'], 'HOUR_NET')
                paired = main.merge_pairs(list(details.values()))
                causes = main.causes.combine([part['causes'] for part in details.values()])
                by_product = {p: {k: v for k, v in info.items() if k != 'causes'} for p, info in details.items()}
                table[arm] = dict(total=total, accounts=accounts, checks=by_product, paths=paths,
                                  matched=paired, causes=causes,
                                  without_trade=str(sum(nets) - max(nets)))
                if arm == ARMS[0]:
                    check(total == parent['tables'][w][str(t)]['total'], 'CONTROL_TOTAL')
                else:
                    metrics = main.prior.comparison(total, table[ARMS[0]]['total'])
                    keys = ('complete', 'wins', 'net', 'closed_net', 'closed_breadth', 'drawdown', 'combined')
                    table[arm]['compare'] = dict({k: metrics[k] for k in keys},
                                                 rounds=base.paired(results, records[ARMS[0], t]))
    expected = (len(study.PRODUCTS) * len(lab.first.WINDOWS) + len(lock['manifests'])) * len(TICKS)
    check(len(ids) == 2 * expected and fields == run.identity(), 'DENOMINATOR')
    stable = {a: sorted(p for p in study.PRODUCTS if all(D(tables[w][str(t)][a]['accounts'][p]['closed_net']) > 0
                     for w in lab.first.WINDOWS for t in TICKS)) for a in ARMS}
    return dict(identity=fields, tables=tables, stable=stable, common=registry, counts=dict(new=expected, all=len(ids)),
                audit=run.engine.pins([__file__, main.__file__, main.causes.__file__, main.prior.__file__, base.__file__,
                                       old.__file__, audit.__file__]))


if __name__ == '__main__':
    with localcontext() as ctx:
        ctx.prec = 28
        result = collect()
        path = run.ROOT / ('summary-' + digest(result) + '.json')
        study.old.original.seal(path, result)
        print('SEALED', result['counts'], path.name, flush=True)
