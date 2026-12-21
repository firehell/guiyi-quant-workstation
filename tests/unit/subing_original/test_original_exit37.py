from datetime import datetime
from decimal import Decimal as D

import pytest

from scripts.research import subing_original_exit37 as study


@pytest.fixture(scope='module')
def audit():
    return study.audit()


def test_frozen_exit_coverage_and_net_attribution(audit):
    accounts = audit['accounts']
    assert audit['input_sha256'] == study.SHA36
    assert audit['factor_check']['verified_15m_bars'] == 981
    assert all(D(error) <= D('0.0000005') for error in audit['factor_check']['max_absolute_error'].values())
    assert [accounts[k]['totals']['losses'] for k in ('base', 'candidate', 'aligned')] == [6, 8, 7]
    assert [accounts[k]['totals']['market_minutes_le_60'] for k in ('base', 'candidate', 'aligned')] == [3, 4, 3]
    for name, expected in {'base': '-14964.108', 'candidate': '-16089.102', 'aligned': '-17302.656'}.items():
        totals = accounts[name]['totals']
        assert sum(D(item['net']) for item in totals['by_terminal_reason'].values()) == D(expected)
        assert sum(D(item['net']) for item in totals['by_exit_leg_reason'].values()) == D(expected)
    assert sum(len(a['long_b19']) for a in accounts.values()) == 11


def test_strict_ema_priority_and_blocked_next_minute(audit):
    accounts = audit['accounts']
    assert sum(a['totals']['ema_priority_over_previous_break'] for a in accounts.values()) == 18
    assert sum(a['totals']['ema_priority_over_adverse_cross'] for a in accounts.values()) == 7
    attempts = []
    for account in accounts.values():
        for row in account['rounds']:
            for exit_ in row['exits']:
                trigger, fill = exit_['trigger'], exit_['fill']
                assert datetime.fromisoformat(trigger['confirmed_at']) < datetime.fromisoformat(fill['at'])
                if exit_['group'] == 'MANAGING_EMA21':
                    assert trigger['strict_ema'] and fill['remaining'] == 0
                attempts.extend(exit_['attempts'])
    assert len(attempts) == 4
    assert all(item['reason'] == 'SLIPPAGE_OUTSIDE_BAR' for item in attempts)


def test_time_exit_and_unresolved_short_do_not_create_new_intents(audit):
    aligned = audit['accounts']['aligned']
    timeout, = [r for r in aligned['rounds'] if r['terminal_group'] == '1450_REMAINING_LOSS']
    assert D(timeout['exits'][-1]['trigger']['residual_gross']) == D('-630')
    assert timeout['exits'][-1]['fill']['quantity'] == 3
    assert timeout['first_unproven']['reasons'] == ['S1_CONSECUTIVE_SECOND_HIGH_ACTION_UNCONFIRMED']
    assert timeout['first_cross_account_difference']['candidate']['status'] == 'P7_PRODUCT_NET_LOSS_STREAK'
    winning, = [r for r in audit['accounts']['candidate']['rounds'] if D(r['net']) > 0]
    assert winning['first_unproven']['remaining'] == 1
    assert winning['exits'][-1]['group'] == 'MANAGING_EMA21'


def test_reason_classifier_keeps_stronger_exit_when_reasons_coincide():
    assert study._category([study.P9, study.B19, 'JM_15M_FIRST_PREVIOUS_LOW']) == 'INITIAL_PROTECTION'
    assert study._category([study.B19, 'JM_15M_FIRST_PREVIOUS_LOW']) == 'MANAGING_EMA21'
    with pytest.raises(ValueError, match='EXIT37_UNCLASSIFIED_EXIT'):
        study._category(['unknown'])
