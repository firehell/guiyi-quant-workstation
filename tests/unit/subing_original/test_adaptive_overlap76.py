from datetime import datetime, timedelta, timezone

import pytest

from scripts.research import subing_adaptive_overlap76 as overlap


AT = datetime(2025, 9, 26, 6, 0, tzinfo=timezone.utc)


def decision(side='SHORT', opens=True):
    return dict(side=side, action='OPEN_'+side if opens else 'WAIT_EVIDENCE')


def grade(side='SHORT', qualified=True):
    return dict(side=side, independent_technical_qualification=qualified)


@pytest.mark.parametrize(('left', 'right', 'others', 'expected'), [
    (decision(), grade(), (), 'A26_30M_WITHIN_OBSERVED_PERIODS'),
    (decision(), grade('LONG', None), (), 'OPPOSITE_15M_30M'),
    (decision('LONG'), grade('LONG', None), (), '30M_LONG_UNPROVEN'),
    (decision(), grade(qualified=False), (), '30M_SHORT_NOT_QUALIFIED'),
    (decision(opens=False), grade(), (), '15M_NOT_QUALIFIED'),
    (decision(), grade(), [dict(frequency='60m', direction='LONG')], 'OPPOSITE_OTHER_PERIOD'),
    (decision(), grade(), [dict(frequency='1d', direction='SHORT')], 'HIGHER_SAME_CLOCK_UNRESOLVED'),
])
def test_a26_requires_independent_same_direction_and_leaves_wider_scope(left, right, others, expected):
    assert overlap.category(left,right,others) == expected


def test_cross_clock_binds_physical_contract_and_confirmation():
    cross = dict(product='jm', physical_contract='JM2601', frequency='30m', direction='SHORT',
                 bar_end=AT.isoformat(), confirmed_at=(AT+timedelta(microseconds=1)).isoformat(),
                 trading_day='2025-09-26', source='30m-source')
    assert overlap.raw_identity(cross,'JM2601','30m',AT) == (AT, AT+timedelta(microseconds=1), '2025-09-26')
    with pytest.raises(ValueError, match='CROSS_IDENTITY'):
        overlap.raw_identity(cross,'JM2509','30m',AT)
    with pytest.raises(ValueError, match='CROSS_IDENTITY'):
        overlap.raw_identity(dict(cross,confirmed_at=AT.isoformat()),'JM2601','30m',AT)


def test_qualified_index_accepts_wire_rows_and_never_uses_account_outcome():
    yes, no = 'A26_30M_WITHIN_OBSERVED_PERIODS', 'HIGHER_SAME_CLOCK_UNRESOLVED'
    row = {'at':AT.isoformat(), 'contract':'JM2601', '15m':decision(), 'category':yes,
           'accounts':[dict(actual_open=None)]}
    rejected = dict(row,contract='JM2509',category=no)
    assert overlap.qualified_pairs(dict(rows=[row,rejected])) == {('JM2601',AT,'SHORT'):row}
    with pytest.raises(ValueError, match='QUALIFIED_KEY'):
        overlap.qualified_pairs(dict(rows=[row,row]))


def test_account_offer_requires_matching_contract_direction_and_clock():
    attempt = dict(status='P7_PRODUCT_NET_LOSS_STREAK')
    book = dict(snapshot=({('JM2601','SHORT',AT):attempt}, {}), rounds={}, bases={})
    result = overlap.requests_at(book, 'JM2601', 'SHORT', AT, open_action=True, market=None)
    assert result['reason'] == attempt['status'] and result['actual_open'] is None
    assert overlap.requests_at(book, 'JM2601', 'LONG', AT, open_action=False, market=None)['status'] == 'NO_POLICY_OFFER'
    with pytest.raises(ValueError, match='OFFER_COVERAGE'):
        overlap.requests_at(book, 'JM2601', 'LONG', AT, open_action=True, market=None)
