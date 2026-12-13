from dataclasses import replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal as D
from hashlib import sha256
import json

from guiyi_quant import subing_original_entry28 as e28
from guiyi_quant import subing_original_entry30 as e30
import pytest

from scripts.research import subing_adaptive_rules62 as r


def _facts(*, opposed=False):
    end = datetime(2025, 1, 9, 2, tzinfo=timezone.utc)
    earlier = end - timedelta(hours=1)
    tick = timedelta(microseconds=1)
    product, contract = 'jm', 'JM2505'
    market = r.p.entry.ShortFacts(product,contract,'15m',end.date(),end,end+tick,end-timedelta(minutes=15),
                                  end-timedelta(minutes=15)+tick,'target','previous',D('.5'),D(100),D(99),D(98),
                                  'UNKNOWN',D(70),D(100))
    prior = tuple(r.p.PriorAverage(r.p.PeriodFact(product,contract,f,earlier,earlier+tick,f'prior-{f}',None,'EMA_SIDE'),
                                   D(-1) if opposed and f=='60m' else D(1),D(1)) for f in ('30m','60m'))
    return r.p.entry.EntryFacts(market,'LONG','EMA21',prior)


def test_missing_geometry_does_not_make_a23_an_opening_rule():
    facts = _facts()
    p17 = r.p.opening.RangeDecision('P17_RANGE_EXIT_CONFIRMED')
    actual = r.market_action(facts,p17)
    equal = r.market_action(facts,p17,D(100))
    assert actual['action']==equal['action']=='WAIT_EVIDENCE'
    assert actual['reason']==equal['reason']=='A24_SIGNED_GEOMETRY_UNPROVEN'
    assert actual['volume_ratio']=='7/10' and equal['volume_ratio']=='1'
    assert not actual['hypothetical'] and equal['hypothetical']


def test_a16_position_veto_is_explicit_and_does_not_depend_on_volume():
    facts = _facts(opposed=True)
    p17 = r.p.opening.RangeDecision('P17_RANGE_EXIT_CONFIRMED')
    for v in (None,D(70),D(100),D(120)):
        current = r.market_action(facts,p17,v)
        assert current['action']=='DO_NOT_OPEN'
        assert current['reason']=='A16_OPPOSITE_30M_AND_60M_AVERAGES'


def test_a23_with_synthetic_earlier_geometry_does_not_wait_for_equal_volume():
    facts = _facts()
    at = facts.market.bar_end
    days = timedelta(days=1)
    market = replace(facts.market, trading_day=(at-days).date(), bar_end=at-days,
                     confirmed_at=facts.market.confirmed_at-days, previous_end=facts.market.previous_end-days,
                     previous_confirmed_at=facts.market.previous_confirmed_at-days, source='donor',
                     previous_source='donor-previous', height=D(1))
    anchor = e28.GeometryAnchor('synthetic-contract-test',market,'LONG','NEAR')
    observed = e30.ReviewedGeometry(anchor,at-days+timedelta(hours=1),'simulated-earlier-receipt')
    unavailable = replace(observed,known_by=at+timedelta(hours=1))
    for v in (None,D(70),D(100),D(120)):
        known = r.p.entry.evaluate_entry(facts,(observed,),as_of=facts.market.confirmed_at,hypothetical_volume=v)
        late = r.p.entry.evaluate_entry(facts,(unavailable,),as_of=facts.market.confirmed_at,hypothetical_volume=v)
        assert (known.action,known.geometry,known.reason)==('OPEN_LONG','NEAR','A23_ALIGNED_SLOPE_AND_NEAR_CROSS')
        assert (late.action,late.geometry)==('WAIT_EVIDENCE','UNPROVEN')
        assert known.intent is None


@pytest.mark.skipif(not (r.p.universe.ROOT/'output/subing-adaptive-59/rank').is_dir(),
                    reason='Requires the local opened chart archive')
def test_fixed_answered_cohort_no_proxy_does_not_borrow_answer_geometry(tmp_path):
    path = r.study(tmp_path)
    raw = path.read_bytes()
    assert sha256(raw).hexdigest()==path.stem
    result = json.loads(raw)
    assert result['prefixes_verified']==28 and result['independent_score'] is None
    assert result['actions']=={'DO_NOT_OPEN':8,'WAIT_EVIDENCE':20}
    assert result['scores']['geometries']=={'ABSTAIN':25}
    assert result['scores']['old23']==result['scores']['a23_fixed23']=={'ABSTAIN':13,'DISAGREE':5,'MATCH':5}
    a12 = result['counterexample']['a12b']
    assert a12['before_matching_lane']=='equal' and a12['after_matching_lane']=='actual'
    raw = (tmp_path/'technical'/(result['technical']+'.json')).read_bytes()
    assert sha256(raw).hexdigest()==result['technical']
    evidence = json.loads(raw)
    assert 'original_actions' not in evidence['rows'][0] and 'geometry_answer' not in evidence['rows'][0]
