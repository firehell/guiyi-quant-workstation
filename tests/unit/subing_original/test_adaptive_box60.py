from dataclasses import replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal as D

from scripts.research import subing_adaptive_box60 as box


AT = datetime(2024, 11, 20, 3, 30, tzinfo=timezone.utc)


def witness():
    edge = box.subing_range.Box('native',AT-timedelta(minutes=30),D('100'),D('105'),D('2'))
    point = box.subing_range.Point(AT,regime='RANGE',phase='RANGE_ACTIVE',reason=None,
                                  er=D('0.2'),chop=68,box=edge)
    return box.Observation(AT,AT+box.TICK,'physical', '2024-11-20',True,D('101'),point,edge)


def test_latest_30m_must_be_confirmed_strictly_before_the_15m_signal():
    prior, same = AT-timedelta(minutes=30)+box.TICK,AT+box.TICK
    assert box.clock_scope([prior,same],AT)==0
    assert box.clock_scope([prior,same],same)==0
    assert box.clock_scope([prior,same],same+box.TICK)==1
    assert box.clock_scope([same],AT) is None


def test_original_phase_with_old_drawn_boundary_does_not_block():
    w = witness()
    missing = replace(w,point=replace(w.point,phase='SEARCHING',reason='BOX_WIDTH_EXCEEDED'),current_box=None)
    assert box.evaluate_box(missing,D('101'))=='RANGE_WITHOUT_BOX'
    waiting = replace(w,point=replace(w.point,phase='BREAK_PENDING'))
    assert box.evaluate_box(waiting,D('101'))=='BOX_BREAK_PENDING'
    retired = replace(w,point=replace(w.point,phase='BREAK_CONFIRMED',trend_candidate=True),retired=True)
    assert box.evaluate_box(retired,D('101'))=='BOX_RETIRED_TREND_SUPPORT'
    assert box.evaluate_box(replace(w,owned=False),D('101'))=='PRIOR_30M_NOT_OWNED'


def test_confirmed_box_requires_native_support_and_both_closes_inside():
    w = witness()
    assert box.evaluate_box(w,D('105'))==box.WAIT
    assert box.evaluate_box(w,D('106'))=='SIGNAL_CLOSE_OUTSIDE_BOX'
    low_support = replace(w,point=replace(w.point,er=box.CFG.range_er+D('0.01')))
    assert box.evaluate_box(low_support,D('102'))=='ACTIVE_BOX_LOW_SUPPORT'
    directional = replace(w,point=replace(w.point,regime='TREND_UP'))
    assert box.evaluate_box(directional,D('102'))=='ACTIVE_BOX_DIRECTIONAL_REGIME'
    assert box.diagnostic('OPEN_LONG',box.WAIT)=='WAIT_R5_V2_BOX'
    assert box.diagnostic('WAIT_OPENING_RANGE',box.WAIT)=='WAIT_OPENING_RANGE'
    assert box.diagnostic('OPEN_SHORT','BOX_BREAK_PENDING')=='OPEN_SHORT'


def test_v2_driver_keeps_as_of_prefix_and_resets_after_a_quality_gap():
    start = AT-timedelta(days=3)
    rows = []
    for i in range(40):
        at = start+timedelta(minutes=30*i)
        rows.append(dict(bar_end=at.isoformat(),confirmed_at=(at+box.TICK).isoformat(),source=str(i),
                         completed=True,quality='VERIFIED',epoch=0,phase='OWNED',trading_day='2024-11-17',
                         high='103',low='98',close='100' if i%2 else '101'))
    full = box.replay_native('JM2501',rows)
    assert full[:32]==box.replay_native('JM2501',rows[:32])
    rows[32]['quality']='BLOCKED'
    resumed = box.replay_native('JM2501',rows)
    assert resumed[:32]==full[:32]
    assert resumed[32].point.reason=='COVERAGE_INVALID'
    assert resumed[33].point.regime=='UNKNOWN' and resumed[33].current_box is None
