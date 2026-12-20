from dataclasses import asdict, replace
from decimal import Decimal as D
from types import SimpleNamespace

import pytest

from scripts.research import subing_adaptive_cohort74 as m
from tests.unit.subing_original.test_adaptive_timing61 import timed_row


@pytest.mark.parametrize('side',['LONG','SHORT'])
def test_native_quotes_are_nested_exchange_interval_for_both_directions(side):
    row = timed_row(16)
    base,terms = row.execution.bar,row.execution.facts
    bar = replace(base,low=base.close-terms.tick_size,high=base.close+terms.tick_size)
    row = replace(row,execution=replace(row.execution,bar=bar))
    check = m.symmetric_quote(row,side,4)
    assert check['shape']=='ONE_ONLY' and check['size_compatible']
    assert [q['reason'] for q in check['quotes']]==[None,m.OUTSIDE]
    unbound = m.symmetric_quote(row,side,10_000)
    assert unbound['shape']=='ONE_ONLY' and not unbound['size_compatible']


def test_close_outside_ohlc_cannot_be_used_to_claim_quote_nesting():
    row = timed_row(16)
    bar = SimpleNamespace(**dict(asdict(row.execution.bar),high=row.execution.bar.close-D(1)))
    invalid = SimpleNamespace(execution=SimpleNamespace(bar=bar,facts=row.execution.facts))
    with pytest.raises(ValueError,match='QUOTE_INTERVAL'):
        m.symmetric_quote(invalid,'LONG',4)


def test_same_clock_does_not_make_different_protection_or_missing_submission_comparable():
    req = dict(contract='JM2601',side='LONG',confirmed_at='k',quantity=4,evidence_id='same',
               protective_stop=True,risk_stop='10.50')
    order = dict(issued=True,request=req,first='clock')
    assert m.comparable(order,dict(order,request=dict(req,risk_stop='10.5')))=='PAIRED_FIRST'
    assert m.comparable(order,dict(order,request=dict(req,risk_stop='10.0')))=='REQUEST_MISMATCH'
    assert m.comparable(order,dict(order,issued=False))=='ONLY_LOW_ISSUED'
