"""Local, synthetic probes of clock and indicator identities; no private archive required."""
from decimal import Decimal as D

import pytest

from scripts.research import subing_original_course14 as classroom
from scripts.research import subing_original_seed14 as seeds


@pytest.mark.parametrize('cross,above,below,volume,previous,expected', [
    ('DEATH', False, True, 3, 1, 'ALIGNED_AND_VOLUME_GREW'),
    ('NONE', False, True, 3, 1, 'NO_FRESH_CROSS'),
    ('GOLDEN', False, True, 3, 1, 'DIRECTION_NOT_ALIGNED'),
    ('GOLDEN', False, False, 3, 1, 'DIRECTION_NOT_ALIGNED'),
    ('GOLDEN', True, False, 3, 0, 'COMPARISON_UNAVAILABLE'),
    ('GOLDEN', True, False, 0, 1, 'COMPARISON_UNAVAILABLE'),
    ('GOLDEN', True, False, 1, 1, 'NO_EXPANSION_VS_PREVIOUS'),
])
def test_components_do_not_give_a_trade_instruction(cross, above, below, volume, previous, expected):
    assert classroom.classify(cross, above, below, D(volume), D(previous)) == expected


def test_wrong_endpoints_are_refused():
    with pytest.raises(ValueError, match='COURSE14_ENDPOINT_DRIFT'):
        classroom.inspect_prefix(dict(rows=[['2023-10-11', '2023-10-11']], endpoints_sha256=''), ())


def test_first_value_and_screen_probe_have_same_initial_conditions_but_different_precision():
    rows = [dict(close=str(200000 + (i % 7) * 250), bar_end=str(i)) for i in range(80)]
    first, probe = (list(seeds._lines(rows, key)) for key in ('first_value', 'screen_probe'))
    assert first[0] == probe[0] == (0., 0., 0.)
    assert first[1] != probe[1] and abs(first[1][0] - probe[1][0]) < 0.05
    for seed in ('first_value', 'sma_window', 'screen_probe'):
        assert list(seeds.events(rows[:55], seed)) == list(seeds.events(rows, seed))[:55]


def test_warmup_is_not_scored_as_signal_and_same_timestamp_changes_are_kept():
    rows = [dict(close=str(200000 + (i % 7) * 250), bar_end=str(i), trading_day='2023-10-10') for i in range(80)]
    report = seeds.compare(rows, '2023-10-10')
    assert report['counts']['warming'] == 34
    assert report['counts']['bars'] == len(rows)
    assert all(int(change['end']) >= 34 for change in report['changed'])
    assert not seeds.compare(rows, '2023-10-11')['counts']
    rows[-1].update(dif=0, dea=0)
    with pytest.raises(ValueError, match='ARCHIVED_INDICATOR_CHANGED'):
        seeds.compare(rows, '2023-10-10')
