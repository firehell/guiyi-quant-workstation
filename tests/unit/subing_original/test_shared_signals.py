from datetime import datetime, timedelta

import pytest

from scripts.research import subing_original_shared_inputs as inputs
from scripts.research import subing_original_shared_signals as signals


@pytest.fixture(scope='module')
def captured():
    if not (inputs.OUTPUT / inputs.SEAL_NAME).is_file():
        pytest.skip('Shared two-day archive not available')
    return inputs.load()


@pytest.fixture(scope='module')
def full(captured):
    return signals.replay(captured)


def test_shared_original_clock_scans_every_verified_market_group(full):
    assert not full['executable'] and full['model_sha256'] == signals.c.MODEL_SHA
    summary = full['summary']
    assert (summary['products'], summary['physical_minute_clocks'], summary['cross_clocks'], summary['crosses']) == (
        15, 1110, 29, 83,
    )
    assert summary['statuses'] == {'WAIT_EVIDENCE': 82, 'OPEN': 1}
    assert summary['strict_short_statuses'] == {'WAIT_EVIDENCE': 3}
    assert summary['reason_counts']['SCOPE_NOT_REVIEWED'] == 79
    assert summary['reason_counts']['SIGNED_NEAR_OR_FAR_BRACKET_UNPROVEN'] == 3
    assert all(not summary[key] for key in ('autonomous_entry_intents', 'orders', 'fills'))
    assert len(full['input_coverage']) == 15 and all(
        set(periods) == set(signals.FREQUENCIES) and all(
            row['status'] == 'VERIFIED' and row['scan']['READY_BARS'] == row['completed_bars']
            for row in periods.values()
        ) for periods in full['input_coverage'].values()
    )
    clocks = full['batches']
    assert [c['at'] for c in clocks] == sorted({c['at'] for c in clocks})
    events = [e for c in clocks for e in c['events']]
    assert len(events) == len({e['event_id'] for e in events})
    assert all(e['bar_end'] == e['confirmed_at'] == c['at'] and e['trading_day'] == c['trading_day']
               for c in clocks for e in c['events'])
    open_, = [e for e in events if e['status'] == 'OPEN']
    assert (open_['product'], open_['contract'], open_['frequency'], open_['side']) == ('jm', 'JM2605', '15m', 'LONG')
    assert open_['bar_end'] == '2026-02-03T13:15:00+00:00'
    assert open_['trading_day'] == '2026-02-04'
    assert open_['learned']['intent'] is None and not open_['learned']['counterfactual']
    assert open_['reasons'] == ['FROZEN_SIGNED_NEAR_SUPPORT', 'SUPPORTIVE_LOCAL_RISING', 'MULTI_CHART_VOLUME_SUPPORT']
    assert open_['daily_context_last_end'] == '2026-02-03T07:00:00+00:00'


@pytest.mark.parametrize('endpoint', [
    '2026-02-03T13:14:00+00:00',
    '2026-02-03T13:15:00+00:00',
    '2026-02-04T07:00:00+00:00',
])
def test_exact_physical_prefix_matches_full_replay(captured, full, endpoint):
    at = datetime.fromisoformat(endpoint)
    truncated = signals.prefix(captured, at)
    assert truncated['days'] == captured['days']
    assert all(signals.c.end(row) <= at for periods in truncated['rows'].values() for rows in periods.values() for row in rows)
    actual = signals.replay(truncated, until=at)
    assert actual['batches'] == [batch for batch in full['batches'] if batch['at'] <= endpoint]


def test_missing_completed_period_and_unfiltered_future_bars_fail_closed(captured):
    at = datetime.fromisoformat('2026-02-03T13:15:00+00:00')
    future = signals.prefix(captured, at + timedelta(minutes=1))
    with pytest.raises(ValueError, match='MINUTE_ORDER'):
        signals.replay(future, until=at)
    cut = signals.prefix(captured, at)
    cut['rows']['jm']['15m'].pop()
    with pytest.raises(ValueError, match='COMPLETED_PERIOD_COVERAGE jm:JM2605:15m'):
        signals.replay(cut, until=at)


def test_declared_data_gap_is_separate_from_no_cross(captured):
    at = datetime.fromisoformat('2026-02-03T13:15:00+00:00')
    cut = signals.prefix(captured, at)
    gap = {'status': 'DATA_INSUFFICIENT', 'reason': 'GIVEN_UNAVAILABLE_COVERAGE'}
    cut['gaps'] = dict(cut['gaps'], jm={'15m': gap})
    report = signals.replay(cut, until=at)
    assert report['input_coverage']['jm']['15m'] == gap
    assert not any(e['product'] == 'jm' and e['frequency'] == '15m'
                   for batch in report['batches'] for e in batch['events'])
