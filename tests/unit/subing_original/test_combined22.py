from datetime import datetime
from decimal import Decimal

import pytest

from scripts.research import subing_original_combined22 as study


@pytest.fixture(scope='module')
def report():
    return study.replay()


def test_all_35_original_training_signals_and_11_requests_replay_without_new_orders(report):
    assert report['window'] == ['2025-12-05', '2026-02-05']
    assert report['total'] == {
        'BLOCKED_BY_NEW_ENTRY_SCREEN': 16,
        'BLOCKED_BY_P7_ON_OLD_ACCOUNT_PREFIX': 7,
        'OLD_SIGNAL_DID_NOT_AUTHORIZE_OPEN': 9,
        'COMPATIBLE_NECESSARY_CONDITIONS_ONLY': 3,
    }
    assert report['old_requests'] == {
        'BLOCKED_BY_NEW_ENTRY_SCREEN': 2,
        'BLOCKED_BY_P7_ON_OLD_ACCOUNT_PREFIX': 6,
        'COMPATIBLE_NECESSARY_CONDITIONS_ONLY': 3,
    }
    assert report['new_intents'] == report['new_fills'] == report['additional_budget_or_funding_assumptions'] == []
    assert report['independent_score'] is None
    for row in report['rows']:
        assert row['independently_qualified'] is False and row['new_intent'] is None
        assert all(datetime.fromisoformat(frame['fact']['bar_end']) < datetime.fromisoformat(row['at'])
                   for frame in row['prior_market'].values())
        assert row['p7']['daily'] == 'RECHECK_DAILY_RISK'
    for row in (r for r in report['rows'] if r['old_request_id'] is not None):
        assert row['previous_account']['positions'] == row['previous_account']['pending_opens'] == []
        assert row['p6']['target_lots'] == 4
        assert Decimal(row['p6']['target_loss']) > 0
        assert row['p6']['capital_check'] is None


def test_streak_is_known_after_third_final_fill_with_a16_and_j2_kept_separate(report):
    requests = {row['at']: row for row in report['rows'] if row['old_request_id'] is not None}
    before = requests['2026-01-09T02:45:00+00:00']
    after = requests['2026-01-12T06:30:00+00:00']
    assert before['p7']['product'] == 'RECHECK_PRODUCT_RISK'
    assert after['p7']['product'] == 'PRODUCT_PAUSED'
    assert after['p7']['stopped_products_before'] == [['jm', '2026-01-09']]
    assert after['p7']['recovery_product'] is None
    a16 = 'A16_STRICT_PRIOR_30M_AND_60M_SLOPES_OPPOSE'
    assert requests['2025-12-24T02:00:00+00:00']['a22']['reasons'] == [a16]
    both = requests['2026-01-30T13:30:00+00:00']
    assert a16 in both['a22']['reasons'] and both['p7']['product'] == 'PRODUCT_PAUSED'
    assert sum(row['p7']['product'] == 'PRODUCT_PAUSED' for row in requests.values()) == 7
    assert any('J2_LOCAL_EMA21_MUST_RISE' in row['a22']['reasons'] for row in report['rows'])
    for row in (r for r in requests.values() if r['classification'] == 'COMPATIBLE_NECESSARY_CONDITIONS_ONLY'):
        assert row['a22']['status'] == 'WAIT_EVIDENCE'
        assert 'NEAR_ZERO_AND_FULL_ENTRY_QUALIFICATION_NOT_ESTABLISHED' in row['a22']['reasons']
