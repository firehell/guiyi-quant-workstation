from dataclasses import replace
from decimal import Decimal as D
from types import SimpleNamespace as NS

import pytest

from scripts.research import subing_adaptive_feasible67 as q
from tests.unit.subing_original.test_adaptive_timing61 import timed_row


def boundary(side):
    item = timed_row(16)
    mark = item.execution.bar
    change = {'high':mark.close+1} if side=='LONG' else {'low':mark.close-1}
    return replace(item,execution=replace(item.execution,bar=replace(mark,**change)))


@pytest.mark.parametrize('side',['LONG','SHORT'])
def test_flags_only_one_tick_inside_and_two_tick_outside(side):
    narrow = q.quote_scope(boundary(side),side)
    assert narrow['risk'] and narrow['one_reason'] is None
    assert narrow['two_reason']=='SLIPPAGE_OUTSIDE_BAR'
    assert not q.quote_scope(timed_row(16),side)['risk']
    item = boundary(side)
    too_thin = replace(item,minimum_order=3)
    assert not q.quote_scope(too_thin,side)['risk']
    just = item.execution.bar
    equal = replace(just,**({'high':just.close} if side=='LONG' else {'low':just.close}))
    both_fail = replace(item,execution=replace(item.execution,bar=equal))
    assert not q.quote_scope(both_fail,side)['risk']


def test_future_receipt_cannot_be_used_as_signal_minute_evidence():
    row = boundary('LONG')
    at = row.execution.bar.bar_end
    contract = row.execution.bar.physical_contract
    candidate = dict(action='OPEN_LONG',side='LONG',at=at.isoformat(),contract=contract,
                     confirmed_at=(at+q.l.base.p9.TICK).isoformat())
    minute = replace(row,received_at=at+q.t.MINUTE)
    with pytest.raises(ValueError,match='FORECAST_PREFIX'):
        q.forecast([candidate],NS(rows={(contract,at):minute}))


def test_gate_changes_one_signal_and_preserves_its_clock_and_side():
    row = boundary('LONG')
    at = row.execution.bar.bar_end
    evidence = q.quote_scope(row,'LONG')
    known = at+q.l.base.p9.TICK
    source = {at:dict(at=at,confirmed_at=known,side='LONG',contract=evidence['contract'],
                      action='OPEN_LONG',reason='ENTRY',evidence='a')}
    result = q.filter_rows(source,{at:dict(evidence,known=known,side='LONG')})
    assert result[at]['action']==q.WAIT and result[at]['prior_action']=='OPEN_LONG'
    assert result[at]['confirmed_at']==known and source[at]['action']=='OPEN_LONG'
