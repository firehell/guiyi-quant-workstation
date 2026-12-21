from datetime import datetime, timedelta, timezone
from decimal import Decimal as D
from types import SimpleNamespace as Obj

import pytest

from scripts.research import subing_original_quotes88 as q


AT = datetime(2026,3,31,6,45,tzinfo=timezone.utc)
TICK = timedelta(microseconds=1)


def completed(*, received=AT):
    return Obj(active_rank1=True,received_at=received,facts_known_at=AT-TICK,
               execution=Obj(bar=Obj(bar_end=AT,confirmed_at=AT,close=D('100'),high=D('100.5'),low=D('98'),
                                     source_identity='auth-minute'),
                             facts=Obj(tick_size=D('.5'))))


def test_signal_headroom_is_directional_and_cannot_use_new_minute():
    item = completed()
    assert q.visible_room(item,'LONG',AT+TICK)['bin']=='1'
    assert q.visible_room(item,'SHORT',AT+TICK)['bin']=='2_OR_MORE'
    with pytest.raises(ValueError,match='SIGNAL_PREFIX'):
        q.visible_room(completed(received=AT+q.MINUTE),'LONG',AT+TICK)


def test_rank1_switch_stops_old_signal_without_borrowing_new_quote():
    first,new_first = AT+q.MINUTE,AT+2*q.MINUTE
    index = dict(active=[(first,'JM2609'),(new_first,'JM2605')],times=[first,new_first])
    ex = Obj(rows={('JM2605',new_first):Obj(facts_known_at=AT)})
    switch = q.first_active(index,ex,'JM2605',AT+TICK)
    assert switch==dict(at=first,other_contract='JM2609',reason='RANK1_SWITCH_BEFORE_OPEN_QUOTE')
    q.terminal_order(dict(issued=True,terminal=dict(status='CANCELLED',reason='NO_LONGER_RANK1',at=first.isoformat())),switch)
    with pytest.raises(ValueError,match='OLD_LEG_CANCELLED'):
        q.terminal_order(dict(issued=True,terminal=dict(status='FILLED',reason='OPEN',at=new_first.isoformat())),switch)


def test_native_single_price_refusal_is_not_a_missing_or_risk_gated_order():
    order = lambda reason: dict(terminal=dict(reason=reason),attempt={})
    quotes = dict(size_compatible=True,quotes=[dict(reason=None),dict(reason=q.OUTSIDE)])
    assert q.classify(order('OPEN'),order(q.OUTSIDE),quotes)==q.DIRECT
    assert q.classify(order('OPEN'),order('P7_PRODUCT_NET_LOSS_STREAK'),quotes)=='OTHER_PAIRED_TERMINAL'
    with pytest.raises(ValueError,match='PRICE_QTY_OR_ACTUAL_RECEIPT'):
        q.classify(order('OPEN'),order('OPEN'),quotes)
