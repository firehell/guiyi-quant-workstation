from datetime import datetime
from decimal import Decimal as D

import pytest

from scripts.research import subing_adaptive_exit40 as study


@pytest.fixture(scope='module')
def audit():
    return study.audit()


def test_frozen_development_reference_profit_and_observability(audit):
    totals = audit['reference_round_counts']
    assert totals['rounds'] == 12
    assert totals['ever_positive'] == totals['ever_positive_after_estimated_close_fee'] == 11
    assert totals['ever_positive_then_net_loss'] == 10
    assert totals['manager_positive_net'] == totals['manager_positive_remaining_net'] == 8
    assert totals['proven_r'] == 12
    assert totals['thresholds_touched'] == {'0.5': 1, '1': 0, '1.5': 0, '2': 0}
    assert 'final_net' not in totals
    assert sum(a['totals']['rounds'] for w in audit['windows'].values() for a in w['accounts'].values()) == 52


def test_each_mark_uses_current_remaining_lots_and_never_double_counts_slippage(audit):
    for window in audit['windows'].values():
        for account in window['accounts'].values():
            rows = account['rounds']
            assert sum(D(r['fees']) for r in rows) == D(account['totals']['fees'])
            assert sum(D(r['final_net']) for r in rows) == D(account['totals']['final_net'])
            for round_ in rows:
                path = round_['minute_path']
                assert path[-1]['quantity'] == 0 and D(path[-1]['net_mark']) == D(round_['final_net'])
                assert D(round_['embedded_slippage']) == 2 * round_['initial_quantity'] * D(30)
                assert all(D(row['net_mark']) == (D(row['settled_gross']) + D(row['remaining_gross']) - D(row['paid_fees']))
                           for row in path)
                assert all(datetime.fromisoformat(row['known_at']) == datetime.fromisoformat(row['at']) + study.TICK_CLOCK
                           for row in path)


def test_p6_distance_is_based_on_actual_filled_price_and_original_formula(audit):
    row = audit['windows']['36']['accounts']['base']['rounds'][0]
    risk = row['initial_protection']
    assert row['side'] == 'SHORT' and D(row['actual_open_price']) == D('1063')
    assert D(risk['price']) == D('1098.574357') and D(risk['execution_protection']) == D('1099')
    assert D(risk['risk_unit']) == (D('1098.574357') - D('1063')) * 4 * 60
    assert D(risk['risk_unit']) != D('7252.056')
    one_touch, = [item for item in audit['windows']['37']['accounts']['base']['rounds']
                  if item['metrics']['first_r_touch']['0.5']['state'] == 'TOUCHED']
    evidence = one_touch['metrics']['first_r_touch']['0.5']
    first = next(bar for bar in one_touch['minute_path'] if bar['at'] == evidence['at'])
    assert evidence['known_at'] == first['known_at']
    assert D(first['net_mark']) >= D(evidence['threshold'])
    assert all(D(bar['net_mark']) < D(evidence['threshold'])
               for bar in one_touch['minute_path'] if bar['at'] < evidence['at'])


def test_missing_protection_does_not_invent_r():
    at = datetime.fromisoformat('2026-01-09T10:46:00+08:00')
    one = dict(at=at, known_at=at+study.TICK_CLOCK, quantity=1, net_mark=D('125'), gross_mark=D('130'),
               net_after_estimated_close_fee=D('118'), remaining_net_after_estimated_close_fee=D('118'),
               manager_observation=None)
    risk = study._protection(None, None, None)
    result = study._metrics([one], risk, D('-20'))
    assert result['positive_before_net_loss'] and result['gross_mfe'] == D('130') and result['mfe'] == D('125')
    assert all(row['state'] == 'UNPROVEN_PROTECTION' and row['known_at'] is None
               for row in result['first_r_touch'].values())
