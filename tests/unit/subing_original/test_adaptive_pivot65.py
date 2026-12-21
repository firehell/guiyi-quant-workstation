from dataclasses import replace
from decimal import Decimal as D

from scripts.research import subing_adaptive_pivot65 as p
from tests.unit.subing_original.test_adaptive_merge64 import START, STEP, bar, pivots


def setup(extra=()):
    roots = pivots(((10,20),(1,9),(4,14)))
    interval,_ = p.merge.envelope('JM2501',roots,START)
    swing = p.structure.State('JM2501',pivots=(*roots,*extra),last_at=START)
    return p.State(p.merge.State(swing,interval)), interval


def test_on_b3_carry_only_unused_confirmed_pivots_and_four_raw_left_bars():
    leftover = p.structure.Pivot('LOW',D('6'),START-2*STEP,START)
    state, old = setup((leftover,))
    for i in range(1,5):
        state,point = p.advance(state,bar(i,20+i),continuous=True)
    assert point.reason==p.merge.B3 and point.previous==old and state.core.interval is None
    assert state.carry.retired_id==p.identity(old)
    assert state.carry.last_used_center==old.pivots[-1].at
    assert state.core.swing.pivots==(leftover,) and state.carry.unused==(leftover,)
    assert state.carry.left_context==tuple(START+i*STEP for i in range(1,5))


def test_right_two_confirmation_uses_verified_left_context_across_semantic_retirement():
    state,old = setup()
    baseline = state.core
    center = START+5*STEP
    for i,close in enumerate((21,22,23,24,11,15,16),start=1):
        market = bar(i,close)
        state,now = p.advance(state,market,continuous=True)
        baseline,_ = p.merge.advance(baseline,market,continuous=True)
        if i in (5,6):
            assert all(item.at!=center for item in state.core.swing.pivots)
    new, = (item for item in state.core.swing.pivots if item.at==center)
    assert (new.price,new.at,new.confirmed_at)==(D('10'),center,START+7*STEP)
    assert not baseline.swing.pivots and p.identity(now.active) is None
    assert new.at>old.pivots[-1].at


def test_same_prices_after_clear_are_fresh_identity_from_different_centers():
    _,old = setup()
    shifted = tuple(replace(x,at=x.at+10*STEP,confirmed_at=x.confirmed_at+10*STEP) for x in old.pivots)
    moved,_ = p.merge.envelope(old.contract,shifted,START+10*STEP)
    assert (old.lower,old.upper)==(moved.lower,moved.upper)
    assert p.identity(old)!=p.identity(moved)
    assert min(x.at for x in moved.pivots)>max(x.at for x in old.pivots)


def test_data_gap_and_epoch_transition_clear_carry():
    state,_ = setup()
    for i in range(1,5):
        state,_ = p.advance(state,bar(i,20+i),continuous=True)
    assert state.carry
    for row, continuous, count in ((bar(5,25,quality='GAP'),True,0),(bar(5,25),False,1)):
        found,point = p.advance(state,row,continuous=continuous)
        assert point.reason=='EVIDENCE_GAP' and found.carry is None
        assert not found.core.swing.pivots and len(found.core.swing.bars)==count


def test_prefix_invariance_with_later_observations_and_no_retired_identity_revives():
    closes = [103,105,108,112,108,105,102,99,102,104,108,110,108,105,102,100,103,105]*4
    ordered = [bar(i,c) for i,c in enumerate(closes+[118,119,120,121,112,110,108])]
    trace = p.drive('JM2501',ordered)
    assert any(carry for _,carry in trace)
    retired = set()
    for frame,carry in trace:
        if carry:
            retired.add(carry.retired_id)
        assert p.identity(frame.active) not in retired
    for n in (8,36,71,76):
        replaced = ordered[:n]+[bar(i,200+i%4) for i in range(n,len(ordered))]
        assert p.drive('JM2501',ordered[:n])==trace[:n]==p.drive('JM2501',replaced)[:n]
