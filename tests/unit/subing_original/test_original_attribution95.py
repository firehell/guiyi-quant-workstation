from decimal import Decimal as D
from types import SimpleNamespace

import pytest

from scripts.research import subing_original_attribution95 as m


def test_stage_precedes_retrospective_geometry():
    mode = m.transfer.distance.BOTH
    info = dict(status='MULTIPLE',geometry='NEAR',contracts=['JM2401','JM2509'])
    row = dict(stage='D3_ONLY',diagnosis={mode:info})
    assert m.classify(row,mode)=='MULTIPLE_NEAR'
    assert m.classify(dict(row,stage='EARLIER_GATE'),mode)=='EARLIER_GATE'
    assert m.classify(dict(row,stage='D3_AND_P18'),mode)=='OPENING_UNRESOLVED'
    info['contracts'] = ['JM2401','JM2401']
    with pytest.raises(ValueError,match='SUPPORT'):
        m.classify(row,mode)


def test_no_missing_signal_fallback_and_exact_settlement():
    def trade(net):
        return SimpleNamespace(settled=D(net),floating=D(3),legs=[dict(fee='0.5')])
    totals = dict(rounds=2,fees='1',net='4',floating='6')
    left = {1:trade(-1),2:trade(5)}
    right = {1:trade(1),3:trade(3)}
    groups = {1:'UNPROVEN',2:'SINGLE_NEAR',3:'UNPROVEN'}
    a = m.attribute(left,groups,totals)
    b = m.attribute(right,groups,totals)
    bridge = m.compare(a,b)
    assert bridge['UNPROVEN']==dict(common=2,new=3,lost=0,delta=5)
    assert bridge['SINGLE_NEAR']==dict(common=0,new=0,lost=-5,delta=-5)
    with pytest.raises(ValueError,match='MISSING_SIGNAL'):
        m.attribute(left,{1:'UNPROVEN'},totals)
    with pytest.raises(ValueError,match='TOTAL'):
        m.attribute(left,groups,dict(totals,floating=0))


def test_matching_signal_clock_cannot_substitute_another_market_source():
    t = '2023-01-03T06:15:00+00:00'
    sources = {('JM2305','LONG',m.transfer.distance.AT(t)):'a'}
    row = dict(product='jm',frequency='15m',contract='JM2305',side='LONG',source='a',at=t)
    m.confirm_sources([row],sources)
    for records in ([dict(row,source='b')],[dict(row,frequency='5m')],[row,row]):
        with pytest.raises(ValueError,match='SIGNAL_SOURCE'):
            m.confirm_sources(records,sources)
