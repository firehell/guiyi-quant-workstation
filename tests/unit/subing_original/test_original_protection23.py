from dataclasses import replace
from datetime import datetime
from decimal import Decimal as D

from scripts.research import subing_original_protection23 as probe


def test_p6_seven_distinct_given_entries_compare_the_same_order_and_time():
    result = probe.replay()
    assert not result['autonomous_entries'] and result['independent_score'] is None
    assert result['scope'] == 'GIVEN_SHORT_OPEN_ONLY' and D(result['comparison_trade_budget']) == 5000
    groups = result['groups']
    assert len({(row['at'], row['frequency']) for row in groups}) == len(groups) == 7
    assert sum(len(row['references']) for row in groups) == 10
    amounts = [D(row['fixed_budget_exposure']) for row in groups]
    assert (min(amounts), max(amounts)) == (D('5411.011200'), D('10376.260560'))
    for row in groups:
        plan = row['p6']
        assert plan['status'] == 'P6_RISK_ESTIMATED' and plan['target_lots'] == 4
        assert D(plan['formula_price']) == D(row['ema']) + 15
        assert D(plan['target_loss']) > D(result['comparison_trade_budget'])
        assert not row['fills'] and row['pending'] is False
        assert row['events'][-1]['reason'] == 'RESEARCH_PLANNED_RISK_LIMIT'
        other = row['p6_only']
        fill, = other['fills']
        assert fill['decision_id'] == row['events'][-1]['decision_id']
        assert fill['action'] == 'OPEN' and fill['contract'] == 'JM2605' and fill['side'] == 'SHORT'
        assert fill['quantity'] == 4 and D(fill['fee']) > 0
        assert datetime.fromisoformat(fill['fill_at']) > datetime.fromisoformat(row['at'])
        assert other['pending'] is False
    lunch = next(r for r in groups if r['at'] == '2026-01-15T03:30:00+00:00')
    assert lunch['p6_only']['fills'][0]['fill_at'] == '2026-01-15T05:31:00+00:00'


def test_given_sizing_condition_cannot_be_reused_for_a_different_request():
    at = datetime.fromisoformat('2026-01-15T03:30:00+00:00')
    request = probe.OpenRequest('case', 'jm', 'JM2605', 'SHORT', 4, at, D(1100), probe.PROBE, protective_stop=True)
    plan = probe.sizing.rule.SizingReview('P6_RISK_ESTIMATED', 4, D(1100), target_loss=D(6500))
    probe_account = probe._P6Probe(request, plan)
    fixed = probe.ledger.account.Account('fixed', probe.POLICY)
    assert not fixed._within_trade_budget(request, D(6500))
    assert probe_account._within_trade_budget(request, D(6500))
    for change in [dict(quantity=5), dict(risk_stop=D(1080)), dict(protective_stop=False),
                   dict(side='LONG'), dict(contract='JM2609'), dict(decision_id='different')]:
        assert not probe_account._within_trade_budget(replace(request, **change), D(6500))
