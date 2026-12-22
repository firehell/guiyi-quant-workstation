"""Audit complete groups against the earlier accounts. Never generates orders or computes hypothetical PnL."""
import argparse
from collections import Counter, defaultdict
from decimal import Decimal as D, localcontext
from statistics import median

from app.backtest_center.codec import digest, encode
from app.backtest_center.plus_reconcile import MONEY_CONTEXT
from scripts.research import subing_breadth_answers as answers, subing_direction_audit as direction
from scripts.research import subing_dynamic_report as previous, subing_relearn_replay as study
from scripts.research.subing_breadth_losses import baseline
from scripts.research.subing_breadth_replay import FIELDS
from scripts.research.subing_course_market import check
from scripts.research.subing_relearn_cards import cards, notes
from scripts.research.subing_relearn_signals import select

AT = study.AT
ARMS = ('daily', *study.ARMS)
TICKS = (1, 2)
META = {'variant', 'decision_policy', 'position_policy', 'availability_policy', 'money_policy',
        'ticks', 'slippage_ticks', 'selected', 'input_sha256'}


def flow(body, stats, details):
    """Explain realized rounds only. A mark before the first size change is not a tradable exit."""
    events = body['filters']
    allowed = {(e['contract'], AT(e['at']), e['frequency'], e['side']): e
               for e in events if e['action'] == 'OPEN'}
    counts = Counter(crosses=sum(e['kind'] == 'CROSS' for e in events),
                     eligible=len(allowed), selected=len(body['applications']),
                     queued=sum(a['status'] == 'QUEUED' for a in body['applications']),
                     opened=len(stats['rounds']), closed=stats['closed'], wins=stats['wins'])
    marks = [(AT(m['at']), D(m['gross'])) for m in body['management'] if m.get('gross') is not None]
    for row in previous.chains(body, stats['rounds']):
        event = allowed[row['contract'], AT(row['signal_at']), row['frequency'], row['side']]
        if not row['closed']:
            continue
        net = D(row['net'])
        gross = net + D(details[row['entry_id']]['round_fees'])
        first = AT(row['steps'][0]['receipt'])
        change = next(AT(s['receipt']) for s in row['steps'] if s['action'] in ('ADD', 'EXIT'))
        seen = [n for t, n in marks if first <= t < change]
        if net <= 0:
            counts['fees_erased'] += int(gross > 0)
            phase = 'unobserved' if not seen else 'positive' if max(seen) > 0 else 'nonpositive'
            counts[phase] += 1
        if 'votes' in event:
            n = sum(v is True for v in event['votes'].values())
            counts[f'votes_{n}'] += 1
            counts[f'wins_{n}'] += int(net > 0)
    check(counts['eligible'] >= counts['selected'] >= counts['queued'] >= counts['opened'] >= counts['closed']
          and counts['unobserved'] + counts['positive'] + counts['nonpositive'] == counts['closed'] - counts['wins'],
          'ROUND_FLOW')
    return dict(counts)


def check_receipts(record, stats, bars, crosses):
    """Match the queued basis to independent physical bars, not just the cash ledger."""
    body = record['result']['report']
    events = body['filters']
    by_at = {(e['contract'], AT(e['at']), e['frequency']): e for e in events}
    initial, queued, trials = {}, {}, set()
    for key, at, freq in by_at:
        event = by_at[key, at, freq]
        if event['kind'] == 'CROSS':
            side = event['side']
            check(crosses[key, freq, at, side]['source'] == event['source'], 'CROSS_SOURCE')
            initial[key, freq, at, side] = event['facts']['local']
    check(len(by_at) == len(events) and initial.keys() == crosses.keys(), 'CROSS_SET')
    planned = select(events)
    apps = body['applications']
    check([AT(a['at']) for a in apps] == list(planned), 'RELEARN_APPLICATIONS')
    for a in apps:
        key, at, freq, side = a['contract'], AT(a['at']), a['frequency'], a['side']
        event, wanted = by_at[key, at, freq], planned[at]
        prev, bar = direction._bar(bars, key, freq, at)
        check(set(a) == set(wanted) | {'day', 'high', 'status'} and all(a[k] == v for k, v in wanted.items())
              and a['day'] == bar['trading_day'] and D(a['high']) >= D(bar['high'])
              and a['source'] == bar['source'] and D(a['ema']) == D(bar['ema'])
              and direction.direction(side, bar['ema'], prev['ema']) == 'ALIGNED'
              and direction.direction(side, bar['close'], bar['ema']) == 'ALIGNED'
              and all(not u or AT(u['known']) < at for u in event['facts']['upper'].values()), 'RELEARN_SELECTED')
        if a['status'] == 'QUEUED':
            queued[key, at] = a
        if a['light']:
            trials.add((key, at))
    allows = {x['parent']: x for x in body['add_checks'] if x['allow']}
    parents = {}
    for attempt in body['attempts']:
        if attempt['role'] != 'OPEN':
            continue
        owner = attempt.get('add_to')
        key, at = attempt['contract'], AT(attempt['signal_bar_end'])
        if owner:
            first = parents[owner]
            evidence = allows.pop(owner)
            check(AT(evidence['at']) == at and evidence['contract'] == key and not first['counter']
                  and not first['light'] and AT(evidence['breakout']['at']) < AT(evidence['pullback']['at']) < at,
                  'ADD_REVIEW')
        else:
            first = parents[attempt['decision']] = queued[key, at]
        _, bar = direction._bar(bars, key, first['frequency'], at)
        pin = attempt['confirmed_basis']
        check(pin['source'] == bar['source'] and D(pin['ema']) == D(bar['ema'])
              and AT(pin['known_at']) == AT(bar['confirmed_at']) <= AT(attempt['signal_available_at'])
              and all(AT(attempt['signal_available_at']) < AT(child['candidate_open_at'])
                      and (not first['light'] or child['quantity'] == 1)
                      for child in attempt['orders']), 'PINNED_BASIS')
    check(not allows, 'UNQUEUED_ADD')
    summary = direction._summary()
    with localcontext(MONEY_CONTEXT):
        details = direction._rounds(record['result']['trades'], stats)
        direction._entries(body, stats, bars, initial, queued, summary, details)
    check(not summary['examples'], 'WRONG_SIDE_FILL')
    result = dict(flow=flow(body, stats, details),
                light=sum((r['contract'], AT(r['signal_at'])) in trials for r in stats['rounds']),
                additions=summary['add_fill']['ALIGNED'], openings=summary['initial_fill']['ALIGNED'],
                corrected=summary['wrong_then_filled'], checks=dict(Counter(r['reason'] for r in body['add_checks'])),
                checkpoints=dict(Counter(str(m['checkpoint']['bar']) for m in body['management'] if m.get('checkpoint'))),
                transfers=sum(bool(m['handover']) for m in body['management']))
    if 'line' in events[0]:
        from scripts.research import subing_relearn_joint as joint
        passed = [e for e in events if e['action'] == 'OPEN']
        arm = record['snapshot']['arm']
        check(all(len(e['votes']) == 5 and AT(e['line']['known_at']) <= AT(e['structure']['confirmed_at'])
                  and (e['line']['available'] and e['line']['same_side'] if arm == 'line' else
                       e['bound']['side'] and e['bound']['opening_known']) for e in passed), 'LINE')
        for event in passed:
            raw = event['line']
            interval = joint.conservative(raw)
            check(interval == event['bound'] and event['votes']['vwap'] is
                  (raw if arm == 'line' else interval)['cross'], 'LINE_VOTE')
            if arm == 'line':
                sign = 1 if event['side'] == 'LONG' else -1
                early = raw['opening']
                check(early['available'] and early['vwap_aligned'] is not None, 'OPEN_OBSERVATION')
                chase = sign * D(early['deviation']) >= D('.01') and not early['vwap_aligned']
                stable = abs(D(raw['deviation'])) < D('.01')
            else:
                chase, stable = interval['chase'], interval['stable']
            check(not chase or raw['minutes'] >= 20 and stable and event['light'], 'CHASE')
        if arm == 'fast':
            check(all(e['frequency'] != '15m' or (e['short']['available'] and e['short']['aligned']
                      and AT(e['short']['known_at']) < AT(e['at'])) for e in passed), 'FAST')
        if arm == 'joint':
            check(all(sum(v is True for v in e['votes'].values()) >= 3 for e in passed), 'SUPPORT')
        full = {(e['contract'], AT(e['at']), e['frequency']) for e in passed if all(e['votes'].values())}
        picked = {(a['contract'], AT(a['at']), a['frequency']) for a in apps}
        filled = {(r['contract'], AT(r['signal_at']), r['frequency']) for r in stats['rounds']}
        result.update(five=len(full), five_selected=len(full & picked), five_filled=len(full & filled),
                      blocked_amount=sum(e['reason'] == 'UNAVAILABLE_VWAP' for e in events),
                      availability=dict(Counter(e['line']['reason'] for e in events)),
                      price=record['snapshot']['price'])
    return result


def cohort(window, product, source, facts, cases, reader=study):
    """Resolve exactly one full group for these module hashes. Superseded smoke runs are never included."""
    folder, arms = reader.ROOT / window / product, reader.ARMS
    pins, protocol, audit = reader.pins(), reader.protocol(), study.old.audit_pins()
    _, proof = previous.unique_proof(folder, window=window, product=product, pins=pins,
                                     study_protocol=protocol, audit=audit)
    bars, crosses = facts
    records, diagnostics, replayed = {}, {}, []
    if reader is study:
        for tick, (record, stats) in source.items():
            with localcontext(MONEY_CONTEXT):
                details = direction._rounds(record['result']['trades'], stats)
                diagnostics['daily', tick] = dict(flow=flow(record['result']['report'], stats, details))
    for item in proof['runs']:
        record, stats = previous.read(folder, item)
        snap = record['snapshot']
        body = record['result']['report']
        arm, tick = snap['arm'], snap['ticks']
        ref = source[tick][0]['snapshot']
        chosen = {AT(row['at']): {k: v for k, v in row.items() if k != 'status'} for row in body['applications']}
        frozen = {k: v for k, v in snap.items() if k not in META - {'input_sha256'}}
        check(snap['reference_input'] == ref['input_sha256'] and arm in arms and tick in TICKS
              and (arm, tick) not in records and stats['audit_pins'] == audit
              and all(snap[k] == ref[k] for k in FIELDS)
              and all(snap['modules'][k] == v for k, v in pins.items())
              and snap == reader.snapshot(frozen, body['filters'], chosen, arm, tick)
              and stats['days'] == source[tick][1]['days'] and stats['fills'] == len(body['native_fills']),
              'RELEARN_PROTOCOL')
        previous.validate_cuts(snap['prefixes'], body['filters'], ref['prefixes'])
        diagnostics[arm, tick] = dict(check_receipts(record, stats, bars, crosses),
                                      interest=snap['interest'], inputs=snap['input_sha256'])
        if 'entry' in snap:
            check(snap['entry'] == ['60m'] and all(r['frequency'] == '60m' for r in stats['rounds']),
                  'HOUR_OPEN')
            diagnostics[arm, tick]['parent'] = snap['parent_input']
        records[arm, tick] = stats
        if tick == 1:
            replayed.extend(match(cases, arm, body, stats))
    check(set(records) == {(a, t) for a in arms for t in TICKS}
          and all(diagnostics[a, 1]['inputs'] == diagnostics[a, 2]['inputs'] for a in arms), 'RUN_MATRIX')
    return records, diagnostics, replayed


def match(cases, arm, body, stats):
    index = {(e['contract'], e['frequency'], AT(e['at']), e['side']): e for e in body['filters']}
    apps = {(e['contract'], e['frequency'], AT(e['at']), e['side']): e for e in body['applications']}
    actual = {(e['contract'], e['frequency'], AT(e['signal_at']), e['side']) for e in stats['rounds']}
    found = []
    for row in cases:
        c = row['card']
        if 'entry_at' in c:
            found.extend(holding_match(row, arm, body))
            continue
        key = c['contract'], c['frequency'], AT(c['at']), c['side']
        e = index.get(key)
        if e is None:
            continue
        check(e['source'] == row['model']['source'] and e['kind'] == 'CROSS', 'OLD_CARD_ID')
        found.append(dict(case=c['case'], arm=arm, target=row['owner']['action'], expected=row['owner']['geometry'],
                          prediction=e['action'], geometry=e['near'], reason=e['reason'], light=e['light'],
                          selected=key in apps, status=apps[key]['status'] if key in apps else None, filled=key in actual))
    return found


def holding_match(row, arm, body):
    c = row['card']
    first = [f for f in body['native_fills'] if f['contract'] == c['contract']
             and f['position_effect'] == 'OPEN' and f['direction'] == c['side']
             and AT(f['native_fill_at']) == AT(c['entry_at']) and D(f['price']) == D(c['price'])
             and f['quantity'] == c['quantity']]
    if not first:
        return []
    source, = [a for a in body['attempts'] if a['signal_id'] == first[0]['signal_id']]
    if source.get('add_to'):
        return []
    app, = [a for a in body['applications'] if a['contract'] == c['contract']
            and AT(a['at']) == AT(source['signal_bar_end'])]
    if app['frequency'] != c['frequency']:
        return []
    opened = AT(c['entry_at'])
    stop = min((AT(f['native_fill_at']) for f in body['native_fills'] if AT(f['native_fill_at']) > opened),
               default=None)
    points = [m for m in body['management'] if opened < AT(m['at']) and (stop is None or AT(m['at']) < stop)]
    point = min(points, key=lambda m: AT(m['at']), default=None)
    if not point or AT(point['at']) != AT(c['at']) or not all(
            point[k] == c[k] for k in ('contract', 'side', 'frequency', 'quantity')):
        return []
    adding = any(a.get('add_to') == source['decision'] and AT(a['signal_bar_end']) == AT(c['at'])
                 for a in body['attempts'])
    return [dict(case=c['case'], arm=arm, target=row['owner']['action'],
                 prediction='ADD' if adding else point['status'], reason=point['reasons'])]


def rate(wins, closed):
    return str(D(100) * wins / closed) if closed else None


def aggregate(records):
    """Only combine like-for-like independent accounts. No hidden suppression of zero trades."""
    values = list(records.values())
    closed = sum(s['closed'] for s in values)
    wins = sum(s['wins'] for s in values)
    pnl = [D(s['net']) for s in values]
    dds = [D(s['drawdown_pct']) for s in values]
    rounds = [r for s in values for r in s['rounds'] if r['closed']]
    check(len(rounds) == closed and sum(D(r['net']) > 0 for r in rounds) == wins, 'WIN_COUNT')
    profits = sum((max(D(r['net']), D(0)) for r in rounds), D(0))
    losses = sum((max(-D(r['net']), D(0)) for r in rounds), D(0))
    return dict(products=len(values), wins=wins, closed=closed, rate=rate(wins, closed),
                open_rounds=sum(len(s['rounds']) - s['closed'] for s in values),
                net=str(sum(pnl)), fees=str(sum(D(s['fees']) for s in values)),
                positive=sum(v > 0 for v in pnl), idle=sum(not s['rounds'] for s in values),
                median=str(median(pnl)), without_best=str(sum(pnl) - max(pnl)),
                median_dd=str(median(dds)), worst_dd=str(max(dds)),
                profit_factor=str(profits / losses) if losses else None,
                average_win=str(profits / wins) if wins else None,
                average_nonwin=str(losses / (closed - wins)) if closed > wins else None,
                thirds=[str(sum(D(s['thirds'][i]) for s in values)) for i in range(3)],
                additions=sum(s['additions'] for s in values),
                guards=dict(sum((Counter(s['guards']) for s in values), Counter())),
                exits=dict(sum((Counter(s['exits']) for s in values), Counter())))


def segment(stats, key, value):
    rounds = [r for r in stats['rounds'] if r[key] == value]
    net = [D(r['net']) for r in rounds]
    closed = [D(r['net']) for r in rounds if r['closed']]
    return dict(wins=sum(n > 0 for n in closed), closed=len(closed), net=str(sum(net)),
                count=len(rounds), marked=len(net) - len(closed))


def summarize(stats):
    return dict({k: v for k, v in stats.items() if k in (
        'run_id', 'closed', 'wins', 'open_qty', 'fees', 'net', 'thirds', 'drawdown_pct', 'additions')},
        frequency={f: segment(stats, 'frequency', f) for f in ('15m', '30m', '60m')},
        side={s: segment(stats, 'side', s) for s in ('LONG', 'SHORT')})


def improvements(row, base):
    return bool(row['rate'] and base['rate'] and D(row['rate']) > D(base['rate'])
                and D(row['net']) > D(base['net']) and row['positive'] > base['positive']
                and D(row['median_dd']) <= D(base['median_dd']))


def compare(tables, arms, products):
    """No rank optimization by product. Require the exact same contracts, windows and stresses."""
    expected = {(w, t) for w in study.WINDOWS for t in TICKS}
    results = {}
    for arm in arms:
        if arm == 'line':
            results[arm] = dict(status='DATA_INSUFFICIENT')
            continue
        cells = {(w, t): tables[w][str(t)][arm] for w, t in expected}
        scores = [improvements(row['total'], tables[w][str(t)]['daily']['total'])
                  for (w, t), row in cells.items()]
        strong = [p for p in products if all(D(c['accounts'][p]['net']) > 0 for c in cells.values())]
        intervals = {}
        for freq in ('15m', '30m', '60m'):
            rows = {p: [c['accounts'][p]['frequency'][freq] for c in cells.values()] for p in products}
            intervals[freq] = {p: min(x['closed'] for x in series) for p, series in rows.items()
                               if all(D(x['net']) > 0 and x['closed'] for x in series)}
        results[arm] = dict(improved=sum(scores), all_improved=all(scores), both=strong, intervals=intervals)
    return results


def collect(*, extra=None, hour=None):
    original, groups = answers.collect(answers.ANSWERS.read_bytes())
    cases = [r for items in groups.values() for r in items]
    products = study.PRODUCTS
    arms = ARMS + (extra.ARMS if extra else ())
    if hour:
        check(extra is not None, 'MISSING_HOUR_PARENT')
        arms += tuple('hour_' + a for a in hour.ARMS)
    tables, review = {}, []
    back = direction.market.evidence()[1]
    later = direction.forward.manifests(products)
    check(digest(later) == direction.forward.FACTORS_PIN, 'FACTORS')
    for window, manifests in (('universe', back), ('forward', later)):
        stats, checks = defaultdict(dict), defaultdict(dict)
        for p in products:
            current = cases if window == 'forward' else ()
            source = baseline(window, p, 'daily')
            facts = direction._facts(source[1][0]['snapshot'], manifests[p])
            basis, diag, answers_here = cohort(window, p, source, facts, current)
            basis.update({('daily', t): row for t, (_, row) in source.items()})
            if extra:
                other, more, compare_here = cohort(window, p, source, facts, current, reader=extra)
                check(all(values['price'] == diag['price', t]['inputs'] for (_, t), values in more.items()),
                      'EXTRA_PRICE')
                basis.update(other)
                diag.update(more)
                answers_here.extend(compare_here)
            if hour:
                separate, explanations, pictures = cohort(window, p, source, facts, current, reader=hour)
                for (a, t), row in separate.items():
                    info = explanations[a, t]
                    check(info['parent'] == diag[a, t]['inputs'] and info['interest'] == diag[a, t]['interest']
                          and info.get('price') == diag[a, t].get('price'), 'HOUR_SOURCE')
                    basis['hour_' + a, t] = row
                    diag['hour_' + a, t] = info
                answers_here.extend(dict(x, arm='hour_' + x['arm']) for x in pictures)
            review.extend(answers_here)
            for key, row in basis.items():
                stats[key][p] = row
                if key in diag:
                    checks[key][p] = diag[key]
            print('AUDITED', window, p, flush=True)
        book = tables[window] = {str(t): {} for t in TICKS}
        for arm in arms:
            for tick in TICKS:
                account = stats[arm, tick]
                check(list(account) == products, 'PRODUCT_SET')
                metrics = checks[arm, tick]
                check(list(metrics) == products, 'FLOW_SET')
                totals = Counter()
                for item in metrics.values():
                    totals.update(item['flow'])
                book[str(tick)][arm] = dict(total=aggregate(account), checks=metrics, flow=dict(totals),
                                             accounts={p: summarize(r) for p, r in account.items()})
    entries = [(r['case'], r['arm']) for r in review if r['case'].startswith('D')]
    check(len(entries) == len(set(entries)) == 12 * (len(arms) - 1), 'ANSWER_COVERAGE')
    check(len({c['run_id'] for w in tables.values() for t in w.values() for a in t.values()
               for c in a['accounts'].values()}) == len(arms) * len(products) * 4, 'UNIQUE_RUNS')
    deck = cards()
    result = dict(protocol=study.protocol(), extra=extra.protocol() if extra else None,
                  tables=tables, comparison=compare(tables, arms, products),
                  original=original, cards=deck, notes=notes(deck), review=review)
    if hour:
        prior = without_hours(result)
        archive = study.ROOT / ('study-' + digest(prior) + '.json')
        check(archive.resolve() == archive and archive.read_text() == encode(prior), 'PRIMARY_DRIFT')
        result.update(hour=hour.protocol(), prior=digest(prior))
    return result


def without_hours(result):
    """Recover the complete first study for an exact comparison with its prior sealed bytes."""
    def mixed(rows):
        return {key: val for key, val in rows.items() if not key.startswith('hour_')}
    return dict({k: v for k, v in result.items() if k not in ('hour', 'prior')},
                tables={w: {t: mixed(rows) for t, rows in book.items()} for w, book in result['tables'].items()},
                comparison=mixed(result['comparison']),
                review=[r for r in result['review'] if not r['arm'].startswith('hour_')])


if __name__ == '__main__':
    from scripts.research import subing_relearn_hour as hourly
    from scripts.research import subing_relearn_joint as joint
    from scripts.research.subing_relearn_view import render
    parser = argparse.ArgumentParser()
    parser.add_argument('--hour', action='store_true')
    extended = parser.parse_args().hour
    data = collect(extra=joint, hour=hourly if extended else None)
    path = study.ROOT / ('study-' + digest(data) + '.json')
    study.old.original.seal(path, data)
    page = study.ROOT / ('research.html' if extended else 'index.html')
    html = render(data)
    check(page.resolve() == page, 'HTML_PATH')
    if not page.exists():
        with page.open('x') as f:
            f.write(html)
    check(page.read_text() == html, 'HTML_DRIFT')
    print('EVIDENCE', path.name)
    print(encode(data['comparison']))
