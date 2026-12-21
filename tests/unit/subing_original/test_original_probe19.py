from copy import deepcopy
from decimal import Decimal as D

import pytest

from scripts.research import subing_original_probe19 as probe


@pytest.fixture(scope='module')
def market():
    if not probe.ARCHIVE.is_file():
        pytest.skip('local read-only probe archive unavailable')
    return probe.load()


def test_sealed_exact_jm_training_prefix_and_current_higher_period_scope(market):
    assert market['window'] == ['2025-12-05', '2026-02-05']
    assert not market['gaps'] and len(market['metadata']['days']) == 43
    assert all(day['rank1'] == 'JM2605' for day in market['metadata']['days'])
    assert [(s['frequency'], s['listed'], len(s['rows'])) for s in market['series']] == [
        ('5m', '2025-05-20', 12279), ('15m', '2025-05-20', 4093),
    ]
    bad = deepcopy(market)
    bad['series'][0]['rows'][-1]['bar_end'] = '2026-02-05T07:05:00+00:00'
    with pytest.raises(ValueError, match='PROBE19_SERIES_IDENTITY'):
        probe._validate(bad)


def test_sealed_replay_and_exact_trade_reasons(market):
    report = probe.replay()
    assert probe.capture_source.encode(report) == probe.REPORT.read_bytes()
    assert report['aggregates'] == {'1m': 14715, '5m': 2943, '15m': 981}
    assert report['strictly_before_15m_context_rows'] == report['completed_rows'] == 2943
    assert report['actual_death_rows'] == len(report['events']) == 116
    assert report['research_counts'] == {'NO_OPEN_SHORT': 40, 'OBSERVE': 19, 'WAIT_EVIDENCE': 57}
    assert report['strict_counts'] == {'NO_OPEN_SHORT': 40, 'WAIT_EVIDENCE': 76}
    assert report['status'] == 'VERIFIED_RESEARCH_ONLY' and not report['independent_15m_entry_supported']
    assert report['verified_prefix_checks'] == 8 and not report['scoring_change'] and not report['orders']
    for event in report['events']:
        current, upper, previous = (event['market'][key] for key in ('current', 'upper', 'upper_previous'))
        assert probe.DT(previous['known']) < probe.DT(upper['known']) < probe.DT(current['end'])
        assert upper['contract'] == current['contract'] == previous['contract'] == 'JM2605'
        assert all(probe.DT(event['end']).isoformat() <= s['rows'][-1]['bar_end'] for s in market['series'])
    example, = [e for e in report['events'] if e['end'] == '2025-12-31T03:25:00+00:00']
    assert example['action']['reason'] == 'NO_MATCHED_VOLUME_DECISION'
    assert D(example['market']['current']['volume']) / D(example['market']['previous']['volume']) < D(3815) / D(470)


def test_missing_mds_frequency_never_falls_back_to_15m_or_a_partial_window(market, monkeypatch):
    bad = deepcopy(market)
    bad['series'][0].pop('rows')
    bad['series'][0]['status'] = 'DATA_INSUFFICIENT'
    monkeypatch.setattr(probe, 'load', lambda: bad)
    result = probe.replay()
    assert result['status'] == 'DATA_INSUFFICIENT' and result['gaps'][0]['frequency'] == '5m'
    assert result['events'] == result['orders'] == []


def test_proven_1m_session_gap_and_inconsistent_canonical_values_fail_closed(market):
    days, rows = probe._old_source(minutes=True)
    with pytest.raises(ValueError, match='PROBE19_MINUTE_ENDPOINTS'):
        probe._aggregations(market, days, rows[1:])
    bad = deepcopy(market)
    first, *_ = (row for row in bad['series'][0]['rows'] if row['trading_day'] == '2025-12-05')
    first['volume'] = str(D(first['volume']) + 1)
    with pytest.raises(ValueError, match='PROBE19_OHLCV_OR_ENDPOINT_MISMATCH 5m'):
        probe._aggregations(bad, days, rows)
