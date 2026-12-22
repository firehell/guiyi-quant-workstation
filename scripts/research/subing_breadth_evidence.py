"""Independent readback of archived selection, cost units and profit-taking decisions."""
from collections import Counter, deque
from datetime import date, timedelta
from decimal import Context, Decimal as D, localcontext

from app.backtest_center.codec import digest
from app.backtest_center.execution_ticks import execution_tick
from app.backtest_center.native_products import GUIDED_PRODUCTS
from scripts.research import subing_atr_breadth as breadth
from scripts.research import subing_breadth_losses as losses
from scripts.research import subing_breadth_replay as study
from scripts.research import subing_course_forward as forward
from scripts.research import subing_dynamic_report as old
from scripts.research.subing_course_market import check
from scripts.research.subing_dynamic_behavior import _physical
from scripts.research.subing_focus import focus

AT = study.AT
NAMES = ('baseline', *study.ARMS)


def bars(snap):
    window, product = snap['window'], snap['product']
    folder = forward.OUTPUT if window == 'forward' else breadth.directory(product)
    table = {}
    for key, pin in snap['factors'].items():
        payload = _physical(folder, product, key, pin)
        for freq in study.signals.base.UPPER:
            seq = payload['frequencies'][freq]['bars']
            index = {AT(r['bar_end']): i for i, r in enumerate(seq)}
            check(len(index) == len(seq) and list(index) == sorted(index), 'SERIES')
            table[key, freq] = seq, index
    return table


def independent_width(product, event, series, *, exact=False):
    at = AT(event['at'])
    seq, index = series[event['contract'], event['frequency']]
    i = index[at]
    current = seq[i]
    check(current['source'] == event['source'] and current['trading_day'] == event['trading_day']
          and current['phase'] == 'OWNED' and current['completed'] and current['quality'] == 'VERIFIED'
          and at <= AT(current['confirmed_at']) <= at + timedelta(seconds=2), 'WIDTH_INPUT')
    history = seq[max(0, i-15):i]
    valid = i >= 15 and all(r['epoch'] == current['epoch'] for r in history)
    tick = execution_tick(product, date.fromisoformat(current['trading_day']))
    total = D(0)
    if valid:
        check(all(r['completed'] and r['source'] and r['quality'] == 'VERIFIED'
                  and AT(r['bar_end']) <= AT(r['confirmed_at']) < at for r in history), 'WIDTH_KNOWN')
        with localcontext(Context(prec=28)):
            for prior, cur in zip(history, history[1:]):
                price = D(str(prior['close']))
                high, low = D(str(cur['high'])), D(str(cur['low']))
                total += max(high - low, abs(high - price), abs(low - price))
            if exact:
                return total
            total /= 14
    return dict(tick=str(tick), count=len(history), mean_tr=str(total) if total else None,
                past=digest([r['source'] for r in history]))


def verify_opportunities(product, arm, events, reference, labels, series):
    check(len(events) == len(reference), 'FILTER_COUNT')
    keys = set()
    for e, original in zip(events, reference, strict=True):
        label = labels[e['trading_day']]
        key = (AT(e['at']), e['frequency'])
        check(e['attention'] == label and key not in keys and e['structure']['source'] == e['source']
              and (not label['known_at'] or AT(label['known_at']) < key[0]), 'EVENT_LINEAGE')
        keys.add(key)
        if arm == 'stand':
            check(e['structure']['break_status'] != 'OUTSIDE' or e['reason'] != 'PASS', 'PREMATURE_BREAK')
        if original['reason'] != 'PASS':
            check(e == original and 'band' not in e, 'UNEXPECTED_NEW_OPEN')
            continue
        check(original['action'] == 'OPEN' and label['active'] is True, 'INELIGIBLE')
        band = independent_width(product, original, series)
        known = band['mean_tr'] is not None
        follow = label['side'] == e['side'] and D(label['efficiency']) * 2 >= 1
        band.update(follow=follow, take=bool(known and (arm == 'cash' or (arm == 'adaptive' and not follow))))
        wanted = dict(original, band=band)
        if arm in ('width', 'adaptive') and (not known or D(band['mean_tr']) < D(band['tick']) * 8):
            band['take'] = False
            wanted.update(reason='UNKNOWN_WIDTH' if not known else 'LOW_WIDTH', action='SKIP')
        check(e == wanted, 'WIDTH_OR_DECISION')


def target_checks(product, filters, applications, fills, management, series=None):
    """Use actual receipts, including partial reductions. No synthetic fills or exit prices."""
    eligible = {(AT(e['at']), e['contract'], e['frequency']): e for e in filters if e['reason'] == 'PASS'}
    proposals = {(AT(e['at']), e['contract']): e for e in applications if e['status'] == 'QUEUED'}
    rows = [(AT(f['native_fill_at']), 0, f) for f in fills]
    rows += [(AT(m['at']), 1, m) for m in management]
    lots = deque()
    evidence = Counter()
    open_event, transferred, total = None, False, None
    for stamp, is_decision, item in sorted(rows, key=lambda x: x[:2]):
        key, qty = item['contract'], item['quantity']
        if not is_decision:
            if item['role'] == 'OPEN':
                if not lots:
                    at = AT(item['signal_bar_end'])
                    app = proposals[at, key]
                    open_event = eligible[at, key, app['frequency']]
                    check(open_event['side'] == item['direction'] and at < stamp, 'TARGET_ANCHOR')
                    transferred = False
                    evidence['eligible'] += int(open_event['band']['take'])
                    if series is not None and open_event['band']['take']:
                        total = independent_width(product, open_event, series, exact=True)
                        check(isinstance(total, D) and total > 0, 'TARGET_RANGE')
                check(open_event['contract'] == key and open_event['side'] == item['direction'], 'TARGET_ADD')
                lots.append((qty, D(item['price'])))
            else:
                check(open_event and open_event['contract'] == key and open_event['side'] == item['direction'],
                      'TARGET_EXIT')
                while qty:
                    count, price = lots.popleft()
                    n = min(count, qty)
                    if n < count:
                        lots.appendleft((count-n, price))
                    qty -= n
            continue
        check(lots and sum(n for n, _ in lots) == qty and open_event['contract'] == key
              and open_event['side'] == item['side'], 'TARGET_HOLD')
        reason = study.CASH in item['reasons']
        band = open_event['band']
        reached = False
        if band['take'] and not transferred and 'gross' in item:
            check(item['frequency'] == open_event['frequency'], 'TARGET_FREQUENCY')
            multiplier = GUIDED_PRODUCTS[product].multiplier
            with localcontext(Context(prec=38)):
                gross = D(item['gross'])
                reached = gross / multiplier >= D(band['mean_tr']) * qty
                if series is not None:
                    seq, index = series[key, item['frequency']]
                    bar = seq[index[stamp]]
                    close = D(str(bar['close']))
                    sign = 1 if item['side'] == 'LONG' else -1
                    points = sum(n * sign * (close - px) for n, px in lots)
                    check(gross == points * multiplier and (points * 14 >= total * qty) == reached,
                          'TARGET_EXACT')
                    evidence['exact_checks'] += 1
            if reached:
                # EMA and the pre-existing protections may pre-empt the new exit.
                check(item['status'] == 'CLEAR' and item['reasons'], 'MISSED_CLOSE')
        if reason:
            check(reached and item['status'] == 'CLEAR', 'UNEXPECTED_CLOSE')
            evidence['take'] += 1
        if item['status'] == 'HANDOVER':
            transferred = True
    return dict(evidence)


def describe(record, stats, arm, path, series):
    snap = record['snapshot']
    report = record['result']['report']
    events = report['filters']
    chosen = study.signals.schedule(events, 'focus')
    check(digest(events) == snap['filters'] and digest(list(chosen.values())) == snap['selected']
          and list(chosen.values()) == [{k: v for k, v in app.items() if k != 'status'}
                                        for app in report['applications']], 'SELECTED')
    rows = list(losses.classify(record, stats))
    check(len(rows) == stats['closed'] and sum(r['profitable'] for r in rows) == stats['wins']
          and D(stats['net']) == sum(D(r['net']) for r in stats['rounds']), 'ROUNDS')
    targets = {} if arm == 'baseline' else target_checks(
        snap['product'], events, report['applications'], report['native_fills'], report['management'], series)
    counts = Counter(e['reason'] for e in events)
    closed = {f: sum((D(r['net']) for r in stats['rounds'] if r['closed'] and r['frequency'] == f), D(0))
              for f in stats['by_frequency']}
    return dict({k: stats[k] for k in ('net', 'fees', 'wins', 'closed', 'open_qty', 'drawdown_pct',
                                        'applications', 'thirds', 'by_frequency', 'additions', 'run_id')},
                product=snap['product'], window=snap['window'], ticks=snap['ticks'], arm=arm,
                path=path, targets=targets,
                vetoes={k: counts[k] for k in ('LOW_WIDTH', 'UNKNOWN_WIDTH', 'AWAIT_PLATFORM')},
                closed_net=str(sum(closed.values(), D(0))), by_period_closed={k: str(v) for k, v in closed.items()},
                distribution=losses.summarize(rows), profits=[str(r['pnl']) for r in rows])


def group(window, product):
    bases = losses.baseline(window, product)
    series = bars(bases[1][0]['snapshot'])
    labels = focus(window)[product]
    folder = study.ROOT / window / product
    path, proof = old.unique_proof(folder, pins=study.pins(), study_protocol=study.protocol(),
                                   audit=study.old.audit_pins(), window=window, product=product)
    records = {}
    for item in proof['runs']:
        record, stats = old.read(folder, item)
        snap = record['snapshot']
        arm, t = snap['arm'], snap['ticks']
        parent = bases[t][0]['snapshot']
        check(arm in study.ARMS and (arm, t) not in records and stats['audit_pins'] == proof['audit']
              and all(snap[k] == parent[k] for k in (*study.FIELDS, 'availability_policy', 'money_policy',
                                                     'position_policy', 'slippage_ticks', 'receipt_policy'))
              and snap['parent_input'] == parent['input_sha256'] and snap['preopen'] == digest(labels)
              and snap['modules'] == dict(parent['modules'], **study.pins())
              and snap['breadth'] == study.VERSION and snap['holding'] == study.management.VERSION + '_' + arm
              and snap['variant'] == 'focus', 'PARENT_IDENTITY')
        events = record['result']['report']['filters']
        old.validate_cuts(snap['prefixes'], events, parent['prefixes'])
        mutable = {'decision_policy', 'availability_policy', 'variant', 'ticks', 'slippage_ticks',
                   'money_policy', 'selected', 'position_policy'}
        frozen = {k: v for k, v in snap.items() if k not in mutable}
        expected, _ = study.snapshot(frozen, events, arm, t, 'focus')
        check(snap == expected, 'PROVENANCE')
        records[arm, t] = (record, stats)
    check(len(records) == 8, 'COVERAGE')
    for t in (1, 2):
        records['baseline', t] = bases[t]
    for arm in NAMES:
        one, two = (records[arm, t][0] for t in (1, 2))
        check(all(one['snapshot'][k] == two['snapshot'][k] for k in ('filters', 'selected', 'input_sha256')),
              'COST_TAPE')
        if arm == 'baseline':
            continue
        events = one['result']['report']['filters']
        reference = records['baseline' if arm == 'cash' else 'stand', 1][0]['result']['report']['filters']
        if arm == 'stand':
            reference = [{k: v for k, v in e.items() if k != 'band'} for e in reference]
        verify_opportunities(product, arm, events, reference, labels, series)
    for a, b in [('baseline', 'cash'), ('width', 'adaptive')]:
        check(records[a, 1][0]['snapshot']['selected'] == records[b, 1][0]['snapshot']['selected'], 'EXIT_ONLY')
    for (arm, _), (record, stats) in records.items():
        root = (old.OUT if arm == 'baseline' else study.ROOT) / window / product
        link = (root / (record['run_id'] + '.json')).relative_to(study.old.ROOT)
        yield describe(record, stats, arm, link.as_posix(), series), record, path.relative_to(study.old.ROOT).as_posix()


if __name__ == '__main__':
    import sys

    w, p = sys.argv[1:]
    check(w in study.WINDOWS and p in study.PRODUCTS, 'SCOPE')
    for summary, _, _ in group(w, p):
        print(summary['arm'], summary['ticks'], summary['wins'], summary['closed'], summary['net'])
