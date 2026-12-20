from datetime import UTC, datetime, timedelta
from decimal import Decimal as D

import pytest

from guiyi_quant.indicators import subing_price, subing_volume
from scripts.research.subing_original_factor_audit import replay_price, verify_pullback


AT = datetime(2025, 12, 11, 2, tzinfo=UTC)


@pytest.mark.parametrize('side', ('LONG', 'SHORT'))
def test_price_audit_both_sides_preserves_prior_triggers_and_same_bar_invalidation(side):
    contract = 'JM2605'
    state = subing_price.PullbackState(contract, side=side)
    steps = ((112, 109, 110, 'UP'), (104, 100, 103, 'NEUTRAL'), (106, 97, 99, 'NEUTRAL'))
    observed = []
    for offset, (high, low, close, direction) in enumerate(steps):
        if side == 'SHORT':
            high, low, close = 200 - low, 200 - high, 200 - close
            direction = 'DOWN' if direction == 'UP' else direction
        at = AT + timedelta(minutes=30 * offset)
        facts = dict(high=D(high), low=D(low), close=D(close), bar_end=at, ema21=D(100), atr14=D(10),
                     trend_direction=direction)
        following, point = subing_price.observe(state, contract=contract, side=side, **facts)
        verify_pullback(state, following, point, side=side, at=at, high=facts['high'], low=facts['low'],
                        close=facts['close'], ema=D(100), atr=D(10), direction=direction)
        observed.append(point)
        state = following
    assert [(row['qualified_hold'], row['breakout']) for row in observed] == [
        (False, False), (True, False), (False, True),
    ]
    assert observed[-1]['breakout_source'] == (AT + timedelta(minutes=30)).isoformat()
    assert observed[-1]['invalidated'] and state.armed_at is None


def test_recent_pivot_is_not_visible_until_both_right_bars_complete():
    rows = [dict(bar_end=(AT + timedelta(minutes=30 * i)).isoformat(), trading_day='2025-12-11',
                 high=str(high), low=str(low), close='104', ema=None)
            for i, (high, low) in enumerate(((105, 99), (106, 100), (111, 101),
                                             (108, 102), (106, 103)))]
    early = replay_price(rows[:-1], '30m')
    full = replay_price(rows, '30m')
    assert full[:-1] == early
    assert not any(row['pivot'] for row in early)
    assert full[-1]['pivot']['side'] == 'HIGH'
    assert full[-1]['pivot']['at'] == AT + timedelta(minutes=60)
    assert full[-1]['pivot']['confirmed_at'] == AT + timedelta(minutes=120)


def test_missing_and_zero_volume_predecessors_are_distinct():
    state = subing_volume.initial_state('JM2605', '30m')
    cases = [(None, 'INPUT_INVALID', None, None), (D(0), 'PREVIOUS_UNAVAILABLE', None, None),
             (D(10), None, None, True), (D(10), None, D(1), False), (D(9), None, D('0.9'), False)]
    for index, (current, reason, ratio, effective) in enumerate(cases):
        at = AT + timedelta(minutes=30 * index)
        state, point = subing_volume.observe(state, contract='JM2605', frequency='30m', bar_end=at, volume=current)
        assert (point.reason, point.ratio, point.effective) == (reason, ratio, effective)
        if index == 2:
            assert point.tier == 'ZERO_BASELINE'
