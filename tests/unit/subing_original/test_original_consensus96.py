from datetime import datetime, timedelta, timezone

import pytest

from scripts.research import subing_original_consensus96 as compare


START = datetime(2025,1,3,2,15,tzinfo=timezone.utc)
FIRST = START+compare.TICK
FILL = START+timedelta(minutes=1)
COMMON = FILL+compare.TICK
END = FILL+timedelta(minutes=1)


def position(qty, *, pending=(), reductions=()):
    return compare.Position(qty,('30m',START) if qty else None,('OPEN',4),reductions,pending,())


class Timeline:
    def __init__(self, events, states):
        self.events,self.states = events,states

    def known(self, clock):
        return self.events.get(clock,{})

    def state(self, clock):
        return next((v for at,v in sorted(self.states.items(),reverse=True) if at<=clock),position(0))


def test_matching_action_with_different_prior_state_is_distinct_from_matched_path():
    parent = Timeline({}, {START:position(3),END:position(0)})
    reduce = ('REDUCE',1,('A20',),'30m',START,'physical')
    a = Timeline({FIRST:{'manage':('zero',)},COMMON:{'exit':(reduce,)}},
                 {START:position(3),END:position(0,reductions=('later clear',))})
    b = Timeline({FIRST:{'manage':('one',),'exit':(reduce,)},FILL:{'fill':('one fill',)},COMMON:{'exit':(reduce,)}},
                 {START:position(3),FIRST:position(3,pending=(reduce,)),FILL:position(2,reductions=('first reduce',)),
                  END:position(0,reductions=('first reduce','smaller clear'))})
    result = compare.compare(dict(parent=parent,zero=a,one=b),[END])
    assert result['first']['manage']['at']==result['first']['exit']['at']==FIRST
    assert result['first']['fill']['at']==FILL
    assert result['joint'][0]['classification']=='MATCHED_EXIT_DIFFERENT_STATE'
    assert result['joint'][0]['quantity']=={'parent':3,'zero':3,'one':2}
    assert result['transitions'][-1]==dict(at=END,relation='BOTH_FLAT',after_divergence=True,
                                           quantity={'parent':0,'zero':0,'one':0})
    assert result['trace'][-1]['after']['zero']['reductions']!=result['trace'][-1]['after']['one']['reductions']


def test_equal_quantity_with_earlier_difference_is_never_a_held_prefix_match():
    assert compare.relation(position(2,reductions=('B19',)),position(2,reductions=('A20',)))==\
        'SAME_QUANTITY_DIFFERENT_PREFIX'
    assert compare.relation(position(2,pending=('REDUCE',)),position(2))=='SAME_QUANTITY_DIFFERENT_PREFIX'
    assert compare.relation(position(2),position(2))=='SAME_HELD_PREFIX'


def test_p9_requires_strictly_earlier_target_and_the_same_physical_identity():
    target_end = START-timedelta(minutes=15)
    target = dict(bar_end=target_end.isoformat(),confirmed_at=(target_end+compare.TICK).isoformat(),
                  contract='JM2505',frequency='30m',supports_holding=True)
    signed = dict(contract='JM2505',known_at=FIRST.isoformat(),target_bar_end=target['bar_end'],
                  from_frequency='15m',to_frequency='30m',evidence_id='P9')
    assert compare.handover_facts(dict(approval=signed,target=target))[:3]==('15m','30m',FIRST)
    for other in (dict(confirmed_at=START.isoformat()),dict(contract='JM2509')):
        with pytest.raises(ValueError,match='P9_SIGNED_CLOCK'):
            compare.handover_facts(dict(approval=signed,target=target | other))


def test_regenerated_p9_ids_only_match_after_signed_market_fact_verification():
    policy = compare.replay.prior.manager.POLICY
    target_end = START-timedelta(minutes=15)
    target = dict(bar_end=target_end.isoformat(),confirmed_at=(target_end+compare.TICK).isoformat(),
                  contract='JM2505',frequency='30m',supports_holding=True)
    signed = dict(contract='JM2505',known_at=FIRST.isoformat(),target_bar_end=target['bar_end'],
                  from_frequency='15m',to_frequency='30m')
    current = dict(end=START.isoformat(),known_at=FIRST.isoformat(),contract='JM2505',source='manager')
    upper = dict(end=target['bar_end'],known_at=target['confirmed_at'],contract='JM2505',source='upper')
    previous = dict(known_at=(START-timedelta(minutes=30)+compare.TICK).isoformat(),contract='JM2505',source='previous')

    def receipt(position_id):
        facts = (policy,'S2','manager','upper','previous',START,position_id)
        identity = f'{policy}:{compare.transfer.proof.payload_hash(facts)}'
        seal = dict(approval=signed | dict(position_id=position_id,evidence_id=identity),target=target)
        return seal,dict(p9_receipt=seal,candidate_upper=target,policy=policy,position_id=position_id,
                         candidate_approval=identity,original_approval_basis='S2',manager_bar=current,
                         upper=upper,upper_predecessor=previous,remaining=3,gross_floating='100')

    a,b = receipt('zero'),receipt('one')
    assert compare.handover_facts(*a)==compare.handover_facts(*b)
    with pytest.raises(ValueError,match='P9_DIF_SOURCE_ID'):
        compare.handover_facts(b[0],b[1] | dict(upper=upper | dict(source='unrelated')))


def test_reverse_uses_the_original_manager_and_physical_source_at_the_same_clock():
    exit_ = ('REDUCE',1,(compare.reverse.A20,),'30m',START,'physical')
    arm = dict(manage=(('30m','EXIT_INTENT',(compare.reverse.A20,),'physical'),),exit=(exit_,))
    events = dict(parent={},zero=arm,one=arm)
    assert compare.classify_reverse(events,('30m','physical'))=='SAME_A20_EXIT'
    other_clock = arm | dict(manage=(('15m','HOLD',(),'otherwise'),))
    assert compare.classify_reverse(events | dict(one=other_clock),('30m','physical'))=='MANAGER_CLOCK_NOT_SHARED'
