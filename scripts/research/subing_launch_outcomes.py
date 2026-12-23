"""Retrospective diagnostics only. Never import future observations into the decision stream.

The horizon starts at the actual decision bar, even for a deferred opening.
Measure subsequent closes, not possible exits, and never reprice a trade.
"""
from collections import defaultdict
from decimal import Decimal as D, localcontext

from app.backtest_center.native_signal_bars import INTRADAY_AVAILABILITY
from app.backtest_center.plus_reconcile import MONEY_CONTEXT
from scripts.research.subing_course_market import AT, check

PERIODS = ('15m', '30m', '60m')
STATES = ('returned', 'held', 'unknown')


def _trusted(row):
    end = AT(row['bar_end'])
    return (row['phase'] == 'OWNED' and row['completed'] and row['factor_ready'] and row['source']
            and row['quality'] == 'VERIFIED' and row['close'] is not None and row['ema'] is not None
            and end <= AT(row['confirmed_at']) <= end + INTRADAY_AVAILABILITY)


def _successors(bars, needed):
    """Use the archive's actual predecessor, allowing scheduled session breaks but no skipped rows."""
    ends = defaultdict(list)
    for contract, freq, at in bars:
        if (contract, freq) in needed:
            ends[contract, freq].append(at)
    result = {}
    for pair, times in ends.items():
        times.sort()
        for before, after in zip(times, times[1:]):
            prev, row = bars[(*pair, after)]
            if prev == bars[(*pair, before)][1] and AT(row['bar_end']) == after:
                result[(*pair, before)] = row
    return result


def _three(next_bar, pair, first):
    chain = []
    previous = first
    for _ in range(3):
        row = next_bar.get((*pair, AT(previous['bar_end'])))
        if (not row or not _trusted(row) or row['epoch'] != first['epoch']
                or row['trading_day'] < previous['trading_day']
                or AT(previous['confirmed_at']) >= AT(row['bar_end'])):
            return []
        chain.append(row)
        previous = row
    return chain


def _classify(bars, next_bar, event):
    pair = event['contract'], event['frequency']
    at = AT(event['at'])
    anchor = bars.get((*pair, at))
    check(anchor and _trusted(anchor[1]) and AT(anchor[1]['bar_end']) == at
          and anchor[1]['source'] == event['source'] and anchor[1]['trading_day'] == event['trading_day'],
          'OUTCOME_BASIS')
    current = original = anchor[1]
    if event.get('launch_origin') is not None:
        prior = bars.get((*pair, AT(event['launch_origin'])))
        check(prior and _trusted(prior[1]) and AT(prior[1]['bar_end']) == AT(event['launch_origin']),
              'OUTCOME_ORIGIN')
        original = prior[1]
        confirmation = _three(next_bar, pair, original)
        check(confirmation and confirmation[-1] == current and original['trading_day'] == current['trading_day'],
              'OUTCOME_DELAY')
        if 'launch_sources' in event:
            check(event['launch_sources'] == [b['source'] for b in (original, *confirmation)],
                  'OUTCOME_DELAY_SOURCE')
    check(event['side'] in ('LONG', 'SHORT'), 'OUTCOME_SIDE')
    sign = 1 if event['side'] == 'LONG' else -1
    edge = (event.get('evidence') or {}).get('edge')
    if edge is not None:
        check(sign * (D(original['close']) - D(edge)) > 0, 'OUTCOME_EDGE')
    following = _three(next_bar, pair, current)
    if not following:
        return 'unknown', 'unknown', 'unknown'
    day = 'same_day' if current['trading_day'] == following[-1]['trading_day'] else 'cross_day'
    ema = any(sign * (D(b['close']) - D(b['ema'])) <= 0 for b in following)
    boundary = 'unknown' if edge is None else (
        'returned' if any(sign * (D(b['close']) - D(edge)) <= 0 for b in following) else 'held')
    return day, boundary, 'returned' if ema else 'held'


def _empty():
    def zero():
        return dict(closed=0, wins=0, open=0, net='0')

    def group():
        return dict(total=zero(), edge={k: zero() for k in STATES}, ema={k: zero() for k in STATES})

    return dict(all=group(), same_day=group(), cross_day=group(), delayed=group(),
                frequency={f: group() for f in PERIODS})


def _add(target, part):
    for k in ('closed', 'wins', 'open'):
        target[k] += part[k]
    target['net'] = str(D(target['net']) + D(part['net']))


def measure(bars, record, stats):
    """Partition actual rounds by close re-entry within three complete bars after signal_at."""
    result = _empty()
    signals = {}
    for event in record['result']['report']['filters']:
        if event['action'] == 'OPEN':
            key = event['contract'], event['frequency'], AT(event['at']), event['side']
            check(key not in signals, 'OUTCOME_DUPLICATE')
            signals[key] = event
    needed = {(r['contract'], r['frequency']) for r in stats['rounds']}
    next_bar = _successors(bars, needed) if needed else {}
    with localcontext(MONEY_CONTEXT):
        for r in stats['rounds']:
            freq = r['frequency']
            event = signals.pop((r['contract'], freq, AT(r['signal_at']), r['side']), None)
            check(event and freq in PERIODS, 'OUTCOME_ENTRY')
            day, edge, ema = _classify(bars, next_bar, event)
            groups = [result['all'], result['frequency'][freq]]
            if day != 'unknown':
                groups.append(result[day])
            if event.get('launch_origin') is not None:
                groups.append(result['delayed'])
            net = D(r['net']) if r['closed'] else D(0)
            part = dict(closed=int(r['closed']), wins=int(net > 0), open=int(not r['closed']), net=str(net))
            for group in groups:
                for target in (group['total'], group['edge'][edge], group['ema'][ema]):
                    _add(target, part)
    total = result['all']['total']
    check(total['closed'] == stats['closed'] and total['wins'] == stats['wins']
          and total['closed'] + total['open'] == len(stats['rounds']), 'OUTCOME_COUNT')
    return result


def combine(measures):
    """Pool counts and closed native net, never average account percentages."""
    result = _empty()

    def merge(target, part):
        if 'closed' in target:
            _add(target, part)
        else:
            for k, v in target.items():
                merge(v, part[k])

    with localcontext(MONEY_CONTEXT):
        for summary in measures:
            merge(result, summary)
    return result
