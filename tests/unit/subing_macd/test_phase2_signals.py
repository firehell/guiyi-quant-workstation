from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
import math

import pytest

from app.market_data.domain import CanonicalBar
from app.market_data.research_inputs import ResearchInputError
from scripts.research import subing_phase2_signal_study as study
from scripts.research import subing_phase2_signals as signals


def bars(count=90):
    first = datetime(2023, 4, 1, tzinfo=UTC)
    result = []
    for i in range(count):
        close = Decimal(f'{1500+12*math.sin(i*math.pi/5):.2f}')
        at = first + timedelta(minutes=30*i)
        result.append(CanonicalBar(at, at.date(), close, close+2, close-1, close, Decimal(i+2), None, None))
    return tuple(result)


def block(frequency='30m', count=90, breaks=()):
    return signals.SourceBlock('jm', 'JM2305', frequency, 'jm:JM2305:2023-04-02',
                               date(2023, 4, 2), date(2023, 4, 2), bars(count), breaks)


@pytest.mark.parametrize('frequency', signals.FREQUENCIES)
def test_each_frequency_has_its_own_causal_state_with_matching_macd_and_warmup(frequency):
    source = block(frequency)
    frames = signals.observe_segment(source)
    partial = signals.observe_segment(replace(source, bars=source.bars[:70]))
    original = signals.observe_segment(block())
    assert partial == frames[:70]
    assert [(f.dif, f.dea, f.histogram, f.cross, f.crossing_height) for f in frames] == [
        (f.dif, f.dea, f.histogram, f.cross, f.crossing_height) for f in original
    ]
    assert all(f.frequency == frequency for f in frames)
    assert frames[47].owned is False and frames[48].bar_index == 0
    assert frames[48].confirmed_at == frames[48].bar_end
    assert frames[48].previous_high == frames[47].high
    assert frames[48].volume_effective and frames[48].volume_ratio > 1
    assert frames[48].volume_tier == ('TIER_1' if frequency == '30m' else None)


def test_day_price_break_resets_macd_previous_volume_and_price():
    raw = block('1d')
    broken = replace(raw, quality_breaks=(raw.bars[43].bar_end,))
    out = signals.observe_segment(broken)
    assert out[0].bar_end == raw.bars[44].bar_end
    assert out[0].previous_low is None and out[0].volume_ratio is None
    assert out[0].cross == 'UNKNOWN'
    assert out[4].owned and out[4].cross == 'UNKNOWN'
    with pytest.raises(ValueError, match='OWNED_FACTOR_PREFIX_INVALID'):
        signals.observe_segment(replace(raw, quality_breaks=(raw.bars[51].bar_end,)))


def test_context_is_strictly_before_and_d_e_f_are_independent_of_one_another():
    frame = signals.observe_segment(block())[49]
    event = replace(frame, cross='GOLDEN', crossing_height=Decimal('3'), legacy_inside=True,
                    volume_effective=True, trend_direction='DOWN', range_regime='TREND_UP')
    earlier = replace(frame, frequency='60m', confirmed_at=frame.confirmed_at-timedelta(hours=1),
                      cross='NONE', trend_direction='UP')
    equal = replace(earlier, confirmed_at=frame.confirmed_at, trend_direction='DOWN')
    other = replace(earlier, contract='JM2309', confirmed_at=frame.confirmed_at-timedelta(minutes=10),
                    trend_direction='DOWN')
    daily = replace(earlier, frequency='1d', confirmed_at=frame.confirmed_at-timedelta(days=1))
    (candidate,) = signals.classify_events((earlier, equal, other, daily, event), {})
    assert candidate.higher_context == (earlier, daily)
    assert all(f.confirmed_at < candidate.observed_at for f in candidate.higher_context)
    expected = {'A': 'QUALIFIED', 'B_FIXED_4': 'QUALIFIED', 'C_FIXED_4': 'QUALIFIED',
                'D_FIXED_4': 'REJECTED', 'E_FIXED_4': 'QUALIFIED', 'F_FIXED_4': 'QUALIFIED',
                'B_ATR_Q25': 'SAMPLE_INSUFFICIENT', 'G_FIXED_4': 'QUALIFIED'}
    assert all(candidate.decisions[key].status == state for key, state in expected.items())
    assert signals.qualified_events((candidate,), 'G_FIXED_4') == (candidate,)


def test_absent_higher_context_is_not_a_neutral_vote_or_acceptance():
    frame = signals.observe_segment(block())[49]
    event = replace(frame, cross='DEATH', crossing_height=Decimal('-2'), legacy_inside=True,
                    volume_effective=True, trend_direction='DOWN', range_regime='TREND_DOWN')
    (candidate,) = signals.classify_events((event,), {})
    assert candidate.decisions['E_FIXED_4'].reason == 'HIGHER_TREND_UNAVAILABLE'
    (daily,) = signals.classify_events((replace(event, frequency='1d'),), {})
    assert daily.decisions['E_ATR_Q25'].reason == 'NO_HIGHER_FREQUENCY'
    assert daily.decisions['D_FIXED_4'].status == daily.decisions['F_FIXED_4'].status == 'QUALIFIED'
    assert daily.decisions['G_FIXED_4'] == daily.decisions['B_FIXED_4']


def test_fitting_rejects_other_window_and_uses_its_own_owned_cell_only():
    frames = signals.observe_segment(block())
    training = study.Tape('jm', study.TRAIN, frames, ())
    result = study.fit_tape(training)[('jm', '30m')]
    assert result['RAW_Q25']['eligible'] == sum(f.owned and f.cross in ('GOLDEN', 'DEATH') for f in frames)
    assert result['RAW_Q25']['status'] == 'INSUFFICIENT_DISTRIBUTION'
    with pytest.raises(ValueError, match='FIT_ON_NONTRAINING_TAPE'):
        study.fit_tape(replace(training, window=study.HISTORY))
    with pytest.raises(ValueError, match='TRAINING_CELL_IDENTITY_INVALID'):
        signals.fit_thresholds((*frames, replace(frames[-1], product='ta')))
    with pytest.raises(ResearchInputError, match='HISTORICAL_SIGNAL_FREEZE_INVALID'):
        study.load_tape(None, 'jm', history_freeze={})
