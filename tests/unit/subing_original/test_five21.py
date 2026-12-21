"""Regression on the sealed five-minute JM development cohort only."""
from datetime import date, datetime
from zoneinfo import ZoneInfo

import pytest

from app.market_data.research_inputs import payload_hash
from scripts.research import subing_original_five21 as study


@pytest.fixture(scope='module')
def verified():
    data = study.load()
    report = study.replay(data)
    assert study.REPORT.read_bytes() == study.inputs.encode(report)
    return data, report


def test_all_same_month_frequency_owners_and_old_test_identity(verified):
    data, report = verified
    assert len(data['segments']) == 10 and len(report['sources']) == 20 and not report['gaps']
    assert tuple(report['window']) == ('2023-01-01', '2025-12-31')
    assert data['segments'][-1]['through'] == '2025-12-31'
    assert report['historical_2024q1'] == {'identity': 'HISTORICAL_TEST_NO_NEW_OOS', 'completed': {'5m': 3954, '15m': 1318}}
    assert (report['total']['5m_completed'], report['total']['15m_completed']) == (49707, 16569)
    assert (report['total']['5m_death'], report['total']['15m_death']) == (1973, 641)
    assert len(report['upper_deaths']) == 641 and all(r['role'] == 'BACKGROUND_ONLY' for r in report['upper_deaths'])
    assert len(report['events']) == 1972 and report['total']['COURSE_SOURCE_DAY_5m'] == 1
    assert report['verified_prefix_checks'] == 59


def test_frozen_research_opens_do_not_become_original_approval(verified):
    _, report = verified
    assert not report['orders'] and report['independent_score'] is None and report['scoring_change'] is False
    opened = [row for row in report['events'] if row['action']['research'] == 'OPEN_SHORT']
    local = ZoneInfo('Asia/Shanghai')
    assert [(row['contract'], study.DT(row['end']).astimezone(local).strftime('%Y-%m-%d %H:%M')) for row in opened] == [
        ('JM2405', '2023-12-25 09:05'), ('JM2505', '2025-02-11 10:35'), ('JM2505', '2025-02-27 09:30')]
    for row in opened:
        assert row['action']['strict'] == 'WAIT_EVIDENCE'
        current, upper = row['market']['current'], row['market']['upper']
        assert current['contract'] == upper['contract']
        assert study.DT(upper['known']) < study.DT(current['end'])
        assert study.DT(row['prior_high_and_volume']['confirmed']) < study.DT(current['end'])
    assert report['total']['strict_WAIT_EVIDENCE'] + report['total']['strict_NO_OPEN_SHORT'] == len(report['events'])


def test_reverse_owned_endpoint_proof_rejects_deleted_row_even_with_recomputed_hashes(verified):
    data, _ = verified
    segment = data['segments'][0]
    series = segment['series'][0]
    rows = series['rows'][:-2] + series['rows'][-1:]
    changed = series | {'rows': rows, 'rows_sha256': payload_hash(rows), 'endpoints_sha256':
                         payload_hash(tuple((datetime.fromisoformat(row[0]), date.fromisoformat(row[1])) for row in rows))}
    altered = data | {'segments': [segment | {'series': [changed, segment['series'][1]]}, *data['segments'][1:]]}
    with pytest.raises(ValueError, match='FIVE21_MARKET_PREFIX_DRIFT'):
        study._validate(altered)


def test_unpinned_caller_input_cannot_claim_the_frozen_market_digest(verified):
    data, _ = verified
    segment = data['segments'][0]
    series = segment['series'][0]
    rows = [*series['rows'][:-1], [*series['rows'][-1][:-1], '999']]
    changed = series | {'rows': rows, 'rows_sha256': payload_hash(rows)}
    altered = data | {'segments': [segment | {'series': [changed, segment['series'][1]]}, *data['segments'][1:]]}
    with pytest.raises(ValueError, match='FIVE21_RAW_MARKET_DRIFT'):
        tuple(study.cohorts(altered))


def test_repeats_and_pending_public_identity_exclusions_are_separate(verified):
    data, report = verified
    pending_keys = study._public_overlap()
    assert pending_keys
    assert not any((row['contract'], study.DT(row['end'])) in pending_keys for row in report['events'])
    assert set(report['old_repeated_scope']) == {'CLASS19_ALREADY_SHOWN', 'PROBE19_ALREADY_REPLAYED', 'SHORT17_ALREADY_REPLAYED'}
    entry = next(bar for _, fast, _ in study.cohorts(data) for bar, owned in fast if owned)
    assert study._excluded(entry, {(entry.contract, entry.end)}) == 'UNDISCLOSED_PENDING_OVERLAP'
    assert study._excluded(entry, {('JM2409', entry.end)}) is None
