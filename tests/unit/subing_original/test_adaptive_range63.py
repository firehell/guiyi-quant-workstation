from datetime import datetime, timedelta, timezone
from decimal import Decimal as D

from scripts.research import subing_adaptive_range63 as r


START = datetime(2024,7,1,1,30,tzinfo=timezone.utc)
STEP = timedelta(minutes=30)


def pivots(highs, lows):
    return tuple(r.structure.Pivot('LOW' if i%2 else 'HIGH', D(value),
                                  START+(i-8)*STEP,START+(i-6)*STEP)
                 for i,value in enumerate(x for pair in zip(highs,lows,strict=True) for x in pair))


def bar(i, price, *, high=None, low=None, epoch=0):
    at = START+i*STEP
    return dict(bar_end=at.isoformat(),confirmed_at=(at+r.box.TICK).isoformat(),phase='OWNED',completed=True,
                quality='VERIFIED',factor_ready=True,source=str(i),epoch=epoch,
                high=price+1 if high is None else high,low=price-1 if low is None else low,close=price)


def seed():
    valid = pivots((110,112,111),(100,99,101))
    interval,_ = r.envelope('JM2501',valid,START)
    return r.State(r.structure.State('JM2501',pivots=valid,last_at=START),interval)


def test_requires_positive_common_interior_and_rejects_coherent_direction():
    interval,_ = r.envelope('JM2501',pivots((110,112,111),(100,99,101)),START)
    assert (interval.lower,interval.upper,interval.common_lower,interval.common_upper)==(99,112,101,110)
    assert r.envelope('JM2501',pivots((110,111,112),(100,101,102)),START)==(None,'COMMON_DIRECTION')
    assert r.envelope('JM2501',pivots((110,114,113),(100,110,104)),START)==(None,'NO_COMMON_SWING_INTERIOR')


def test_b3_retires_old_range_and_never_restores_old_pivots_on_return():
    state = seed()
    frozen = state.interval
    for i in range(1,5):
        state,point = r.advance(state,bar(i,113,high=116,low=111),continuous=True)
        assert point.reason==(r.PENDING if i<4 else r.B3)
        assert (point.active or point.previous)==frozen
        assert len(point.closes)==i
    assert state.interval is None and not state.swing.pivots
    state,point = r.advance(state,bar(5,108),continuous=True)
    assert state.interval is None and point.reason=='SWING_PREFIX_UNPROVEN'


def test_inside_and_boundary_close_fail_early_but_opposite_side_or_gap_invalidate():
    state = seed()
    frozen = state.interval
    state,_ = r.advance(state,bar(1,113),continuous=True)
    same,point = r.advance(state,bar(2,112),continuous=True)
    assert same.interval==frozen and not same.closes and point.reason=='RETURN_BEFORE_B3'
    opposite,point = r.advance(state,bar(2,98),continuous=True)
    assert opposite.interval is None and not opposite.swing.pivots and point.reason=='OPPOSITE_EDGE_INVALIDATED'
    gap,point = r.advance(state,bar(2,113),continuous=False)
    assert gap.interval is None and not gap.swing.pivots and point.reason=='EVIDENCE_GAP'


def test_new_confirmed_pivot_can_invalidate_the_active_range_without_a_close_outside():
    mixed = pivots((113,110,111),(99,100,101))
    interval,_ = r.envelope('JM2501',mixed,START)
    candles = tuple(r.structure.Bar(START+i*STEP,D(high),D('103'),D('106'))
                    for i,high in ((-3,108),(-2,109),(-1,112),(0,109)))
    history = r.structure.State('JM2501',bars=candles,pivots=mixed,last_at=START)
    state,point = r.advance(r.State(history,interval),bar(1,106),continuous=True)
    assert point.reason=='COMMON_DIRECTION' and point.previous==interval
    assert point.tested_pivots[-1].confirmed_at==r.AT(bar(1,106)['bar_end'])
    assert state.interval is None and not state.swing.pivots


def test_same_price_input_prefix_matches_even_with_future_changes():
    closes = [103,105,108,112,108,105,102,99,102,104,108,110,108,105,102,100,103,105]*5
    rows = [bar(i,x) for i,x in enumerate(closes)]
    full = r.drive('JM2501',rows)
    assert any(point.active for point in full)
    for cutoff in (8,35,60):
        prefix = r.drive('JM2501',rows[:cutoff])
        altered = rows[:cutoff]+[bar(i,200+i%5) for i in range(cutoff,len(rows))]
        assert prefix==full[:cutoff]==r.drive('JM2501',altered)[:cutoff]
