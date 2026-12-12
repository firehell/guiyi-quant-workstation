from collections import Counter
from copy import deepcopy
from datetime import UTC, datetime
from decimal import Decimal
import gzip
import json
from types import SimpleNamespace

import pytest

from app.market_data.research_inputs import payload_hash
from scripts.research import subing_original_feature_profiles as profiles
from scripts.research.subing_original_profile_prefixes import prefix_facts


def event(*, event_time='2023-01-04T02:00:00+00:00', side='LONG', height='2', ratio='1', effective=False):
    segment = 'jm:JM2305:2023-01-03'
    identity = dict(product='jm', contract='JM2305', segment_id=segment, frequency='30m', bar_index=1,
                    trading_day='2023-01-04')
    frame = dict(**identity, bar_end=event_time, confirmed_at=event_time,
                 cross=profiles.SIDES[side], owned=True, crossing_height=height, atr14='10',
                 close='110', ema21='100', previous_high='109', previous_low='100',
                 volume_effective=effective, volume_ratio=ratio, volume_tier='NOT_EXPANDED',
                 trend_direction='UP', range_regime='TREND_UP', range_phase='SEARCHING', range_confirmed_at=None)
    decision = {variant: {'status': 'QUALIFIED', 'reason': None} for variant in profiles.VARIANTS}
    decision['B_ATR_Q25'] = {'status': 'SAMPLE_INSUFFICIENT', 'reason': 'LEARNED_WIDTH_UNAVAILABLE'}
    return dict(**identity, event_id=f'{segment}:30m:{event_time}', observed_at=event_time, side=side,
                confirmed_close='110', factor_frame=frame, higher_context=[], decisions=decision)


def counts(events):
    return {variant: dict(Counter(row['decisions'][variant]['status'] for row in events))
            for variant in profiles.VARIANTS}


def test_profiles_keep_missing_scale_separate_from_equal_volume_and_zero_predecessor():
    equal_bar = event()
    zero_bar = event(event_time='2023-01-04T03:00:00+00:00', side='SHORT', height='-4',
                     ratio=None, effective=True)
    long = profiles.summarize_direction([equal_bar], counts([equal_bar]))
    short = profiles.summarize_direction([zero_bar], counts([zero_bar]))
    assert long['marginal']['height_sign'] == {'POSITIVE': 1}
    assert short['marginal']['height_sign'] == {'NEGATIVE': 1}
    assert long['marginal']['previous_bar_range'] == {'ABOVE': 1}
    assert long['distribution']['height_atr14']['p50'] == Decimal('0.2')
    assert short['marginal']['volume'] == {'ZERO_BASELINE_INCREASED': 1}
    assert short['distribution']['volume_ratio']['missing'] == 1
    assert long['joint_near_volume_price_environment']['ATR_Q25']['rows'] == [
        ['SAMPLE_INSUFFICIENT', 'EQUAL', 'ABOVE', 'UP', 'SOURCE_UNAVAILABLE', 'TREND_UP', 1],
    ]
    assert long['variant_decisions']['B_ATR_Q25']['reason'] == {'LEARNED_WIDTH_UNAVAILABLE': 1}


def test_event_archive_rejects_same_endpoint_higher_context_and_bad_digest(tmp_path):
    base = event()
    segment = {'segment_id': base['segment_id'], 'frequency': '30m', 'contract': 'JM2305',
               'since': '2023-01-03', 'through': '2023-02-01', 'owned_bars': 100}
    path = tmp_path / 'jm-training-events.jsonl.gz'

    def write(row):
        with gzip.open(path, 'wt', encoding='utf-8') as stream:
            stream.write(json.dumps(row) + '\n')
        return payload_hash([row])

    assert profiles.read_events(tmp_path, 'jm', write(base), [segment]) == [base]
    with pytest.raises(ValueError, match='PROFILE_EVENT_HASH_MISMATCH'):
        profiles.read_events(tmp_path, 'jm', 'unmatched', [segment])
    same_time = deepcopy(base)
    same_time['higher_context'].append(dict(same_time['factor_frame'], frequency='60m'))
    with pytest.raises(ValueError, match='PROFILE_HIGHER_CONTEXT_MISMATCH'):
        profiles.read_events(tmp_path, 'jm', write(same_time), [segment])


def test_continuous_factors_use_independent_frequency_state_and_reject_interleaved_blocks():
    start = SimpleNamespace(contract='JM2305', segment_id='jm:JM2305:2023-01-03',
                            bar_end=datetime(2023, 1, 4, 2, tzinfo=UTC), high=Decimal(112),
                            low=Decimal(109), close=Decimal(110), ema21=Decimal(100), atr14=Decimal(5),
                            trend_direction='UP', frequency='30m', owned=True, cross='GOLDEN')
    hour = SimpleNamespace(**{**vars(start), 'frequency': '60m', 'cross': 'DEATH'})
    facts = prefix_facts([start, hour])
    assert len(facts) == 2
    assert all(row['structure']['phase'] == 'UNKNOWN' for row in facts.values())
    assert all(row['pullback_or_rebound']['qualified_hold'] is False for row in facts.values())
    with pytest.raises(ValueError, match='PROFILE_PREFIX_BLOCK_NOT_CONTIGUOUS'):
        prefix_facts([start, hour, start])
