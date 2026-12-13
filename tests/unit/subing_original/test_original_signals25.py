from dataclasses import replace
from datetime import datetime, timedelta
from hashlib import sha256
import json
from subprocess import run
import sys

import pytest

from scripts.research import subing_original_signals25 as signals


AT = datetime.fromisoformat('2026-02-03T13:15:00+00:00')


@pytest.fixture(scope='module')
def captured():
    if not (signals.inputs.OUTPUT / signals.inputs.SEAL_NAME).is_file():
        pytest.skip('Shared two-day archive unavailable')
    return signals.inputs.load()


@pytest.fixture(scope='module')
def full(captured):
    return signals.replay(captured)


def test_two_day_strict_and_frozen_decisions_remain_separate(full):
    data = (json.dumps(full, ensure_ascii=False, indent=2, sort_keys=True) + '\n').encode()
    assert sha256(data).hexdigest() == 'b46041003304f4f76c0fe3b897e917b4e7a1622e804814485ecf7ccd5dbcb0f3'
    summary = full['summary']
    assert (summary['products'], summary['minutes'], summary['cross_clocks'], summary['crosses']) == (15, 1110, 29, 83)
    assert summary['current_strict_statuses'] == {'WAIT_EVIDENCE': 83}
    assert summary['frozen_statuses'] == {'OPEN': 1, 'WAIT_EVIDENCE': 82}
    assert sum(summary['unsupported_scopes'].values()) == 79
    events = [row for batch in full['batches'] for row in batch['events']]
    open_, = [row for row in events if row['frozen']['status'] == 'OPEN']
    assert open_['frozen_basis'] == 'RECOMPUTED_AND_VERIFIED_AGAINST_SEAL'
    assert open_['condition_support']['status'] == 'PASS_KNOWN_NECESSARY'
    assert open_['condition_support']['upper_slopes'] == [['30m', '0.164971'], ['60m', '0.425895']]
    assert open_['condition_support']['slope'] == '1.941396'
    assert open_['ema21']['value'] == '1165.08603'
    assert open_['actual_volume'] == '159873.000000000000000000'
    assert len(open_['ema21']['source_identity']) == 64 and open_['ema21']['bar_source_identity'] == open_['event_id']
    assert all(row['intent'] is None and row['current_strict']['intent'] is None and row['frozen']['intent'] is None
               for row in events)
    assert sum(row['current_strict'].get('mode') == 'ORIGINAL_EVIDENCE' for row in events) == 3


@pytest.mark.parametrize('offset', (-1, 0))
def test_only_exact_inclusive_physical_prefix_matches_full(captured, full, offset):
    at = AT + timedelta(minutes=offset)
    prefix = signals.old.prefix(captured, at)
    expected = [batch for batch in full['batches'] if datetime.fromisoformat(batch['at']) <= at]
    assert signals.replay(captured, until=at)['batches'] == expected
    assert signals.replay(prefix, until=at)['batches'] == expected
    if offset == 0:
        prefix['rows']['jm']['15m'].pop()
        with pytest.raises(ValueError, match='MARKET_OR_EXACT_PREFIX_REQUIRED'):
            signals.replay(prefix, until=at)


def test_current_condition_fails_when_recomputed_old_model_disagrees(captured, monkeypatch):
    evaluator = signals.old.c.entry.evaluate_learned_entry

    def drift(*args, **kwargs):
        return replace(evaluator(*args, **kwargs), reasons=('ALTERED_REASON',))

    monkeypatch.setattr(signals.old.c.entry, 'evaluate_learned_entry', drift)
    with pytest.raises(ValueError, match='JM_FROZEN_MODEL_REPLAY_DRIFT'):
        signals.replay(captured, until=AT)


def test_stream_rejects_missing_minutes_rows_and_future_data_before_advancing(captured):
    view = signals.old.prefix(captured, AT)
    _, timeline, grouped, _, _ = signals.old._market(view, AT)
    stream = signals.SignalStream(captured, until=AT)
    first = timeline[0]
    with pytest.raises(ValueError, match='STREAM_CLOCK_MISMATCH'):
        stream.step(timeline[1], grouped.get(timeline[1], ()))
    with pytest.raises(ValueError, match='MISSING_COMPLETED_ENDPOINT_OR_CROSS'):
        stream.finish()
    with pytest.raises(ValueError, match='STREAM_COMPLETED_ROWS_MISMATCH'):
        stream.step(first, grouped[AT])
    for at in timeline[:-1]:
        stream.step(at, grouped.get(at, ()))

    rows = grouped[AT]
    product, freq, raw = rows[-1]
    for altered in (rows[:-1], (*rows, rows[0]),
                    (*rows[:-1], (product, freq, dict(raw, volume='0')))):
        with pytest.raises(ValueError, match='STREAM_COMPLETED_ROWS_MISMATCH'):
            stream.step(AT, altered)
    volume = raw['volume']
    try:
        raw['volume'] = '0'
        with pytest.raises(ValueError, match='STREAM_COMPLETED_ROWS_MISMATCH'):
            stream.step(AT, rows)
    finally:
        raw['volume'] = volume
    events = stream.step(AT, reversed(rows))
    assert events and any(row['frozen']['status'] == 'OPEN' for row in events)
    events[0]['ema21']['value'] = 'tampered-return-value'
    report = stream.finish()
    assert report['batches'][-1]['events'][0]['ema21']['value'] != 'tampered-return-value'
    with pytest.raises(ValueError, match='STREAM_CLOCK_MISMATCH'):
        stream.step(AT, rows)


def test_fresh_process_rebuilds_from_raw_prefix_then_handles_later_market(captured, full):
    _, timeline, groups, _, _ = signals.old._market(captured, until=None)
    cutoff = AT + timedelta(minutes=31)
    prefix = [(at.isoformat(), groups.get(at, ())) for at in timeline if at <= cutoff]
    suffix = [(at.isoformat(), groups.get(at, ())) for at in timeline if at > cutoff]
    worker = '''
import json
import sys
from datetime import datetime
from scripts.research import subing_original_signals25 as api

source = api.inputs.load(expected_sha256=api.inputs.MARKET_SHA)
stream = api.SignalStream(source)
prefix_events = [event for at, rows in json.loads(sys.stdin.readline())
                 for event in stream.step(datetime.fromisoformat(at), rows)]
suffix_events = [event for at, rows in json.loads(sys.stdin.readline())
                 for event in stream.step(datetime.fromisoformat(at), rows)]
print(json.dumps(dict(prefix=prefix_events, suffix=suffix_events, full=stream.finish())))
'''
    actual = json.loads(run((sys.executable, '-B', '-c', worker), check=True, capture_output=True, text=True,
                            input='\n'.join((json.dumps(prefix), json.dumps(suffix))) + '\n').stdout)
    assert actual['prefix'] == [row for batch in full['batches'] if datetime.fromisoformat(batch['at']) <= cutoff
                                for row in batch['events']]
    assert actual['suffix'] == [row for batch in full['batches'] if datetime.fromisoformat(batch['at']) > cutoff
                                for row in batch['events']]
    assert actual['full'] == full
