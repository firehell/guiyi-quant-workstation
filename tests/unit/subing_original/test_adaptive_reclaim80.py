from decimal import Decimal as D

import pytest

from scripts.research import subing_adaptive_reclaim80 as m


def local(folder,pin):
    if not (folder/(pin+'.json')).is_file():
        pytest.skip('requires sealed historical JM evidence')
    return m.read(folder,pin)


@pytest.mark.parametrize('quantity,previous,action',[
    ('99','100','OBSERVE'), ('100','100','OPEN_SHORT'), ('101','100','OPEN_SHORT'),
    (None,'100','WAIT_EVIDENCE'), ('100','0','WAIT_EVIDENCE'), ('NaN','100','WAIT_EVIDENCE')])
def test_volume_only_applies_to_a_new_short(quantity,previous,action):
    q,p = D(quantity) if quantity else None,D(previous)
    assert m.response('DO_NOT_OPEN','OPEN_SHORT',q,p)==action
    for kept in ('OPEN_SHORT','OPEN_LONG','WAIT_EVIDENCE','DO_NOT_OPEN','WAIT_OPENING_RANGE'):
        assert m.response(kept,kept,q,p)==kept
    assert m.response('DO_NOT_OPEN','WAIT_OPENING_RANGE',q,p)=='WAIT_OPENING_RANGE'
    with pytest.raises(ValueError,match='NOT_EXCEPTION'):
        m.response('WAIT_EVIDENCE','OPEN_SHORT',q,p)


def test_scoring_preserves_the_jm15_gap_and_separates_counterfactuals():
    m.protocol()
    assessment = local(m.OUTPUT,m.REVIEWED)
    assert assessment['review']==m.REVIEW and assessment['source']==m.ANSWERS
    assert assessment['tally']['revised_given_union']==dict(base=51,price=54,volume=55)
    assert assessment['tally']['revised_market_union']==dict(base=49,price=52,volume=53)
    actual = [c for c in assessment['cases'] if (c['era'],c['scale'],c['group'])==('revised','market','union')]
    assert len(actual)==len({(*c['key'],D(c['volume'])) for c in actual})==80
    assert all(len(set(c['actions'].values()))==1 for c in actual if c['key'][2]=='15m')
    gains = [r for r in actual if r['matches']['volume'] and not r['matches']['base']]
    assert len(gains)==4 and {r['key'][0] for r in gains}=={'sa'}
    assert all(not r['matches']['volume'] for r in actual if 'V02' in r['names'])


def test_design_retains_every_earlier_opening_and_blocks_only_the_new_lower_volume():
    local(m.OUTPUT/'design',m.DESIGN)
    price,scale,_ = m.bundle(m.PRICE)
    volume,target,_ = m.bundle(m.CONFIRM)
    assert scale==target and len(price)==len(volume)==1379
    reference = local(m.old.quote.OUTPUT,m.old.MARKET)
    count = 0
    for key,old in zip(price,reference['rows'],strict=True):
        p,v = price[key],volume[key]
        assert m.wire(p)==old['technical']
        if p!=v:
            assert old['baseline']['reason']==m.old.quote.VETO and p['action']=='OPEN_SHORT'
            assert m.Fraction(p['volume_ratio'])<1 and p['range_reason']==m.old.quote.upper.P17
            assert v['action']==v['before_range']=='OBSERVE'
            assert set(k for k in p if p[k]!=v[k])<=set(('before_range','action','reason','evidence'))
            count+=1
    assert count==25


@pytest.mark.parametrize('ticks',[1,2])
def test_direct_effect_and_subsequent_fills_tie_to_equity(ticks):
    sealed = local(m.OUTPUT,m.SUMMARY)
    data = sealed['results'][str(ticks)]
    for arm,index in [(m.PRICE,'price'),(m.CONFIRM,'volume')]:
        report = m.load(arm,ticks)
        stats = data['stats'][index]
        assert report['settled_net']==stats['net'] and D(stats['realized'])+D(stats['floating'])==D(stats['net'])
        assert stats['lots']==3 and stats['days']==783 and stats['pending']==0
    changes = data['changes']
    for name,r in changes.items():
        by_group = data['decomposition']['groups'][name]
        assert D(r['net'])==sum(D(x['net']) for x in by_group.values())==sum(map(D,r['quarters']['deltas']))
        assert D(r['direct'])+D(r['other'])==D(r['net'])
        assert by_group['original']['count']==341
    assert D(changes['volume']['net'])==D(changes['price']['net'])+D(changes['switch']['net'])
    assert D(changes['volume']['direct'])<0<D(changes['switch']['net'])
    assert (D(changes['volume']['net'])>0)==(ticks==1)
