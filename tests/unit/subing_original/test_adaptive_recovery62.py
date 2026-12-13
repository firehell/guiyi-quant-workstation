from dataclasses import replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal as D

from scripts.research import subing_adaptive_recovery62 as r


START = datetime(2024,11,20,1,30,tzinfo=timezone.utc)
EDGE = r.box.subing_range.Box('known-native',START,D('100'),D('110'),D('3'))


def frame(i, price, *, edge=None, phase='SEARCHING', owned=True, retired=False):
    end = START+i*timedelta(minutes=30)
    point = r.box.subing_range.Point(end,regime='RANGE',phase=phase,box=edge,er=D('0.1'),chop=68)
    return r.box.Observation(end,end+r.box.TICK,str(i),'2024-11-20',owned,D(price),point,edge,retired)


def test_original_b3_freezes_existing_bounds_and_native_retirement_is_not_confirmation():
    prior = frame(0,105,edge=EDGE,phase='RANGE_ACTIVE')
    state, step = r.advance(None,None,prior,continuous=True)
    assert state is None
    amended = replace(EDGE,upper=D('118'),revision=1)
    frames = [
        frame(1,111,edge=EDGE,phase='BREAK_PENDING'),
        frame(2,112,edge=EDGE,phase='BREAK_CONFIRMED',retired=True),
        frame(3,111,edge=amended,phase='RANGE_ACTIVE'),
        frame(4,113),
    ]
    for i, current in enumerate(frames):
        state, step = r.advance(state,prior,current,continuous=True)
        assert step.kind==(r.PENDING if i<3 else 'C04_B3_CONFIRMED')
        assert state.box==EDGE and state.seed.end==START and len(state.sequence)==i+1
        prior = current
    assert state.ready and state.sequence[-1].known==frames[-1].known
    assert r.box.clock_scope([x.known for x in frames],frames[-1].end)==2


def test_equal_or_other_side_fails_and_owned_quality_gap_does_not_bridge():
    base = frame(0,105,edge=EDGE,phase='RANGE_ACTIVE')
    down = frame(1,99,edge=EDGE,phase='BREAK_PENDING')
    chain,_ = r.advance(None,base,down,continuous=True)
    assert chain.side=='SHORT'
    for price in (100,111):
        state,failed = r.advance(chain,down,frame(2,price),continuous=True)
        assert state is None and failed.kind=='C04_CHAIN_FAILED'
    for owned,continuous in ((False,True),(True,False)):
        state,failed = r.advance(chain,down,frame(2,98,owned=owned),continuous=continuous)
        assert state is None and failed.kind=='COVERAGE_OR_OWNERSHIP_RESET'
    state,_ = r.advance(None,frame(0,105,edge=EDGE,phase='RANGE_ACTIVE',owned=False),down,continuous=True)
    assert state is None


def test_post_break_requires_a_new_same_side_qualified_signal_and_never_creates_a_trade():
    seed = frame(0,104,edge=EDGE,phase='RANGE_ACTIVE')
    prior = seed
    chain = None
    for i in range(1,5):
        current = frame(i,111)
        chain, step = r.advance(chain,prior,current,continuous=True)
        prior = current
    row = dict(verdict='NO_CURRENT_BOX', close=D('111'), side='LONG',prior_30=None)
    qualified = dict(action='OPEN_LONG', range_reason='P17_RANGE_EXIT_CONFIRMED')
    assert r.classify(row,step,qualified)==r.READY
    assert r.classify(dict(row,side='SHORT'),step,qualified)=='POST_B3_OPPOSITE_CROSS'
    assert r.classify(dict(row,close=D('110')),step,qualified)=='POST_B3_TARGET_CLOSE_BACK_OR_OTHER_SIDE'
    assert r.classify(row,step,dict(qualified,action='WAIT_OPENING_RANGE'))==(
        'POST_B3_INDEPENDENT_TECHNICAL_SIGNAL_UNPROVEN')
    state, event = r.advance(chain,prior,frame(5,110),continuous=True)
    assert state is None and event.kind=='POST_B3_RETURN_UNPROVEN'
