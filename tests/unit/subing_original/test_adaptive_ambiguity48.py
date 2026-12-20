from decimal import Decimal as D

import pytest

from scripts.research import subing_adaptive_ambiguity48 as ambiguity


@pytest.fixture(scope='module')
def report():
    return ambiguity.report()


def test_only_one_fixed_round_and_four_conditions_per_cost(report):
    assert report['single_round_only'] is True and report['author_action'] is None
    assert report['contract'] == 'JM2405'
    assert report['admitted_signal'] == '2024-01-30T03:30:00+00:00'
    for rows in report['paths'].values():
        assert [x['reduction'] for x in rows] == [0, 1, 2, 3]
        assert all(x['status'] == 'CLOSED' and x['remaining'] == 0 for x in rows)
        assert all(x['opening_before_fork'] == 3 for x in rows)
        assert [x['quantity_at_original_clear'] for x in rows] == [3, 2, 1, 0]
        prefix = [(f['quantity'], f['price'], f['fee'], f['fill_at']) for f in rows[0]['fills'][:2]]
        assert all([(f['quantity'], f['price'], f['fee'], f['fill_at']) for f in x['fills'][:2]] == prefix
                   for x in rows)
        assert all(sum(f['quantity'] for f in x['fills'][1:]) == 4 for x in rows)


def test_zero_base_reproduces_original_receipts_and_net(report):
    baseline = report['paths']['base'][0]
    assert D(baseline['closed_net']) == D('12605.997')
    assert D(baseline['fees']) == D('84.003')
    assert [x['fill_at'] for x in baseline['fills']] == ['2024-01-30T05:31:00+00:00',
                                                       '2024-01-31T02:46:00+00:00',
                                                       '2024-02-01T02:31:00+00:00']
    assert [x['fee_kind'] for x in baseline['fills']] == ['open', 'close', 'close']
    all_size = report['paths']['base'][3]
    assert D(all_size['difference_to_zero']) == D('-450.045')
    assert all_size['quantity_at_original_clear'] == 0
    assert len(all_size['fills']) == 3


def test_three_ticks_waits_for_first_valid_buy_quote(report):
    high = report['paths']['high'][1]
    retries = high['retry_quotes']
    first = retries[0]
    assert first['event']['at'] == '2024-01-31T03:01:00+00:00'
    assert first['event']['reason'] == 'SLIPPAGE_OUTSIDE_BAR'
    assert D(first['quote']) == D('1728.5') > D(first['high']) == D('1728')
    assert high['fills'][2]['fill_at'] == '2024-01-31T03:02:00+00:00'
    assert D(high['fills'][2]['price']) == D('1726.5')
    assert high['original_clear_at'] == '2024-02-01T02:15:00.000001+00:00'
    assert high['fills'][3]['fill_at'] == '2024-02-01T02:32:00+00:00'
    assert D(high['closed_net']) == D('12192.024')
