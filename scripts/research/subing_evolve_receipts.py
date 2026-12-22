"""Read Backtest Center receipts only. No execution, pricing or signal generation."""
from bisect import bisect_left
from collections import Counter, defaultdict
from datetime import timezone
from decimal import Context, Decimal as D, localcontext

from scripts.research import subing_evolve_management as management, subing_relearn_report as prior
from scripts.research.subing_course_market import check

AT = prior.AT
ARMS = (*management.ARMS, 'rules', 'near', 'amount', 'resonance')


def _early(body, bars):
    count = management.verify_early(body)
    ends = defaultdict(list)
    if count:
        for key, freq, end in bars:
            ends[key, freq].append(end)
        for times in ends.values():
            times.sort()
    for row in body['management']:
        transfer = row['handover']
        if not transfer or 'early' not in transfer:
            continue
        key, at, detail = row['contract'], AT(row['at']), transfer['early']
        freq, end = transfer['active_frequency'], AT(transfer['upper_end'])
        _, mark = prior.direction._bar(bars, key, row['frequency'], at)
        # Daily confirmation has its own latency. Never apply the intraday bound to it.
        prev, cur = bars[key, freq, end]
        times = ends[key, freq]
        i = bisect_left(times, at)
        check(i and times[i-1] == end and AT(prev['bar_end']) <= AT(prev['confirmed_at']) < end == AT(cur['bar_end'])
              <= AT(cur['confirmed_at']) == AT(detail['known_at']) < at
              and AT(mark['confirmed_at']) == AT(transfer['active_since'])
              and transfer['evidence'] == management.VERSION + ':early:' + mark['source']
              and cur['phase'] == 'OWNED' and prev['epoch'] == cur['epoch']
              and all(x['completed'] and x['quality'] == 'VERIFIED' and x['factor_ready'] for x in (prev, cur))
              and detail['source'] == cur['source'] and detail['previous'] == prev['source']
              and D(detail['previous_ema']) == D(str(prev['ema']))
              and all(D(detail[k]) == D(str(cur[k])) for k in ('close', 'ema', 'dif', 'dea')), 'EARLY_BAR')
    return count


def _early_receipts(record, stats, bars, crosses):
    """The legacy chain requires six closes. Validate the full management tape in _early.

    The order-only view keeps the actual HOLD records required to link an add.
    All management-dependent counts below use the unmodified full tape.
    """
    body = record['result']['report']
    adds = {(a['contract'], AT(a['signal_bar_end'])) for a in body['attempts'] if a.get('add_to')}
    holds = [r for r in body['management'] if (r['contract'], AT(r['at'])) in adds]
    orders = dict(record, result=dict(record['result'], report=dict(body, management=holds)))
    result = prior.check_receipts(orders, stats, bars, crosses)
    rows = body['management']
    result.update(transfers=sum(bool(r['handover']) for r in rows),
                  checkpoints=dict(Counter(str(r['checkpoint']['bar']) for r in rows if r.get('checkpoint'))))
    # Same observable interval as prior.flow: first receipt up to the next fill (exclusive).
    fills = body['native_fills']
    intervals = {a['native_trade_id']: (AT(a['native_fill_at']), AT(b['native_fill_at']))
                 for a, b in zip(fills, fills[1:])}
    marks = [(AT(r['at']), D(r['gross'])) for r in rows if r.get('gross') is not None]
    counts = Counter()
    for row in stats['rounds']:
        if row['closed'] and D(row['net']) <= 0:
            start, stop = intervals[row['entry_id']]
            seen = [n for at, n in marks if start <= at < stop]
            counts['unobserved' if not seen else 'positive' if max(seen) > 0 else 'nonpositive'] += 1
    check(sum(counts.values()) == stats['closed'] - stats['wins'], 'EARLY_FLOW')
    for key in ('positive', 'nonpositive', 'unobserved'):
        result['flow'].pop(key, None)
    result['flow'].update(counts)
    return result


def _management(body, arm, bars):
    """Reconcile each raised floor and losing-add obligation to the actual outstanding lots."""
    selected = {(a['contract'], AT(a['at'])): a for a in body['applications'] if a['status'] == 'QUEUED'}
    tape = [(AT(f['native_fill_at']), 0, f) for f in body['native_fills']]
    tape.extend((AT(m['at']), 1, m) for m in body['management'])
    lots, losses, floors = [], set(), 0
    for at, managed, row in sorted(tape, key=lambda v: v[:2]):
        key = row['contract']
        if not managed:
            qty = row['quantity']
            if row['position_effect'] == 'OPEN':
                if not lots:
                    entry = selected[key, AT(row['signal_bar_end'])]
                    transferred, trail = False, None
                lots.append((row, qty))
            else:
                while qty:
                    lot, left = lots.pop(0)
                    if left > qty:
                        lots.insert(0, (lot, left - qty))
                    qty -= min(left, qty)
            continue
        check(lots and sum(q for _, q in lots) == row['quantity']
              and all(f['contract'] == key and f['direction'] == row['side'] for f, _ in lots), 'MANAGED_LOTS')
        if 'profit_floor' in row:
            proof = row['profit_floor']
            _, bar = prior.direction._bar(bars, key, row['frequency'], at)
            sign = 1 if row['side'] == 'LONG' else -1
            cost = sum(D(f['price']) * q for f, q in lots)
            qty = row['quantity']
            mean, target = cost / qty, D(proof['target'])
            check(arm == 'protect' and not transferred and AT(proof['through']) == at
                  and proof['source'] == bar['source'] and entry['frequency'] == row['frequency']
                  and entry['target'] is not None and D(entry['target']) == target > 0
                  and D(proof['fill_mean']) == mean == D(row['trail_next'])
                  and (trail is None or sign * (mean - trail) > 0)
                  and D(row['gross']) > 0 and 'TRAILING_CLOSE' not in row['reasons']
                  and sign * (D(bar['close']) * qty - cost) >= target * qty, 'PROFIT_FLOOR')
            floors += 1
        if management.holding.ADD_LOSS in row['reasons'] or 'add_fill' in row:
            uid = row['add_fill']
            check(len(lots) == 2 and uid not in losses and row['status'] == 'REDUCE'
                  and row['reasons'] == [management.holding.ADD_LOSS] and D(row['add_gross']) < 0
                  and row['target_quantity'] == lots[0][1] and row['add_quantity'] == lots[1][1]
                  and uid == lots[1][0]['native_trade_id'] and D(row['add_price']) == D(lots[1][0]['price'])
                  and AT(lots[1][0]['native_fill_at']) + management.holding.base.p9.MINUTE <= at, 'ADD_LOSS')
            losses.add(uid)
        transferred = transferred or bool(row['handover'])
        if row.get('trail_next') is not None:
            trail = D(row['trail_next'])
    return floors, len(losses)


def _approved(proof, first, series, source):
    """Independently locate the first break, held retest and day break in the pinned prefix."""
    signal, fill, at = map(AT, (proof['signal_at'], proof['fill_at'], proof['at']))
    day, side = proof['trading_day'], proof['side']
    check(proof['version'] == management.VERSION and proof['reason'] == 'PASS'
          and proof['contract'] == first['contract'] and side == first['direction']
          and day == first['trading_day'] and signal == AT(first['signal_bar_end'])
          and fill == AT(first['native_fill_at']) and signal < fill < at, 'ADD_ORIGIN')
    prefix = [r for r in series if AT(r['bar_end']) <= at]
    today = [r for r in prefix if r['trading_day'] == day]
    start = next(i for i, r in enumerate(prefix) if AT(r['bar_end']) == signal)
    check(start >= 4 and prefix[start]['trading_day'] == day and AT(prefix[start]['confirmed_at']) < fill
          and len(today) >= 3 and AT(today[-1]['bar_end']) == at, 'ADD_PREFIX')
    rows = prefix[start-4:]
    check(all(r['phase'] == 'OWNED' and r['completed'] and r['quality'] == 'VERIFIED' and r['factor_ready']
              and r['source'] and r['epoch'] == rows[-1]['epoch'] and r['trading_day'] <= day
              and AT(r['bar_end']) <= AT(r['confirmed_at'])
              and (i == len(rows)-1 or AT(r['confirmed_at']) < AT(rows[i+1]['bar_end']))
              for i, r in enumerate(rows)), 'ADD_BARS')
    sign = 1 if side == 'LONG' else -1
    near, far, extreme = ('high', 'low', max) if sign == 1 else ('low', 'high', min)
    for i in range(4, len(rows)-2):
        r, refs = rows[i], rows[i-4:i]
        level = extreme(D(x[near]) for x in refs)
        if (i == 4 or AT(r['bar_end']) > fill) and sign * (D(r['close']) - level) > 0:
            break
    else:
        raise ValueError('ADD_FIRST_BREAK')
    origin = D(r[far])
    check(proof['breakout'] == dict(management.add._point(r), prior_four=str(level), origin=str(origin),
                                     references=[x['source'] for x in refs]), 'ADD_BREAKOUT')
    pullback = None
    for j in range(i, len(rows)):
        r = rows[j]
        edge, close = D(r[far]), D(r['close'])
        check(sign * (close - D(str(r['ema']))) > 0 and sign * (D(str(r['dif'])) - D(str(r['dea']))) > 0
              and sign * (close - level) >= 0 and sign * (edge - origin) >= 0, 'ADD_INTERRUPTED')
        retreat, touch = sign * (close - D(rows[j-1]['close'])) < 0, sign * (edge - level) <= 0
        if not pullback and j > i and fill < AT(r['bar_end']) < at and (retreat or touch):
            pullback = dict(management.add._point(r), edge=str(edge), retreat=retreat, touch=touch)
    check(pullback and pullback == proof['pullback'], 'ADD_RETEST')
    prev, cur = today[-2:]
    high = extreme(D(x[near]) for x in today[:-1])
    final = proof['rebreak']
    expected = dict(management.add._point(cur), prior_day_extreme=str(high), previous_at=prev['bar_end'],
                    previous_ema=str(prev['ema']), volume=str(cur['volume']), previous_volume=str(prev['volume']))
    check(all(final[k] == v for k, v in expected.items()) and sign * (D(cur['close']) - high) > 0
          and sign * (D(cur['close']) - D(first['price'])) > 0
          and sign * (D(str(cur['ema'])) - D(str(prev['ema']))) > 0
          and D(final['volume']) > D(final['previous_volume']) >= 0
          and final['minute'] == source + ':' + at.astimezone(timezone.utc).isoformat()
          and final['previous_minute'] == source + ':' + AT(prev['bar_end']).astimezone(timezone.utc).isoformat()
          and D(final['oi']) > D(final['previous_oi']) >= 0, 'ADD_REBREAK')


def _adds(body, arm, bars, files):
    approved = [r for r in body['add_checks'] if r['allow']]
    check(len(approved) == len({r['parent'] for r in approved})
          == sum(bool(a.get('add_to')) for a in body['attempts']), 'ADD_COUNT')
    if arm != 'add':
        check(not any('prior_reason' in r for r in body['add_checks']), 'UNEXPECTED_ADD_POLICY')
        return dict(add_approved=len(approved), prior_checks={}, add_comparison={})
    counts = Counter(r['prior_reason'] for r in body['add_checks'] if r['reason'] not in ('LIGHT', 'COUNTER'))
    sources = {key: pin for key, pin, *_ in files}
    orders = {o['native_order_id']: a for a in body['attempts'] for o in a['orders'] if o['filled']}
    parents = {orders[f['native_order_id']]['decision']: f for f in body['native_fills']
               if f['position_effect'] == 'OPEN' and not orders[f['native_order_id']].get('add_to')}
    series = defaultdict(list)
    wanted = {(r['contract'], r['frequency']) for r in approved}
    if wanted:
        for (contract, freq, _), (_, bar) in bars.items():
            if (contract, freq) in wanted:
                series[contract, freq].append(bar)
        for rows in series.values():
            rows.sort(key=lambda r: AT(r['bar_end']))
    for r in approved:
        first = parents[r['parent']]
        child, = orders[first['native_order_id']]['orders']
        check(first['quantity'] == child['quantity'] == child['filled'] > 0, 'ADD_INCOMPLETE_BASE')
        check(any(a['status'] == 'QUEUED' and a['contract'] == r['contract'] and a['frequency'] == r['frequency']
                  and AT(a['at']) == AT(first['signal_bar_end']) for a in body['applications']), 'ADD_FREQUENCY')
        _approved(r, first, series[r['contract'], r['frequency']], sources[r['contract']])
    return dict(add_approved=len(approved), prior_checks=dict(counts),
                add_comparison=dict(Counter(r['prior_reason'] for r in approved)))


def check_receipts(record, stats, bars, crosses):
    snap, body = record['snapshot'], record['result']['report']
    arm = snap['arm']
    check(arm in ARMS and all(a['frequency'] in snap['entry'] for a in body['applications']), 'EVOLVE_ARM')
    check(arm == 'early' or not any('early' in (r['handover'] or {}) for r in body['management']), 'UNEXPECTED_EARLY')
    with localcontext(Context(prec=28)):
        early = _early(body, bars) if arm == 'early' else 0
        reader = _early_receipts if early else prior.check_receipts
        result = reader(record, stats, bars, crosses)
        floors, losses = _management(body, arm, bars)
        adds = _adds(body, arm, bars, snap.get('files', ()))
        check(losses <= result['additions'] <= adds['add_approved'], 'ADD_TOTAL')
    return dict(result, early=early, profit_floor=floors, add_loss=losses, **adds)
