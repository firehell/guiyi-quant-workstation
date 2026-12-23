"""Boundary and negative controls for the entry study."""
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

from scripts.research import subing_entrylab_replay as replay, subing_entrylab_signals as signals


def sample(side='LONG'):
    at = datetime.fromisoformat('2024-01-20T09:30:00+08:00')
    rows = []
    for i in range(6):
        dt = at - timedelta(days=5-i)
        rows.append(dict(bar_end=dt.isoformat(), confirmed_at=dt.isoformat(), epoch=1, source=str(i),
                         phase='OWNED', completed=True, factor_ready=True, quality='VERIFIED',
                         trading_day=str(dt.date()), close='100', high='101', low='99', volume='10'))
    close = '102' if side == 'LONG' else '98'
    rows[-1].update(close=close, volume='30', **{'high' if side == 'LONG' else 'low': close})
    part = SimpleNamespace(ends={'15m': [signals.AT(x['bar_end']) for x in rows]}, data={'15m': rows},
                           product='jm', contract='JM2405')
    point = dict(recent_low='99', recent_high='101', confirmed_at=at.isoformat(),
                 low_known_at=at.isoformat(), high_known_at=at.isoformat(),
                 space_long=None, space_short=None, break_status='OUTSIDE')
    facts = dict(gap='2', local='ALIGNED', close=close, upper={'30m': dict(trend=True), '1d': dict(trend=True)})
    e = dict(at=at.isoformat(), source='5', action='OPEN', reason='PASS', structure=point, impulse=True,
             aligned=True, facts=facts, frequency='15m', side=side, volume='30', previous='10',
             near='NEAR', band=dict(mean_tr='1'))
    return part, rows, e


@pytest.mark.parametrize('side', ['LONG', 'SHORT'])
def test_contrast(side):
    part, rows, e = sample(side)
    proof = signals.observe(part, {}, e)
    assert proof['space'] == 'CLEAR'
    assert [a for a in signals.ARMS if signals.reason(e, proof, a) != 'PASS'] == ['flow']
    assert signals.reason(e, proof, 'flow') == 'OI_UNKNOWN'
    proof['interest'] = [{'value': '3'}, {'value': '3'}]
    assert signals.reason(e, proof, 'flow') == 'OI_NOT_UP'
    proof['interest'][1]['value'] = '4'
    assert signals.reason(e, proof, 'flow') == 'PASS'
    e['facts']['upper']['1d'] = None
    assert signals.reason(e, proof, 'align') == 'UPPER_CONFLICT'
    assert signals.reason(e, proof, 'force') == signals.reason(e, proof, 'trail') == 'PASS'
    blocked = dict(e, entry_check=proof, reason='UPPER_CONFLICT', action='SKIP')
    assert replay.original(blocked) == e
    assert replay.original(e) == e
    with pytest.raises(ValueError, match='ENTRY_FAMILY'):
        signals.reason(blocked, proof, 'force')


@pytest.mark.parametrize('side,level', [('LONG', 'high'), ('SHORT', 'low')])
def test_clearance_and_repeated_extension(side, level):
    part, rows, e = sample(side)
    rows[4]['close'] = rows[4][level] = '101.5' if side == 'LONG' else '98.5'
    assert signals.observe(part, {}, e)['stretched'] is False
    e['facts']['gap'] = '2.01'
    proof = signals.observe(part, {}, e)
    assert signals.reason(e, proof, 'location') == 'EXTENSION'
    assert signals.reason(e, proof, 'impulse') == 'PASS'
    e['band']['mean_tr'] = None
    assert signals.reason(e, signals.observe(part, {}, e), 'location') == 'EXTENSION_UNKNOWN'
    point = e['structure']
    point['space_' + side.lower()] = '1'
    assert signals.ahead(e) == 'BLOCKED'
    point['space_' + side.lower()] = None
    point['recent_' + level] = e['facts']['close']
    assert signals.ahead(e) == 'BLOCKED'
    point['recent_' + level] = None
    assert signals.ahead(e) == 'UNKNOWN'
    point['recent_' + level] = '100'
    point[level + '_known_at'] = '2025-01-10T10:00:00+08:00'
    with pytest.raises(ValueError, match='LEVEL_TIME'):
        signals.ahead(e)


@pytest.mark.parametrize('side', ['LONG', 'SHORT'])
def test_no_touch_or_inverted_cross(side):
    part, rows, e = sample(side)
    assert not signals.passed(side, '101' if side == 'LONG' else '99', rows[1:5])
    with pytest.raises(ValueError, match='ENTRY_JOIN'):
        signals.observe(part, {}, dict(e, aligned=False))
    with pytest.raises(ValueError, match='ENTRY_JOIN'):
        signals.observe(part, {}, dict(e, near='FAR'))
    with pytest.raises(ValueError, match='IMPULSE'):
        signals.observe(part, {}, dict(e, impulse=False))


@pytest.mark.parametrize('key,value', [('phase', 'WARMUP'), ('epoch', 0), ('completed', False), ('source', ''),
                                        ('confirmed_at', '2024-01-20T09:30:00+08:00'),
                                        ('trading_day', '2024-01-20'), ('quality', 'REJECTED')])
def test_clock_contamination(key, value):
    part, rows, e = sample()
    rows[2][key] = value
    assert signals.reason(e, signals.observe(part, {}, e), 'clock') == 'CLOCK_UNKNOWN'


def test_relative_volume_is_not_an_adjacent_bar():
    part, rows, e = sample()
    for r in rows[:3]:
        r['volume'] = '20'
    proof = signals.observe(part, {}, e)
    assert signals.reason(e, proof, 'clock') == 'CLOCK_VOLUME'
    assert signals.reason(e, proof, 'force') == 'PASS'
    assert len(proof['clock']) == 5
    for r in rows[:3]:
        r['volume'] = '0'
    assert signals.reason(e, signals.observe(part, {}, e), 'clock') != 'PASS'
    rows[2]['bar_end'] = '2024-01-17T09:45:00+08:00'
    assert not signals.same_clock(rows[:-1], rows[-1])
