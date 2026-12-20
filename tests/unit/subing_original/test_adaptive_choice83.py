from dataclasses import replace
from datetime import datetime, timedelta
from fractions import Fraction as F
from types import SimpleNamespace

import pytest

from scripts.research import subing_adaptive_choice83 as m, subing_adaptive_projection83 as projection


def test_exact_probability_with_one_open_or_one_observation():
    # At ratio 1/2, a single observation has likelihood 1/4 below, 3/4 above.
    assert m.posterior([(F(1,2),True)],F(1,2))==dict(uniform=F(3,4),mixture=F(1,2))
    assert m.posterior([(F(1,2),False)],F(1,2))==dict(uniform=F(1,4),mixture=F(1,10))
    assert m.posterior([(F(1,2),True)],F(1))==dict(uniform=0,mixture=0)
    assert m.posterior([],F(1,4))==dict(uniform=None,mixture=None)
    assert m.posterior([(F(1,4),True)],None)==dict(uniform=None,mixture=None)
    with pytest.raises(ValueError,match='RATIO'):
        m.posterior([(F(1,2),True)],-1.0)
    assert m.candidate('OPEN_LONG',F(1,2))=='OPEN_LONG'
    assert m.candidate('OPEN_SHORT',F(3,4))=='OBSERVE'
    for forbidden in ('WAIT_EVIDENCE','DO_NOT_OPEN','WAIT_OPENING_RANGE'):
        assert m.candidate(forbidden,F(1))==forbidden


def test_probability_is_monotone_with_unsorted_conflicting_donors_and_no_cross_bucket_substitution():
    sample = [(F(1,2),False),(F(2),True),(F(1,2),True),(F(3,4),True)]
    for p in ('mixture','uniform'):
        weights = [m.posterior(sample,F(i,10))[p] for i in range(12)]
        assert weights==sorted(weights,reverse=True) and weights[-2:]==[0,0]
    assert m.comparable(dict(minutes=(15,30)),dict(ratio='1/2')) is None
    assert m.comparable(dict(minutes=(15,15)),dict(ratio='1/2'))==F(1,2)


def test_donor_exclusion_uses_physical_instant_and_separate_receipt():
    k = ('jm','JM2605','15m','2026-01-12','2026-01-12T06:30:00+00:00','LONG')
    prev = (*k[:3],'2026-01-09','2026-01-09T02:45:00+00:00','LONG')
    item = m.Example(prev,'A','2026-01-09T02:45:00.000001+00:00',F(1,3),True)
    alias = replace(item,key=(*k[:4],'2026-01-12T14:30:00+08:00','LONG'))
    opposite = replace(item,key=(*prev[:-1],'SHORT'))
    assert m.donors(k,'leave_chart',[alias,item,opposite])==[item]
    assert not m.donors(k,'leave_month',[item])
    assert m.donors(k,'earlier_day',[item])==[item]
    assert not m.donors(k,'received_prior',[item])
    assert not m.donors(k,'received_prior',[replace(item,received=k[4])])
    signed = replace(item,received='2026-01-10T12:00:00+00:00')
    assert m.donors(k,'received_prior',[signed])==[signed]
    with pytest.raises(ValueError,match='DUPLICATE'):
        m.donors(k,'earlier_day',[signed,item])


def test_only_full_session_buckets_count_and_lunch_break_is_not_a_bar():
    start = datetime.fromisoformat('2023-02-21T09:00:00+08:00')
    s = SimpleNamespace(start=start,end=start+timedelta(minutes=28))
    second = SimpleNamespace(start=start+timedelta(hours=4),end=start+timedelta(hours=4,minutes=30))
    full = projection.full_buckets([SimpleNamespace(contract='JM2305',sessions=[s,second])])
    assert len(full)==3 and ('JM2305',s.end) not in full and ('JM2305',second.end) in full


@pytest.mark.skipif(not (m.iso.OUTPUT/(m.ISOTONIC+'.json')).is_file(),reason='Requires the 54 archived charts')
def test_all_physical_charts_and_unique_quantity_actions(tmp_path):
    pin = m.study(tmp_path).stem
    assert pin==projection.SCORES
    report = m.chain.read(tmp_path,pin)
    assert not report['executable'] and report['independent_score'] is None
    scores = report['scores']['revised']
    for mode,n in zip(m.MODES,[52,51,51,49],strict=True):
        assert scores[mode]['all']['union']['fallback_mixture']['exact']==n
    examples = {x['name']:x for x in report['evidence']['revised']['leave_chart']}
    assert 'A2' not in examples['A2']['training'] and 'A12b' in examples['A2']['training']
    assert examples['A2']['sensitivity'][0]['drop']==examples['A12b']['key']


@pytest.mark.skipif(not (m.OUTPUT/(projection.SCORES+'.json')).is_file(),reason='Requires offline market proofs')
def test_full_market_prefix_and_no_training_receipt_at_the_original_clock(tmp_path):
    pin = projection.study(tmp_path).stem
    assert pin=='5fd272f54287e41faf6ed5a46b6f4644d716e81dc7d3c414c29a8ae7b5df76b2'
    report = m.chain.read(tmp_path,pin)
    assert len(report['rows'])==1379
    assert all(r['modes']['received_prior']['choice']==r['rank'] for r in report['rows'])
    assert sum(r['modes']['earlier_day']['choice']=='OBSERVE' for r in report['rows'])==3
    assert sum(r['modes']['other_month_prior']['choice'] in m.cases.OPEN for r in report['rows'])==365
    stable = []
    for mode, n in [('earlier_day',7),('other_month_prior',6)]:
        stable.append({r['source'] for r in report['rows'] if (probe:=r['modes'][mode]['additional_check'])
                       and not probe['reversals']})
        assert len(stable[-1])==n
    assert len(stable[0]&stable[1])==5
