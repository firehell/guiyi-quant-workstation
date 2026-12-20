from datetime import datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest

from app.backtest_center.errors import BacktestError
from app.backtest_center.newow_jm60_study import ExtendLeg, lines
from app.backtest_center.plus_inputs import MINUTE, Session, local


END = local(datetime(2025, 10, 27, 10, 0))


def prefix():
    return [SimpleNamespace(physical_contract='JM2601', completed=True, high=Decimal(103), low=Decimal(97),
                            close=Decimal(100), bar_end=END - timedelta(hours=i)) for i in reversed(range(10))]


def test_boundary_excludes_oldest_and_does_not_consume_live_bucket():
    bars = prefix()
    bars[0].high = Decimal(199)
    level = lines(bars)
    assert (level.trend, level.lower, level.upper, level.yellow) == (100, 97, 103, False)
    minute = SimpleNamespace(end=END + MINUTE, high=Decimal(100), low=Decimal(95), volume=1)
    assert not level.touches(minute, 'newow_dual_fusion', False)
    minute.end += MINUTE
    assert level.touches(minute, 'newow_dual_fusion', False) == ['trend', 'oscillation']
    minute.volume = 0
    assert not level.touches(minute, 'newow_dual_fusion', False)


def test_clear_below_boundary_is_strict_and_position_specific():
    level = lines(prefix())
    minute = SimpleNamespace(end=END + 2 * MINUTE, low=Decimal(100), high=Decimal(103), volume=1)
    assert level.touches(minute, 'newow_dual_fusion', True) == ['oscillation']
    minute.low -= Decimal('0.5')
    assert level.touches(minute, 'newow_trend', True) == ['trend']
    assert not level.touches(minute, 'newow_trend', False)


@pytest.mark.parametrize('change', [dict(completed=False), dict(physical_contract='JM2605'), dict(bar_end=END)])
def test_invalid_line_history_is_blocked(change):
    bars = prefix()
    vars(bars[1]).update(change)
    with pytest.raises(BacktestError):
        lines(bars)


def test_break_carries_only_intent_within_ownership():
    end = END + 15 * MINUTE
    morning = Session(END.date(), END - 60 * MINUTE, end)
    later = Session(END.date(), end + 15 * MINUTE, end + 75 * MINUTE)
    decision = SimpleNamespace(available_at=end + timedelta(seconds=2), session=(morning.start, end))
    source = SimpleNamespace(session=later)
    leg = SimpleNamespace(sessions=[morning], intent=None,
                          packet=SimpleNamespace(minutes={later.start + 2 * MINUTE: source}))
    attempt = {}
    ExtendLeg.schedule(leg, decision, attempt)
    assert attempt['reason'] == 'END_OF_SEGMENT' and leg.intent is None
    leg.sessions.append(later)
    attempt = {}
    ExtendLeg.schedule(leg, decision, attempt)
    assert leg.intent[0] == later.start + MINUTE and attempt['carried']
    with pytest.raises(BacktestError):
        ExtendLeg.schedule(leg, decision, {})
