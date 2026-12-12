"""Exercise the released classroom archive without a database or any blind data."""
from datetime import datetime
from decimal import Decimal as D
import gzip
import json

import pytest

from scripts.research import subing_original_class19 as study


@pytest.fixture(scope='module')
def evidence():
    result = study.replay()
    assert study.REPORT.read_bytes() == study.encoded(result)
    return result


def test_distinguishes_jm_breakout_from_the_earlier_death_cross(evidence):
    jm = evidence['cases']['jm_short_breakout']
    first = jm['depicted_bar']
    prior = jm['last_macd_death_before_break']
    assert first['end'] == '2023-11-21 11:25' and prior['end'] == '2023-11-21 10:35'
    assert (first['macd_cross'], prior['macd_cross'], prior['intersection']) == ('NONE', 'DEATH', 0.7386166692074673)
    assert D(first['ohlcv']['volume']) == 10519 and D(first['previous_volume']) == 798
    assert first['dif'] < first['dea'] and D(first['ohlcv']['close']) < D(first['sma21'])
    day = jm['strict_before_1d']
    assert D(day['ohlcv']['close']) > D(day['sma21']) > D(day['previous_sma21'])
    end = datetime.fromisoformat(first['ohlcv']['bar_end'])
    assert all(datetime.fromisoformat(jm[key]['ohlcv']['bar_end']) < end
               for key in ('strict_before_15m', 'strict_before_1d'))
    assert jm['exact_order_fill_or_contemporaneous_box_proven'] is False
    assert evidence['order_intent'] is None and evidence['independent_score'] is None


def test_sa_cross_clock_symbol_and_role_remain_separate(evidence):
    cases = evidence['cases']
    ticks = cases['sa_short_countertrend']['observations']
    assert (ticks['21:10']['macd_cross'], ticks['21:10']['average_cross']) == ('DEATH', 'NONE')
    assert (ticks['21:20']['macd_cross'], ticks['21:20']['average_cross']) == ('NONE', 'DEATH')
    assert (ticks['22:15']['macd_cross'], ticks['22:50']['average_cross']) == ('GOLDEN', 'GOLDEN')
    assert all(row['ohlcv']['trading_day'] == '2023-11-24' for row in ticks.values())
    old_symbol = cases['sa2409_symbol_conflict']
    assert old_symbol['screen_date'] < old_symbol['verified_first_listing']
    assert not old_symbol['physical_series_remap_proven']
    assert not cases['sa_box_volume']['exact_circled_bar_proven']


def test_missing_middle_bar_fails_calendar_and_source_checks():
    raw = json.loads(gzip.decompress(study.MARKET.read_bytes()))['series'][0]
    row = len(raw['rows']) - 6
    altered = dict(raw, rows=raw['rows'][:row] + raw['rows'][row+1:])
    with pytest.raises(ValueError, match='CLASS19_PREFIX_DRIFT'):
        tuple(study._frames(altered))


def test_iron_death_volume_and_strict_close_are_not_simultaneous():
    from decimal import Decimal
    from scripts.research import subing_original_iron19 as iron

    if not iron.MARKET.exists() or not iron.VIDEO.exists():
        pytest.skip('no local I2309 course archive')
    result = iron.replay()
    assert iron.entry._encode(result) == iron.REPORT.read_bytes()
    path = result['path']
    signal = result['cross']
    assert signal['cross'] == 'DEATH' and Decimal(signal['volume_ratio']) < 1
    for at in ['0802 15:00', '0802 21:05']:
        assert path[at]['cross'] == 'NONE' and Decimal(path[at]['volume_ratio']) > 1
    touch = path['0802 21:45']
    assert Decimal(touch['close']) == Decimal(touch['previous_high']) and not touch['over_previous_high']
    assert not any(path[t]['over_previous_high'] for t in result['cursor_neighborhood'])
    assert result['first_strict_close_above_previous_high'] == '0803 09:10'
    assert path['0803 09:10']['below_sma']
    assert result['intent'] is result['independent_score'] is None
