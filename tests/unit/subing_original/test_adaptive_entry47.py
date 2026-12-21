from datetime import datetime, timedelta, timezone
from copy import deepcopy

import pytest

from scripts.research import subing_adaptive_entry47 as model

START = datetime(2023, 1, 4, 1, tzinfo=timezone.utc)


def bar(offset, ema, close, freq, **changes):
    at = START + timedelta(minutes=offset)
    row = dict(phase='OWNED', epoch=1, trading_day='2023-01-04', completed=True, quality='VERIFIED',
               bar_end=at.isoformat(), confirmed_at=(at + timedelta(microseconds=1)).isoformat(),
               volume='100', volume_ratio='1', ema=str(ema), ema_slope='1', high='102', low='98',
               close=str(close), source=f'{freq}-{offset}')
    return dict(row, **changes)


def example():
    lower = [bar(15, 99, 100, '15m'), bar(30, 100, 101, '15m'), bar(45, 101, 102, '15m'),
             bar(60, 102, 103, '15m', volume='5', volume_ratio='1/20')]
    freq = {'15m': dict(bars=lower)}
    for f, delta in [('30m', 30), ('60m', 60)]:
        freq[f] = dict(bars=[bar(60-delta*2, 98, 98, f), bar(60-delta, 99, 100, f), bar(60, 90, 88, f)])
    cross = dict(lower[-1], frequency='15m', direction='LONG', product='jm', physical_contract='JM2305',
                 height='1.5', half_median=dict(count=20, last_reference=lower[0]['bar_end'],
                                               verdict='NEAR', reason='AT_MOST_HALF'),
                 relative04=dict(verdict='UNPROVEN', evidence={}))
    return dict(product='jm', physical_contract='JM2305', frequencies=freq, crossings={'15m': [cross]})


def test_strict_upper_and_prefix_parity_with_volume_observation():
    segment = example()
    decision, = model.decisions(segment)
    assert decision['action'] == 'OPEN_LONG'
    assert model.decisions(segment, relative=True)[0]['action'] == 'WAIT_EVIDENCE'
    prefix = deepcopy(segment)
    for f in ('30m', '60m'):
        prefix['frequencies'][f]['bars'].pop()
    assert model.decisions(prefix) == (decision,)
    segment['frequencies']['60m']['bars'][1]['ema'] = '97'
    assert model.decisions(segment)[0]['reason'] == 'A16_OPPOSITE_30M_AND_60M_AVERAGES'


def test_range_tie_is_not_exit_and_opening_is_not_a_break():
    segment = example()
    tape = model.Tape(segment)
    target, = segment['crossings']['15m']
    first = dict(target, **tape.rows['15m'][0])
    assert tape.opening(first).reason == 'P17_WAIT_FIRST_CLOSE_AFTER_OPENING_RANGE'
    tape.rows['15m'][-1]['close'] = target['close'] = '102'
    assert tape.judge(target)['action'] == 'WAIT_OPENING_RANGE'
    tape.rows['15m'][1]['quality'] = 'GAP'
    assert tape.opening(target).reason == 'P17_COMPLETED_15M_PREFIX_UNPROVEN'


def test_short_prior_adjacent_and_same_clock_exclusion():
    segment = example()
    target, = segment['crossings']['15m']
    target['direction'] = 'SHORT'
    lower = segment['frequencies']['15m']['bars'][-1]
    for b in (lower, target):
        b.update(ema_slope='-1', ema='100')
    assert model.decisions(segment)[0]['reason'] == 'A27_ADJACENT_UPPER_CLOSE_ABOVE_AVERAGE'
    segment['frequencies']['30m']['bars'][1]['close'] = '97'
    assert model.decisions(segment)[0]['action'] == 'OPEN_SHORT'
    segment['frequencies']['30m']['bars'][1]['confirmed_at'] = lower['bar_end']
    assert model.decisions(segment)[0]['action'] == 'WAIT_EVIDENCE'


def test_unbound_time_or_market_cannot_silently_pass():
    segment = example()
    target, = segment['crossings']['15m']
    target['half_median']['last_reference'] = target['bar_end']
    with pytest.raises(ValueError, match='BACKGROUND'):
        model.decisions(segment)
    target['physical_contract'] = 'JM2309'
    with pytest.raises(ValueError, match='CROSS_SOURCE'):
        model.decisions(segment)
