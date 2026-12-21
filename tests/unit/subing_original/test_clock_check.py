"""Adversarial checks on the registered JM development tape only."""
from datetime import timedelta

import pytest

from scripts.research import subing_original_clock_check as clock

c = clock.c


@pytest.fixture(scope='module')
def sample():
    return clock.data('development')


def test_declared_scope_precedes_all_calculation(sample):
    model, rows, start, stop, sources, _, days = sample
    with pytest.raises(ValueError, match='MINUTE_WINDOW'):
        c.replay(model, rows, start, sources, [], days, through=stop - timedelta(days=1))
    with pytest.raises(ValueError, match='MINUTE_WINDOW'):
        c._scope(rows, start, stop, [])
    with pytest.raises(ValueError, match='BAR_OUT_OF_SCOPE'):
        c._scope(rows, start, stop, days[:1] + days[2:])
    with pytest.raises(ValueError, match='SESSION_IDENTITY'):
        c._scope(rows, start, stop, [dict(days[0], contract='JM2609'), *days[1:]])
    with pytest.raises(ValueError, match='UNREGISTERED_WINDOW'):
        c.collect_minutes(None, start - timedelta(days=1), rows, through=stop)


def test_missing_daily_or_late_warmup_is_not_background(sample):
    _, rows, start, stop, _, _, days = sample
    with pytest.raises(ValueError, match='MISSING_TRADING_DAY'):
        c._scope(dict(rows, **{'1d': rows['1d'][:-1]}), start, stop, days)
    daily = rows['1d'].copy()
    first = next(i for i, r in enumerate(daily) if r['trading_day'] == str(start))
    daily[first - 1] = dict(daily[first - 1], bar_end=days[0]['sessions'][0]['end'])
    with pytest.raises(ValueError, match='WARMUP_OVERLAP'):
        c._scope(dict(rows, **{'1d': daily}), start, stop, days)
    daily[first - 1] = rows['1d'][first - 1]
    daily[first] = dict(daily[first], bar_end=days[0]['sessions'][0]['end'])
    with pytest.raises(ValueError, match='DAILY_ENDPOINT'):
        c._scope(dict(rows, **{'1d': daily}), start, stop, days)


def test_frame_and_minute_coverage(sample):
    _, rows, start, _, _, records, days = sample
    with pytest.raises(ValueError, match='MISSING_MINUTE'):
        clock.frames(rows, start, records[:-1], days)
    with pytest.raises(ValueError, match='FRAME_COVERAGE'):
        clock.frames(dict(rows, **{'30m': rows['30m'][:-1]}), start, records, days)
    with pytest.raises(ValueError, match='INVALID_EXECUTION_DAY'):
        clock.frames(rows, start, records, [dict(days[0], rank1=False), *days[1:]])


def test_prefix_cannot_consume_future_or_duplicate_observation(sample):
    model, rows, start, stop, _, records, days = sample
    warm, events = clock.frames(rows, start, records, days)
    settings = dict(model=c.entry.entry_model_payload(model), since=str(start), through=str(stop), scenario='base',
                    run_id='clock-negative-probe', warm=warm)
    stream = clock.ResearchStream(settings)
    stamp, day, raw, _ = events[0]
    future = next(item[-1] for item in events if '1d' in item[-1])
    with pytest.raises(ValueError, match='SOURCE_TIMING'):
        stream.step((stamp, day, raw, future))
    assert stream.count == 0
    stream.step(events[0])
    state = stream.fingerprint()
    with pytest.raises(ValueError, match='SOURCE_TIMING'):
        stream.step(events[0])
    assert stream.fingerprint() == state
    with pytest.raises(ValueError, match='RESTART_MISMATCH'):
        clock.restart(settings, events[:2], 1, 'wrong-digest', state)
    stream.step(events[1])
    clock.restart(settings, events[:2], 1, state, stream.fingerprint())


def test_training_snapshot_is_bound_to_reviewed_source(monkeypatch):
    original = c.load_inputs()
    monkeypatch.setattr(c, 'load_inputs', lambda: (*original[:3], {}))
    with pytest.raises(ValueError, match='TRAINING_IDENTITY'):
        clock.data('training')
