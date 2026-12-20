from dataclasses import replace
from decimal import Decimal as D
from types import SimpleNamespace

import pytest

from scripts.research import subing_adaptive_slippage75 as m
from tests.unit.subing_original.test_adaptive_timing61 import timed_row


@pytest.mark.parametrize(('side','raw'),[
    ('LONG',dict(open=99,low=97,close=100,high=101)),
    ('SHORT',dict(open=101,low=99,close=100,high=103)),
])
def test_favorable_body_consumes_one_tick_from_open_room_in_both_directions(side,raw):
    original = timed_row(16)
    bar = replace(original.execution.bar,**{k:D(v) for k,v in raw.items()})
    minute = replace(original,execution=replace(original.execution,bar=bar))
    result = m.close_geometry(minute,side,4)
    assert (result['opening_room_ticks'],result['signed_body_ticks'],result['closing_room_ticks'])==(2,1,1)
    assert [x['signed_to_open_ticks'] for x in result['price_quotes']]==[D(2),D(3)]
    assert [x['decision'] for x in result['price_quotes']]==['OPEN',m.NATIVE_ABANDONED]


def test_two_tick_miss_can_occur_even_when_minute_moves_against_the_trade():
    original = timed_row(16)
    bar = replace(original.execution.bar,open=D(101),high=D(101),close=D(100),low=D(98))
    minute = replace(original,execution=replace(original.execution,bar=bar))
    result = m.close_geometry(minute,'LONG',4)
    assert result['opening_room_ticks']==0 and result['signed_body_ticks']==-1
    assert result['price_quotes'][1]['decision']==m.NATIVE_ABANDONED


def test_prior_drift_needs_each_minute_and_cannot_use_later_confirmations():
    rows = [timed_row(n,close=100+n) for n in range(10,16)]
    start,end = (r.execution.bar.bar_end for r in (rows[0],rows[-1]))
    contract = rows[0].execution.bar.physical_contract
    lookup = {(contract,r.execution.bar.bar_end):r for r in rows}
    market = SimpleNamespace(rows=lookup)
    assert m.drift(market,contract,'LONG',start,end,cutoff=end)['value']==D(5)
    assert m.drift(market,contract,'LONG',start,end,cutoff=start)['reason']=='NOT_YET_KNOWN'
    del lookup[contract,end-m.MINUTE]
    assert m.drift(market,contract,'LONG',start,end,cutoff=end)['reason']=='MISSING_ACTIVE_MINUTE'
