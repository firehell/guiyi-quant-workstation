"""Causal entry filters. All values are synthetic unit fixtures, not study results."""
from datetime import datetime, timedelta
from decimal import Decimal as D
import json
from types import SimpleNamespace as NS

import pytest

from app.backtest_center.codec import digest
from scripts.research.subing_breakout_evidence import observe

AT = datetime.fromisoformat('2025-01-10T10:00:00+08:00')
KEY = 'JM2505'
MIN = timedelta(minutes=1)


def scenario(side='LONG'):
    def price(x):
        return str(x if side == 'LONG' else 200 - x)

    def bar(end, volume, close=100, high=101, low=99, ema=100):
        if side == 'SHORT':
            low, high = high, low
        return dict(bar_end=end.isoformat(), trading_day=str(end.date()), completed=True,
                    confirmed_at=(end + timedelta(microseconds=1)).isoformat(), quality='VERIFIED',
                    epoch=0, factor_ready=True, phase='OWNED', source=f'{end.isoformat()}/{volume}',
                    open='100', close=price(close), high=price(high), low=price(low), volume=str(volume),
                    ema=price(ema))

    hours = [bar(AT - timedelta(days=5-j), v) for j, v in enumerate((80, 30, 70, 10, 90))]
    hours[2].update(bar(AT - timedelta(days=3), 70, high=102))
    hours += [bar(AT - 60 * MIN, 20), bar(AT, 73, close=104, high=105, ema=101)]
    prev, cur = hours[-2:]
    lower = [bar(AT - i * MIN, 30, close=101) for i in (60, 30, 0)]
    small = [bar(AT - i * MIN, v, close=c, high=h) for i, v, c, h in (
        (60, 2, 100, 101), (45, 5, 101, 101), (30, 4, 103, 103), (15, 12, 104, 104), (0, 52, 104, 105))]
    daily = [dict(bar(AT - timedelta(days=i), 200, close=103, high=104, ema=101), epoch=7,
                  phase='LISTING_PREFIX', dif=1.5 if side == 'LONG' else -1.5, dea=0.0) for i in (2, 1)]
    data = {'60m': hours, '30m': lower, '15m': small, '1d': daily}
    part = NS(data=data, product='jm', contract=KEY,
              ends={f: [datetime.fromisoformat(r['bar_end']) for r in rows] for f, rows in data.items()})
    minutes = {}
    for n, r in enumerate((prev, cur)):
        at = datetime.fromisoformat(r['bar_end'])
        minute = NS(bar_end=at, confirmed_at=at, physical_contract=KEY, frequency='1m', product='jm',
                    source_identity=f'minute-{n}', observation_eligible=True, close=D(r['close']),
                    trading_day=at.date(), open_interest=D(1000+n), session_open_at=AT - 120 * MIN)
        minutes[KEY, at] = NS(execution=NS(bar=minute), active_rank1=True, received_at=at)
    point = {k: cur[k] for k in ('bar_end', 'confirmed_at', 'source')}
    for level in ('high', 'low'):
        point['recent_' + level] = hours[2][level]
        point[level + '_at'] = hours[2]['bar_end']
        point[level + '_known_at'] = hours[4]['confirmed_at']
    day = dict(source=daily[-1]['source'], known=daily[-1]['confirmed_at'])
    event = dict(contract=KEY, source=cur['source'], at=cur['bar_end'], trading_day=cur['trading_day'],
                 side=side, action='OPEN', reason='PASS', frequency='60m', volume='73', previous='20',
                 range_high=hours[2]['high'], range_low=hours[2]['low'], structure=point,
                 facts=dict(close=cur['close'], upper={'1d': day}),
                 prior=[dict(day, frequency='1d', gap='2' if side == 'LONG' else '-2',
                             slope='0')])
    return part, minutes, event


@pytest.mark.parametrize('side', ['LONG', 'SHORT'])
def test_first_break_only_and_frozen_prefix(side):
    part, minutes, e = scenario(side)
    proof = observe(part, minutes, e)
    assert json.loads(json.dumps(proof)) == proof
    assert proof['inner'] is False  # First close outside is 4 vs 5. Later 12 vs 4 and 52 vs 12 are ignored.
    assert proof['trace']['inner']['first']['at'] == (AT - 30 * MIN).isoformat()
    assert all(proof[key] is True for key in ('lower', 'turn', 'day', 'swing', 'clock', 'interest'))
    assert proof['trace']['clock']['median'] == '70'
    for f, rows in part.data.items():
        part.ends[f].append(AT + MIN)
        rows.append(dict(completed=False, source='future'))
    assert digest(observe(part, minutes, e)) == digest(proof)


def test_inclusive_three_times_and_simultaneous_close():
    part, minutes, e = scenario()
    rows = part.data['15m']
    rows[2]['close'] = rows[3]['close'] = '102'  # Touching the old level is not a break.
    rows[3]['volume'], rows[4]['volume'] = '16', '48'
    proof = observe(part, minutes, e)
    assert proof['inner'] is True and proof['trace']['inner']['first']['at'] == e['at']
    rows[-1]['confirmed_at'] = (AT + timedelta(microseconds=2)).isoformat()
    assert observe(part, minutes, e)['inner'] is None


@pytest.mark.parametrize('change', [dict(epoch=2), dict(trading_day='2025-01-09'), dict(phase='NON_DOMINANT'),
                                    dict(physical_contract='JM2509'), dict(quality='REJECTED'), dict(low='98'),
                                    dict(high='106'), dict(volume='6'), dict(open='99'), dict(completed=False)])
def test_incomplete_or_mismatched_child_bars(change):
    part, minutes, e = scenario()
    part.data['15m'][1].update(change)
    assert observe(part, minutes, e)['inner'] is None


def test_no_missing_endpoint_or_zero_volume_substitution():
    part, minutes, e = scenario()
    rows = part.data['15m']
    rows[1]['volume'], rows[2]['volume'] = '0', '9'
    assert observe(part, minutes, e)['trace']['inner']['reason'] == 'INNER_NO_BASE'
    del part.ends['15m'][1], rows[1]
    assert observe(part, minutes, e)['trace']['inner']['reason'] == 'INNER_COVERAGE'


def test_first_child_requires_previous_same_trading_day():
    part, minutes, e = scenario()
    rows = part.data['15m']
    rows[1].update(close='103', high='104')
    rows[0].update(volume='1')
    assert observe(part, minutes, e)['inner'] is True
    rows[0]['trading_day'] = '2025-01-09'
    assert observe(part, minutes, e)['inner'] is None


@pytest.mark.parametrize('change', [dict(epoch=1), dict(confirmed_at=AT.isoformat()), dict(factor_ready=False),
                                    dict(ema=None), dict(quality='REJECTED'), dict(source=None)])
def test_nearest_lower_only_without_fallback(change):
    part, minutes, e = scenario()
    part.data['30m'][-2].update(change)
    assert observe(part, minutes, e)['lower'] is None


def test_lower_does_not_read_simultaneous_or_substitute_older():
    part, minutes, e = scenario()
    rows = part.data['30m']
    rows[-2]['close'] = '100'
    assert observe(part, minutes, e)['lower'] is False
    del rows[-2], part.ends['30m'][-2]
    assert observe(part, minutes, e)['lower'] is None


def test_missing_interest_is_not_unchanged_and_clock_needs_five_owned_days():
    part, minutes, e = scenario()
    minute = minutes[KEY, AT].execution.bar
    minute.open_interest = D(1000)
    part.data['60m'][0]['volume'] = '73'
    part.data['60m'][2]['volume'] = '73'
    proof = observe(part, minutes, e)
    assert proof['interest'] is False and proof['clock'] is False
    minute.open_interest = None
    part.data['60m'][0]['phase'] = 'LISTING_PREFIX'
    proof = observe(part, minutes, e)
    assert proof['interest'] is None and proof['clock'] is None and proof['inner'] is False
    del minutes[KEY, AT - 60 * MIN]
    assert observe(part, minutes, e)['trace']['interest']['reason'] == 'MINUTE_UNVERIFIED'


def test_momentum_is_distinct_from_price_and_turn_is_not_a_continuing_slope():
    part, minutes, e = scenario()
    part.data['1d'][-1]['dif'] = 0
    part.data['60m'][-3]['ema'] = '99'
    proof = observe(part, minutes, e)
    assert proof['day'] is False and proof['turn'] is False


@pytest.mark.parametrize('where', ['prior', 'facts', 'day', 'swing', 'current', 'parent'])
def test_parent_joins_fail_closed(where):
    part, minutes, e = scenario()
    if where == 'prior':
        e['prior'][0]['source'] = 'other'
    elif where == 'facts':
        e['facts']['upper']['1d']['known'] = AT.isoformat()
    elif where == 'day':
        part.data['1d'][-1]['confirmed_at'] = AT.isoformat()
    elif where == 'swing':
        e['structure']['high_known_at'] = (AT + MIN).isoformat()
    elif where == 'current':
        e['source'] = 'other'
    else:
        e['action'] = 'SKIP'
    with pytest.raises(ValueError, match='BREAKOUT_'):
        observe(part, minutes, e)


def test_short_session_tail_does_not_accumulate_across_recess():
    part, minutes, e = scenario()
    minutes[KEY, AT].execution.bar.session_open_at = AT - 15 * MIN
    for f in ('15m', '30m'):
        part.ends[f] = [part.ends[f][0], AT]
        part.data[f] = [part.data[f][0], part.data[f][-1]]
    part.data['15m'][-1]['volume'] = '73'
    proof = observe(part, minutes, e)
    assert proof['inner'] is True
    assert len(proof['trace']['inner']['sources']) == 1
    assert proof['trace']['lower']['at'] == (AT - 60 * MIN).isoformat()


def test_local_break_still_below_older_pivot():
    part, minutes, e = scenario()
    rows, point = part.data['60m'], e['structure']
    rows[1]['high'] = point['recent_high'] = '106'
    point['high_at'], point['high_known_at'] = rows[1]['bar_end'], rows[3]['confirmed_at']
    assert observe(part, minutes, e)['swing'] is False
