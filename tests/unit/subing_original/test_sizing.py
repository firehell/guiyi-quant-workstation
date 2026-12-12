from dataclasses import replace
from datetime import date, datetime, timedelta
from decimal import Decimal as D

import pytest

from guiyi_quant.subing_original_position_v3 import first_reduction_quantity
from guiyi_quant.subing_original_sizing import RiskBudget, TechnicalStop, plan_position
from scripts.research import subing_original_sizing as audit


AT = datetime.fromisoformat('2026-01-12T14:30:00+08:00')
DAY = date(2026, 1, 12)


def plan(*, side='LONG', budget=None, stop=None, contract='JM2605'):
    return plan_position(
        contract=contract, frequency='15m', side=side, trading_day=DAY, decision_at=AT,
        entry_reference=D(1230), multiplier=D(60),
        budget=budget if budget is not None else RiskBudget(D(2500), DAY, AT - timedelta(hours=1), 'given-risk-approval'),
        stop=stop if stop is not None else TechnicalStop(
            contract, '15m', side, D(1220 if side == 'LONG' else 1240),
            AT, AT, 'given-same-frequency-anchor',
        ),
    )


@pytest.mark.parametrize('side', ['LONG', 'SHORT'])
def test_nominal_sizing_keeps_explicit_technical_anchor(side):
    result = plan(side=side)
    assert result.nominal_size.quantity == 4
    assert result.nominal_size.stop_loss_per_lot == D(600)
    assert result.nominal_size.planned_stop_loss == D(2400)
    assert result.stop.price == (D(1220) if side == 'LONG' else D(1240))
    tiny = replace(result.budget, amount=D(599))
    assert plan(side=side, budget=tiny).nominal_size.quantity == 0


@pytest.mark.parametrize('contract', ['KQ.m@DCE.JM', 'JM88', 'JM888', 'JM8888', 'JM2613', 'JM2600', None])
def test_matching_nonphysical_identifiers_still_fail_closed(contract):
    with pytest.raises(ValueError, match='ORIGINAL_INITIAL_SIZING_IDENTITY'):
        plan(contract=contract)


def test_three_digit_physical_month_is_supported():
    assert plan(contract='SR601').contract == 'SR601'


@pytest.mark.parametrize('change', [
    {'contract': 'JM2609'}, {'frequency': '1d'}, {'side': 'SHORT'}, {'price': D(1230)},
    {'confirmed_at': AT + timedelta(microseconds=1)}, {'bar_end': AT + timedelta(minutes=15)},
    {'source_identity': ''},
])
def test_missing_matching_known_stop_fails_closed(change):
    with pytest.raises(ValueError, match='ORIGINAL_INITIAL_SIZING_STOP_UNPROVEN'):
        plan(stop=replace(plan().stop, **change))


@pytest.mark.parametrize('change', [
    {'trading_day': DAY - timedelta(days=1)}, {'confirmed_at': AT + timedelta(minutes=1)}, {'source_identity': ''},
])
def test_budget_must_be_approved_for_the_decision_day_in_time(change):
    with pytest.raises(ValueError, match='ORIGINAL_INITIAL_SIZING_BUDGET_UNPROVEN'):
        plan(budget=replace(plan().budget, **change))


def test_p3_first_reduction_is_independent_of_initial_size():
    assert [first_reduction_quantity(lots) for lots in (1, 2, 3, 4, 5, 6, 8)] == [0, 0, 0, 1, 1, 1, 2]


@pytest.mark.skipif(not all((audit.INPUT / n).exists() for n in audit.PINNED), reason='Local opened JM2605 audit sources required')
def test_archive_distinguishes_probes_rejected_quotes_and_fills():
    report = audit.audit()
    result = report['summary']
    assert result['simulated_trades'] == 9 and result['simulated_fills'] == 22
    assert report['accepted_original_technical_stops_for_nine_trades'] == 0
    assert result['fill_quantity_paths'] == {'4→3→0': 4, '4→0': 5}
    assert all(not row['opening']['protective_stop_active'] for row in report['trades'])
    assert result['opening_rejections'] == result['exit_unfilled_attempts'] == {'SLIPPAGE_OUTSIDE_BAR': 2}
    assert all(D(row['candidate_price']) > D(row['attempt_high']) and row['cost_at_candidate_is_hypothetical_if_rejected']
               for row in report['opening_rejections'])
    assert D(result['fees']) == D('503.352') and D(result['slippage_in_fill_prices_already']) == D(2160)
    assert result['probe_completed_close_episodes'] == 5 and result['loss_exceeds_opening_limit_count'] == 1
    worst, = [trade for trade in report['trades'] if trade['net_loss_exceeds_research_opening_limit']]
    assert D(worst['net']) == D('-6659.028')
    assert D(worst['opening']['account_risk_reservation']) == D('2909.844')
    assert worst['price_path']['first_completed_close_at_or_below_probe'] == '2026-01-12T06:37:00+00:00'
