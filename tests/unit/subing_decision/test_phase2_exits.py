from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal as D
from types import SimpleNamespace

import pytest

from scripts.research.subing_phase2_exits import (
    ALL_RULES,
    ExitFrame,
    ExitPosition,
    choose_exit,
    exit_comparison_profiles,
    exit_frames,
)


NOW = datetime(2023, 5, 8, 2, tzinfo=UTC)


def frame(**fields):
    return replace(ExitFrame('JM2309', NOW, NOW, D(100)), **fields)


def position(side='LONG', quantity=3):
    return ExitPosition('position-1', 'JM2309', side, quantity, NOW-timedelta(hours=1))


@pytest.mark.parametrize('side', ['LONG', 'SHORT'])
def test_mirrored_strict_reference_and_half_quantity(side):
    observation = (frame(previous_low=D(101), previous_high=D(107)) if side == 'LONG'
                   else frame(previous_low=D(95), previous_high=D(99)))
    reduced = choose_exit(observation, position(side))
    assert (reduced.action, reduced.quantity, reduced.reason) == ('REDUCE', 1, 'PREVIOUS_BAR')
    assert choose_exit(observation, position(side, 5)).quantity == 2
    assert choose_exit(observation, position(side, 1)) is None
    equal = frame(previous_low=D(100), previous_high=D(100), ema21=D(100))
    assert choose_exit(equal, position(side)) is None


def test_hard_risk_full_exit_and_pending_upgrade():
    observation = frame(previous_low=D(101), macd_cross='DEATH', crossing_height=D('0.01'))
    opened = position(quantity=4)
    reduced = choose_exit(observation, opened)
    assert (reduced.action, reduced.quantity) == ('REDUCE', 2)
    assert reduced.triggers == ('PREVIOUS_BAR', 'MACD_REVERSE_CROSS')
    assert choose_exit(observation, opened, pending=reduced) is None
    assert choose_exit(observation, opened) == reduced
    assert opened.quantity == 4
    updated = frame(bar_end=NOW+timedelta(minutes=1), confirmed_at=NOW+timedelta(minutes=1),
                    hard_risk_reason='DAY_LOSS')
    full = choose_exit(updated, replace(opened, quantity=3), pending=reduced)
    assert (full.action, full.quantity, full.reason) == ('CLEAR', 3, 'DAY_LOSS')
    assert full.supersedes_intent_id == reduced.intent_id
    assert choose_exit(updated, opened, enabled=frozenset()).reason == 'DAY_LOSS'


def test_full_exit_priority_and_knowledge_time():
    data = frame(ema21=D(101), previous_low=D(102), range_low=D(103), range_high=D(107),
                 range_known_at=NOW-timedelta(minutes=30))
    decision = choose_exit(data, position())
    assert (decision.action, decision.quantity, decision.reason) == ('CLEAR', 3, 'EMA')
    assert decision.triggers == ('EMA', 'CONFIRMED_RANGE', 'PREVIOUS_BAR')
    assert choose_exit(data, position(), enabled={'CONFIRMED_RANGE'}).reason == 'CONFIRMED_RANGE'
    assert choose_exit(replace(data, range_known_at=NOW), position(), enabled={'CONFIRMED_RANGE'}) is None
    assert choose_exit(data, replace(position(), opened_at=NOW)) is None
    with pytest.raises(ValueError, match='EXIT_CONTRACT_MISMATCH'):
        choose_exit(data, replace(position(), contract='JM2401'))


def factors(highs, diffs, **edits):
    return [SimpleNamespace(
        product='jm', contract='JM2309', segment_id='jm-1', frequency='30m',
        bar_end=NOW+timedelta(minutes=30*i), confirmed_at=NOW+timedelta(minutes=30*i),
        high=D(high), low=D(high-3), close=D(high-1), ema21=None,
        previous_high=None, previous_low=None, dif=D(dif), cross='NONE', crossing_height=None,
        range_lower=None, range_upper=None, range_phase=None, **edits,
    ) for i, (high,dif) in enumerate(zip(highs, diffs, strict=True))]


def test_divergence_two_right_bars_and_prefix_invariance():
    rows = factors([101, 105, 110, 106, 102, 111, 116, 112, 109],
                   [1, 2, 5, 3, 2, 2, 4, 5, 6])
    frames = list(exit_frames(rows))
    assert frames[:-1] == list(exit_frames(rows[:-1]))
    assert all(x.macd_divergence is None for x in frames[:-1])
    divergence = frames[-1].macd_divergence
    assert divergence is not None and divergence.side == 'BEARISH'
    assert (divergence.first.at, divergence.second.at, divergence.confirmed_at) == (
        rows[2].bar_end, rows[6].bar_end, rows[8].confirmed_at,
    )
    assert choose_exit(frames[-1], position()).reason == 'MACD_BEARISH_DIVERGENCE'
    rows[6].dif = D(-1)
    assert list(exit_frames(rows))[-1].macd_divergence is None


def test_box_is_from_previous_known_frame_and_resets_on_segment():
    rows = factors([101, 102, 103, 104], [1, 2, 3, 4])
    rows[0].range_lower, rows[0].range_upper, rows[0].range_phase = D(97), D(105), 'RANGE_ACTIVE'
    rows[1].range_lower, rows[1].range_upper, rows[1].range_phase = D(98), D(107), 'BREAK_CONFIRMED'
    rows[2].range_lower, rows[2].range_upper, rows[2].range_phase = D(99), D(106), 'RANGE_ACTIVE'
    rows[3].segment_id = 'different-segment'
    a,b,c,d = exit_frames(rows)
    assert a.range_low is None
    assert (b.range_low, b.range_high, b.range_known_at) == (D(97), D(105), rows[0].confirmed_at)
    assert c.range_low is None and d.range_low is None


def test_rule_family_fixed_ablation_members():
    profiles = exit_comparison_profiles()
    assert profiles['HARD_ONLY'] == frozenset()
    assert profiles['ALL_RULES'] == ALL_RULES
    assert len(profiles) == 10
    for rule in ALL_RULES:
        assert profiles[f'ONLY_{rule}'] == {rule}
        assert profiles[f'WITHOUT_{rule}'] == ALL_RULES - {rule}
