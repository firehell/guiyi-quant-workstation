"""Check sealed entry observations against the physical factors, without dispatching a replay."""
from bisect import bisect_left, bisect_right
from datetime import timedelta, timezone
from decimal import Decimal as D, InvalidOperation
from zoneinfo import ZoneInfo

from app.backtest_center.codec import digest
from app.backtest_center.native_signal_bars import INTRADAY_AVAILABILITY
from scripts.research.subing_course_market import AT, check

LOCAL = ZoneInfo('Asia/Shanghai')
QUARTER = timedelta(minutes=15)
KEY = ('contract', 'source', 'at', 'side', 'trading_day')


def _stamp(bar, *names):
    values = {k: str(bar[k]) for k in names}
    return dict(values, source=bar['source'], at=bar['bar_end'], known=bar['confirmed_at'])


def _index(part, contract, product):
    check((part['physical_contract'], part['product']) == (contract, product), 'AUDIT_CONTRACT')
    index = {}
    for frequency in ('60m', '30m', '15m', '1d'):
        data = part['frequencies'][frequency]
        bars = data['bars']
        ends = [AT(b['bar_end']) for b in bars]
        check(data['owned_status'] == 'VERIFIED' and ends == sorted(set(ends))
              and all(t.tzinfo for t in ends), 'AUDIT_SERIES')
        for b in bars:
            check(b.get('contract', contract) == b.get('physical_contract', contract) == contract
                  and b.get('product', product) == product and b.get('frequency', frequency) == frequency,
                  'AUDIT_SCOPE')
        index[frequency] = ends, bars
    return index


def _valid(b, epoch, daily=False):
    end, known = AT(b['bar_end']), AT(b['confirmed_at'])
    return (epoch is not None and b['epoch'] == epoch and b['completed'] is True and b['source']
            and b['quality'] == 'VERIFIED' and b['phase'] in ('OWNED', 'NON_DOMINANT', 'LISTING_PREFIX')
            and end <= known and (daily or known - end <= INTRADAY_AVAILABILITY))


def _clock(hours, i, trace):
    cur = hours[i]
    at = AT(cur['bar_end'])
    sample = []
    seen = set()
    for j in range(i - 1, -1, -1):
        b = hours[j]
        if b['phase'] != 'OWNED' or b['epoch'] != cur['epoch']:
            break
        if AT(b['bar_end']).astimezone(LOCAL).time() != at.astimezone(LOCAL).time():
            continue
        day = b['trading_day']
        if (day >= cur['trading_day'] or day in seen or not _valid(b, cur['epoch'])
                or AT(b['confirmed_at']) >= at or D(b['volume']) < 0):
            break
        seen.add(day)
        sample.append(dict(day=day, through=b['bar_end'], known=b['confirmed_at'],
                           source=b['source'], volume=str(b['volume'])))
        if len(sample) == 5:
            base = sorted(D(x['volume']) for x in sample)[2]
            check(trace == dict(sample=sample, median=str(base)), 'AUDIT_CLOCK')
            return D(cur['volume']) > base
    check(trace == {'reason': 'CLOCK_INSUFFICIENT'}, 'AUDIT_CLOCK_SHORT')
    return None


def _interest(pair, trace, source, missing, observed):
    """Dispatch verifies each value against its minute. Here only the serialized pair is available."""
    if pair[0]['phase'] != 'OWNED':
        check(trace == {'reason': 'MINUTE_UNVERIFIED'}, 'AUDIT_OI_OWNER')
        return None
    if trace == {'reason': 'OI_MISSING'}:
        check(missing > 0, 'AUDIT_OI_MISSING')
        return None
    check(isinstance(trace, list) and len(trace) == 2, 'AUDIT_OI_PAIR')
    values = []
    for item, b in zip(trace, pair, strict=True):
        end = AT(b['bar_end'])
        origin = source + ':' + end.astimezone(timezone.utc).isoformat()
        check(set(item) == {'at', 'known', 'source', 'value'} and item['source'] == origin
              and AT(item['at']) == AT(item['known']) == end <= AT(b['confirmed_at'])
              and isinstance(item['value'], str), 'AUDIT_OI_TIME')
        value = D(item['value'])
        check(value.is_finite() and value >= 0 and observed.setdefault(origin, value) == value, 'AUDIT_OI_VALUE')
        values.append(value)
    return values[1] > values[0]


def _inside(index, prev, cur, edge, sign, trace):
    # A verified parent interval contains 1–4 quarter bars, including the short session tails.
    # Derive it from consecutive physical endpoints instead of accepting the recorded start.
    ends, bars = index['15m']
    before, at = AT(prev['bar_end']), AT(cur['bar_end'])
    lo, hi = bisect_right(ends, before), bisect_right(ends, at)
    block = bars[lo:hi]
    start = at - len(block) * QUARTER
    check(0 < len(block) <= 4 and before <= start
          and ends[lo:hi] == [start + n * QUARTER for n in range(1, len(block) + 1)]
          and all(_valid(b, cur['epoch']) and b['phase'] == 'OWNED' and b['trading_day'] == cur['trading_day']
                  and AT(b['confirmed_at']) <= AT(cur['confirmed_at']) and D(b['volume']) >= 0 for b in block),
          'AUDIT_INNER_COVERAGE')
    prices = (D(block[0]['open']), max(D(b['high']) for b in block), min(D(b['low']) for b in block),
              D(block[-1]['close']), sum(D(b['volume']) for b in block))
    check(prices == tuple(D(cur[k]) for k in ('open', 'high', 'low', 'close', 'volume')), 'AUDIT_INNER_BAR')
    j = next(n for n in range(lo, hi) if sign * (D(bars[n]['close']) - edge) > 0)
    first = bars[j]
    expected = dict(start=start, sources=[b['source'] for b in block],
                    first=_stamp(first, 'volume', 'close'))
    result = None
    if (not j or (j == lo and ends[j-1] != before) or not _valid(bars[j-1], cur['epoch'])
            or bars[j-1]['phase'] != 'OWNED' or bars[j-1]['trading_day'] != cur['trading_day']
            or AT(bars[j-1]['confirmed_at']) >= ends[j] or bars[j-1].get('volume') is None):
        expected['reason'] = 'INNER_PREVIOUS'
    else:
        expected['previous'] = _stamp(bars[j-1], 'volume')
        base = D(bars[j-1]['volume'])
        if base > 0:
            result = D(first['volume']) >= base * 3
        else:
            expected['reason'] = 'INNER_NO_BASE'
    check(dict(trace, start=AT(trace['start'])) == expected, 'AUDIT_INNER_TRACE')
    return result, start


def _lower(index, prev, cur, start, sign, trace):
    ends, bars = index['30m']
    at = AT(cur['bar_end'])
    i = bisect_left(ends, at) - 1
    if i < 0:
        check(trace == {'reason': 'LOWER_MISSING'}, 'AUDIT_LOWER_MISSING')
        return None
    b = bars[i]
    expected = start + 2 * QUARTER if at - start > 2 * QUARTER else AT(prev['bar_end'])
    if (ends[i] != expected or not _valid(b, cur['epoch']) or not b['factor_ready']
            or b.get('ema') is None or b.get('close') is None or AT(b['confirmed_at']) >= at):
        check(trace == {'reason': 'LOWER_UNVERIFIED'}, 'AUDIT_LOWER_UNVERIFIED')
        return None
    check(trace == _stamp(b, 'close', 'ema'), 'AUDIT_LOWER')
    return sign * (D(b['close']) - D(b['ema'])) > 0


def _day(index, e, sign, trace):
    ends, bars = index['1d']
    at = AT(e['at'])
    i = bisect_left(ends, at)
    check(i >= 2 and len(e['prior']) == 1, 'AUDIT_DAILY_PAIR')
    a, b = bars[i-2:i]
    prior, upper = e['prior'][0], e['facts']['upper']['1d']
    check(all(_valid(r, b['epoch'], daily=True) and r['factor_ready'] for r in (a, b))
          and AT(a['confirmed_at']) < ends[i-1] and AT(b['confirmed_at']) < at
          and prior['frequency'] == '1d' and prior['known'] == upper['known'] == b['confirmed_at']
          and prior['source'] == upper['source'] == b['source'] and trace == _stamp(b, 'dif', 'dea')
          and D(prior['gap']) == D(b['close']) - D(b['ema']) and D(prior['slope']) == D(b['ema']) - D(a['ema']),
          'AUDIT_DAILY')
    return sign * (D(str(b['dif'])) - D(str(b['dea']))) > 0


def _swing(index, i, point, level, sign, trace):
    ends, bars = index['60m']
    pivot_at = AT(point[level + '_at'])
    j = bisect_left(ends, pivot_at)
    check(2 <= j <= i - 2 and ends[j] == pivot_at, 'AUDIT_PIVOT_TIME')
    pivot, confirm, cur = bars[j], bars[j+2], bars[i]
    group = bars[j-2:j+3]
    peers = group[:2] + group[3:]
    high = D(pivot['high']) > max(D(b['high']) for b in peers)
    low = D(pivot['low']) < min(D(b['low']) for b in peers)
    check(high != low and high == (sign > 0)
          and all(_valid(b, cur['epoch']) and b['factor_ready'] for b in group)
          and D(pivot[level]) == D(point['recent_' + level])
          and point[level + '_known_at'] == confirm['confirmed_at']
          and AT(confirm['confirmed_at']) <= AT(cur['confirmed_at'])
          and trace == dict(_stamp(pivot, level), confirmed_by=confirm['source'], confirmed_at=confirm['confirmed_at']),
          'AUDIT_PIVOT')
    return sign * (D(cur['close']) - D(pivot[level])) > 0


def _verify_entry(index, e, proof, source, missing, observed):
    check(e['frequency'] == '60m' and e['reason'] == 'PASS' and e['side'] in ('LONG', 'SHORT')
          and proof == dict({k: e[k] for k in KEY}, facts=proof['facts']), 'AUDIT_JOIN')
    facts, point = proof['facts'], e['structure']
    trace = facts['trace']
    ends, bars = index['60m']
    at = AT(e['at'])
    i = bisect_left(ends, at)
    check(4 <= i < len(ends) and ends[i] == at, 'AUDIT_HOUR_TIME')
    old, prev, cur = bars[i-2:i+1]
    check(cur['phase'] == 'OWNED' and cur['trading_day'] == e['trading_day']
          and e['source'] == point['source'] == cur['source'] and e['at'] == point['bar_end'] == cur['bar_end']
          and point['confirmed_at'] == cur['confirmed_at'] and D(e['facts']['close']) == D(cur['close'])
          and D(e['volume']) == D(cur['volume']) > D(prev['volume']) == D(e['previous']) > 0
          and all(_valid(b, cur['epoch']) and b['factor_ready'] for b in bars[i-4:i+1])
          and all(AT(bars[n]['confirmed_at']) < ends[n+1] for n in range(i-4, i)), 'AUDIT_HOUR_SOURCE')
    sign, level = (1, 'high') if e['side'] == 'LONG' else (-1, 'low')
    prior = bars[i-4:i]
    edge = (max if sign > 0 else min)(D(b[level]) for b in prior)
    check(D(e['range_' + level]) == edge and sign * (D(cur['close']) - edge) > 0
          and trace['edge'] == str(edge) and trace['boundary'] == [_stamp(b, level) for b in prior]
          and trace['hour'] == [_stamp(b, 'close', 'ema', 'volume') for b in (old, prev, cur)], 'AUDIT_BOUNDARY')
    inner, start = _inside(index, prev, cur, edge, sign, trace['inner'])
    expected = dict(
        inner=inner, lower=_lower(index, prev, cur, start, sign, trace['lower']),
        clock=_clock(bars, i, trace['clock']), day=_day(index, e, sign, trace['day']),
        interest=_interest((prev, cur), trace['interest'], source, missing, observed),
        swing=_swing(index, i, point, level, sign, trace['swing']),
        turn=sign * (D(prev['ema']) - D(old['ema'])) <= 0 < sign * (D(cur['ema']) - D(prev['ema'])))
    check(set(trace) == set(expected) - {'turn'} | {'edge', 'boundary', 'hour'}
          and set(facts) == set(expected) | {'trace'} and all(facts[k] is v for k, v in expected.items()),
          'AUDIT_FLAGS')


def verify(parts, snap, rows, proofs):
    """parts are hash-checked _physical outputs. Audit every parent OPEN, including unfilled ones."""
    try:
        sources = {contract: pin for contract, pin, *_ in snap['files']}
        check(snap['arm'] == 'far_before' and snap['ticks'] == 1 and snap['entry'] == ['60m']
              and snap['filters'] == digest(rows) and len(sources) == len(snap['files'])
              and sources.keys() == parts.keys() == snap['factors'].keys() == set(snap['physical_contracts'])
              and 0 <= snap['interest']['missing'] <= snap['interest']['count'], 'AUDIT_CONTROL')
        opens = [e for e in rows if e['action'] == 'OPEN']
        check(len(opens) == len(proofs), 'AUDIT_COUNT')
        observed, indexes = {}, {}
        for e, proof in zip(opens, proofs, strict=True):
            key = e['contract']
            if key not in indexes:
                indexes[key] = _index(parts[key], key, snap['product'])
            _verify_entry(indexes[key], e, proof, sources[key], snap['interest']['missing'], observed)
    except (KeyError, TypeError, IndexError, InvalidOperation, StopIteration):
        check(False, 'AUDIT_MALFORMED')
