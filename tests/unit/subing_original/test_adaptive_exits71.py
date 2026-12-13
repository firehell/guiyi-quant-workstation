from decimal import Decimal as D
from types import SimpleNamespace

import pytest

from scripts.research import subing_adaptive_exits71 as m


def test_match_quantity_and_clock_before_attributing_slippage():
    at = '2025-09-26T06:01:00+00:00'
    late = '2025-09-26T06:03:00+00:00'
    common = dict(contract='JM2601',side='SHORT',action='OPEN',fill_at=at,quantity=4,fee_kind='open')
    a = dict(common,price='1220',fee='2.0')
    b = dict(common,price='1219.5',fee='1.9')
    x = dict(common,action='CLEAR',fill_at=late,price='1210',fee='1',fee_kind='close')
    y = dict(x,quantity=3)
    source = SimpleNamespace(facts=SimpleNamespace(multiplier=D(60)),bar=SimpleNamespace(source_identity='minute'))
    market = SimpleNamespace(rows={('JM2601',m.AT(at)):SimpleNamespace(execution=source)})
    rows,same = m.matching_value(SimpleNamespace(legs=[a,x]),SimpleNamespace(legs=[b,y]),market)
    assert not same and len(rows)==1
    assert (rows[0]['price_effect'],rows[0]['fee_effect'],rows[0]['net'])==(D(-120),D('.1'),D('-119.9'))


def test_quote_shift_needs_same_obligation_and_same_fill_minute():
    at = '2025-09-26T06:01:00+00:00'
    known = '2025-09-26T06:00:00.000001+00:00'
    key = known,'CLEAR',4,('STOP',)
    fill = dict(key=key,order={'source':'original'},fills=[dict(fill_at=at)],unfilled_quote=[])
    delayed = dict(key=key,order={'source':'candidate'},fills=[],unfilled_quote=[dict(at=m.AT(at))])
    [change] = m.quote_shift({known:[fill]},{known:[delayed]})
    assert change['replayed_rejection'] and change['blocked']['fills']==[]
    assert m.quote_shift({known:[fill]},{known:[dict(delayed,key=(known,'CLEAR',3,('STOP',)))]})==[]


def test_opening_exchange_rejection_is_first_known_after_submitting():
    at = '2025-09-26T06:01:00+00:00'
    known = '2025-09-26T06:00:00.000001+00:00'
    prior = dict(at=known,status='PENDING',reason='AFTER_CONFIRMATION_ONLY')
    a = dict(record=dict(status='QUEUED',known_at=known),events=[prior,dict(at=at,status='FILLED',reason='OPEN')],leg={})
    b = dict(a,events=[prior,dict(at=at,status='REJECTED',reason='SLIPPAGE_OUTSIDE_BAR')],leg=None)
    assert m.first_entry_change(a,b)==at
    held = dict(b,record=dict(status='SAME_CLOCK_CHANGE_OR_OCCUPIED',known_at=known),events=[])
    assert m.first_entry_change(a,held)==known
    ref = dict(costs='alternative',fee_factor='1',entry_ticks=2,exit_ticks=1)
    with pytest.raises(ValueError,match='COST_IDENTITY'):
        m.profile(ref,(1,2,2))
