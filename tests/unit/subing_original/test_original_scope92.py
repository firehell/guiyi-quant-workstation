from dataclasses import replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal as D

import pytest

from guiyi_quant.subing_original_entry27 import ShortFacts
from guiyi_quant.subing_original_entry28 import EntryFacts, GeometryAnchor, PriorAverage
from guiyi_quant.subing_original_entry29 import AdjacentAverage
from guiyi_quant.subing_original_entry30 import ReviewedGeometry
from guiyi_quant.subing_original_period_review import PeriodFact
from guiyi_quant.subing_original_risk31 import RangeDecision
from scripts.research import subing_original_scope92 as study


AT = datetime(2023, 1, 10, 6, tzinfo=timezone.utc)
TICK = timedelta(microseconds=1)
P17 = RangeDecision('P17_RANGE_EXIT_CONFIRMED')


def _facts(product, frequency, *, price_delta='10'):
    contract = 'JM2305' if product=='jm' else 'SA2305'
    prev = AT-timedelta(minutes=int(frequency[:-1]))
    m = ShortFacts(product,contract,frequency,AT.date(),AT,AT+TICK,prev,prev+TICK,'fact','prior',D('4'),
                   D('90'),D('100'),D('102'),'UNKNOWN',D(30),D(40))
    higher = study.adjacent_rule.ADJACENT_SHORT[frequency]
    end = AT-timedelta(days=1)
    bar = PeriodFact(product,contract,higher,end,end+TICK,'upper-source',None,'EMA_SIDE')
    average = PriorAverage(bar,D(1),D(price_delta))
    return EntryFacts(m,'SHORT','EMA21',(average,)), AdjacentAverage(end,average)


@pytest.mark.parametrize(('product','freq','scope','confirmed'), [
    ('jm','60m',study.DIRECT,True), ('jm','30m',study.JM,False),
    ('jm','15m',study.JM,False), ('sa','30m',study.OTHER,False),
])
def test_scope_distinguishes_direct_confirmation_and_contextual_extension(product,freq,scope,confirmed):
    facts,upper = _facts(product,freq)
    proof = study.scope_finding(facts,upper,as_of=AT+TICK)
    assert proof['scope']==scope and proof['confirmed_rejection'] is confirmed
    assert proof['price_minus_ema']==10 and proof['market_gate']==study.ABOVE


def test_same_clock_and_equality_do_not_create_a_confirmed_rejection():
    facts, upper = _facts('jm','60m',price_delta='0')
    proof = study.scope_finding(facts,upper,as_of=AT+TICK)
    assert proof['market_gate']=='A27_ADJACENT_UPPER_CLOSE_AT_AVERAGE'
    assert not proof['confirmed_rejection']
    bar = replace(upper.average.bar,bar_end=AT,confirmed_at=AT+TICK)
    later = AdjacentAverage(AT,replace(upper.average,bar=bar,close_minus_average=D(10)))
    proof = study.scope_finding(facts,later,as_of=AT+TICK)
    assert proof['market_gate']=='A27_STRICT_PRIOR_ADJACENT_PRICE_REQUIRED'


def test_remove_only_inferred_veto_no_open_without_geometry_and_p17():
    facts, upper = _facts('sa','30m')
    live = study.diagnostics(facts,upper,P17,(),study.distance.LIVE)
    assert live[study.CURRENT]['action']=='DO_NOT_OPEN'
    assert live[study.JM_CONTEXT]['action']==live[study.A25_ONLY]['action']=='WAIT_EVIDENCE'
    previous = facts.market
    delta = timedelta(days=7)
    witness = replace(previous,bar_end=previous.bar_end-delta,confirmed_at=previous.confirmed_at-delta,
                      previous_end=previous.previous_end-delta,previous_confirmed_at=previous.previous_confirmed_at-delta,
                      trading_day=previous.trading_day-delta,source='known-chart',previous_source='older-chart',
                      height=D(6))
    library = (ReviewedGeometry(GeometryAnchor('known-near',witness,'SHORT','NEAR'),AT+delta,'review'),)
    permitted = study.diagnostics(facts,upper,P17,library,study.distance.DAY)
    assert permitted[study.JM_CONTEXT]['action']=='OPEN_SHORT'
    blocked = study.diagnostics(facts,upper,RangeDecision('P18_SCOPE_UNPROVEN'),library,study.distance.DAY)
    assert blocked[study.JM_CONTEXT]['before_range']=='OPEN_SHORT'
    assert blocked[study.JM_CONTEXT]['action']=='WAIT_OPENING_RANGE'
    assert study.diagnostics(facts,upper,P17,library,study.distance.LIVE)==live


def test_a25_direct_veto_is_not_removed_in_any_profile():
    facts, upper = _facts('jm','60m')
    result = study.diagnostics(facts,upper,P17,(),study.distance.LIVE)
    assert {v['action'] for v in result.values()}=={'DO_NOT_OPEN'}
    assert {v['reason'] for v in result.values()}=={study.ABOVE}


def test_a25_correction_does_not_relabel_original_equal_answer():
    labels = study.action_labels('U01',('OPEN_SHORT','OPEN_SHORT'),('DO_NOT_OPEN','DO_NOT_OPEN'))
    assert labels['actual_updated']=='DO_NOT_OPEN'
    assert labels['equal_original']=='OPEN_SHORT'
    assert labels['equal_if_revised_rule']=='DO_NOT_OPEN'
    assert labels['equal_owner_revision'] is None
