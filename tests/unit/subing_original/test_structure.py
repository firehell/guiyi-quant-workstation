"""Synthetic completed factor rows. No archived charts or account decisions."""
from datetime import datetime, timedelta, timezone
import json

import pytest

from scripts.research.subing_structure import analyze

START = datetime(2025, 5, 1, tzinfo=timezone.utc)
BOX = [100, 103, 110, 105, 101, 96, 99, 102, 108, 103, 99, 95, 99, 102, 109, 104, 100, 97, 99, 103]


def bars(closes):
    items = []
    for i, value in enumerate(closes):
        at = START + timedelta(minutes=15*i)
        items.append(dict(bar_end=at.isoformat(), confirmed_at=(at + timedelta(microseconds=1)).isoformat(),
                          quality='VERIFIED', completed=True, source=f'bar-{i}', epoch=0, factor_ready=True,
                          close=str(value), high=str(value+1), low=str(value-1), dif='2', dea='1'))
    return items


def test_points_are_only_visible_after_second_right_close_and_box_is_known_before_break():
    tape = bars(BOX + [112])
    obs = analyze(tape)
    assert len(obs) == len(tape) and analyze([]) == []
    assert json.loads(json.dumps(obs)) == obs
    assert not obs[3]['recent_high'] and obs[4]['recent_high'] == '111'
    assert obs[4]['high_at'] == tape[2]['bar_end']
    assert obs[4]['high_known_at'] == tape[4]['confirmed_at']
    assert not obs[18]['box_low']
    assert obs[19]['in_box'] and obs[19]['stage'] == 'RANGE'
    assert (obs[19]['box_high'], obs[19]['box_low']) == ('111', '94')
    assert (obs[19]['recent_high'], obs[19]['recent_low']) == ('110', '96')
    assert (obs[19]['space_long'], obs[19]['space_short']) == ('6', '7')
    assert obs[20]['box_known_at'] == tape[19]['confirmed_at'] < obs[20]['break_at']
    assert obs[20]['space_long'] is None and not obs[20]['in_box']


@pytest.mark.parametrize('side,price,edge,opposite', [('LONG', 112, 111, 93), ('SHORT', 93, 94, 112)])
def test_three_separate_following_closes_freeze_then_retire_the_box(side, price, edge, opposite):
    rows = bars(BOX + [price]*4 + [100])
    steps = analyze(rows)[-5:]
    assert [x['bars_after_break'] for x in steps] == [0, 1, 2, 3, None]
    assert [x['held_three'] for x in steps] == [False, False, False, True, False]
    assert [x['break_status'] for x in steps] == ['OUTSIDE']*3 + ['CONFIRMED', 'NONE']
    assert all(x['break_side'] == side and x['break_at'] == rows[20]['bar_end']
               and x['box_known_at'] == rows[19]['confirmed_at'] for x in steps[:4])
    assert [x['stage'] for x in steps[:4]] == ['BREAKOUT']*3 + ['EARLY']
    assert not steps[-1]['false_break'] and steps[-1]['box_high'] is None
    for n in (1, 2, 3):
        for back in (100, edge):
            last = analyze(bars(BOX + [price]*n + [back]))[-1]
            assert last['break_status'] == 'RETURNED' and last['bars_after_break'] == n
            assert last['false_break'] and last['in_box'] and not last['held_three']
        jump, after = analyze(bars(BOX + [price]*n + [opposite, 100]))[-2:]
        assert jump['break_status'] == 'OPPOSITE' and jump['break_side'] == side
        assert not jump['false_break'] and not jump['in_box'] and after['box_high'] is None


@pytest.mark.parametrize('sign,kind', [(1, 'TOP'), (-1, 'BOTTOM')])
def test_divergence_requires_later_reverse_cross_and_is_not_backfilled(sign, kind):
    rows = bars([100 + sign*(v-100) for v in [*BOX[:8], 112, 103, 99, 98, 98]])
    for i, row in enumerate(rows):
        row.update(dif=str(sign * {2: 5, 8: 3, 11: 0, 12: 0}.get(i, 2)), dea=str(sign))
    obs = analyze(rows)
    assert all(not p['divergence'] and not p['confirmed_divergence'] for p in obs[:10])
    assert obs[10]['divergence'] == kind and obs[10]['confirmed_divergence'] is None
    assert obs[11]['confirmed_divergence'] == kind and not obs[11]['divergence']
    assert not obs[12]['confirmed_divergence']
    rows[10]['dif'] = '0'  # Same confirmation bar, even if the MACD lines crossed.
    assert all(not p['confirmed_divergence'] for p in analyze(rows))
    rows[8]['dif'] = str(6*sign)
    assert not analyze(rows)[10]['divergence']


@pytest.mark.parametrize('sign,direction', [(1, 'LONG'), (-1, 'SHORT')])
def test_common_monotone_structure_is_not_a_platform_and_late_is_an_observation(sign, direction):
    prices = [100, 104, 110, 106, 102, 95, 99, 103, 111, 105, 101, 97, 100, 104, 112, 106, 102, 99, 101, 104]
    rows = bars([100 + sign*(v-100) for v in prices])
    for row in rows:
        row.update(dif=str(sign*2), dea=str(sign))
    obs = analyze(rows)
    assert obs[13]['stage'] == 'EARLY' and obs[13]['trend'] == direction
    assert obs[-1]['stage'] == 'TREND' and obs[-1]['trend'] == direction and not obs[-1]['in_box']
    rows[8]['dif'] = str(sign*3)
    assert analyze(rows)[-1]['stage'] == 'LATE'


def test_new_confirmed_swing_invalidates_structure_without_relabeling_previous_box():
    prices = BOX + [110, 106, 104]
    prices[5] = 93  # Three lows already rising. The new high completes three rising highs.
    observations = analyze(bars(prices))
    assert observations[-2]['in_box']
    current = observations[-1]
    assert current['break_status'] == 'INVALID' and current['reason'] == 'COMMON_DIRECTION'
    assert not current['in_box'] and not current['false_break'] and current['box_high'] is None


def test_an_outside_bar_or_tied_high_is_not_a_confirmed_turn():
    rows = bars([100, 103, 110, 105, 101])
    rows[2]['low'] = '90'
    point = analyze(rows)[-1]
    assert point['recent_high'] is None and point['recent_low'] is None
    rows[2]['low'] = '109'
    rows[3]['high'] = rows[2]['high']
    assert analyze(rows)[-1]['recent_high'] is None


@pytest.mark.parametrize('field,old,new', [('physical_contract', 'JM2505', 'JM2509'),
                                           ('contract', 'RB2505', 'RB2509'),
                                           ('epoch', 1, 2), ('frequency', '15m', '30m')])
def test_change_of_tape_resets_all_state(field, old, new):
    rows = [dict(r, **{field: old if i < 21 else new}) for i, r in enumerate(bars(BOX+[112, 100, 102]))]
    full = analyze(rows)
    assert full[20]['break_side'] == 'LONG' and full[21:] == analyze(rows[21:])
    assert not full[21]['false_break'] and full[21]['recent_low'] is None


@pytest.mark.parametrize('patch', [dict(completed=False), dict(factor_ready=False), dict(quality='MISSING'),
                                  dict(source=None), dict(epoch=None)])
def test_quality_interruptions_never_carry_a_pending_break(patch):
    rows = bars(BOX + [112, 112, 112, 112])
    rows[21].update(patch)
    obs = analyze(rows)
    assert not obs[21]['ready'] and obs[21]['break_status'] == 'INVALID'
    assert obs[22:] == analyze(rows[22:]) and not obs[-1]['held_three']


def test_every_prefix_matches_independent_recalculation_and_replacement_of_future():
    rows = bars(BOX + [112, 113, 105, 112, 113, 114, 114] + BOX)
    original = json.dumps(rows)
    full = analyze(rows)
    for n in range(len(rows)+1):
        tail = [dict(r, high='201', low='199', close='200', dif='-3') for r in rows[n:]]
        assert analyze(rows[:n]) == full[:n] == analyze(rows[:n] + tail)[:n]
    assert json.dumps(rows) == original


def test_confirmation_must_be_strictly_prior_to_the_next_endpoint():
    rows = bars(BOX)
    rows[2]['confirmed_at'] = rows[3]['bar_end']
    with pytest.raises(ValueError, match='CLOCK'):
        analyze(rows)
    rows[2]['confirmed_at'] = rows[1]['bar_end']
    with pytest.raises(ValueError, match='CLOCK'):
        analyze(rows)
