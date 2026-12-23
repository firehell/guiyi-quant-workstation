"""Entry-time observations on the authenticated physical tape of the original 60m openings."""
from bisect import bisect_left, bisect_right
from decimal import Decimal as D
from statistics import median

from app.backtest_center.native_signal_bars import INTRADAY_AVAILABILITY, intraday_endpoints
from app.backtest_center.plus_inputs import Session
from scripts.research import subing_entrylab_signals as entries, subing_relearn_add as evidence
from scripts.research.subing_course_market import AT, check


def _stamp(row, *fields):
    return dict(at=row['bar_end'], known=row['confirmed_at'], source=row['source'],
                **{k: str(row[k]) for k in fields})


def _valid(part, row, freq, epoch, end):
    return (row.get('physical_contract', part.contract) == row.get('contract', part.contract) == part.contract
            and row.get('product', part.product) == part.product and row.get('frequency', freq) == freq
            and row.get('epoch') == epoch and epoch is not None and row.get('source')
            and row.get('completed') is True and row.get('quality') == 'VERIFIED'
            and row.get('phase') in ('LISTING_PREFIX', 'NON_DOMINANT', 'OWNED')
            and row.get('confirmed_at') and AT(row['bar_end']) == end <= AT(row['confirmed_at'])
            and (freq == '1d' or AT(row['confirmed_at']) <= end + INTRADAY_AVAILABILITY))


def _interest(prev, cur):
    if not prev or not cur:
        return None, dict(reason='MINUTE_UNVERIFIED')
    if prev.open_interest is None or cur.open_interest is None:
        return None, dict(reason='OI_MISSING')
    check(min(prev.open_interest, cur.open_interest) >= 0, 'BREAKOUT_OI')
    return cur.open_interest > prev.open_interest, [
        dict(at=b.bar_end.isoformat(), known=b.confirmed_at.isoformat(),
             source=b.source_identity, value=str(b.open_interest)) for b in (prev, cur)]


def _inner(part, session, prev, cur, edge, sign):
    if session is None:
        return None, dict(reason='SESSION_UNKNOWN')
    # The signal endpoint is authenticated. Clip the session there, retaining a legal short tail.
    start = max((t for t in intraday_endpoints((session,), '60m') if t < session.end),
                default=session.start)
    expected = sorted(t for t in intraday_endpoints((session,), '15m') if start < t <= session.end)
    ends = part.ends.get('15m', ())
    left, right = bisect_right(ends, start), bisect_right(ends, session.end)
    if list(ends[left:right]) != expected:
        return None, dict(reason='INNER_COVERAGE')
    rows = part.data['15m']
    block = rows[left:right]
    if len(block) != len(expected) or not all(
            _valid(part, r, '15m', cur['epoch'], t) and r['phase'] == 'OWNED'
            and r['trading_day'] == cur['trading_day'] and AT(r['confirmed_at']) <= AT(cur['confirmed_at'])
            and all(r.get(k) is not None for k in ('open', 'high', 'low', 'close', 'volume'))
            and D(r['volume']) >= 0 for r, t in zip(block, expected, strict=True)):
        return None, dict(reason='INNER_UNVERIFIED')
    values = (D(block[0]['open']), max(D(r['high']) for r in block), min(D(r['low']) for r in block),
              D(block[-1]['close']), sum(D(r['volume']) for r in block))
    if values != tuple(D(cur[k]) for k in ('open', 'high', 'low', 'close', 'volume')):
        return None, dict(reason='INNER_OHLCV')
    first = next(j for j in range(left, right) if sign * (D(rows[j]['close']) - edge) > 0)
    row = rows[first]
    trace = dict(start=start.isoformat(), sources=[r['source'] for r in block],
                 first=_stamp(row, 'close', 'volume'))
    # Never substitute a later, stronger bar. A session break is allowed within the trading day.
    prior = rows[first - 1] if first else None
    prior_end = AT(prev['bar_end']) if first == left else ends[first - 1]
    if not (prior and _valid(part, prior, '15m', cur['epoch'], prior_end)
            and prior['phase'] == 'OWNED' and prior['trading_day'] == cur['trading_day']
            and AT(prior['confirmed_at']) < ends[first] and prior.get('volume') is not None):
        return None, dict(trace, reason='INNER_PREVIOUS')
    trace['previous'] = _stamp(prior, 'volume')
    if D(prior['volume']) <= 0:
        return None, dict(trace, reason='INNER_NO_BASE')
    return D(row['volume']) >= 3 * D(prior['volume']), trace


def _lower(part, session, prev, cur, sign):
    at = AT(cur['bar_end'])
    ends = part.ends.get('30m', ())
    i = bisect_left(ends, at) - 1
    if i < 0 or session is None:
        return None, dict(reason='LOWER_MISSING')
    expected = max((t for t in intraday_endpoints((session,), '30m') if t < at),
                   default=AT(prev['bar_end']))
    row = part.data['30m'][i]
    if not (ends[i] == expected and _valid(part, row, '30m', cur['epoch'], expected)
            and row['factor_ready'] and row.get('ema') is not None and row.get('close') is not None
            and AT(row['confirmed_at']) < at):
        return None, dict(reason='LOWER_UNVERIFIED')
    return sign * (D(row['close']) - D(row['ema'])) > 0, _stamp(row, 'close', 'ema')


def _daily(part, e, at, sign):
    # The daily tape may have its own warm-up epoch. Its source must match BOTH parent observations.
    ends = part.ends['1d']
    stop = bisect_left(ends, at)
    check(stop >= 2 and len(e['prior']) == 1, 'BREAKOUT_DAY_PAIR')
    a, b = part.data['1d'][stop-2:stop]
    prior, upper = e['prior'][0], e['facts']['upper']['1d']
    check(_valid(part, a, '1d', b['epoch'], ends[stop-2]) and _valid(part, b, '1d', b['epoch'], ends[stop-1])
          and a['factor_ready'] and b['factor_ready'] and AT(a['confirmed_at']) < ends[stop-1]
          and AT(b['confirmed_at']) < at and prior['frequency'] == '1d'
          and prior['known'] == b['confirmed_at'] == upper['known']
          and prior['source'] == b['source'] == upper['source']
          and D(prior['gap']) == D(b['close']) - D(b['ema'])
          and D(prior['slope']) == D(b['ema']) - D(a['ema']), 'BREAKOUT_DAY_SOURCE')
    return sign * (D(str(b['dif'])) - D(str(b['dea']))) > 0, _stamp(b, 'dif', 'dea')


def _swing(part, point, cur, i, level, sign):
    end = AT(point[level + '_at'])
    ends = part.ends['60m']
    j = bisect_left(ends, end, 0, i)
    check(j + 2 <= i and ends[j] == end, 'BREAKOUT_SWING_TIME')
    pivot, confirmed = part.data['60m'][j], part.data['60m'][j+2]
    check(_valid(part, pivot, '60m', cur['epoch'], end)
          and _valid(part, confirmed, '60m', cur['epoch'], ends[j+2])
          and confirmed['confirmed_at'] == point[level + '_known_at']
          and AT(confirmed['confirmed_at']) <= AT(cur['confirmed_at'])
          and D(pivot[level]) == D(point['recent_' + level]), 'BREAKOUT_SWING_SOURCE')
    return sign * (D(cur['close']) - D(pivot[level])) > 0, dict(
        _stamp(pivot, level), confirmed_by=confirmed['source'], confirmed_at=confirmed['confirmed_at'])


def observe(part, minutes, e):
    """Read only an eligible parent decision. A missing optional observation is never a negative vote."""
    check(e['action'] == 'OPEN' and e['reason'] == 'PASS' and e['frequency'] == '60m'
          and e['contract'] == part.contract and e['side'] in ('LONG', 'SHORT'), 'BREAKOUT_PARENT')
    at, point = AT(e['at']), e['structure']
    ends, rows = part.ends['60m'], part.data['60m']
    i = bisect_left(ends, at)
    check(4 <= i < len(rows) and ends[i] == at, 'BREAKOUT_CLOCK')
    old, prev, cur = rows[i-2:i+1]
    check(cur['phase'] == 'OWNED' and cur['source'] == point['source'] == e['source']
          and cur['bar_end'] == point['bar_end'] == e['at'] and cur['trading_day'] == e['trading_day']
          and cur['confirmed_at'] == point['confirmed_at'] and D(e['facts']['close']) == D(cur['close'])
          and D(e['volume']) == D(cur['volume']) > D(prev['volume']) == D(e['previous']) > 0
          and all(_valid(part, rows[j], '60m', cur['epoch'], ends[j]) and rows[j]['factor_ready']
                  and (j == i or AT(rows[j]['confirmed_at']) < ends[j+1]) for j in range(i-4, i+1)),
          'BREAKOUT_SOURCE')
    sign, level, extreme = (1, 'high', max) if e['side'] == 'LONG' else (-1, 'low', min)
    edge = extreme(D(r[level]) for r in rows[i-4:i])
    check(edge == D(e['range_' + level]) and sign * (D(cur['close']) - edge) > 0, 'BREAKOUT_EDGE')
    turn = sign * (D(cur['ema']) - D(prev['ema'])) > 0 >= sign * (D(prev['ema']) - D(old['ema']))
    trace = dict(hour=[_stamp(r, 'close', 'ema', 'volume') for r in (old, prev, cur)],
                 edge=str(edge), boundary=[_stamp(r, level) for r in rows[i-4:i]])
    result = dict(turn=turn, trace=trace)
    sample = entries.same_clock(rows[:i], cur)
    base = median(D(r['volume']) for r in sample) if sample else None
    result['clock'] = D(cur['volume']) > base if base is not None else None
    trace['clock'] = dict(sample=sample, median=str(base)) if sample else dict(reason='CLOCK_INSUFFICIENT')
    before, now = (evidence._terminal(minutes, part, row) for row in (prev, cur))
    result['interest'], trace['interest'] = _interest(before, now)
    start = getattr(now, 'session_open_at', None)
    session = Session(now.trading_day, start, at) if start and start < at else None
    result['inner'], trace['inner'] = _inner(part, session, prev, cur, edge, sign)
    result['lower'], trace['lower'] = _lower(part, session, prev, cur, sign)
    result['day'], trace['day'] = _daily(part, e, at, sign)
    result['swing'], trace['swing'] = _swing(part, point, cur, i, level, sign)
    return result
