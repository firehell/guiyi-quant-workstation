from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest

from guiyi_quant.indicators import subing_range
from scripts.research import subing_candidate_trend102 as trend


START = datetime(2025, 1, 2, tzinfo=timezone.utc)
TICK = timedelta(microseconds=1)


def _series(count=40):
    rows = []
    for i in range(count):
        end = START + timedelta(minutes=30 * i)
        close = 100 + i if i < 35 else 135 - 5 * (i - 35)
        rows.append(dict(
            bar_end=end.isoformat(), confirmed_at=(end + TICK).isoformat(), source=f'physical-{i}',
            completed=True, factor_ready=i >= 33, quality='VERIFIED', epoch=0,
            close=str(close), high=str(close + 2), low=str(close - 2), ema=str(close), volume='10',
        ))
    return rows


@pytest.mark.parametrize(('side', 'raw', 'state', 'inside', 'admitted'), (
    ('LONG', ('UP', 'NEUTRAL'), ('TREND_UP', 'RANGE'), False, ('V0', 'V1', 'V2', 'V4')),
    ('LONG', ('NEUTRAL', 'UP'), ('RANGE', 'TREND_UP'), True, ('V0', 'V1', 'V2', 'V3')),
    ('LONG', ('UP', 'DOWN'), ('TREND_DOWN', 'TREND_UP'), False, ('V0',)),
    ('LONG', ('NEUTRAL', 'NEUTRAL'), ('RANGE', 'RANGE'), False, ('V0',)),
    ('SHORT', ('DOWN', 'NEUTRAL'), ('RANGE', 'TREND_DOWN'), False, trend.VERSIONS),
    ('SHORT', ('UP', 'NEUTRAL'), ('RANGE', 'TREND_DOWN'), False, ('V0', 'V2', 'V3', 'V4')),
))
def test_filter_versions(side, raw, state, inside, admitted):
    flags = trend._allow(side, *raw, *state, inside)
    assert tuple(flags) == trend.VERSIONS
    assert tuple(version for version, allowed in flags.items() if allowed) == admitted


def test_higher_series_prefix_parity_and_strict_confirmation_clock():
    rows = _series()
    full = trend._history('JM2505', '30m', rows)
    assert trend._history('JM2505', '30m', rows[:35]) == full[:35]
    times = [bar.known for bar, _, _ in full]
    later = full[35][0]
    assert trend._prior(times, full, later.end) == full[34]
    assert trend._prior(times, full, later.known) == full[34]
    assert trend._prior(times, full, later.known + TICK) == full[35]


def test_fail_closed_for_quality_gaps_and_unready_latest_witness():
    rows = _series()
    rows[34] = dict(rows[34], quality='BLOCKED')
    with pytest.raises(ValueError, match='PHYSICAL_PREFIX'):
        trend._history('JM2505', '30m', rows)
    rows[34] = dict(rows[34], quality='VERIFIED', factor_ready=False)
    observations = trend._history('JM2505', '30m', rows)
    times = [bar.known for bar, _, _ in observations]
    with pytest.raises(ValueError, match='PRIOR_UNPROVEN'):
        trend._prior(times, observations, observations[35][0].end)
    with pytest.raises(ValueError, match='MISSING_PRIOR'):
        trend._prior(times, observations, observations[0][0].end)
    rows[34] = dict(rows[34], factor_ready=True, epoch=1)
    rows[35] = dict(rows[35], epoch=1)
    observations = trend._history('JM2505', '30m', rows[:36])
    times = [bar.known for bar, _, _ in observations]
    with pytest.raises(ValueError, match='PRIOR_UNPROVEN'):
        trend._prior(times, observations, observations[35][0].end)


@pytest.mark.parametrize('phase', ('RANGE_ACTIVE', 'RANGE_EXPANDING'))
def test_active_box_includes_its_decimal_boundaries(phase):
    box = subing_range.Box('box', START, Decimal('100'), Decimal('105'), Decimal('2'))
    point = subing_range.Point(START, regime='RANGE', phase=phase, box=box)
    assert trend._inside(Decimal('100'), point)
    assert trend._inside(Decimal('105'), point)
    assert not trend._inside(Decimal('105.0001'), point)
    point = subing_range.Point(START, regime='RANGE', phase='BREAK_PENDING', box=box)
    assert not trend._inside(Decimal('103'), point)
