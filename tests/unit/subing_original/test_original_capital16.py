from dataclasses import replace
from datetime import timedelta
from decimal import Decimal as D
import json

import pytest

from guiyi_quant import subing_original_capital16 as cap
from guiyi_quant.subing_original_sizing import RiskBudget, TechnicalStop
from scripts.research import subing_original_capital16 as study
from tests.unit.subing_original.test_account import START, minute


def inputs(side='SHORT'):
    facts = minute(1).execution.facts
    return dict(decision_at=START, entry=cap.EntryPrice('JM2605', START.date(), '15m', side, D(100), START, 'mark'),
                stop=TechnicalStop('JM2605', '15m', side, D(110 if side == 'SHORT' else 90), START, START, 'anchor'),
                budget=RiskBudget(D(1000), START.date(), START, 'budget'),
                execution=cap.ExecutionReceipt(facts, START, 1, 20, 'order-size'),
                costs=cap.KnownCosts(1, 1, START, 'simulation-costs'),
                funding=cap.MarginRoom(D(750), START.date(), START, 'reconciled-margin'))


@pytest.mark.parametrize('side', ['LONG', 'SHORT'])
def test_sizing_consumes_loss_and_margin_budgets_without_tightening_original_stop(side):
    supplied = inputs(side)
    view = cap.review_capital(**supplied)
    assert view.status == 'PRETRADE_CEILING_REVIEWED'
    assert (view.stop, view.nominal_ceiling, view.risk_ceiling, view.room_ceiling, view.lots) == (
        supplied['stop'].price, 10, 8, 7, 7)
    assert view.estimated_loss_per_lot == D(124)
    assert view.evidence == ('mark', 'anchor', 'budget', 'terms', 'order-size', 'simulation-costs', 'reconciled-margin')
    denied = cap.review_capital(**(supplied | {'execution': replace(supplied['execution'], minimum_order=8)}))
    assert denied.status == 'REJECT_BELOW_MINIMUM_ORDER' and denied.lots == 0 and denied.stop == view.stop


def test_no_trade_when_stop_or_money_evidence_is_missing_or_late():
    supplied = inputs()
    future = START + timedelta(seconds=1)
    for updates, expected in (
        ({'entry': None}, 'WAIT_ENTRY_REFERENCE'),
        ({'stop': replace(supplied['stop'], confirmed_at=future)}, 'WAIT_TECHNICAL_STOP'),
        ({'stop': replace(supplied['stop'], contract='JM2609')}, 'WAIT_TECHNICAL_PLAN_IDENTITY'),
        ({'budget': None}, 'WAIT_APPROVED_LOSS_BUDGET'),
        ({'execution': replace(supplied['execution'], known_at=None)}, 'WAIT_EXECUTION_RECEIPT_TIME'),
        ({'execution': replace(supplied['execution'], maximum_order=None)}, 'WAIT_ORDER_BOUNDS'),
        ({'costs': None}, 'WAIT_COST_POLICY'),
        ({'funding': replace(supplied['funding'], known_at=future)}, 'WAIT_AVAILABLE_MARGIN'),
    ):
        result = cap.review_capital(**(supplied | updates))
        assert result.status == expected and result.lots is None


def test_exact_integer_ceiling_and_exit_price_limit():
    assert cap._floor(D('2.9999999999999999999999999999999999'), D(1)) == 2
    assert cap._floor(D(5000), D(504)) == 9
    given = inputs()
    for stop in (D(200), D(201)):
        plan = cap.review_capital(**(given | {'stop': replace(given['stop'], price=stop)}))
        assert plan.status == 'WAIT_EXIT_QUOTE_WITHIN_DAILY_LIMITS' and plan.lots is None
    midpoint = cap.range_midpoint(D(105), D(110))
    result = cap.review_capital(**(given | {'stop': replace(given['stop'], price=midpoint)}))
    assert midpoint == D('107.5') and result.status == 'WAIT_PRICE_OR_TICK_EVIDENCE'
    with pytest.raises(ValueError, match='FEE_BOUND_DAILY_LIMIT'):
        cap.fee_only_bound(D(100), D(201), 'SHORT', given['execution'].facts, D(5000))


def test_lesson_report_rebuilds_same_prices_and_refuses_counterpart_order():
    if not study.REPORT.exists():
        pytest.skip('local class evidence missing')
    result = study.replay()
    assert study.source.encode(result) == study.REPORT.read_bytes()
    archived = json.loads(study.REPORT.read_bytes())
    oi = archived['oil_midpoint_case']
    assert (D(oi['exact_midpoint']), oi['nominal_ceiling_lots'], oi['dated_terms_zero_slippage_sensitivity']['lots']) == (
        D('8883.5'), 10, 9)
    assert not oi['midpoint_is_exchange_tick'] and oi['executable_size'] is None
    assert len(oi['overlapping_bars_after_both_extrema']) == 7
    cf = archived['cotton_buffer_case']
    assert [row['screen_ma21'] for row in cf['cursors']] == ['17262.62', '17235.95', '17183.57']
    assert cf['executable_size'] is None
    assert {w['listed'] for w in archived['iron_volatility_examples']['cursors']} == {'2023-09-15'}
    assert archived['orders'] == [] and not archived['original_risk_rule_verified_for_all_scopes']
    funding = archived['class_funding_notes']['010']
    assert D(funding['stated_example_margin_over_capital']['100']) == D('.125')
    assert not funding['generic_denominator_proven']
