from decimal import Decimal
import gzip

import pytest

from scripts.research import subing_original_entry15 as study


def test_frozen_course_prefix_replays_without_actions():
    market = gzip.decompress((study.OUTPUT / 'market.json.gz').read_bytes())
    result = study.replay(market)
    assert study._encode(result) == (study.OUTPUT / 'report.json').read_bytes()
    assert result['action'] is result['human_score'] is result['intent'] is None
    iron = result['market']['I2401/5m']['facts']
    before, short, rebound = (iron[key] for key in ('1012 13:45', '1012 13:50', '1012 14:10'))
    assert before['cross'] == 'NONE'
    assert short['cross'] == 'DEATH' and short['below_sma']
    assert (short['volume'], short['previous_volume'], short['adjacent_volume']) == (1661, 5276, 'SHRUNK')
    assert short['strict_prior_15m']['local_end'] == before['local_end']
    assert rebound['cross'] == 'GOLDEN' and rebound['above_sma']
    assert rebound['strict_prior_15m']['local_end'] == iron['1012 14:00']['local_end']

    alkali = result['market']['SA2309/5m']['facts']
    assert alkali['0720 11:25']['cross'] == 'GOLDEN' and alkali['0720 11:25']['adjacent_volume'] == 'GROWN'
    assert alkali['0720 11:30']['cross'] == 'NONE'


def test_unproven_and_equal_volume_are_distinct_and_input_identity_is_pinned():
    assert study._relation({'volume_ratio': None, 'volume': Decimal(8)}) == 'UNPROVEN'
    assert study._relation({'volume_ratio': Decimal(1), 'volume': Decimal(8)}) == 'EQUAL'
    with pytest.raises(ValueError, match='ENTRY15_MARKET_HASH_CHANGED'):
        study.replay(b'[]')
