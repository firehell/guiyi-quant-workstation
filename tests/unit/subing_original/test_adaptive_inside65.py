from datetime import datetime, timedelta, timezone
from decimal import Decimal as D
from types import SimpleNamespace as NS

import pytest

from scripts.research import subing_adaptive_inside65 as i


def test_all_upper_sets_including_the_strongest_configuration():
    classes = i.rules()
    assert len(set(classes))==19
    assert classes[0]==128 and classes[-1]==255
    for mask in classes:
        assert not i.allows(mask,None) and i.allows(mask,7)
        for state in range(8):
            for stronger in range(8):
                if state & stronger == state and i.allows(mask,state):
                    assert i.allows(mask,stronger)


def test_projection_collapses_unseen_states_without_losing_eligible_disagreements():
    rows = [dict(state=s,eligible=s!=0,at=t) for t,s in enumerate([0,1,2,3,3,7])]
    groups = i.groups(rows)
    assert [x['added'] for x in groups]==[[5],[3,4,5],[1,3,4,5],[2,3,4,5],[1,2,3,4,5]]
    assert sorted(m for x in groups for m in x['masks'])==list(i.rules())
    projections = tuple(sorted({m & 142 for m in i.rules()}))
    assert i.questions(projections)[0]==3
    assert i.questions((128,))==(0,None)
    assert i.questions((128,136))==(1,3)


def example(a,b,v,w):
    at = datetime(2025,12,24,2,tzinfo=timezone.utc)
    times = (at-timedelta(minutes=15),at)
    def point(t):
        return dict(ended_at=t,known_at=t+i.opening.TICK,contract='JM2605',source='test')
    day = NS(closes=[NS(**point(t),close=D(p)) for t,p in zip(times,[a,b])],
             vwap=[NS(**point(t),value=D(p),width=timedelta(minutes=15)) for t,p in zip(times,[v,w])],
             gaps=())
    strong = a>v and b>w and w>v and b>a
    op = dict(allow=strong,reason='VWAP_STRENGTH_RECHECK' if strong else 'STILL_IN_RANGE_WITHOUT_STRENGTH',
              p17_reason='P18_UNPROVEN',side='LONG',checked=times,at=at,contract='JM2605',
              price_delta=D(b-a),vwap_delta=D(w-v),turnover_gaps=[],known_at=at+i.opening.TICK,
              p17_action='WAIT_OPENING_RANGE',before_range='OPEN_LONG')
    return day,op


@pytest.mark.parametrize('args,state', [((10,12,9,10),7),((10,12,10,11),3),((10,12,11,11),2),
                                         ((10,12,11,12),1),((10,10,8,9),None)])
def test_strict_boundary_and_no_label_path(args,state):
    day,op = example(*args)
    assert i.classify(day,op)['state']==state
    assert not i.classify(day,dict(op,before_range='DO_NOT_OPEN'))['eligible']


def test_later_average_and_unverified_turnover_cannot_unlock():
    day,op = example(10,12,9,10)
    day.vwap[-1].known_at+=i.opening.TICK
    with pytest.raises(ValueError,match='SOURCE'):
        i.classify(day,op)
    day.gaps=(op['at'],)
    with pytest.raises(ValueError,match='CLOCK'):
        i.classify(day,op)
