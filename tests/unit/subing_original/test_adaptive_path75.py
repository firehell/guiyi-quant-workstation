from decimal import Decimal as D
from itertools import product

import pytest

from scripts.research import subing_adaptive_path75 as p


def local(folder,pin):
    if not (folder/(pin+'.json')).is_file():
        pytest.skip('Requires locally sealed JM research records')
    return p.read(folder,pin)


def test_min_max_selects_a_whole_record_with_no_direction_override():
    labels = ['FAR','UNPROVEN','NEAR']
    for i,j in product(range(3),repeat=2):
        a = dict(side='SHORT',geometry=labels[i],source='anchor',scale_source='old')
        b = dict(a,geometry=labels[j],scale_source='new')
        assert p.select('intersection',a,b) is (a if i<=j else b)
        assert p.select('union',a,b) is (a if i>=j else b)
        with pytest.raises(ValueError,match='SOURCE'):
            p.select('wave',a,dict(b,source='other'))
        with pytest.raises(ValueError,match='ARM'):
            p.select(p.chain.STRICT,a,b)


def test_cost_bridge_keeps_unmatched_economics_outside_the_price_effect():
    change = dict(groups={'same':dict(matched_price='-10',matched_fee='-0.03',residual='0'),
                          'other':dict(matched_price='0',matched_fee='0',residual='20')},
                  net='9.97',settlement_mark='1')
    a,b = dict(net='5',floating='1'),dict(net='14.97',floating='2')
    assert p.cost_bridge(change,a,b)==dict(matched_price=-10,matched_fee=D('-0.03'),residual=20)
    with pytest.raises(ValueError,match='MARK'):
        p.cost_bridge(change,a,dict(b,floating='3'))
    with pytest.raises(ValueError,match='COST'):
        p.cost_bridge(change,a,dict(b,net='15'))


def test_reconstruct_every_entry_decision_from_sealed_parents():
    p.protocol()
    design = local(p.OUTPUT/'design',p.DESIGN)
    old = local(p.chain.OUTPUT/'accounts',p.chain.PINS[p.chain.PROBE,1])['signal_decisions']
    new = local(p.wave.OUTPUT/'signals',design['inputs']['wave'])['rows']
    assert len(old)==len(new)==1379
    for arm,count in zip(p.ARMS,(341,253,420,332),strict=True):
        rows = [p.select(arm,a,b) for a,b in zip(old,new,strict=True)]
        assert sum(x['action'].startswith('OPEN_') for x in rows)==count
        if arm!='median':
            assert local(p.OUTPUT/'signals',design['signals'][arm])['rows']==rows


@pytest.mark.parametrize('ticks',[1,2])
def test_accounts_bridge_both_removal_orders_and_quarter_marks(ticks):
    report = local(p.OUTPUT/'paired',p.PAIRED[ticks])
    assert report['ticks']==ticks and report['design']==p.DESIGN
    base = local(p.chain.OUTPUT/'accounts',p.chain.PINS[p.chain.PROBE,ticks])
    design = local(p.OUTPUT/'design',p.DESIGN)
    for name in p.POLICIES:
        local(p.OUTPUT/'accounts',p.PINS[name,ticks])
        pin,book = p.load(name,ticks,design,base)
        stats = report['accounts'][name]
        assert stats['account']==pin and D(book['settled_net'])==sum(D(q['net']) for q in stats['quarters'])
    pairs = report['pairs']
    effects = report['changes']['net']
    assert D(effects['remove'])==(D(pairs['median_intersection']['net'])+D(pairs['union_wave']['net']))/2
    assert D(effects['add'])==(D(pairs['median_union']['net'])+D(pairs['intersection_wave']['net']))/2
    assert D(effects['add'])+D(effects['remove'])==D(pairs['median_wave']['net'])
    assert pairs['median_intersection']['groups']['REMOVED']['count']==88
    assert pairs['median_union']['groups']['ADDED']['count']==79
    assert D(pairs['median_intersection']['quarters']['without_best_quarter'])>0


def test_answered_charts_never_add_to_the_sealed_replay():
    report = local(p.OUTPUT,p.FINAL)
    assert report['review']==p.REVIEW and report['design']==p.DESIGN
    assert report['scores']==p.wire(p.scores())
    for r in report['scores'].values():
        assert r['actions']['original/actual']['counts']==dict(match=19,missed_open=5,false_open=6,
                                                              different_non_open=5)
        assert sum(r['geometry'].values())==27
        assert r['actions']['revised/actual']['counts']['match']==20
