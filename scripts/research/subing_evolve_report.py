"""Reconcile the predeclared paired groups from native receipts. No execution or pricing here."""
import argparse
from collections import Counter, defaultdict
from decimal import Decimal as D, localcontext
import gc

from app.backtest_center.codec import digest
from scripts.research import subing_evolve_develop as dev, subing_evolve_holdout as out
from scripts.research import subing_evolve_settle as settle
from scripts.research import subing_evolve_receipts as receipts, subing_relearn_report as old
from scripts.research.subing_course_market import check
from scripts.research.subing_evolve_engine import AT, TICKS, study
from scripts.research.subing_evolve_history import hour, index
from scripts.research.subing_dynamic_report import read, unique_proof, validate_cuts

CONTROLS = ('rules', 'price', 'bounds')
PRODUCTS = study.PRODUCTS
ROOT = index.ROOT


def facts(p, root, manifest):
    """Same physical source check as the earlier study, plus the daily handover series."""
    bars, crosses = {}, {}
    for key, pin in manifest['pins'].items():
        raw = old.direction.behavior._physical(root, p, key, pin)
        for freq in ('15m', '30m', '60m', '1d'):
            series = raw['frequencies'][freq]
            check(series['owned_status'] == 'VERIFIED', 'SERIES')
            for prev, cur in zip(series['bars'], series['bars'][1:]):
                at = AT(cur['bar_end'])
                check(AT(prev['bar_end']) < at, 'BAR_ORDER')
                if cur['phase'] == 'OWNED':
                    bars[key, freq, at] = prev, cur
            if freq == '1d':
                continue
            for event in raw['crossings'][freq]:
                uid = key, freq, AT(event['bar_end']), event['direction']
                check(uid not in crosses and event['physical_contract'] == key and event['frequency'] == freq,
                      'CROSS_ID')
                crosses[uid] = event
    return bars, crosses


def controls(window, product, prior):
    result, sources = {}, {}
    for arm in CONTROLS:
        spec = hour.joint if arm == 'bounds' else study
        folder = spec.ROOT / window / product
        _, proof = unique_proof(folder, window=window, product=product, pins=spec.pins(),
                                study_protocol=spec.protocol(), audit=study.old.audit_pins())
        for tick in TICKS:
            item = proof['runs'][2 * spec.ARMS.index(arm) + tick - 1]
            record, stats = read(folder, item)
            snap = record['snapshot']
            table = prior['tables'][window][str(tick)][arm]
            check(snap['arm'] == arm and snap['ticks'] == tick and snap['product'] == product
                  and snap['window'] == window and snap['input_sha256'] == table['checks'][product]['inputs']
                  and old.summarize(stats) == table['accounts'][product], 'CONTROL_SOURCE')
            result[arm, tick] = stats
            if tick == 1:
                sources[arm] = snap, record['result']['report']['filters']
    return result, sources


def event_key(e):
    return e['contract'], e['frequency'], e['at']


def check_amount(events, price, bounds):
    source = {event_key(e): e for e in price}
    original = {event_key(e): e for e in bounds}
    counts = Counter()
    check(len(price) == len(source) == len(events) == len(bounds)
          and list(source) == list(original) == list(map(event_key, events)), 'AMOUNT_SEQUENCE')
    for e in events:
        dev.amount.verify(e)
        parent, control = source[event_key(e)], original[event_key(e)]
        check(e['price_gate'] == dict(reason=parent['reason'], action=parent['action'])
              and all(e[k] == v for k, v in parent.items() if k not in ('reason', 'action', 'light')),
              'AMOUNT_PARENT')
        line = e['line']
        for a, b in [(line, control['line'])] + [(line[k], control['line'][k]) for k in ('previous', 'opening')]:
            check((a is None and b is None) or a is not None and b is not None
                  and a['at'] == b['at'] and a['ohlcv'] == b['bounds'] and a['available'] == b['available'],
                  'AMOUNT_BASE')
        counts['events'] += 1
        counts['exact'] += int(line['available'])
        counts[line['amount']['reason']] += 1
        if e['price_gate']['reason'] == 'PASS':
            counts['eligible'] += 1
            counts['exact_eligible'] += int(line['available'])
            counts['side_unknown'] += int(e['bound']['side'] is None)
            counts['old_side_unknown'] += int(control['bound']['side'] is None)
            counts['after_' + e['reason']] += 1
            counts['before_' + control['reason']] += 1
    return dict(counts)


def check_near(events, bars):
    counts, origin = Counter(), {}
    for event in events:
        key, freq, at = event_key(event)
        g = event['geometry']
        if event['kind'] == 'CROSS':
            prev, cur = bars[key, freq, AT(at)]
            cross = study.rules.cross_point((float(prev['dif']), float(prev['dea'])),
                                            float(cur['dif']), float(cur['dea']))
            check(g == dict(at=at, height=str(cross.height), sources=[prev['source'], cur['source']],
                            band=event['band'])
                  and dev.near.classify(g['height'], g['band']['mean_tr'], event['rank_near']) == event['near'],
                  'GEOMETRY')
            origin[key, freq, at] = g, event['near']
            counts[event['rank_near'] + '_' + event['near']] += 1
        check(origin[key, freq, event['cross_at']] == (g, event['near']), 'NEAR_WATCH')
    return dict(counts)


def group(spec, window, p):
    folder = ROOT / window / p
    engine = settle if spec is dev else spec
    _, proof = unique_proof(folder, window=window, product=p, **engine.identity())
    check(len(proof['runs']) == len(spec.ARMS) * len(TICKS), 'GROUP_SIZE')
    return proof['runs']


def verify_residual(body, arm):
    """Identify every REDUCE already submitted when CLEAR became available and inspect its actual balance."""
    orders = {o['native_order_id']: a for a in body['attempts'] for o in a['orders'] if o['filled']}
    fills = body['native_fills']
    reduces = [f for f in fills if f['role'] == 'REDUCE']
    total = 0
    for action in body['attempts']:
        proof = action.get('prior_reduction')
        if action['role'] != 'CLEAR':
            check(not proof, 'NON_CLEAR')
            continue
        concurrent = [f for f in reduces if f['contract'] == action['contract']
                      and AT(f['modeled_fill_at']) == AT(action['signal_bar_end'])]
        if not concurrent:
            check(not proof, 'UNEXPECTED_RESIDUAL')
            continue
        f, = concurrent
        owner = orders[f['native_order_id']]
        size = abs(f['positions_before'][f['contract']])
        left = size - f['quantity']
        check(arm == 'add' and left > 0 and owner['signal_id'] == f['signal_id']
              and proof == dict(signal=f['signal_id'], order=f['native_order_id'], filled=f['quantity'],
                                initial=size, remaining=left)
              and abs(f['positions_after'][f['contract']]) == left
              and AT(f['native_order_at']) < AT(action['signal_available_at']) < AT(f['native_fill_at']),
              'CLEAR_LINK')
        for order in action['orders']:
            check(order['quantity'] == left and AT(order['candidate_open_at']) >= AT(f['native_fill_at'])
                  and 0 <= order['filled'] <= left, 'CLEAR_RETRY')
            left -= order['filled']
        total += 1
    return total


def verify_repeat(left, right, a, b):
    check(left['run_id'] != right['run_id'], 'DUPLICATE_REPEAT')

    def comparable(record, stats):
        fields = ('trading_day', 'contract', 'direction', 'side', 'position_effect', 'native_order_at',
                  'modeled_fill_at', 'native_fill_at', 'quantity', 'price', 'fee')
        snap = record['snapshot']
        fills = record['result']['report']['native_fills']
        check(len(fills) == stats['fills'], 'REPEAT_COUNT')
        modules = {k: v for k, v in snap['modules'].items() if k != 'subing_evolve_coverage.py'}
        identity = {k: v for k, v in snap.items() if k not in ('modules', 'input_sha256')}
        audit = {k: v for k, v in stats.items() if k not in ('run_id', 'result_sha256', 'rounds')}
        trades = [{k: v for k, v in row.items() if k not in ('entry_id', 'entry_ids')} for row in stats['rounds']]
        return identity, modules, audit, trades, [tuple(f[k] for k in fields) for f in fills]

    check(comparable(left, a) == comparable(right, b), 'REPEAT_OUTCOMES')
    return a['fills']


def repeated(p, primary):
    """Optional local repeat after removing the per-process file cache. Never pool identical accounts."""
    pins = out.identity()
    pins['pins']['subing_evolve_coverage.py'] = 'f46135878dac1051d480d8fa1bc1b766bf5302e76ebad5a7163c64b8b9ea1aea'
    folder = ROOT / 'history' / p
    _, proof = unique_proof(folder, window='history', product=p, **pins)
    fills = 0
    for item, current in zip(proof['runs'], primary, strict=True):
        left, a = read(folder, item)
        right, b = read(folder, current)
        fills += verify_repeat(left, right, a, b)
    return dict(original=digest(proof['runs']), primary=digest(primary), fills=fills, accounts=len(primary))


def cohort(spec, window, p, manifest, proof, prior, cases, template):
    if spec is dev:
        result, sources = controls(window, p, prior)
        anchor = sources['rules'][0]
        root = old.direction.forward.OUTPUT if window == 'forward' else old.direction.market.directory(p)
    else:
        result, sources, anchor, root = {}, {}, None, index.DATA
    bars, crosses = facts(p, root, manifest)
    details, replayed = {}, []
    for item in proof:
        record, stats = read(ROOT / window / p, item)
        snap, body = record['snapshot'], record['result']['report']
        events = body['filters']
        a, t = snap['arm'], snap['ticks']
        chosen = {AT(x['at']): {k: v for k, v in x.items() if k != 'status'} for x in body['applications']}
        frozen = {k: v for k, v in snap.items() if k not in old.META - {'input_sha256'}}
        if anchor is None:
            anchor = snap
        check(a in spec.ARMS and t in TICKS and (a, t) not in result
              and snap['window'] == window and snap['product'] == p and stats['audit_pins'] == study.old.audit_pins()
              and snap['factors'] == manifest['pins'] and snap['rank'] == manifest['rank']
              and snap['reference_input'] == anchor['reference_input']
              and all(snap[k] == anchor[k] for k in old.FIELDS)
              and all(snap['modules'][k] == v for k, v in spec.identity()['pins'].items())
              and snap == (settle if spec is dev else spec).snapshot(frozen, events, chosen, a, t)
              and stats['fills'] == len(body['native_fills']), 'STUDY_PROTOCOL')
        if spec is out:
            check(stats['days'] == index.DAYS and all(r['frequency'] == '60m' for r in stats['rounds'])
                  and snap['cohort'] == out.PIN and snap['holdout'] == index.protocol()
                  and all(snap[k] == template[k] for k in ('execution', 'engine', 'rollover', 'holding', 'add',
                                                           'receipt_policy', 'protocol', 'study_protocol'))
                  and all(snap['modules'].get(k) == v for k, v in template['modules'].items()
                          if k != 'subing_course_forward.py'), 'HISTORY_TEMPLATE')
        else:
            baseline = sources['price' if a == 'amount' else 'rules'][0]
            check(snap['parent_input'] == baseline['input_sha256'] and stats['days'] == result['rules', t]['days']
                  and (a not in dev.management.ARMS or snap['filters'] == anchor['filters']
                       and snap['selected'] == anchor['selected']), 'DEV_ANCHOR')
        validate_cuts(snap['prefixes'], events, anchor['prefixes'])
        with localcontext(old.MONEY_CONTEXT):
            info = receipts.check_receipts(record, stats, bars, crosses)
        info['residual_clears'] = verify_residual(body, a)
        if a == 'amount':
            info.pop('blocked_amount', None)
            info['intervals'] = check_amount(events, sources['price'][1], sources['bounds'][1])
        if a == 'near':
            info['geometry'] = check_near(events, bars)
        if t == 1 and cases:
            replayed.extend(old.match(cases, a, body, stats))
        details[a, t] = dict(info, inputs=snap['input_sha256'])
        result[a, t] = stats
    check(all(details[a, 1]['inputs'] == details[a, 2]['inputs'] for a in spec.ARMS), 'COST_PAIR')
    return result, details, replayed


def account(stats):
    closed = [D(r['net']) for r in stats['rounds'] if r['closed']]
    check(len(closed) == stats['closed'] and sum(n > 0 for n in closed) == stats['wins'], 'CLOSED')
    return dict(old.summarize(stats), closed_net=str(sum(closed, D(0))),
                open_rounds=len(stats['rounds']) - len(closed))


def changes(records, baseline):
    """Pair by actual signal and entry time. Exit changes can create different later entry opportunities."""
    counts = Counter()
    for p, stats in records.items():
        def closed(rows):
            done = [r for r in rows if r['closed']]
            out = {(r['contract'], r['side'], r['frequency'], r['signal_at'], r['entry_at']): D(r['net'])
                   for r in done}
            check(len(out) == len(done), 'DUPLICATE_TRADE')
            return out
        prev, cur = closed(baseline[p]['rounds']), closed(stats['rounds'])
        counts.update(better_product=int(D(stats['net']) > D(baseline[p]['net'])),
                      worse_product=int(D(stats['net']) < D(baseline[p]['net'])),
                      base_only=len(prev.keys() - cur.keys()), new_only=len(cur.keys() - prev.keys()))
        for key in cur.keys() & prev.keys():
            counts.update(common=1, improved=int(cur[key] > prev[key]), impaired=int(cur[key] < prev[key]),
                          to_win=int(prev[key] <= 0 < cur[key]), lost_win=int(cur[key] <= 0 < prev[key]))
    return dict(counts)


def summary(records, expected):
    check(records and records.keys() <= set(expected) and len(set(expected)) == len(expected), 'DENOMINATOR')
    data = old.aggregate(records)
    closed_net = sum((D(r['net']) for account in records.values() for r in account['rounds'] if r['closed']), D(0))
    return dict(data, expected=len(expected), missing=sorted(set(expected) - records.keys()),
                closed_net=str(closed_net), residual=str(D(data['net']) - closed_net),
                fills=sum(s['fills'] for s in records.values()))


def compare(row, base):
    check(row['expected'] == base['expected'] and row['missing'] == base['missing'], 'UNPAIRED')
    tests = dict(complete=not row['missing'], enough=min(row['closed'], base['closed']) >= 30,
                 profitable=D(row['net']) > 0, diversified=D(row['without_best']) > 0,
                 majority=2 * row['positive'] > row['expected'],
                 wins=row['wins'] * base['closed'] > base['wins'] * row['closed'],
                 net=D(row['net']) > D(base['net']), breadth=row['positive'] > base['positive'],
                 drawdown=D(row['median_dd']) <= D(base['median_dd']))
    return dict(tests, passed=all(tests.values()))


def aggregate(data, checks, spec, prior, window, products):
    report = {}
    for tick in TICKS:
        items = report[str(tick)] = {}
        for arm in (() if spec is out else CONTROLS) + spec.ARMS:
            records = data[arm, tick]
            check(list(records) == products, 'SYMBOL_SET')
            metrics = checks[arm, tick] if arm in spec.ARMS else prior['tables'][window][str(tick)][arm]['checks']
            total = summary(records, PRODUCTS)
            if arm not in spec.ARMS:
                check(old.aggregate(records) == prior['tables'][window][str(tick)][arm]['total'], 'PARENT_TOTAL')
            sums = {k: sum(r.get(k, 0) for r in metrics.values()) for k in (
                'light', 'additions', 'openings', 'corrected', 'transfers', 'early', 'profit_floor',
                'add_loss', 'add_approved', 'residual_clears')}
            for k in ('checks', 'prior_checks', 'add_comparison', 'flow', 'intervals', 'geometry'):
                counts = Counter()
                for info in metrics.values():
                    counts.update(info.get(k, {}))
                sums[k] = dict(counts)
            entry = items[arm] = dict(total=total, accounts={p: account(r) for p, r in records.items()},
                                      diagnostics=sums)
            if spec is out:
                entry['subset'] = summary({p: records[p] for p in products if p in index.SUBSET}, index.SUBSET)
            if arm in spec.ARMS and arm != 'rules':
                comparisons = ('price', 'bounds') if arm == 'amount' else ('rules',)
                entry['comparisons'] = {a: compare(total, items[a]['total']) for a in comparisons}
                entry['changes'] = {a: changes(records, data[a, tick]) for a in comparisons}
                if spec is out:
                    entry['subset_comparison'] = compare(entry['subset'], items['rules']['subset'])
    return report


def prior_study():
    prior = out.history.read(study.ROOT / ('study-' + dev.PRIOR + '.json'))
    check(digest(prior) == dev.PRIOR and prior['hour'] == hour.protocol(), 'PARENT_REPORT')
    return prior


def verify_native(lock):
    from app.backtest_center.plus_inputs import _hash, BASE_FILES
    base = index.DATA / 'native/bundle'
    hashes = out.coverage.STORES.copy()
    for p in lock['manifests']:
        files = index.verified(p)[2]['data_files']
        for name in BASE_FILES:
            check(hashes.setdefault(name, files[name]) == files[name], 'NATIVE_COMMON')
        for c in lock['manifests'][p]['pins']:
            hashes['h5/future/' + c + '.h5'] = files[c + '.h5']
    check(all((base / k).resolve() == base / k and _hash(base / k) == h for k, h in hashes.items()), 'BUNDLE_DRIFT')
    return digest(hashes)


def reference(prior):
    spec = hour
    uid = prior['tables']['forward']['1']['hour_resonance']['accounts']['ap']['run_id']
    snap = out.history.read(spec.ROOT / 'forward' / 'ap' / (uid + '.json'))['snapshot']
    check(digest(snap) == uid and snap['study_protocol'] == hour.protocol(), 'TEMPLATE')
    return snap


def collect(stage, repeat=False):
    spec = out if stage == 'history' else dev
    prior = prior_study()
    template = reference(prior)
    fixed = spec.identity()
    report = dict(identity=fixed, template=digest(template), stage=stage, tables={})
    cases, reviews = [], []
    if spec is out:
        lock = out.history.locked(out.PIN)
        report.update(native=verify_native(lock), missing=lock['missing'], subset=index.SUBSET)
        products = [p for p in PRODUCTS if p not in lock['missing']]
        check(set(products) == set(lock['manifests']), 'LOCK_SCOPE')
        manifests = dict(history=lock['manifests'])
    else:
        products = PRODUCTS
        report['settle'] = settle.identity()
        original, groups = old.answers.collect(old.answers.ANSWERS.read_bytes())
        check(original == prior['original'], 'ANSWERS')
        cases = [r for items in groups.values() for r in items]
        manifests = dict(universe=old.direction.market.evidence()[1], forward=old.direction.forward.manifests(PRODUCTS))
        check(digest(manifests['forward']) == old.direction.forward.FACTORS_PIN, 'FORWARD')
    # Require all products and all cost pairs before opening the first result.
    proofs = {(w, p): group(spec, w, p) for w in spec.WINDOWS for p in products}
    ids = {r['run_id'] for rows in proofs.values() for r in rows}
    check(len(ids) == len(products) * len(spec.WINDOWS) * len(spec.ARMS) * len(TICKS), 'DUPLICATE_RUN')
    if repeat:
        check(spec is out, 'REPEAT_HISTORY_ONLY')
        report['repeat'] = {p: repeated(p, proofs['history', p]) for p in products}
        check(sum(info['accounts'] for info in report['repeat'].values()) == len(ids), 'REPEAT_SET')
        print('REPEATED', len(ids), flush=True)
    report.update(count=len(ids), groups=digest([proofs[k] for k in sorted(proofs)]))
    for window in spec.WINDOWS:
        results, checks = defaultdict(dict), defaultdict(dict)
        for product in products:
            records, diag, review = cohort(spec, window, product, manifests[window][product],
                                           proofs[window, product], prior, cases if window == 'forward' else [],
                                           template)
            reviews.extend(review)
            for k, item in records.items():
                results[k][product] = item
            for k, info in diag.items():
                checks[k][product] = info
            print('RECONCILED', window, product, flush=True)
            gc.collect()
        report['tables'][window] = aggregate(results, checks, spec, prior, window, products)
    if spec is dev:
        expected = {(f'D{i:02d}', a) for i in range(1, 13) for a in spec.ARMS}
        found = [(r['case'], r['arm']) for r in reviews if r['case'].startswith('D')]
        check(len(found) == len(expected) and set(found) == expected, 'CARD_COVERAGE')
        report['review'] = reviews
    check(fixed == spec.identity() and (spec is out or report['settle'] == settle.identity()), 'STUDY_DRIFT')
    report['audit'] = out.engine.pins([__file__, receipts.__file__, old.__file__, old.direction.__file__])
    return report


def main(stage, repeat=False):
    with localcontext() as ctx:
        ctx.prec = 28
        result = collect(stage, repeat)
        path = ROOT / (stage + '-' + digest(result) + '.json')
        study.old.original.seal(path, result)
        print('SEALED', result['count'], path.name, flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('stage', choices=('history', 'development'))
    parser.add_argument('--repeat', action='store_true')
    args = parser.parse_args()
    main(args.stage, args.repeat)
