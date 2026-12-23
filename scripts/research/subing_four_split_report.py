"""Read and pair native receipts for the post-hoc FAR and selective protection checks."""
import argparse
from collections import Counter, defaultdict
from decimal import Decimal as D, localcontext
import gc
import json

from app.backtest_center.codec import digest
from app.backtest_center.plus_reconcile import MONEY_CONTEXT
from scripts.research import subing_four_report as report, subing_four_split as split
from scripts.research.subing_course_market import check
from scripts.research.subing_evolve_engine import AT, TICKS, study

lab, holding, old, audit = report.lab, report.holding, report.old, report.audit
base, cross = report.report, report.cross
CONTROLS = ('probe', 'trail')
ARMS = (*CONTROLS, *split.ARMS)


def _frozen(snap):
    return {k: v for k, v in snap.items() if k not in old.META - {'input_sha256'}}


def _group(spec, window, product):
    folder = spec.ROOT / window / product
    pins = dict(spec.identity(), window=window, product=product)
    _, proof = audit.unique_proof(folder, **pins)
    runs = proof['runs']
    check(folder == folder.resolve() and proof == dict(pins, runs=runs)
          and len(runs) == len({r['run_id'] for r in runs}) == len(spec.ARMS) * len(TICKS), 'SPLIT_GROUP')
    for arm in (CONTROLS if spec is lab else split.ARMS):
        for index, tick in enumerate(TICKS):
            ref = runs[len(TICKS) * spec.ARMS.index(arm) + index]
            record, stats = audit.read(folder, ref)
            snap, body = record['snapshot'], record['result']['report']
            chosen = {AT(a['at']): {k: v for k, v in a.items() if k != 'status'} for a in body['applications']}
            check(len(chosen) == len(body['applications']) and snap['arm'] == arm and snap['ticks'] == tick
                  and snap['window'] == window and snap['product'] == product and snap['study'] == spec.VERSION
                  and snap == spec.snapshot(_frozen(snap), body['filters'], chosen, arm, tick), 'SPLIT_SNAPSHOT')
            yield arm, tick, record, stats


def _decision_tape(arm, snap, events, anchor, original):
    check(arm in ARMS and snap['entry'] == anchor['entry'], 'SPLIT_SCOPE')
    if arm in split.ARMS:
        check(snap['parent'] == split.PARENT and snap['parent_input'] == anchor['input_sha256'], 'SPLIT_PARENT')
    if arm == 'only':
        check(events == split.restrict(original)
              and all(e['path'] == 'FAR' and e['light'] for e in events if e['action'] == 'OPEN'), 'FAR_ONLY')
    else:
        check(events == original and snap['selected'] == anchor['selected'], 'SPLIT_ENTRY')
    audit.validate_cuts(snap['prefixes'], events, anchor['prefixes'])
    if arm in split.ARMS:
        cuts = split.prefix(original, anchor['prefixes']) if arm == 'only' else anchor['prefixes']
        check(_frozen(snap) == split.freeze(_frozen(anchor), events, cuts, arm), 'SPLIT_LINEAGE')


def _floor(lots, entry, at, row, bars):
    """On an unimpeded holding close the floor can already be tighter than 60%."""
    if row['status'] not in ('HOLD', 'HANDOVER') or entry['target'] is None or D(row['gross']) <= 0:
        return
    _, bar = old.direction._bar(bars, row['contract'], row['frequency'], at)
    with localcontext(MONEY_CONTEXT):
        sign = 1 if row['side'] == 'LONG' else -1
        qty, close = row['quantity'], D(bar['close'])
        cost = sum(price * n for price, n in lots)
        if sign * (qty * close - cost) >= qty * D(entry['target']):
            mean = cost / qty
            floor = mean + holding.lab.FRACTION * (close - mean)
            check(row['trail_next'] is not None and sign * (D(row['trail_next']) - floor) >= 0, 'SPLIT_FLOOR')


def locks(body, bars, arm, expected):
    """Assign each raised level to the original selected entry through adds and FIFO closes."""
    paths = {(e['contract'], AT(e['at']), e['frequency'], e['side']): e['path']
             for e in body['filters'] if e['action'] == 'OPEN'}
    selected = {(a['contract'], AT(a['at'])): a for a in body['applications'] if a['status'] == 'QUEUED'}
    tape = [(AT(f['native_fill_at']), 0, f) for f in body['native_fills']]
    tape.extend((AT(m['at']), 1, m) for m in body['management'])
    lots, counts = [], dict.fromkeys(report.PATHS, 0)
    for at, managed, row in sorted(tape, key=lambda x: x[:2]):
        key, qty = row['contract'], row['quantity']
        if not managed:
            if row['position_effect'] == 'OPEN':
                if not lots:
                    stamp = AT(row['signal_bar_end'])
                    entry = selected[key, stamp]
                    path = paths[key, stamp, entry['frequency'], entry['side']]
                    transferred = False
                check(arm != 'only' or path == 'FAR', 'FAR_FILL')
                check(path != 'FAR' or (entry['light'] and qty == 1 and not lots), 'FAR_SIZE')
                lots.append((D(row['price']), qty))
            else:
                while qty:
                    check(lots, 'SPLIT_CLOSE')
                    price, n = lots.pop(0)
                    if n > qty:
                        lots.insert(0, (price, n - qty))
                    qty -= min(n, qty)
            continue
        check(lots and sum(n for _, n in lots) == qty and key == entry['contract'], 'SPLIT_BALANCE')
        enabled = arm == 'trail' or arm == 'split' and path != 'FAR'
        if 'locked_profit' in row:
            check(enabled and not transferred, 'SPLIT_LOCK_ROUTE')
            counts[path] += 1
        if enabled and not transferred:
            _floor(lots, entry, at, row, bars)
        transferred = transferred or bool(row['handover'])
    check(sum(counts.values()) == expected, 'SPLIT_LOCK_COUNT')
    return counts


def cohort(w, p, manifest, parent, registry, lock):
    root = cross.transfer.DATA if w == 'transfer' else (
        old.direction.forward.OUTPUT if w == 'forward' else old.direction.market.directory(p))
    bars, crosses = audit.facts(p, root, manifest)
    data, meta, pairs = {}, {}, {}
    for spec in (lab, split):
        for arm, tick, record, stats in _group(spec, w, p):
            snap, body = record['snapshot'], record['result']['report']
            events = body['filters']
            base.consistent(registry, snap)
            if arm == 'probe' and tick == 1:
                anchor, original, days = snap, events, stats['days']
            check((arm, tick) not in data and stats['days'] == days and stats['audit_pins'] == study.old.audit_pins()
                  and stats['fills'] == len(body['native_fills']) and snap['rank'] == manifest['rank']
                  and snap['factors'] == manifest['pins'] and all(r['frequency'] in snap['entry'] for r in stats['rounds'])
                  and all(snap[k] == anchor[k] for k in (*old.FIELDS, 'reference_input', 'interest')), 'SPLIT_INPUT')
            if w == 'transfer':
                cross._minutes(snap, lock['verified'][p])
                check(days == cross.transfer.DAYS, 'TRANSFER_DAYS')
            signature = snap['input_sha256'], snap['filters'], snap['selected']
            check(pairs.setdefault(arm, signature) == signature, 'COST_PAIR')
            _decision_tape(arm, snap, events, anchor, original)
            if arm in CONTROLS:
                prior = parent['tables'][w][str(tick)][arm]
                check(prior['accounts'][p] == audit.account(stats)
                      and prior['checks'][p]['input'] == snap['input_sha256'], 'SPLIT_CONTROL')
            info = old.check_receipts(record, stats, bars, crosses)
            info.update(holding.verify(body, bars, 'trail' if arm in ('split', 'trail') else 'probe'),
                        paths=report.paths(body, stats), residuals=audit.verify_residual(body, 'add'),
                        input=snap['input_sha256'], audit_sha256=digest(stats), result_sha256=record['result_sha256'])
            info['locks'] = locks(body, bars, arm, info['locked'])
            if arm == 'only':
                check(info['openings'] == info['light'] == len(stats['rounds']) and not info['additions']
                      and not info['tactical_selected'], 'FAR_EXPOSURE')
            data[arm, tick], meta[arm, tick] = stats, info
    check(len({s['run_id'] for s in data.values()}) == len(ARMS) * len(TICKS), 'SPLIT_RUN_IDS')
    return data, meta


def cell(data, details, tick, expected):
    table = {}
    for arm in ARMS:
        records, checks = data[arm, tick], details[arm, tick]
        check(records.keys() == checks.keys() == data['probe', tick].keys(), 'SPLIT_UNIVERSE')
        total, accounts = base.summarize(records, expected)
        paths = report.combine(list(checks.values()))
        check(sum(D(x['net']) for x in paths.values()) == D(total['closed_net'])
              and sum(x['count'] for x in paths.values()) == total['closed']
              and sum(x['wins'] for x in paths.values()) == total['wins'], 'SPLIT_PATHS')
        closed = [D(r['net']) for s in records.values() for r in s['rounds'] if r['closed']]
        item = table[arm] = dict(total=total, accounts=accounts, checks=checks, by=base.distribution(records),
                                 paths=paths, flow=dict(sum((Counter(c['flow']) for c in checks.values()), Counter())),
                                 locks={k: sum(c['locks'][k] for c in checks.values()) for k in report.PATHS},
                                 positive=sorted(p for p, a in accounts.items() if D(a['net']) > 0),
                                 closed_positive=sorted(p for p, a in accounts.items() if D(a['closed_net']) > 0))
        item['counts'] = {k: sum(c[k] for c in checks.values()) for k in next(iter(checks.values()))
                          if k.startswith('tactical_') or k in ('locked', 'light', 'additions', 'transfers', 'residuals')}
        item['closed_without_top_trade'] = str(sum(closed) - max(closed)) if closed else None
        for path, group in paths.items():
            amounts = {p: D(c['paths'][path]['net']) for p, c in checks.items()}
            group['positive'] = sorted(p for p, n in amounts.items() if n > 0)
            group['without_best'] = str(sum(amounts.values()) - max(amounts.values()))
        item['compare'] = {b: dict(report.comparison(total, table[b]['total']),
                                   rounds=base.paired(records, data[b, tick])) for b in CONTROLS if b in table and b != arm}
    return table


def stability(tables, windows):
    cells = [tables[w][str(t)] for w in windows for t in TICKS]
    result = {}
    for arm in ARMS:
        def positive(key):
            return sorted(set.intersection(*(set(c[arm][key]) for c in cells)))
        result[arm] = dict(closed_all=positive('closed_positive'), marked_all=positive('positive'),
                           without_best=sum(D(c[arm]['total']['closed_without_best']) > 0 for c in cells),
                           combined={b: sum(c[arm]['compare'][b]['combined'] for c in cells)
                                     for b in cells[0][arm]['compare']})
    return result


def collect(validation=None):
    parent = json.loads((lab.ROOT / ('report-' + split.PARENT + '.json')).read_bytes())
    pin, lock = split.identity(), cross.cohort()
    check(digest(parent) == split.PARENT and parent['identity'] == lab.identity()
          and parent['missing'] == lock['missing'], 'SPLIT_REPORT')
    manifests = dict(universe=old.direction.market.evidence()[1], forward=old.direction.forward.manifests(study.PRODUCTS),
                     transfer=lock['manifests'])
    check(digest(manifests['forward']) == old.direction.forward.FACTORS_PIN, 'FORWARD')
    if validation:
        w, p = validation
        check(w in lab.WINDOWS and p in manifests[w], 'VALIDATION')
        cohort(w, p, manifests[w][p], parent, {}, lock)
        print('RECEIPT_CHECK', w, p, flush=True)
        return
    tables, registry, ids = {}, {}, set()
    for w in lab.WINDOWS:
        expected = cross.PRODUCTS if w == 'transfer' else study.PRODUCTS
        data, checks = defaultdict(dict), defaultdict(dict)
        for p in expected:
            if w == 'transfer' and p in lock['missing']:
                continue
            records, details = cohort(w, p, manifests[w][p], parent, registry, lock)
            for key, record in records.items():
                check(record['run_id'] not in ids, 'REUSED_ACCOUNT')
                ids.add(record['run_id'])
                data[key][p], checks[key][p] = record, details[key]
            gc.collect()
            print('RECONCILED', w, p, flush=True)
        tables[w] = {str(t): cell(data, checks, t, expected) for t in TICKS}
        for tick in TICKS:
            for arm in CONTROLS:
                check(tables[w][str(tick)][arm]['total'] == parent['tables'][w][str(tick)][arm]['total'],
                      'SPLIT_CONTROL_TOTAL')
    n = (len(study.PRODUCTS) * len(lab.first.WINDOWS) + len(lock['manifests'])) * len(TICKS)
    check(len(ids) == n * len(ARMS) and split.identity() == pin and parent['identity'] == lab.identity(), 'SPLIT_MATRIX')
    return dict(identity=pin, parent=split.PARENT, missing=lock['missing'], common=registry, tables=tables,
                counts=dict(new=n * len(split.ARMS), all=len(ids)), stability=stability(tables, lab.first.WINDOWS),
                transfer_stability=stability(tables, cross.WINDOWS),
                audit=lab.engine.pins([__file__, report.__file__, holding.__file__, base.__file__, audit.__file__,
                                       old.__file__, old.direction.__file__]))


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--check', nargs=2, metavar=('WINDOW', 'PRODUCT'))
    with localcontext() as ctx:
        ctx.prec = 28
        validation = parser.parse_args().check
        result = collect(validation)
        if not validation:
            path = split.ROOT / ('summary-' + digest(result) + '.json')
            study.old.original.seal(path, result)
            print('SEALED', result['counts'], path.name, flush=True)
