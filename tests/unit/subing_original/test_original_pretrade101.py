from datetime import datetime, timezone
from decimal import Decimal as D
from types import SimpleNamespace

import pytest

from scripts.research import subing_original_execution101 as execution
from scripts.research import subing_original_pretrade101 as audit


def when(month, day):
    return datetime(2024, month, day, tzinfo=timezone.utc)


def test_order_bounds_do_not_prove_a_daily_cap_or_transfer_to_another_day():
    day = when(1, 25).date()
    rules = {('SH2405', day): (1, 100, 'reviewed')}
    terms = SimpleNamespace(minimum_qty=1, maximum_qty=100)
    observed = execution.bounds_evidence('sh', 'SH2405', day, terms, {}, rules)
    assert observed['cap'] is None and observed['cap_status'] == 'DAILY_CAP_UNPROVEN'
    assert execution.bounds_evidence('sh', 'SH2405', when(1, 26).date(), terms, {}, rules) is None
    terms.maximum_qty = 101
    with pytest.raises(ValueError, match='EXECUTION101_SH_BOUND_CONFLICT'):
        execution.bounds_evidence('sh', 'SH2405', day, terms, {}, rules)


def filled(contract, stamp, settled, gross, distance='RANK59_NEAR'):
    return audit.Case(contract, 'LONG', stamp.date().isoformat(), stamp, distance, 'AT_OR_BELOW_REFERENCE',
                      D(4800), '5000', 'QUEUED', None, 'CLOSED', settled, D(gross), D(10), D(0))


def test_planned_risk_includes_cost_and_treats_budget_equality_as_within():
    assert audit.planned_risk(dict(planned=4, cost_per_lot='1250', budget='5000')) == (
        'AT_OR_BELOW_REFERENCE', D(5000))
    assert audit.planned_risk(dict(planned=4, cost_per_lot='1250.01', budget='5000')) == (
        'ABOVE_REFERENCE', D('5000.04'))
    assert audit.planned_risk(dict(planned=4, budget='5000')) == (None, None)
    with pytest.raises(ValueError, match='PREORDER_RISK'):
        audit.planned_risk(dict(planned=4, cost_per_lot='NaN', budget='5000'))


def test_forward_uses_neither_target_contract_nor_exit_at_or_after_cutoff():
    before = when(4, 2)
    target = filled('JM2405', before, when(4, 3), 400)
    rows = [filled('JM2405', when(2, 1), when(2, 2), -100),  # Entire target contract excluded.
            filled('JM2401', when(1, 1), when(1, 2), 5),  # Positive gross, negative net.
            filled('JM2401', when(1, 2), when(1, 3), 100, 'FENCE_ONLY_NEAR'),
            filled('JM2401', when(3, 28), before, 100),
            filled('JM2401', when(3, 29), when(4, 3), 100), target]
    cutoff = dict.fromkeys(('2024Q1',), when(1, 1)) | {'2024Q2': before}
    full = audit.forward(rows, cutoff, 'distance', exclude_contract=False)['rows'][-1]
    removed = audit.forward(rows, cutoff, 'distance', exclude_contract=True)['rows'][-1]
    assert (full['training'], full['training_same'], full['prediction'], full['baseline']) == (3, 2, D('.25'), D('.4'))
    assert (removed['training'], removed['training_same'], removed['prediction'], removed['baseline']) == (
        2, 1, D(1)/3, D('.5'))
    assert removed['last_training_exit'] == when(1, 3)


def test_unclosed_and_unfilled_are_kept_out_of_win_labels():
    from dataclasses import replace

    winner = filled('JM2401', when(1, 1), when(1, 2), '110')
    live = replace(winner, outcome='OPEN_AT_END', settled_at=None, floating=D(220))
    rejected = replace(live, outcome='NO_FILL', gross=None, fees=None, floating=None,
                       unfilled_receipt='REJECTED:SLIPPAGE_OUTSIDE_BAR')
    panel = audit.aggregate([winner, live, rejected])
    assert (panel['requests'], panel['closed'], panel['wins'], panel['closed_net']) == (3, 1, 1, D(100))
    assert (panel['open'], panel['open_realized'], panel['open_floating']) == (1, D(100), D(220))
    assert panel['unfilled'] == {'REJECTED:SLIPPAGE_OUTSIDE_BAR': 1}


@pytest.mark.skipif(not (audit.fence.OUTPUT/f'{audit.REVIEW}.json').is_file(), reason='Local sealed candidate data')
def test_real_four_accounts_reconcile_and_forward_differences_use_matched_targets():
    result = audit.study()
    account = result['accounts']
    assert [r['totals']['closed'] for r in account.values()] == [234, 190, 305, 250]
    assert [r['totals']['open'] for r in account.values()] == [1, 1, 1, 1]
    assert [account[f'fence/{t}']['features']['distance']['all']['FENCE_ONLY_NEAR']['closed']
            for t in (1, 2)] == [86, 75]
    for name, r in account.items():
        for feature, panel in r['features'].items():
            for mode in ('forward', 'forward_other_contract'):
                forward = panel[mode]
                score = forward['brier']['all']
                assert score['n'] == forward['with_prediction']
                assert forward['total_closed'] == forward['with_prediction'] + forward['missing']
                assert all(row['last_training_exit'] < row['cap'] <= row['known']
                           for row in forward['rows'] if row['training'])
                if feature == 'distance' and name.startswith('rank59'):
                    assert score['prediction'] == score['baseline']
                else:
                    assert score['prediction'] > score['baseline']
