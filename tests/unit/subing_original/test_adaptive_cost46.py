from dataclasses import replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal as D

import pytest

from guiyi_quant.paper import FeeSchedule
from guiyi_quant.subing_inputs import ExecutionBar, ExecutionFacts, StrategyBar
from guiyi_quant.subing_original.account import ExecutionMinute, _quote
from scripts.research.subing_adaptive_cost46 import (
    _costed_tape,
    _input_identity,
    _rejections,
)


AT = datetime(2026, 4, 1, 1, 10, tzinfo=timezone.utc)


def _minute():
    fees = FeeSchedule(D('0.001'), D(0), D('0.002'), D(0), D('0.004'), D(0), 'original-fees')
    facts = ExecutionFacts('JM2605', AT.date(), D('0.5'), D(60), D(100), D('0.1'), D('0.1'),
                           D(120), D(80), fees, 'original-facts')
    bar = StrategyBar('jm', 'JM2605', '1m', AT, AT.date(), D(100), D(101), D('99.5'), D(100), D(10),
                      None, 'physical-price', AT, session_open_at=AT-timedelta(minutes=10),
                      session_close_at=AT+timedelta(minutes=10))
    return ExecutionMinute(ExecutionBar(bar, facts), AT, AT-timedelta(hours=1), True, 1, 50)


def test_scaled_fees_preserve_tick_bar_contract_and_facts_clock():
    row = _minute()
    scaled, = _costed_tape((row,), D('1.5'))
    assert scaled.execution.bar is row.execution.bar
    assert scaled.facts_known_at == row.facts_known_at
    facts = scaled.execution.facts
    assert (facts.tick_size, facts.limit_up, facts.limit_down, facts.physical_contract,
            facts.source_id) == (D('0.5'), D(120), D(80), 'JM2605', 'original-facts')
    assert (facts.fees.open_rate, facts.fees.close_rate, facts.fees.close_today_rate) == (
        D('0.0015'), D('0.003'), D('0.006'),
    )
    assert _input_identity((row,)) == _input_identity(_costed_tape((row,), D(1)))
    assert _input_identity((row,)) != _input_identity((scaled,))


def test_three_tick_native_open_can_reject_same_bar_that_one_tick_fills():
    row, = _costed_tape((_minute(),), D(2))
    assert _quote(row, 'LONG', True, 1) == (D('100.5'), None)
    assert _quote(row, 'LONG', True, 3) == (D('101.5'), 'SLIPPAGE_OUTSIDE_BAR')


def test_conflicting_dated_terms_fail_before_replay():
    row = _minute()
    changed = replace(row, execution=replace(row.execution, facts=replace(row.execution.facts, limit_up=D(121))))
    with pytest.raises(ValueError, match='DATED_TERMS_DRIFT'):
        _costed_tape((row, changed), D(2))


def test_independent_adverse_quote_validates_annotated_rejection():
    iso = AT.isoformat()
    day = str(AT.date())
    reason = 'SLIPPAGE_OUTSIDE_BAR'
    event = dict(at=iso, decision_id='request', reason=reason, status='REJECTED')
    run = dict(candidates=[dict(request_id='request', side='LONG',
                                confirmed_at=(AT-timedelta(minutes=1)).isoformat())],
               account=dict(account=dict(order_events=[event]), opening_plans={'request': ({}, {
                   'formula_price': '95', 'target_lots': 4,
               })}))
    proof = dict(rejected_orders=[dict(event)])
    market = dict(minutes={AT: (iso, day, '100', '101', '99.5', '100', '10')},
                  days={day: {'lower': '80', 'upper': '120'}})
    assert _rejections(run, proof, market, D('1.5'))[0]['adverse_quote'] == D('101.5')
    with pytest.raises(ValueError, match='UNSUPPORTED_REJECTION'):
        _rejections(run, proof, market, D('.5'))
