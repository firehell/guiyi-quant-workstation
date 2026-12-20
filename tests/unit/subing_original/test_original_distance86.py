from dataclasses import replace
from datetime import timedelta
from decimal import Decimal as D
from fractions import Fraction

import pytest

from guiyi_quant.subing_original_entry28 import EntryFacts, GeometryAnchor
from guiyi_quant.subing_original_entry30 import ReviewedGeometry
from guiyi_quant.subing_original_risk31 import RangeDecision
from scripts.research import subing_original_distance86 as study
from tests.unit.subing_original.test_original_entry28 import AT, average, market

TICK = timedelta(microseconds=1)


def facts(day=0, height='-3', price='1000'):
    m = replace(market(day,frequency='15m',height=height),close=D(price),previous_local_ema=D('999'),
                confirmed_at=AT+timedelta(days=day)+TICK)
    return EntryFacts(m,'LONG','EMA21',tuple(average(m,f,slope='1') for f in ('30m','60m')))


def witness(name,day,height,price='1000',label='NEAR',known=AT):
    m = facts(day,height,price).market
    return ReviewedGeometry(GeometryAnchor(name,m,'LONG',label),known,'proof-'+name)


def test_continuous_distance_is_exact_and_price_dependent():
    donors = (witness('a',-2,'-4','2000'),witness('b',-1,'-3','1000'),witness('c',-3,'-6','900','FAR'))
    for p in (1,600,900,1000,1300,1500,1600,2000,2200,2500,5000):
        for h in ('-0.01','-2','-3','-3.001','-4','-6','-7','-11'):
            target = facts(height=h,price=str(p))
            proof = study.explain(target,study.selection(target,donors,study.LIVE))
            assert Fraction(proof['near_bound'])==max(min(4,Fraction(p,500)),min(3,Fraction(p*3,1000)))
            assert Fraction(proof['far_bound'])==max(6,Fraction(p,150))
            assert proof['geometry']==study.entry.evaluate_entry(target,donors,as_of=AT+TICK).geometry
    assert study.explain(facts(),donors)['near_by']==('b',)
    assert study.explain(facts(price='1500'),donors)['near_by']==('a','b')
    assert study.explain(facts(price='2000'),donors)['near_by']==('a',)
    assert not study.conflicts(donors)


def test_overlap_endpoints_are_conflicts_without_new_decisions():
    donors = (witness('a',-2,'-8','2000'),witness('b',-1,'-3','1000','FAR'))
    assert study.conflicts(donors)==[dict(near='a',far='b',close_low='750',close_high='8000/3')]
    for price in ('750','1000'):
        target = facts(price=price)
        out = study.observation(target,None,RangeDecision(study.replay.discipline.P17),donors,as_of=AT+TICK)
        assert out['geometry']=='CONFLICT' and out['action']=='WAIT_EVIDENCE' and out['intent'] is None
    assert study.explain(facts(price='749'),donors)['geometry']=='FAR'


def test_late_or_simultaneous_input_never_unblocks_an_old_confirmation():
    target = facts()
    opening = RangeDecision(study.replay.discipline.P17)
    for lag in (1,2,3600):
        donors = (witness('a',-1,'-4',known=AT+TICK*lag),)
        assert study.observation(target,None,opening,donors,as_of=AT+timedelta(days=10))['geometry']=='UNPROVEN'
    donor = witness('ok',-1,'-4')
    with pytest.raises(ValueError,match='NOT_KNOWN'):
        study.observation(target,None,opening,(donor,),as_of=AT)
    assert study.observation(target,None,opening,(donor,),as_of=AT+TICK)['action']=='OPEN_LONG'
    assert study.observation(target,None,RangeDecision('P18_UNPROVEN'),(donor,),as_of=AT+TICK)['action']=='WAIT_OPENING_RANGE'


def test_exclude_physical_month_even_with_exchange_suffix_and_block_leaks():
    target = facts()
    donor = witness('ok',-1,'-4')
    assert study.selection(target,(donor,),study.OTHER)==()
    m = donor.anchor.market
    for other in (replace(m,contract='JM2605.DCE'),replace(m,source=target.market.source),
                  replace(m,trading_day=target.market.trading_day),replace(m,height=D(4))):
        assert study.selection(target,(replace(donor,anchor=replace(donor.anchor,market=other)),),study.BOTH)==()
    late = witness('late',1,'-6',known=AT+timedelta(days=2))
    assert study.selection(target,(late,),study.DAY)==(late,)
    assert study.selection(target,(late,),study.EARLY)==()
    with pytest.raises(ValueError,match='DUPLICATE'):
        study.validate((donor,donor))


def test_frontier_does_not_discard_supported_inner_examples():
    donors = (witness('a',-1,'-4'),witness('b',-2,'-5'),witness('c',-3,'-7',label='FAR'))
    assert study.catalog(donors)[0]['images'][0]['covered_by']==['b']
    assert study.explain(facts(),donors)['supports_after_any_single_removal']
    assert not study.explain(facts(height='-5'),donors)['supports_after_any_single_removal']
    assert study.explain(facts(),())['near_bound'] is None


def test_calibration_snapshot_and_page_are_separate_from_historical_eligibility():
    from scripts.research import subing_original_distance_view86 as view
    with pytest.raises(ValueError,match='LIBRARY_VERSION'):
        study.load_library('0'*64)
    if not (study.OUTPUT/(study.RESULT+'.json')).exists():
        pytest.skip('requires the fixed local calibration archive')
    archive = study.load_library(study.LIBRARY)
    result = study.read(study.OUTPUT,study.RESULT)
    history = study.read(study.OUTPUT/'historical',result['historical'])
    assert history['library']==result['library']==study.LIBRARY
    assert len(history['rows'])==1379 and all(r['intent'] is None and r['donors']==0 for r in history['rows'])
    assert result['assessment']['independent_score'] is None
    assert result['overlaps']==study.conflicts(archive)==[]
    assert study.wire(study.calibrations(archive))==result['assessment']['geometry']
    page = view.render()
    assert page.count('<svg')==page.count('<circle')==page.count('<details')==len(archive)==30
    assert page.count('<polyline')==60 and page.count('<tr>')==150
    assert 'A33' in page and 'MAR02' not in page and 'V05' not in page
