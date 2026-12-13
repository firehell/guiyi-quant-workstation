from datetime import datetime, timezone
from decimal import Decimal as D
from types import SimpleNamespace as Obj

import pytest

from scripts.research import subing_adaptive_friction78 as friction


AT = datetime(2024,9,26,6,1,tzinfo=timezone.utc)
KEY = ('JM2501','LONG',AT)


def legs(side, price, fee, remaining):
    open_ = dict(contract=KEY[0],side=side,fill_at=AT.isoformat(),action='OPEN',quantity=4,price=price,fee=fee)
    return Obj(legs=[open_,dict(quantity=4-remaining)],path=Obj(closed=not remaining))


@pytest.mark.parametrize(('side','after_price'), [('LONG','100.5'),('SHORT','99.5')])
def test_direct_extra_tick_preserves_its_cash_and_terminal_unit_split(side, after_price):
    market = Obj(rows={(KEY[0],AT):Obj(execution=Obj(facts=Obj(tick_size=D('.5'),multiplier=D(60))))})
    low = legs(side,'100','42',0)
    high = legs(side,after_price,'41.75',1)
    r = friction.direct_open(low,high,market)
    assert r == dict(price=D(-120),fee=D('.25'),cash=D('-89.75'),floating=D(-30),net=D('-119.75'),observed=True)
    assert friction.direct_open(low,None,market)['observed'] is False


@pytest.mark.parametrize(('value','label'), [(-2,'LOST_WIN'),(3,'AVOIDED_LOSS'),(0,'ZERO')])
def test_only_actual_comparable_outside_quote_enters_the_price_exclusion_group(value,label):
    high = dict(terminal=dict(reason='SLIPPAGE_OUTSIDE_BAR'))
    assert friction.classify(high,True,None,dict(shape='ONE_ONLY',size_compatible=True),dict(net=D(value))) == (
        'QUOTE_EXCLUSION_'+label)
    assert friction.classify(high,True,None,None,dict(net=D(value)))=='LOW_ONLY'
    with pytest.raises(ValueError,match='DIRECT_EXCLUSION'):
        friction.classify(high,True,None,dict(shape='BOTH',size_compatible=True),dict(net=D(value)))


def test_p7_and_occupancy_remain_separate_observed_account_states():
    book = dict(risk=dict(blocked={KEY:dict(known_at=AT)}))
    state = dict(inventory=[KEY],pending=[],fills=[],order_events=[])
    assert friction.gate_evidence(book,KEY,friction.chain.base.p7.STREAK,state)[0]=='P7'
    assert friction.gate_evidence(book,KEY,friction.chain.pause.OCCUPIED,state)[0]=='OCCUPANCY_OR_SAME_CLOCK'
    missing = dict(inventory=[],pending=[],fills=[],order_events=[])
    with pytest.raises(ValueError,match='OCCUPANCY_BLOCK'):
        friction.gate_evidence(book,KEY,friction.chain.pause.OCCUPIED,missing)
