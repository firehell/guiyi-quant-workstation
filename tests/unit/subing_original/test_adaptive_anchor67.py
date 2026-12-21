from datetime import datetime, timedelta, timezone
from fractions import Fraction as F
import json

from scripts.research import subing_adaptive_anchor67 as a


AT = datetime(2026,1,2,14,tzinfo=timezone.utc)
EARLIER = AT-timedelta(days=30)


def _point(rank, wave, *, contract='JM2605', at=AT, known=None, side='LONG', sign=1):
    key = ('jm',contract,'15m',str(at.date()),at.isoformat(),side)
    return a.Point(key,at,known or at+timedelta(microseconds=1),sign,(F(rank),F(wave)))


def _anchor(label, rank, wave, *, contract='JM2509', known=None, expiry=EARLIER,
            receipt='CALIBRATION_RECEIPT_CLOCK', recorded=EARLIER):
    point = _point(rank,wave,contract=contract,at=EARLIER-timedelta(days=2),known=known)
    return a.Anchor(point,(label+str(rank),),label,expiry,recorded,receipt)


def test_requires_same_anchor_on_both_coordinates_and_same_source_month_for_both_classes():
    target = _point('1/2','3/2')
    one = _anchor('NEAR','3/5',1)
    two = _anchor('NEAR','2/5',2)
    far = _anchor('FAR','9/10',3)
    scores = a.decide(target,[one,two,far])
    assert scores['months']['JM2509']['status']=='TWO_CLASS_ORDERED'
    assert scores['verdict']=='UNPROVEN' and scores['reason']=='OUTSIDE_SUPPORTED_ANCHORS'
    separate = _anchor('FAR','9/10',3,contract='JM2505')
    assert a.decide(target,[one,two,separate])['reason']=='NO_ORDERED_TWO_CLASS_MONTH'
    assert a.decide(_point('2/5',2),[one,two,far])['verdict']=='NEAR'


def test_intersecting_or_equal_month_bounds_and_opposing_month_votes_abstain():
    target = _point('1/2','3/2')
    near = _anchor('NEAR','3/5',2)
    tied = _anchor('FAR','3/5',3)
    own = a.decide(target,[near,tied])
    assert own['months']['JM2509']['status']=='INTERNAL_ORDER_CONFLICT' and own['verdict']=='UNPROVEN'
    first = [near,_anchor('FAR','9/10',4)]
    second = [_anchor('NEAR','1/10','1/3',contract='JM2505'),_anchor('FAR','2/5',1,contract='JM2505')]
    both = a.decide(target,first+second)
    assert both['reason']=='CROSS_MONTH_CONFLICT' and both['votes']=={'NEAR':['JM2509'],'FAR':['JM2505']}


def test_strict_market_retirement_and_actual_answer_clock():
    target = _point('1/2',2)
    ok = _anchor('NEAR','3/5',3)
    candidates = [ok,_anchor('NEAR','3/5',3,contract=target.contract),
                  _anchor('NEAR','3/5',3,known=target.at),_anchor('NEAR','3/5',3,expiry=target.at),
                  _anchor('NEAR','3/5',3,receipt='LOCAL_ORIGINAL_FILE_CREATION_PROXY'),
                  _anchor('NEAR','3/5',3,recorded=target.at),
                  _anchor('NEAR','3/5',3,expiry=target.at-timedelta(hours=2))]
    assert a.eligible(target,candidates,'other_month')==[candidates[i] for i in (0,2,3,4,5,6)]
    assert a.eligible(target,candidates,'retired_before')==[candidates[i] for i in (0,4,5)]
    assert a.eligible(target,candidates,'received_before')==[ok]


def test_54_frozen_market_coordinates_and_actual_timing_bound(tmp_path):
    market = a.market(tmp_path)
    assert market.stem=='c8b252d8fd0b7232a0a39ebcf4526cf9fe7b5770ce52eb2e7d9fd7b14ead600a'
    assert all('human' not in row for row in json.loads(market.read_bytes())['rows'])
    reviewed = a.review(market.stem,tmp_path)
    assert reviewed.stem=='f93f23e4c73cc37872993b7c14f1e378cfc5f6c6e43229de086e7c441847af3b'
    scores = json.loads(reviewed.read_bytes())['scores']
    assert scores['all']['other_month']['geometry']['FAR/FAR']==1
    assert scores['all']['retired_before']['geometry']=={'FAR/UNPROVEN':13,'NEAR/NEAR':9,'NEAR/UNPROVEN':32}
    assert scores['jm15']['received_before']['geometry']=={'FAR/UNPROVEN':5,'NEAR/UNPROVEN':22}
