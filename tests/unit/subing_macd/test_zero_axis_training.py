from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal as D
import math
from types import SimpleNamespace

import pytest

from app.market_data.domain import CanonicalBar, ResolvedContractSegment
from app.market_data.research_inputs import ResearchInputError
from scripts.research import subing_jm_zero_axis as research


def make_bars(count):
    first = datetime(2023, 4, 1, tzinfo=UTC)
    bars = []
    for i in range(count):
        close = D(f'{1500+12*math.sin(i*math.pi/5):.2f}')
        at = first+timedelta(minutes=30*i)
        bars.append(CanonicalBar(at, at.date(), close, close+2, close-1, close, D(200+i), None, None))
    return tuple(bars)


def test_factor_features_keep_only_owned_bars_and_are_prefix_invariant():
    bars = make_bars(140)
    segment = research.Segment('JM2305', date(2023, 4, 2), date(2023, 4, 3), bars, {})
    all_events, owned, evidence = research.observe(segment)
    partial_events, _, _ = research.observe(replace(segment, bars=bars[:100]))
    assert {event['side'] for event in partial_events} == {'GOLDEN', 'DEATH'}
    assert partial_events == [event for event in all_events if event['bar_end'] <= bars[99].bar_end]
    assert evidence['warmup'] == research.bar_span(bars[:48])
    assert owned == bars[48:]
    assert sum(evidence['macd_bar_counts'].values()) == len(owned)
    for event in all_events:
        assert event['bar_end'] == owned[event['bar_index']].bar_end
        assert event['previous_volume_end'] < event['bar_end']
        assert event['height_atr'] == event['height']/event['atr14']
        assert event['volume_tier'] == 'TIER_1'


def test_nearest_rank_threshold_ignores_labels_and_preserves_ties_and_missing():
    events = [dict(side=side, height=D(i%10), height_atr=None if i==1 else D(i%10)/2, labels='unused')
              for i in range(60) for side in research.SIDES]
    raw = research.fit_threshold(events, 'height')
    atr = research.fit_threshold(events, 'height_atr')
    assert raw['interval'] == [D(-2), D(2)]
    assert raw['eligible_by_side'] == {'GOLDEN': 60, 'DEATH': 60}
    assert raw['inside_at_q25'] == 36
    assert atr['interval'] == [D(-1), D(1)]
    assert atr['inside_at_q25_by_side'] == {'GOLDEN': 17, 'DEATH': 17}
    assert atr['missing'] == 2
    assert research.fit_threshold(events[:30], 'height')['interval'] is None
    all_zero = [dict(event, height=D(0)) for event in events]
    assert research.fit_threshold(all_zero, 'height')['status'] == 'INSUFFICIENT_DISTRIBUTION'
    one_side_inside = [dict(event, height_atr=D(5) if event['side'] == 'DEATH' else event['height_atr'])
                       for event in events]
    assert research.fit_threshold(one_side_inside, 'height_atr')['interval'] is None


@pytest.mark.parametrize('side', research.SIDES)
def test_price_labels_exclude_confirmation_bar_and_report_switch_or_fold_end(side):
    bars = tuple(replace(bar, open=D(100-i), high=D(102-i), low=D(99-i), close=D(100-i))
                 for i, bar in enumerate(make_bars(6)))
    bars = (replace(bars[0], high=D(180), low=D(20)), *bars[1:])
    event = dict(side=side, bar_index=0, close=D(100), atr14=D(2))
    outcome = research.labels(event, bars, is_final_segment=False)
    expected = dict(GOLDEN=('LOSS', -3, 1, 4), DEATH=('WIN', 3, 4, 1))[side]
    assert tuple(outcome['3'][key] for key in ('direction', 'move_points', 'mfe_points', 'mae_points')) == expected
    assert outcome['3']['end'] == bars[3].bar_end
    assert outcome['3']['move_atr'] == D(expected[1])/2
    assert outcome['5']['status'] == 'LABELED'
    assert outcome['8'] == dict(status='PURGED_RANK1_SWITCH', available_bars=5)
    final = research.labels(event, bars, is_final_segment=True)
    assert final['8'] == dict(status='PURGED_FOLD_END', available_bars=5)
    groups = research.group_outcomes([dict(labels=outcome), dict(labels=final)])
    assert groups['3']['n_labeled'] == 2
    assert groups['3']['win'] == (2 if side == 'DEATH' else 0)
    assert groups['8']['n_labeled'] == 0 and groups['8']['win_rate'] is None
    assert groups['8']['n_purged_rank1_switch'] == groups['8']['n_purged_fold_end'] == 1


@pytest.mark.parametrize('why', ('future_endpoint', 'future_trading_month'))
def test_load_rejects_overlapping_month_before_requesting_any_physical_bytes(why):
    day = date(2023, 12, 29)
    end = datetime(2023, 12, 29, 7, tzinfo=UTC)
    owner = ResolvedContractSegment('JM2405', day, day)
    month = SimpleNamespace(year=2024 if why == 'future_trading_month' else 2023,
                            month=1 if why == 'future_trading_month' else 12,
                            coverage_end=end if why == 'future_trading_month' else end+timedelta(seconds=1),
                            source_coverage_end=None)

    class Market:
        catalog = SimpleNamespace(trading_days=lambda *args: (day,), partitions_before=lambda *args: (month,))

        def session_windows(self, **kwargs):
            return (SimpleNamespace(end=end),)

        def actual_dominant_segments(self, symbol, since, through):
            assert (since, through) == (research.TRAIN_FROM, research.TRAIN_THROUGH)
            return (owner,)

        def contract_source_evidence(self, **kwargs):
            pytest.fail('Holdout boundary must be checked before fingerprinting partition bytes')

    with pytest.raises(ResearchInputError, match='TRAINING_PARTITION_TOUCHES_HOLDOUT'):
        research.load_segments(Market())
