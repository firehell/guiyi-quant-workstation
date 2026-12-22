"""Read the original daily, one-tick accounts. Compare receipts to each signal's completed local EMA21."""
from collections import defaultdict
from datetime import datetime, timedelta
from decimal import Decimal as D, localcontext

from app.backtest_center.codec import digest, encode
from app.backtest_center.native_signal_bars import INTRADAY_AVAILABILITY
from app.backtest_center.plus_reconcile import MONEY_CONTEXT
from scripts.research import subing_atr_breadth as market, subing_course_forward as forward
from scripts.research import subing_dynamic_behavior as behavior, subing_dynamic_report as report
from scripts.research.subing_breadth_losses import baseline
from scripts.research.subing_course_audit import _filled_orders
from scripts.research.subing_course_market import check
from scripts.research.subing_direction import direction
from scripts.research.subing_dynamic_management import VERSION

AT = datetime.fromisoformat
STEPS = ('cross', 'break', 'observe', 'pass', 'selected', 'initial_signal', 'initial_fill',
         'add_signal', 'add_fill')


def _summary():
    """Selected means scheduled, signal means queued, fill counts receipts including partial fills."""
    counts = {key: dict(ALIGNED=0, OPPOSITE=0, ON_LINE=0) for key in STEPS}
    return dict(**counts, products=0, runs={}, selected_break=0, initial_break=0, wrong_then_filled=0,
                wrong_cross_observed=0, examples=[])


def _facts(snap, manifest):
    """Index only pinned physical segments. The actual crossover clock is recorded separately."""
    product, window = snap['product'], snap['window']
    root = forward.OUTPUT if window == 'forward' else market.directory(product)
    check(snap['factors'] == manifest['pins'] and snap['rank'] == manifest['rank']
          and set(snap['physical_contracts']) == set(snap['factors']), 'DIRECTION_MARKET')
    bars, crosses = {}, {}
    for contract, pin in snap['factors'].items():
        data = behavior._physical(root, product, contract, pin)
        for freq in ('15m', '30m', '60m'):
            series = data['frequencies'][freq]
            check(series['owned_status'] == 'VERIFIED', 'DIRECTION_SERIES')
            rows = series['bars']
            for prev, cur in zip(rows, rows[1:]):
                at = AT(cur['bar_end'])
                check(AT(prev['bar_end']) < at, 'DIRECTION_CLOCK')
                if cur['phase'] == 'OWNED':
                    bars[contract, freq, at] = prev, cur
            for event in data['crossings'][freq]:
                key = contract, freq, AT(event['bar_end']), event['direction']
                check(key not in crosses and event['physical_contract'] == contract and event['frequency'] == freq,
                      'DIRECTION_CROSS_ID')
                crosses[key] = event
    return bars, crosses


def _bar(bars, contract, freq, at):
    prev, cur = bars[contract, freq, at]
    check(cur['phase'] == 'OWNED' and AT(cur['bar_end']) == at and prev['epoch'] == cur['epoch']
          and AT(prev['bar_end']) <= AT(prev['confirmed_at']) < at <= AT(cur['confirmed_at'])
          <= at + INTRADAY_AVAILABILITY and all(
              r['source'] and r['factor_ready'] and r['completed'] and r['quality'] == 'VERIFIED'
              for r in (prev, cur)), 'DIRECTION_BAR')
    return prev, cur


def _continuation(event, bar):
    if (event['action'] != 'OBSERVE' or event['age'] >= 3 or not bar['factor_ready']
            or event['trading_day'] != bar['trading_day'] or bar['phase'] != 'OWNED'):
        return False
    sign = 1 if event['side'] == 'LONG' else -1
    return sign * (D(str(bar['dif'])) - D(str(bar['dea']))) > 0


def _events(body, bars, crosses, summary):
    initial, events = {}, {}
    next_bar = {(contract, freq, AT(prev['bar_end'])): bar
                for (contract, freq, _), (prev, bar) in bars.items()}
    check(len(next_bar) == len(bars), 'DIRECTION_ADJACENCY')
    resets = {key[:3] for key in crosses}
    for event in body['filters']:
        key = contract, freq, at, side = behavior.human._key(event)
        prev, bar = _bar(bars, contract, freq, at)
        tag = direction(side, bar['close'], bar['ema'])
        aligned = tag == 'ALIGNED' and direction(side, bar['ema'], prev['ema']) == 'ALIGNED'
        seed = contract, freq, AT(event['cross_at']), side
        check(key not in events and bar['source'] == event['source'] == event['structure']['source']
              and bar['trading_day'] == event['trading_day'] and event['aligned'] == aligned
              and (event['action'] == 'OPEN') == (event['reason'] == 'PASS'), 'DIRECTION_EVENT')
        if event['kind'] == 'CROSS':
            cross = crosses[key]
            check(seed == key and key not in initial and event['age'] == 0 and all(
                  cross[k] == bar[k] for k in ('source', 'trading_day', 'confirmed_at')), 'DIRECTION_CROSS')
            initial[key] = tag
            summary['cross'][tag] += 1
            summary['wrong_cross_observed'] += int(tag == 'OPPOSITE' and event['action'] == 'OBSERVE')
        else:
            prior = events.get((contract, freq, AT(prev['bar_end']), side))
            check(event['kind'] == 'BREAK' and seed in initial and 1 <= event['age'] <= 3 and seed[2] < at
                  and prior and _continuation(prior, bar) and event['age'] == prior['age'] + 1
                  and key[:3] not in resets and AT(prior['cross_at']) == seed[2]
                  and bars[seed[:3]][1]['epoch'] == bar['epoch'], 'DIRECTION_BREAK')
            summary['break'][tag] += 1
        if event['action'] == 'OBSERVE':
            summary['observe'][tag] += 1
        if event['reason'] == 'PASS':
            summary['pass'][tag] += 1
        events[key] = event
    check(initial.keys() == crosses.keys(), 'DIRECTION_CROSS_COVERAGE')
    for key, event in events.items():
        if event['action'] != 'OBSERVE':
            continue
        check(event['age'] < 3 and event['near'] == 'NEAR', 'DIRECTION_EXPIRED')
        following = next_bar.get(key[:3])
        if not following or following['epoch'] != bars[key[:3]][1]['epoch'] or not _continuation(event, following):
            continue
        clock = key[0], key[1], AT(following['bar_end'])
        check(clock in resets or (*clock, key[3]) in events, 'DIRECTION_MISSING_BREAK')
    chosen = list(report.signals.schedule(body['filters'], 'daily').values())
    check(chosen == [{k: v for k, v in a.items() if k != 'status'} for a in body['applications']],
          'DIRECTION_SELECTION')
    queued = {}
    for app in body['applications']:
        contract, freq, at, side = behavior.human._key(app)
        bar = bars[contract, freq, at][1]
        summary['selected'][direction(side, bar['close'], bar['ema'])] += 1
        summary['selected_break'] += int(app['kind'] == 'BREAK')
        if app['status'] == 'QUEUED':
            queued[contract, at] = app
    return initial, queued


def _receipt(attempt, child, fill, side, prior):
    available = AT(attempt['signal_available_at'])
    at = AT(fill['native_order_at'])
    check(all(attempt[k] == fill[k] for k in ('contract', 'signal_id', 'signal_bar_end', 'role', 'origin',
                                               'signal_available_at'))
          and all(child[k] == fill[k] for k in ('direction', 'native_order_id', 'native_order_at',
                                                  'position_effect', 'side'))
          and fill['direction'] == side and fill['side'] == ('BUY' if side == 'LONG' else 'SELL')
          and fill['position_effect'] == 'OPEN' and 0 < fill['quantity'] == child['filled'] <= child['quantity']
          and fill['positions_before'] == prior
          and available < at == AT(fill['modeled_fill_at']) == AT(child['candidate_open_at'])
          and at + timedelta(minutes=1) == AT(fill['native_fill_at']) == AT(child['candidate_bar_end']),
          'DIRECTION_RECEIPT')


def _rounds(trades, stats):
    """Reconcile the whole original position, including additions, partial exits and terminal marks."""
    groups, details = defaultdict(list), {}
    for trade in trades:
        groups[trade['native_entry_id']].append(trade)
    for row in stats['rounds']:
        parts = [t for uid in row['entry_ids'] for t in groups.pop(uid)]
        fees = sum(D(t['fees']) for t in parts)
        net = sum(D(t['unrealized_pnl']) - D(t['fees']) if t['status'] == 'OPEN'
                  else D(t['net_pnl']) for t in parts)
        left = sum(t['quantity'] for t in parts if t['status'] == 'OPEN')
        check(all(t['contract'] == row['contract'] and t['direction'] == row['side']
                  and t['status'] in ('CLOSED', 'OPEN') for t in parts)
              and net == D(row['net']) and left == row['open_qty'] and row['closed'] == (left == 0)
              and sum(t['quantity'] for t in parts) == row['total_quantity'], 'DIRECTION_ROUND')
        outcome = 'OPEN' if left else 'WIN' if net > 0 else 'LOSS' if net < 0 else 'FLAT'
        for uid in row['entry_ids']:
            details[uid] = dict(round_closed=not left, round_net=str(net), round_fees=str(fees), round_outcome=outcome)
    check(not groups, 'DIRECTION_TRADES')
    return details


def _entries(body, stats, bars, initial, queued, summary, details):
    orders = _filled_orders(body)
    receipts = {f['native_order_id']: f for f in body['native_fills']}
    check(len(receipts) == len(body['native_fills']) and orders.keys() == receipts.keys(), 'DIRECTION_ORDERS')
    managed = {(row['contract'], AT(row['at'])): row for row in body['management'] if row['status'] == 'HOLD'}
    parents, seen, filled = {}, set(), []
    for attempt in body['attempts']:
        if attempt['role'] != 'OPEN':
            continue
        key, at, owner = attempt['contract'], AT(attempt['signal_bar_end']), attempt.get('add_to')
        if owner:
            app, first = parents[owner]
            current = managed[key, at]
            check(owner not in seen and AT(first['native_fill_at']) < at and first['contract'] == key
                  and current['side'] == first['direction'] and current['quantity'] == first['quantity']
                  and current['frequency'] == app['frequency'] and not current['handover'], 'DIRECTION_ADD')
            seen.add(owner)
            prior = first['positions_after']
        else:
            app = queued.pop((key, at))
            prior = {}
        side, freq = app['side'], app['frequency']
        prev, bar = _bar(bars, key, freq, at)
        if owner:
            evidence = digest([VERSION, 'ADD', owner, bar['source'], prev['source']])
        else:
            evidence = digest([{k: v for k, v in app.items() if k != 'status'}, bar['source']])
        check(AT(attempt['origin']) == at and AT(attempt['signal_available_at']) == at + INTRADAY_AVAILABILITY
              and attempt['decision'] == stats['run_id'] + ':' + evidence
              and all(o['direction'] == side and o['position_effect'] == 'OPEN' for o in attempt['orders'])
              and D(attempt['order_reference_price']) == D(bar['close']) and (
                  bar['trading_day'] == first['trading_day'] if owner else app['source'] == bar['source']),
              'DIRECTION_BASIS')
        kind = 'add' if owner else 'initial'
        summary[kind + '_signal'][direction(side, bar['close'], bar['ema'])] += 1
        if not attempt['orders'] or not attempt['orders'][0]['filled']:
            continue
        child, = attempt['orders']
        fill = receipts[child['native_order_id']]
        _receipt(attempt, child, fill, side, prior)
        filled.append(fill['native_trade_id'])
        tag = direction(side, fill['price'], bar['ema'])
        summary[kind + '_fill'][tag] += 1
        if tag != 'ALIGNED':
            summary['examples'].append(dict(kind=kind, contract=key, frequency=freq, side=side,
                                            signal=attempt['signal_bar_end'], close=bar['close'], ema=bar['ema'],
                                            order=fill['native_order_at'], trade_id=filled[-1], **details[filled[-1]],
                                            receipt=fill['native_fill_at'], price=fill['price'], position=tag))
        if not owner:
            parents[attempt['decision']] = app, fill
            summary['initial_break'] += int(app['kind'] == 'BREAK')
            summary['wrong_then_filled'] += int(app['kind'] == 'BREAK'
                and initial[key, freq, AT(app['cross_at']), side] == 'OPPOSITE')
    ids = [uid for r in stats['rounds'] for uid in r['entry_ids']]
    check(not queued and len(parents) == len(stats['rounds']) and len(filled) == len(parents) + stats['additions']
          and len(ids) == len(filled) == len(set(filled)) and set(ids) == set(filled)
          == {f['native_trade_id'] for f in receipts.values() if f['position_effect'] == 'OPEN'},
          'DIRECTION_COVERAGE')


def _one(window, product, manifest, summary):
    record, stats = baseline(window, product, 'daily')[1]
    snap, body = record['snapshot'], record['result']['report']
    behavior._index(record, window, product)
    n, start, end = ((forward.N, forward.START, forward.END) if window == 'forward'
                     else (300, '2023-01-03', '2024-03-29'))
    check((stats['days'], snap['start'], snap['end']) == (n, start, end)
          and stats['applications'] == len(body['applications']) and stats['fills'] == len(body['native_fills']),
          'DIRECTION_WINDOW')
    bars, crosses = _facts(snap, manifest)
    initial, queued = _events(body, bars, crosses, summary)
    with localcontext(MONEY_CONTEXT):
        details = _rounds(record['result']['trades'], stats)
        _entries(body, stats, bars, initial, queued, summary, details)
    summary['runs'][product] = record['run_id']
    summary['products'] += 1


def collect():
    back = market.evidence()[1]
    later = forward.manifests(market.PRODUCTS)
    check(digest(later) == forward.FACTORS_PIN, 'DIRECTION_FACTORS')
    result = {}
    for window, manifests in (('universe', back), ('forward', later)):
        summary = result[window] = _summary()
        for product in market.PRODUCTS:
            _one(window, product, manifests[product], summary)
        check(len(set(summary['runs'].values())) == summary['products'] == 20, 'DIRECTION_MATRIX')
    return result


if __name__ == '__main__':
    print(encode({w: {k: v for k, v in row.items() if k != 'runs'} for w, row in collect().items()}))
