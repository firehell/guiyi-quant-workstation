"""Read and reconcile completed native results only. No dispatch, intent or trade simulation."""
import argparse
from collections import Counter, defaultdict
from decimal import Decimal as D, localcontext
import gc
import json

from app.backtest_center.codec import digest
from app.backtest_center.native_products import GUIDED_PRODUCTS
from scripts.research import subing_carry_causes as causes, subing_carry_replay as run
from scripts.research import subing_evolve_receipts as receipts, subing_four_report as prior
from scripts.research import subing_launch_replay as last
from scripts.research.subing_course_market import check
from scripts.research.subing_evolve_engine import AT, TICKS, study

lab, policy, old, audit, base = run.lab, run.policy, prior.old, prior.audit, prior.report
ARMS = ('probe', *run.ARMS)
LAUNCH = '264d3da37de6f4b479f79de25d7ae8c9a37024398612f19ee0223c9eac118e6c'
STOPS = {policy.SHORT_STOP: ('short_time', 'TACTICAL', 3), policy.TREND_STOP: ('trend_time', 'TREND', 5),
         policy.WARNING: ('short_warn', 'TACTICAL', None)}


def records(w, p):
    for spec, arms in ((lab, ('probe',)), (run, run.ARMS)):
        folder = spec.ROOT / w / p
        _, proof = audit.unique_proof(folder, window=w, product=p, **spec.identity())
        check(folder == folder.resolve() and len(proof['runs']) == len(spec.ARMS) * len(TICKS)
              == len({r['run_id'] for r in proof['runs']}), 'GROUP_COUNT')
        for arm in arms:
            for tick in TICKS:
                item = proof['runs'][2 * spec.ARMS.index(arm) + tick - 1]
                record, stats = audit.read(folder, item)
                snap, body = record['snapshot'], record['result']['report']
                frozen = {k: v for k, v in snap.items() if k not in old.META - {'input_sha256'}}
                chosen = {AT(x['at']): {k: v for k, v in x.items() if k != 'status'} for x in body['applications']}
                check(len(chosen) == len(body['applications']) and snap['window'] == w and snap['product'] == p
                      and snap == spec.snapshot(frozen, body['filters'], chosen, arm, tick), 'SNAPSHOT')
                yield arm, tick, record, stats, frozen


def intervention(arm, path, row, before, bar, qty, cost):
    reason, = row['reasons']
    intended, scope, number = STOPS[reason]
    close = D(bar['close'])
    sign = 1 if row['side'] == 'LONG' else -1
    check((arm, path) == (intended, scope) and row['status'] == 'CLEAR' and not row['handover']
          and AT(before['confirmed_at']) < AT(row['at']) == AT(bar['bar_end'])
          and row['side'] in ('LONG', 'SHORT') and row['quantity'] == qty and (scope != 'TACTICAL' or qty == 1), 'INTERVENTION_PATH')
    if number is None:
        edge = D(before['low' if sign > 0 else 'high'])
        check(row['previous_breach'] and row['breaks'] == 1 and sign * (close - edge) < 0, 'WARN')
    else:
        check(row['basis_bars'] == number and D(row['gross']) <= 0 and sign * (close * qty - cost) <= 0, 'TIME')


def required(arm, path, row, previous, bar, handed, reducing, breaks):
    """Independently identify eligible stops, including an omitted action or miscounted breach."""
    reasons = set(row['reasons'])
    is_new = bool(STOPS.keys() & reasons)
    if handed or reducing:
        check(not is_new, 'CARRY_PENDING_OR_HANDED')
        return
    long = row['side'] == 'LONG'
    adverse = D(bar['close']) < D(previous['low']) if long else D(bar['close']) > D(previous['high'])
    check(row['previous_breach'] == adverse and row['breaks'] == breaks + adverse, 'BREACH_SEQUENCE')
    due = None
    if arm == 'short_warn' and path == 'TACTICAL' and not breaks and adverse:
        due = policy.WARNING
    if D(row['gross']) <= 0:
        if arm == 'short_time' and path == 'TACTICAL' and row['basis_bars'] == 3:
            due = policy.SHORT_STOP
        if arm == 'trend_time' and path == 'TREND' and row['basis_bars'] == 5:
            due = policy.TREND_STOP
    if due:
        source = policy.parent.holding
        prior_clear = {source.base.b19.B19, source.DAY_HIGH, source.CASH, 'TRAILING_CLOSE',
                       source.base.duration.SIXTY_REASON, 'S2_OPPOSITE_EDGE_AFTER_REENTRY_PROXY'}
        check(row['status'] == 'CLEAR' and len(row['reasons']) == 1
              and (due in reasons or reasons <= prior_clear), 'MISSED_INTERVENTION')
    else:
        check(not is_new, 'UNEXPECTED_INTERVENTION')


def review(body, arm, bars, product):
    """Bind the selected source, actual FIFO quantity, gross mark, exit condition and attribution."""
    selected = {AT(a['at']): a for a in body['applications']}
    routes = policy.routes(body['filters'], selected)
    tape = [(AT(f['native_fill_at']), 0, f) for f in body['native_fills']]
    tape.extend((AT(m['at']), 1, m) for m in body['management'])
    orders = causes._filled_orders(body)
    counts, lots = Counter(), []
    multiplier = D(str(GUIDED_PRODUCTS[product].multiplier))
    for at, managed, r in sorted(tape, key=lambda e: e[:2]):
        contract, qty = r['contract'], r['quantity']
        if not managed:
            if r['position_effect'] == 'OPEN':
                if not lots:
                    stamp = AT(r['signal_bar_end'])
                    breaks, reducing = 0, False
                    path, n, handed = routes[contract][stamp], 0, False
                    check(selected[stamp]['status'] == 'QUEUED', 'UNSELECTED')
                lots.append((D(r['price']), qty))
            else:
                attempt, child = orders[r['native_order_id']]
                check(attempt['role'] == r['role'] and child['filled'] == qty, 'EXIT_CHILD')
                reducing = r['role'] == 'REDUCE' and qty < child['quantity']
                while qty:
                    price, size = lots.pop(0)
                    if size > qty:
                        lots.insert(0, (price, size-qty))
                    qty -= min(size, qty)
            continue
        check(lots and sum(q for _, q in lots) == qty, 'CARRY_QTY')
        if 'basis_bars' in r:
            n += 1
            check(r['basis_bars'] == n, 'BASIS_NUMBER')
            check('safe' in r or r['status'] == 'CLEAR', 'MISSING_BASIS_PATH')
        if 'safe' in r:
            before, bar = bars[contract, r['frequency'], at]
            cost = sum(price*q for price, q in lots)
            sign = 1 if r['side'] == 'LONG' else -1
            check(bar['completed'] and bar['quality'] == 'VERIFIED'
                  and D(r['gross']) == sign * (D(bar['close'])*qty-cost) * multiplier, 'MARK')
            required(arm, path, r, before, bar, handed, reducing, breaks)
            breaks = r['breaks']
            if STOPS.keys() & set(r['reasons']):
                check(not handed, 'CARRY_AFTER_TRANSFER')
                intervention(arm, path, r, before, bar, qty, cost)
                counts['exit_signal'] += 1
            if 'profit_floor' in r:
                check(arm == 'trend_floor' and path == 'TREND' and not handed, 'FLOOR_PATH')
                counts['floor'] += 1
        check(not reducing or r['status'] in ('REDUCE', 'CLEAR'), 'REDUCTION_LOST')
        reducing = r['status'] == 'REDUCE'
        if r['handover']:
            check(path != 'TACTICAL' and not (path == 'TREND' and arm == 'trend_local'), 'HANDOVER_PATH')
            if 'early' in r['handover']:
                check((arm, path) == ('trend_early', 'TREND'), 'EARLY_PATH')
                counts['early'] += 1
            counts['transfer_' + path] += 1
            n, handed = 0, True
    return dict(counts)


def key(r):
    return tuple(r[k] for k in ('contract', 'side', 'frequency', 'signal_at', 'entry_at'))


def index(body, stats, held):
    """Price and quantity have to match to receive paired credit."""
    fills = {f['native_trade_id']: f for f in body['native_fills'] if f['role'] == 'OPEN'}
    paths = {(e['contract'], AT(e['at']), e['frequency'], e['side']): e['path']
             for e in body['filters'] if e['action'] == 'OPEN'}
    result = {}
    for r in stats['rounds']:
        if key(r) not in held:
            continue
        f = fills[r['entry_id']]
        check(r['quantity'] == f['quantity'], 'FIRST_SIZE')
        path = paths[r['contract'], AT(r['signal_at']), r['frequency'], r['side']]
        result[key(r)] = (path, f['quantity'], D(f['price']), AT(f['native_fill_at']), D(r['net']))
    check(result.keys() == held, 'HELD_KEYS')
    return result


def paired(before, after):
    common = before.keys() & after.keys()
    exact = {k for k in common if before[k][:-1] == after[k][:-1]}
    result = {}
    for name in ('all', *causes.PATHS):
        pairs = [(before[k][-1], after[k][-1]) for k in sorted(exact) if name == 'all' or before[k][0] == name]
        result[name] = dict(count=len(pairs), changed=sum(a != b for a, b in pairs),
                            fixed=sum(a <= 0 < b for a, b in pairs), lost=sum(b <= 0 < a for a, b in pairs),
                            net=str(sum((b-a for a, b in pairs), D(0))))
    result['all'].update(removed=len(before)-len(common), added=len(after)-len(common), different=len(common-exact))
    return result


def cohort(w, p, manifest, parent, lock, registry, groups):
    root = lab.cross.transfer.DATA if w == 'transfer' else (
        old.direction.forward.OUTPUT if w == 'forward' else old.direction.market.directory(p))
    bars, crosses = audit.facts(p, root, manifest)
    data, details, cards, signatures, anchors = {}, {}, [], {}, {}
    for arm, tick, record, stats, frozen in records(w, p):
        snap, body = record['snapshot'], record['result']['report']
        events = body['filters']
        base.consistent(registry, snap)
        if arm == 'probe':
            verified = parent['tables'][w][str(tick)]['probe']
            check(verified['accounts'][p] == audit.account(stats)
                  and verified['checks'][p]['input'] == snap['input_sha256'], 'CONTROL')
            if tick == 1:
                original, source, chosen, days = events, frozen, snap['selected'], stats['days']
        else:
            check(frozen == run.freeze(source, original, arm), 'LINEAGE')
        check(events == original and snap['selected'] == chosen and stats['days'] == days
              and stats['audit_pins'] == study.old.audit_pins() and stats['fills'] == len(body['native_fills'])
              and snap['rank'] == manifest['rank'] and snap['factors'] == manifest['pins']
              and signatures.setdefault(arm, frozen['input_sha256']) == snap['input_sha256'], 'SHARED_INPUT')
        if w == 'transfer':
            lab.cross._minutes(snap, lock['verified'][p])
            check(days == lab.cross.transfer.DAYS, 'TRANSFER_DAYS')
        audit.validate_cuts(snap['prefixes'], events, source['prefixes'])
        counts = review(body, arm, bars, p)
        early = receipts._early(body, bars)
        reader = receipts._early_receipts if early else old.check_receipts
        info = reader(record, stats, bars, crosses)
        floors, restores = receipts._management(body, 'protect' if arm == 'trend_floor' else 'rules', bars)
        adds = receipts._adds(body, 'rules', bars, snap['files'])
        check(floors == counts.get('floor', 0) and early == counts.get('early', 0)
              and restores <= info['additions'] <= adds['add_approved'] and info['openings'] == len(stats['rounds']),
              'CARRY_TOTAL')
        held = set()
        results = causes.measure(bars, record, stats, keys=held)
        observed = index(body, stats, held)
        if arm == 'probe':
            anchors[tick] = observed
        info.update(prior.holding.verify(body, bars, arm), residuals=audit.verify_residual(body, 'add'),
                    paths=prior.paths(body, stats), causes=results, counts=counts, matched=paired(anchors[tick], observed),
                    input=snap['input_sha256'], result_sha256=record['result_sha256'], audit_sha256=digest(stats))
        if w == 'forward':
            cards.extend(prior.cards.match(groups['blind'], arm, tick, record, stats))
            cards.extend(dict(r, tick=tick, run_id=stats['run_id'])
                         for r in old.match(groups['holding'], arm, body, stats))
        data[arm, tick], details[arm, tick] = stats, info
    return data, details, cards


def merge_pairs(rows):
    result = {}
    for path in ('all', *causes.PATHS):
        parts = [r['matched'][path] for r in rows]
        result[path] = {k: sum(p[k] for p in parts) for k in parts[0] if k != 'net'}
        result[path]['net'] = str(sum(D(p['net']) for p in parts))
    return result


def cell(data, checks, expected, tick):
    table = {}
    for arm in ARMS:
        records, details = data[arm, tick], checks[arm, tick]
        check(records.keys() == data['probe', tick].keys() == details.keys(), 'SCOPE')
        total, accounts = base.summarize(records, expected)
        net = [D(r['net']) for v in records.values() for r in v['rounds'] if r['closed']]
        parts = list(details.values())
        paths = prior.combine(parts)
        check(sum(D(g['net']) for g in paths.values()) == D(total['closed_net']) == sum(net)
              and sum(g['wins'] for g in paths.values()) == total['wins']
              and sum(g['count'] for g in paths.values()) == total['closed'], 'PATH_CASH')
        row = table[arm] = dict(total=total, accounts=accounts, by=base.distribution(records), paths=paths,
                               causes=causes.combine([v['causes'] for v in parts]), matched=merge_pairs(parts),
                               without_trade=str(sum(net) - max(net)) if net else None,
                               positive=sorted(p for p in records if D(accounts[p]['closed_net']) > 0))
        for path, metrics in paths.items():
            amounts = {p: D(v['paths'][path]['net']) for p, v in details.items()}
            metrics['positive'] = sorted(p for p, n in amounts.items() if n > 0)
            metrics['without_best'] = str(sum(amounts.values()) - max(amounts.values()))
        for k in ('flow', 'counts'):
            row[k] = dict(sum((Counter(v[k]) for v in parts), Counter()))
        row['checks'] = {p: {k: v for k, v in c.items() if k != 'causes'} for p, c in details.items()}
        if arm == 'probe':
            continue
        metrics = prior.comparison(total, table['probe']['total'])
        keys = ('complete', 'wins', 'net', 'closed_net', 'closed_breadth', 'drawdown', 'combined')
        row['compare'] = dict({k: metrics[k] for k in keys}, rounds=base.paired(records, data['probe', tick]))
        paired_all = row['matched']['all']
        shared = paired_all['count'] + paired_all['different']
        check(shared + paired_all['removed'] == table['probe']['causes']['all']['total']['closed']
              and shared + paired_all['added'] == row['causes']['all']['total']['closed'], 'HELD_PAIRS')
    return table


def stability(tables):
    scores = {}
    for arm in ARMS:
        cells = [tables[w][str(t)][arm] for w in lab.first.WINDOWS for t in TICKS]
        scores[arm] = dict(positive=sorted(set.intersection(*(set(c['positive']) for c in cells))),
                           path_positive={k: sorted(set.intersection(*(set(c['paths'][k]['positive']) for c in cells)))
                                          for k in causes.PATHS},
                           combined=sum(c['compare']['combined'] for c in cells) if arm != 'probe' else None,
                           without_best=sum(D(c['total']['closed_without_best']) > 0 for c in cells),
                           without_trade=sum(c['without_trade'] is not None and D(c['without_trade']) > 0 for c in cells))
    return scores


def calibration(cards, groups):
    for arm in ARMS:
        for tick in TICKS:
            rows = [r for r in cards if (r['arm'], r['tick']) == (arm, tick)]
            check(sorted(r['case'] for r in rows if r['case'].startswith('D')) == [f'D{i:02}' for i in range(1, 13)],
                  'CARD_MATRIX')
            for item in groups['holding']:
                case = item['card']['case']
                hits = [e for e in rows if e['case'] == case]
                check(len(hits) <= 1, 'HOLDING_DUPLICATE')
                if not hits:
                    cards.append(dict(case=case, arm=arm, tick=tick, target=item['owner']['action'],
                                      prediction=None, reason='NO_COMPARABLE_POSITION'))
    return sorted(cards, key=lambda r: (r['arm'], r['tick'], r['case']))


def collect(validation=None):
    parent = run.reference.parent()
    baseline = json.loads((last.ROOT / f'report-{LAUNCH}.json').read_bytes())
    check(digest(baseline) == LAUNCH and baseline['identity'] == last.identity(), 'LAUNCH_PARENT')
    fields, lock = run.identity(), lab.cross.cohort()
    answers, groups = old.answers.collect(old.answers.ANSWERS.read_bytes())
    check(answers == parent['original'] and len(groups['blind']) == 12 and len(groups['holding']) == 2, 'CALIBRATION')
    manifests = dict(universe=old.direction.market.evidence()[1], forward=old.direction.forward.manifests(study.PRODUCTS),
                     transfer=lock['manifests'])
    check(digest(manifests['forward']) == old.direction.forward.FACTORS_PIN, 'FORWARD')
    if validation:
        w, p = validation
        check(w in run.WINDOWS and p in manifests[w], 'VALIDATION')
        cohort(w, p, manifests[w][p], parent, lock, {}, groups)
        print('RECEIPT_CHECK', w, p, flush=True)
        return
    tables, cards, registry, ids = {}, [], {}, set()
    for w in run.WINDOWS:
        data, checks = defaultdict(dict), defaultdict(dict)
        products = lab.cross.PRODUCTS if w == 'transfer' else study.PRODUCTS
        for p in products:
            if w == 'transfer' and p in lock['missing']:
                continue
            results, details, sheet = cohort(w, p, manifests[w][p], parent, lock, registry, groups)
            for k, stats in results.items():
                check(stats['run_id'] not in ids, 'DUPLICATE')
                ids.add(stats['run_id'])
                data[k][p], checks[k][p] = stats, details[k]
            cards.extend(sheet)
            gc.collect()
            print('RECONCILED', w, p, flush=True)
        tables[w] = {str(t): cell(data, checks, products, t) for t in TICKS}
        for t in TICKS:
            now = tables[w][str(t)]['probe']
            previous = baseline['tables'][w][str(t)]['probe']
            held, old_held = now['causes']['all']['total'], previous['outcomes']['all']['edge']['held']
            check(now['total'] == previous['total'] and now['accounts'] == previous['accounts']
                  and held['wins'] == old_held['wins'] and held['closed'] == old_held['closed']
                  and D(held['net']) == D(old_held['net']), 'CONTROL_TOTAL')
    size = (len(lab.first.WINDOWS) * len(study.PRODUCTS) + len(lock['manifests'])) * len(TICKS)
    check(len(ids) == size * len(ARMS) and run.identity() == fields, 'MATRIX')
    return dict(identity=fields, counts=dict(new=size * len(run.ARMS), all=len(ids)), common=registry,
                tables=tables, stability=stability(tables), missing=lock['missing'], launch=LAUNCH,
                review=calibration(cards, groups),
                audit=run.engine.pins([__file__, causes.__file__, causes.outcomes.__file__, receipts.__file__,
                                       prior.__file__, base.__file__, prior.cards.__file__, audit.__file__,
                                       old.__file__, old.direction.__file__]))


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--check', nargs=2, metavar=('WINDOW', 'PRODUCT'))
    with localcontext() as ctx:
        ctx.prec = 28
        validation = parser.parse_args().check
        result = collect(validation)
        if not validation:
            path = run.ROOT / ('report-' + digest(result) + '.json')
            study.old.original.seal(path, result)
            print('SEALED', result['counts'], path.name, flush=True)
