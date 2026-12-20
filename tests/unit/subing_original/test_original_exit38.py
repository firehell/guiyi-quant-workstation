from datetime import datetime
from decimal import Decimal as D

import pytest

from scripts.research import subing_original_exit38 as study


def _at(value):
    return datetime.fromisoformat(value)


@pytest.fixture(scope='module')
def report():
    return study.audit()


def _case(accounts, key, at):
    row, = [item for item in accounts[key]['rounds'] if item['first_unresolved']
            and _at(item['first_unresolved']['at']) == _at(at)]
    return row


def test_two_window_unresolved_coverage_and_signed_account_share(report):
    all_windows = report['windows']
    assert report['counts']['round_occurrences'] == 42
    assert report['counts']['unresolved_round_occurrences'] == 7
    assert report['counts']['distinct_unresolved_signals'] == 4
    expected = {
        '36': {'base': (1, '-4011.420'), 'candidate': (2, '-2597.385'), 'aligned': (2, '-4668.216')},
        '37': {'base': (0, '0'), 'candidate': (1, '-1644.783'), 'aligned': (1, '-1644.783')},
    }
    for version, items in expected.items():
        for key, (count, net) in items.items():
            totals = all_windows[version][key]['totals']
            assert totals['unresolved_rounds'] == count
            assert D(totals['net_in_unresolved_rounds']) == D(net)
            assert D(totals['net_in_unresolved_rounds']) + D(totals['net_in_other_rounds']) == D(totals['net'])


def test_february_nine_nonbreaking_rising_close_is_neither_pullback_nor_consecutive(report):
    for key in ('candidate', 'aligned'):
        row = _case(report['windows']['37'], key, '2026-02-09T10:15:00+08:00')
        gap = row['first_unresolved']
        assert gap['manager'] == '30m' and gap['bucket_minutes'] == 15
        assert gap['category'] == 'SHORT_SECOND_GAPPED_NO_LOWER_CLOSE'
        assert gap['label_has_false_adjacency'] and not gap['pullback_before']
        assert gap['intervening_managed_bars'] == 1
        middle, = [item for item in row['manager_prefix']
                   if _at(item['at']) == _at('2026-02-09T10:00:00+08:00')]
        assert D(middle['close']) == D('1137.5') > D(middle['previous_close']) == D('1135')
        assert not middle['previous_break'] and gap['previous_break'] and not gap['strict_ema']
        assert row['classified_observations'][0]['category'] == 'T5_TRANSFER_PROVED'
        assert row['classified_observations'][2]['category'] == 'A20_WAITING_ON_PRIOR_OBLIGATION'
        closing = row['proven_exit_legs'][-1]
        assert closing['group'] == '1450_REMAINING_LOSS' and closing['receipts'][0]['quantity'] == 3
        assert _at(closing['receipts'][0]['at']) == _at('2026-02-09T14:53:00+08:00')
        assert [item['status'] for item in closing['events']] == ['PENDING', 'UNFILLED', 'UNFILLED', 'FILLED']
        assert D(row['mark_to_later_execution']['mark_to_later_fill_before_fee']) == D('-540')


def test_last_lot_a20_known_and_fifteen_minute_third_break_remains_open(report):
    row = _case(report['windows']['36'], 'candidate', '2026-01-19T22:30:00+08:00')
    assert row['classified_observations'][0]['category'] == 'A20_LAST_LOT_WAIT_PROVED'
    assert row['first_unresolved']['category'] == 'SHORT_THIRD_ONE_LOT_OUTSIDE_S4'
    assert row['first_unresolved']['intervening_managed_bars'] == 8
    assert row['proven_exit_legs'][-1]['group'] == 'MANAGING_EMA21'
    assert D(row['net']) == D('1414.035')
    prior_gap = _case(report['windows']['36'], 'aligned', '2026-01-15T14:30:00+08:00')
    assert prior_gap['first_unresolved']['label_has_false_adjacency']
