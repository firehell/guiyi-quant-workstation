"""Post-trade attribution for closed rounds whose next three closes held the original edge.

The three bars are a retrospective label even if the position closed earlier.
Only native receipts establish inventory. No repricing, exit simulation or decision use.
"""
from decimal import Decimal as D, localcontext

from app.backtest_center.plus_reconcile import MONEY_CONTEXT
from scripts.research import subing_launch_outcomes as outcomes
from scripts.research.subing_course_audit import _filled_orders
from scripts.research.subing_course_market import AT, check

PATHS = ('TREND', 'TACTICAL', 'FAR')
GROUPS = dict(reason=(), third_reason=(), third_mark=('positive', 'negative', 'flat', 'unknown', 'by_third', 'not_opened'),
              timed_reason=(), timed_favorable=(), fee_erased=('yes', 'no'),
              timing=('by_third', 'after_third', 'not_opened'),
              handover=('yes', 'no'), favorable=('yes', 'no', 'unknown'))
COUNTS = ('closed', 'wins', 'losses', 'flat')
MONEY = ('net', 'win_net', 'loss_net')


def _metric(value=None):
    settled = value is not None
    if not settled:
        value = D(0)
    return dict(closed=int(settled), wins=int(value > 0), losses=int(value < 0), flat=int(settled and not value),
                net=str(value), win_net=str(value) if value > 0 else '0', loss_net=str(value) if value < 0 else '0')


def _group():
    return dict(total=_metric(), **{name: {k: _metric() for k in states} for name, states in GROUPS.items()})


def _add(target, part):
    for k in COUNTS:
        target[k] += part[k]
    for k in MONEY:
        target[k] = str(D(target[k]) + D(part[k]))


def _merge(target, part):
    _add(target['total'], part['total'])
    for name in GROUPS:
        for state, item in part[name].items():
            _add(target[name].setdefault(state, _metric()), item)


def _verify(result):
    pooled = _group()
    for path in PATHS:
        _merge(pooled, result[path])
    check(pooled == result['all'], 'CARRY_PATH_SUM')
    for group in result.values():
        for name, states in GROUPS.items():
            check(not states or set(group[name]) == set(states), 'CARRY_STATES')
            total = _metric()
            for part in group[name].values():
                check(all(type(part[k]) is int and part[k] >= 0 for k in COUNTS)
                      and part['closed'] == sum(part[k] for k in ('wins', 'losses', 'flat'))
                      and D(part['loss_net']) <= 0 <= D(part['win_net'])
                      and bool(part['losses']) == bool(D(part['loss_net']))
                      and bool(part['wins']) == bool(D(part['win_net']))
                      and D(part['win_net']) + D(part['loss_net']) == D(part['net']), 'CARRY_METRIC')
                _add(total, part)
            check(total == group['total'], 'CARRY_GROUP_SUM')
    return result


def combine(measures):
    """Pool exact counts and settled net amounts, including the negative-only sum."""
    result = {k: _group() for k in ('all', *PATHS)}
    with localcontext(MONEY_CONTEXT):
        for summary in measures:
            _verify(summary)
            for k in result:
                _merge(result[k], summary[k])
        return _verify(result)


def _closed(body, bars, rounds):
    """Match the last actual fill to its own order. Partial exits and abandoned intents do not decide why."""
    if any(m['handover'] for m in body['management']):
        from scripts.research.subing_evolve_receipts import _early
        # Verifies the full tape, including the physical evidence for a 3–5 safe-close transfer.
        _early(body, bars)
    orders = _filled_orders(body)
    pending = {r['entry_id']: r for r in rounds}
    check(len(pending) == len(rounds), 'CARRY_DUPLICATE')
    tape = [(AT(f['native_fill_at']), 0, f) for f in body['native_fills']]
    tape.extend((AT(m['at']), 1, m) for m in body['management'])
    current, size, last, freq = None, 0, None, None
    for at, managed, item in sorted(tape, key=lambda x: x[:2]):
        contract, qty = item['contract'], item['quantity']
        if managed:
            handover = item['handover']
            check(current and current['contract'] == contract and current['side'] == item['side']
                  and qty == size and item['frequency'] == freq
                  and bool(handover) == (item['status'] == 'HANDOVER'), 'CARRY_MANAGEMENT')
            if handover:
                freq = handover['active_frequency']
                transferred = AT(handover['active_since'])
            continue
        order = orders.pop(item['native_order_id'], None)
        check(order and order[1]['filled'] == qty
              and all(item[k] == order[0][k] for k in ('contract', 'signal_id', 'signal_bar_end', 'role'))
              and AT(item['signal_bar_end']) < AT(item['modeled_fill_at']) < at
              and (last is None or last < at), 'CARRY_RECEIPT')
        last = at
        if not current:
            current = pending.pop(item['native_trade_id'], None)
            check(current and item['role'] == 'OPEN' and not order[0].get('add_to')
                  and AT(item['signal_bar_end']) == AT(current['signal_at'])
                  and AT(item['modeled_fill_at']) == AT(current['entry_at']), 'CARRY_ENTRY')
            fills, freq, transferred = [], current['frequency'], None
        fills.append(item)
        size += qty if item['role'] == 'OPEN' else -qty
        sign = 1 if current['side'] == 'LONG' else -1
        check(current['contract'] == contract and current['side'] == item['direction'] and size >= 0
              and item['positions_after'] == ({contract: sign * size} if size else {}), 'CARRY_BALANCE')
        if not size:
            reasons = order[0]['reasons']
            check(current['closed'] and not current['open_qty'] and item['role'] in ('CLEAR', 'ROLL_CLOSE_OLD')
                  and [f['native_trade_id'] for f in fills if f['role'] == 'OPEN'] == current['entry_ids']
                  and reasons and all(reasons) and (not transferred or transferred < at), 'CARRY_EXIT')
            yield current, fills, '、'.join(reasons), bool(transferred)
            current = None
    check(not orders and not pending and (not current or not current['closed'] and current['open_qty'] == size),
          'CARRY_TERMINAL')


def _marks(next_bar, pair, anchor, fills, sign, third):
    """A verified entry-frequency close favorable to remaining FIFO cost, before fees.

    Consider only stable intervals after receipt and before the next modeled fill.
    A missing segment or no observable close cannot prove an absence of favorable closes.
    """
    lots, previous, ever, mark = [], anchor, 'unknown', 'unknown'
    for fill, change in zip(fills, fills[1:]):
        qty = fill['quantity']
        if fill['role'] == 'OPEN':
            lots.append((D(fill['price']), qty))
        else:
            while qty:
                price, held = lots.pop(0)
                if held > qty:
                    lots.insert(0, (price, held - qty))
                qty -= min(held, qty)
        size = sum(n for _, n in lots)
        cost = sum(price * n for price, n in lots)
        start, stop = AT(fill['native_fill_at']), AT(change['modeled_fill_at'])
        while True:
            bar = next_bar.get((*pair, AT(previous['bar_end'])))
            if not bar:
                return 'yes' if ever == 'yes' else 'unknown', mark
            at = AT(bar['bar_end'])
            if at >= stop:
                break
            if (not outcomes._trusted(bar) or bar['epoch'] != anchor['epoch']
                    or bar['trading_day'] < previous['trading_day'] or AT(previous['confirmed_at']) >= at):
                return 'yes' if ever == 'yes' else 'unknown', mark
            previous = bar
            if start < at and AT(bar['confirmed_at']) < stop:
                gross = sign * (D(bar['close']) * size - cost)
                if at == third:
                    mark = 'positive' if gross > 0 else 'negative' if gross < 0 else 'flat'
                if gross > 0:
                    ever = 'yes'
                elif ever == 'unknown':
                    ever = 'no'
            if ever == 'yes' and at >= third:
                return ever, mark
    return ever, mark


def measure(bars, record, stats, *, keys=None):
    """Read one audited account. An optional empty set receives settled keys only after verification.

    Timing uses native receipts, including equality at the third bar end.
    """
    check(keys is None or isinstance(keys, set) and not keys, 'CARRY_KEY_SCOPE')
    with localcontext(MONEY_CONTEXT):
        matched = set()
        expected = outcomes.measure(bars, record, stats)['all']['edge']['held']
        body = record['result']['report']
        signals = {(e['contract'], e['frequency'], AT(e['at']), e['side']): e
                   for e in body['filters'] if e['action'] == 'OPEN'}
        needed = {(r['contract'], r['frequency']) for r in stats['rounds'] if r['closed']}
        next_bar = outcomes._successors(bars, needed) if needed else {}
        result = {k: _group() for k in ('all', *PATHS)}
        for r, fills, reason, transferred in _closed(body, bars, stats['rounds']):
            pair = r['contract'], r['frequency']
            at = AT(r['signal_at'])
            event = signals[*pair, at, r['side']]
            if outcomes._classify(bars, next_bar, event)[1] != 'held':
                continue
            matched.add((r['contract'], r['side'], r['frequency'], r['signal_at'], r['entry_at']))
            anchor = bars[*pair, at][1]
            third = AT(outcomes._three(next_bar, pair, anchor)[-1]['bar_end'])
            timing = ('by_third' if AT(fills[-1]['native_fill_at']) <= third else
                      'not_opened' if AT(fills[0]['native_fill_at']) > third else 'after_third')
            favorable, mark = _marks(next_bar, pair, anchor, fills, 1 if r['side'] == 'LONG' else -1, third)
            if timing != 'after_third':
                check(mark == 'unknown', 'MARK_OUTSIDE_HOLDING')
                mark = timing
            fees = sum(D(f['fee']) for f in fills)
            net = D(r['net'])
            check(fees >= 0, 'CARRY_FEES')
            labels = dict(reason=reason, timing=timing, handover='yes' if transferred else 'no', favorable=favorable,
                          third_mark=mark, third_reason=mark + '/' + reason,
                          timed_reason=timing + '/' + reason, timed_favorable=timing + '/' + favorable,
                          fee_erased='yes' if net <= 0 < net + fees else 'no')
            check(event['path'] in PATHS, 'CARRY_PATH')
            metric = _metric(D(r['net']))
            for group in (result['all'], result[event['path']]):
                _add(group['total'], metric)
                for name, label in labels.items():
                    _add(group[name].setdefault(label, _metric()), metric)
        total = result['all']['total']
        check(len(matched) == total['closed'] == expected['closed'] and total['wins'] == expected['wins']
              and D(total['net']) == D(expected['net']),
              'CARRY_HELD_SUM')
        _verify(result)
        if keys is not None:
            keys.update(matched)
        return result
