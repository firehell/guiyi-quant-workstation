from datetime import datetime, timedelta, timezone
from decimal import Decimal as D

import pytest

from scripts.research import subing_adaptive_merge64 as m


START = datetime(2024,9,2,2,0,tzinfo=timezone.utc)
STEP = timedelta(minutes=30)


def pivots(pairs):
    points = [(side,price) for low,high in pairs for side,price in (('LOW',low),('HIGH',high))]
    return tuple(m.structure.Pivot(side,D(price),START+(i-8)*STEP,START+(i-6)*STEP)
                 for i,(side,price) in enumerate(points))


def bar(i, close, *, lower=None, quality='VERIFIED'):
    at = START+i*STEP
    return dict(bar_end=at.isoformat(),confirmed_at=(at+m.box.TICK).isoformat(),source=str(i),completed=True,
                phase='OWNED',quality=quality,factor_ready=True,epoch=0,close=close,high=close+1,
                low=close-1 if lower is None else lower)


def test_newest_confirmed_leg_bridges_two_older_disjoint_segments_without_backfill():
    swings = pivots(((10,20),(1,9),(4,14)))
    lower,_ = m.envelope('JM2501',swings[:-1],START)
    assert lower is None
    with pytest.raises(ValueError,match='MERGE_PIVOT_CLOCK'):
        m.envelope('JM2501',swings,swings[-1].confirmed_at-m.box.TICK)
    box,_ = m.envelope('JM2501',swings,START)
    assert (box.lower,box.upper)==(1,20)
    assert box.overlaps==((1,3,D(10),D(14)),(2,3,D(4),D(9)))
    assert all(p.confirmed_at <= box.known for p in box.pivots)


def test_touch_alone_or_common_monotone_direction_does_not_form_a_box():
    assert m.envelope('JM2501',pivots(((10,20),(1,9),(9,10))),START)==(None,'DISCONNECTED_SWING_SEGMENTS')
    assert m.envelope('JM2501',pivots(((100,110),(102,112),(104,114))),START)==(None,'COMMON_DIRECTION')


def test_b0_boundaries_freeze_false_break_resets_and_retired_box_cannot_return():
    swings = pivots(((10,20),(1,9),(4,14)))
    box,_ = m.envelope('JM2501',swings,START)
    state = m.State(m.structure.State('JM2501',pivots=swings,last_at=START),box)
    state,first = m.advance(state,bar(1,21,lower=12),continuous=True)
    assert first.reason==m.PENDING and first.active==box and len(first.closes)==1
    reset,failed = m.advance(state,bar(2,20),continuous=True)
    assert reset.interval==box and reset.closes==() and failed.reason=='RETURN_BEFORE_B3'
    for i in (2,3,4):
        state,point = m.advance(state,bar(i,22,lower=10),continuous=True)
    assert point.reason==m.B3 and point.previous==box and len(point.closes)==4
    assert state.interval is None and not state.swing.pivots
    following = m.following(dict(known=point.known.isoformat()),dict(lower='1',upper='20'),bar(5,17),False)
    assert following['reentered']
    fresh,result = m.advance(state,bar(5,17),continuous=True)
    assert fresh.interval is None and result.reason=='SWING_PREFIX_UNPROVEN'


def test_b0_gap_clears_only_the_old_box_and_next_proven_bar_is_retained():
    swings = pivots(((10,20),(1,9),(4,14)))
    box,_ = m.envelope('JM2501',swings,START)
    state = m.State(m.structure.State('JM2501',pivots=swings,last_at=START),box)
    state,_ = m.advance(state,bar(1,21),continuous=True)
    current,step = m.advance(state,bar(2,22),continuous=False)
    assert step.reason=='EVIDENCE_GAP' and not current.interval and not current.swing.pivots
    assert len(current.swing.bars)==1 and current.swing.bars[-1].at==START+2*STEP
    assert m.following(dict(known=step.known.isoformat()),dict(lower='1',upper='20'),bar(3,17),True) is None


def test_full_stream_cold_prefix_is_invariant_to_later_price_changes():
    values = [103,105,108,112,108,105,102,99,102,104,108,110,108,105,102,100,103,105]*4
    raw = [bar(i,x) for i,x in enumerate(values)]
    fixed = m.drive('JM2501',raw)
    assert any(x.active for x in fixed)
    for n in (8,30,66):
        replacement = raw[:n]+[bar(i,180+i%4) for i in range(n,len(raw))]
        assert m.drive('JM2501',raw[:n])==fixed[:n]==m.drive('JM2501',replacement)[:n]
