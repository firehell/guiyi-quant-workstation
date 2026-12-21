from decimal import Decimal as D
from types import SimpleNamespace

import pytest

from scripts.research import subing_adaptive_retry79 as s


def local(folder,pin):
    if not (folder/(pin+'.json')).is_file():
        pytest.skip('Requires sealed JM research archives')
    return s.read(folder,pin)


def test_no_grant_over_position_pending_exit_or_diagnostic_exclusion(monkeypatch):
    order = SimpleNamespace(contract='JM2501',side='LONG',confirmed_at=17)
    state = s.Account.__new__(s.Account)
    state.positions,state.pending_exits,state.omitted = {},{},set()
    monkeypatch.setattr(s.grace.Account,'_grant_if_only_quote_blocks',lambda self,row,req:req)
    grant = s.Account._grant_if_only_quote_blocks
    for field in ('positions','pending_exits'):
        getattr(state,field)['JM2501'] = 1
        assert grant(state,None,order) is None
        getattr(state,field).clear()
    state.omitted.add(('JM2501','LONG',17))
    assert grant(state,None,order) is None
    order.confirmed_at += 1
    assert grant(state,None,order) is order


@pytest.mark.parametrize('ticks,n,filled,count,delta',[
    (1,14,13,13,'2167.005'),(2,70,42,41,'20304.8262')])
def test_direct_is_same_initial_quote_not_every_retry_fill(ticks,n,filled,count,delta):
    s.protocol()
    report = local(s.OUTPUT,s.SUMMARY)['results'][str(ticks)]
    local(s.OUTPUT/'accounts',s.ACCOUNTS[ticks])
    before,after = s.load(ticks,s.ACCOUNTS[ticks])
    direct = s.restored(before,after)
    assert len(after['grace'])==n and sum(g['terminal']=='FILLED' for g in after['grace'])==filled
    assert len(direct)==count
    pair = report['changes']['retry']
    assert D(after['settled_net'])-D(before['settled_net'])==D(pair['net'])==D(delta)
    assert sum(D(v['net']) for v in pair['paths'].values())==D(delta)
    assert sum(v['count'] for v in pair['paths'].values())==253
    if ticks==2:
        assert pair['focus']['count']==len(s.focus())==54 and pair['focus']['outcomes']['FILLED']==31
    rows = [dict(r,key=(*r['key'][:2],s.AT(r['key'][2])),net=D(r['net'])) for r in pair['rows']]
    next(r for r in rows if r['path_change']=='DIRECT_RETRY')['before'] = 'OTHER'
    with pytest.raises(ValueError,match='DIRECT'):
        s.explain(dict(rows=rows,net=D(delta)),direct,{})


def test_omission_replays_the_freed_position():
    r = local(s.OUTPUT,s.SUMMARY)['results']['2']
    local(s.OUTPUT/'accounts',s.TAIL)
    keys = [(c,d,s.AT(at)) for _,(c,d,at) in r['removed']]
    _,tail = s.load(2,s.TAIL,keys)
    with pytest.raises(ValueError,match='IDENTITY'):
        s.load(2,s.TAIL,keys[:1])
    removal = r['changes']['removal']
    assert len(tail['grace'])==69 and removal['groups']['LOST']['count']==2
    assert D(removal['indirect'])==D(removal['groups']['UNLOCKED']['net'])==D('3146.802')
    assert D(removal['net'])==D(removal['indirect'])-sum(D(a) for a,_ in r['removed'])
    assert D(r['changes']['tail']['net'])==D('-18416.0268')
