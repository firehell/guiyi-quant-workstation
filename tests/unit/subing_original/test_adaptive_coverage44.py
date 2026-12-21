from datetime import UTC, date, datetime
from types import SimpleNamespace

import pytest

from app.market_data.research_inputs import payload_hash
from scripts.research import subing_adaptive_coverage44 as coverage


def test_registered_windows_and_protocol():
    coverage.check_plan()
    assert coverage.WINDOWS == {'2023': ('2023-01-01', '2023-12-31'),
                                '2024q1': ('2024-01-01', '2024-03-31')}
    assert len(coverage.TRADING_PRODUCTS) == 15
    assert coverage.FREQUENCIES == ('15m', '30m', '60m', '1d')


def test_shared_receipts_keep_interruption_separate():
    summary = {'runs': [{'frequency': '30m', 'status': status} for status in
                       ('COMPLETE', 'VALUATION_OR_EXIT_UNVERIFIED', 'SIGNAL_INPUTS_INSUFFICIENT')]}
    audit = {'runs': 2, 'runs_verified': {
        '30m-first.json': {'verification': {'interrupted': False}},
        '30m-second.json': {'verification': {'interrupted': True}},
    }}
    result = coverage._account_coverage(summary, audit)
    assert result['30m']['audited'] == {'complete': 1, 'interrupted': 1}
    assert result['15m']['audited'] == {}
    with pytest.raises(ValueError, match='COVERAGE44_RECEIPT_COUNT'):
        coverage._account_coverage(summary, dict(audit, runs=3))


def test_product_carries_execution_gaps_across_price_frequencies():
    seg = dict(contract='JM2405', selected_since='2024-01-02', selected_through='2024-03-29',
               market_status='VERIFIED', price_bars=100, trading_day_count=58)
    row = dict(product='jm', mapping_status='VERIFIED', eligible_since='2024-01-01',
               frequencies={f: [seg] for f in ('30m', '60m', '1d')})
    current = dict(contract='JM2405', since='2024-01-02', through='2024-03-29',
                   rank1=True, status='VERIFIED', endpoint_count=1_000, order_upper_days_unproven=['2024-01-02'])
    old = dict(contract='JM2401', since='2024-01-02', through='2024-01-02',
               rank1=False, status='DATA_INSUFFICIENT')
    checked = coverage._product(row, [current, old])
    assert checked['pricing']['30m']['status'] == 'VERIFIED'
    assert checked['pricing']['15m']['status'] == 'NOT_CERTIFIED'
    assert checked['order_upper_days_unproven'] == checked['outgoing_switches'] == 1
    assert checked['outgoing_verified'] == 0
    with pytest.raises(ValueError, match='COVERAGE44_PRODUCT_SEGMENTS'):
        coverage._product(row, [dict(current, contract='JM2409')])


def test_15m_scope_cannot_substitute_other_trading_day(monkeypatch):
    day = date(2024, 1, 2)
    session = SimpleNamespace(start=datetime(2024, 1, 2, 1, tzinfo=UTC), end=datetime(2024, 1, 2, 7, tzinfo=UTC))
    market = SimpleNamespace(
        session_windows=lambda **_: (session,),
        expected_contract_replay_endpoints=lambda **kwargs: [(session.end, day)] if 'since' in kwargs else [],
    )
    row = dict(contract='JM2405', selected_since=str(day), selected_through=str(day),
               trading_days_sha256=payload_hash([date(2024, 1, 3)]))

    def forbidden(*args):
        pytest.fail('mismatched date must fail before prices are queried')

    monkeypatch.setattr(coverage.phase2, 'read_range', forbidden)
    checked = coverage._m15_segment(market, 'jm', row)
    assert checked['market_status'] == 'DATA_INSUFFICIENT'
    assert checked['market_diagnostic']['code'] == 'COVERAGE44_15M_TRADING_DAY_DRIFT'
    assert checked['warmup_status'] == 'WARMING'
