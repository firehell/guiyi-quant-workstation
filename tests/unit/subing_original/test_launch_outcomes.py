"""Synthetic labels for the retrospective reader. No account engine or market access."""
from datetime import datetime, timedelta
from decimal import Decimal as D

import pytest

from scripts.research import subing_launch_outcomes as reader

START = datetime.fromisoformat('2025-01-06T10:00:00+08:00')
PAIR = 'JM2505', '15m'


def sample(side='LONG', *, net='-12.35', closed=True, delay=0, count=6):
    sign = 1 if side == 'LONG' else -1
    bars, points = {}, []
    previous = {}
    for i in range(count + 1):
        end = START + i * timedelta(minutes=15)
        row = dict(phase='OWNED', epoch=1, source=f's{i}', quality='VERIFIED', factor_ready=True,
                   completed=True, trading_day='2025-01-06', bar_end=end.isoformat(),
                   confirmed_at=(end + timedelta(seconds=1)).isoformat(),
                   close=str(100 + sign * 4), ema=str(100 - sign * 2))
        bars[(*PAIR, end)] = previous, row
        points.append(row)
        previous = row
    event = dict(contract=PAIR[0], frequency=PAIR[1], action='OPEN', side=side, trading_day='2025-01-06',
                 at=points[delay]['bar_end'], source=points[delay]['source'], evidence=dict(edge='100'))
    if delay:
        event['launch_origin'] = points[0]['bar_end']
    record = dict(result=dict(report=dict(filters=[event])))
    position = dict(contract=PAIR[0], frequency=PAIR[1], signal_at=event['at'], side=side, closed=closed, net=net)
    stats = dict(rounds=[position], closed=int(closed), wins=int(closed and D(net) > 0))
    return bars, record, stats, points, event


@pytest.mark.parametrize('side', ('LONG', 'SHORT'))
@pytest.mark.parametrize('index', (1, 2, 3))
def test_touch_is_return_even_if_recovered_and_ema_is_separate(side, index):
    bars, record, stats, points, _ = sample(side)
    points[index]['close'] = '100'
    points[4]['close'] = points[4]['ema']
    out = reader.measure(bars, record, stats)
    total = dict(closed=1, wins=0, net='-12.35', open=0)
    assert out['all']['edge']['returned'] == total == out['same_day']['ema']['held']
    assert out['frequency']['15m'] == out['all']
    points[index]['close'] = points[index]['ema']
    assert reader.measure(bars, record, stats)['all']['ema']['returned'] == total


def test_ema_moves_every_bar_and_fixed_boundary_can_still_hold():
    bars, record, stats, points, _ = sample()
    points[2]['ema'] = points[2]['close']
    result = reader.measure(bars, record, stats)['all']
    assert result['ema']['returned'] == result['edge']['held'] == result['total']


@pytest.mark.parametrize('error', ['missing', 'end', 'epoch', 'source', 'quality', 'factor', 'phase',
                                   'clock', 'roll', 'cycle', 'predecessor'])
def test_never_stitch_a_partial_horizon(error):
    bars, record, stats, points, _ = sample()
    points[1]['close'] = '94'
    at = START + timedelta(minutes=30)
    key = (*PAIR, at)
    if error == 'missing':
        del bars[key]
    elif error == 'end':
        for k in list(bars):
            if k[2] > at:
                del bars[k]
    elif error == 'epoch':
        points[2]['epoch'] += 1
    elif error == 'source':
        points[2]['source'] = ''
    elif error == 'quality':
        points[2]['quality'] = 'REJECTED'
    elif error == 'factor':
        points[2]['factor_ready'] = False
    elif error == 'phase':
        points[2]['phase'] = 'WARMUP'
    elif error == 'clock':
        points[2]['confirmed_at'] = (at + timedelta(seconds=5)).isoformat()
    elif error == 'roll':
        bars['JM2509', PAIR[1], at] = bars.pop(key)
    elif error == 'cycle':
        bars[PAIR[0], '30m', at] = bars.pop(key)
    else:
        bars[key] = dict(points[1], source='other'), points[2]
    result = reader.measure(bars, record, stats)
    assert result['all']['edge']['unknown'] == result['all']['ema']['unknown'] == result['all']['total']
    assert not result['same_day']['total']['closed'] and not result['cross_day']['total']['closed']


def test_cross_day_and_unclosed_have_separate_denominators():
    bars, record, stats, points, _ = sample(closed=False, net='500')
    points[3]['trading_day'] = '2025-01-07'
    result = reader.measure(bars, record, stats)
    assert result['all'] == result['cross_day']
    assert result['cross_day']['edge']['held'] == dict(closed=0, wins=0, open=1, net='0')
    assert not result['same_day']['total']['open']


def test_delayed_signal_uses_next_three_after_decision_not_confirmation_bars():
    bars, record, stats, points, event = sample(delay=3)
    event['launch_sources'] = [b['source'] for b in points[:4]]
    points[5]['close'] = '100'
    summary = reader.measure(bars, record, stats)
    assert summary['all'] == summary['delayed']
    assert summary['delayed']['edge']['returned'] == summary['all']['total']
    points[5]['close'] = '101'
    assert reader.measure(bars, record, stats)['delayed']['edge']['held']['closed'] == 1
    event['launch_sources'][1] = 'bad'
    with pytest.raises(ValueError, match='OUTCOME_DELAY_SOURCE'):
        reader.measure(bars, record, stats)


@pytest.mark.parametrize('delay', (2, 3, 4))
def test_confirmation_requires_three_adjacencies_and_same_trading_day(delay):
    bars, record, stats, points, event = sample(delay=delay)
    if delay == 3:
        points[delay]['trading_day'] = event['trading_day'] = '2025-01-07'
    with pytest.raises(ValueError, match='OUTCOME_DELAY'):
        reader.measure(bars, record, stats)


def test_event_and_round_must_match_uniquely():
    bars, record, stats, _, event = sample()
    events = record['result']['report']['filters']
    events.append(dict(event))
    with pytest.raises(ValueError, match='OUTCOME_DUPLICATE'):
        reader.measure(bars, record, stats)
    events.pop()
    stats['rounds'].append(dict(stats['rounds'][0]))
    with pytest.raises(ValueError, match='OUTCOME_ENTRY'):
        reader.measure(bars, record, stats)
    stats['rounds'].pop()
    event['source'] = 'unrelated'
    with pytest.raises(ValueError, match='OUTCOME_BASIS'):
        reader.measure(bars, record, stats)
    event['action'] = 'SKIP'
    with pytest.raises(ValueError, match='OUTCOME_ENTRY'):
        reader.measure(bars, record, stats)


def test_missing_edge_not_marked_held_zero_accounts_and_pooling():
    bars, record, stats, _, event = sample(net='10.51')
    event.pop('evidence')
    known = reader.measure(bars, record, stats)
    assert known['all']['edge']['unknown'] == known['all']['ema']['held'] == known['all']['total']
    zero = reader.measure({}, dict(result=dict(report=dict(filters=[]))), dict(rounds=[], closed=0, wins=0))
    assert reader.combine([]) == zero
    pooled = reader.combine([known, zero, reader.measure(*sample()[:3]), reader.measure(*sample(closed=False)[:3])])
    assert pooled['all']['total'] == dict(closed=2, open=1, wins=1, net='-1.84')
    assert pooled['frequency']['15m'] == pooled['all'] == pooled['same_day']
    assert pooled['frequency']['60m']['total']['net'] == '0'
