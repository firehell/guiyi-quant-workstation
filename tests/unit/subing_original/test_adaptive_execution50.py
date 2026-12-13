from copy import deepcopy
from datetime import date, datetime, timedelta, timezone
from hashlib import sha256

import pytest

from scripts.research import subing_adaptive_execution50 as evidence


def test_eight_fixed_development_folds_and_plan():
    evidence.check_plan()
    assert list(evidence.FOLDS) == list(range(2, 10))
    assert evidence.FOLDS[2][0] == date(2024, 4, 1)
    assert evidence.FOLDS[9][1] == date(2026, 3, 31)
    for earlier, later in zip(range(2, 9), range(3, 10), strict=True):
        assert evidence.FOLDS[earlier][1] + timedelta(days=1) == evidence.FOLDS[later][0]


def event_basis():
    start = datetime(2024, 4, 1, 1, tzinfo=timezone.utc)
    end = start + timedelta(minutes=15)
    opening = dict(start=start, end=end)
    bars = [dict(high='1122', low='1102', close='1110') for _ in range(15)]
    bars[-1]['close'] = '1115.5'
    return dict(sessions=[opening], bars=bars), [
        dict(bar_end=end.isoformat(), high='1122.0', low='1102', close='1115.5')]


def test_minute_to_event_crosscheck_uses_physical_prices_and_close_clock():
    minute_proof, prior_event = event_basis()
    evidence._check_event_basis(minute_proof, prior_event)
    wrong_daily_price = deepcopy(prior_event)
    wrong_daily_price[0]['close'] = '1110'
    with pytest.raises(ValueError, match='EXEC50_EVENT_BASIS_OHLC'):
        evidence._check_event_basis(minute_proof, wrong_daily_price)
    outside_session = deepcopy(prior_event)
    outside_session[0]['bar_end'] = '2024-04-01T01:16:00+00:00'
    with pytest.raises(ValueError, match='EXEC50_EVENT_BASIS_CLOCK'):
        evidence._check_event_basis(minute_proof, outside_session)
    minute_proof['bars'].append(minute_proof['bars'][-1])
    with pytest.raises(ValueError, match='EXEC50_EVENT_BASIS_MINUTE_TAIL'):
        evidence._check_event_basis(minute_proof, prior_event)


def test_loader_validates_identity_and_rejects_incomplete_rank1(tmp_path, monkeypatch):
    monkeypatch.setattr(evidence, 'OUTPUT', tmp_path)
    with pytest.raises(ValueError, match='EXEC50_DIGEST'):
        evidence.read_fold('../etc')
    raw = b'{}'
    digest = sha256(raw).hexdigest()
    (tmp_path / (digest + '.json')).write_bytes(raw + b'\n')
    with pytest.raises(ValueError, match='EXEC50_SNAPSHOT_DRIFT'):
        evidence.read_fold(digest)
    state = dict(plan=evidence.PLAN, event_tape=evidence.TAPE, fold=2,
                 span=['2024-04-01', '2024-06-30'], status='RANK1_INPUT_BLOCKED')
    digest = evidence.store(state).stem
    with pytest.raises(ValueError, match='EXEC50_FOLD_INPUT_BLOCKED'):
        evidence.read_fold(digest)
    state['status'] = 'EXECUTION_INPUTS_COMPLETE'
    state['rank1'] = {'2026-04-01': 'JM2605'}
    digest = evidence.store(state).stem
    with pytest.raises(ValueError, match='EXEC50_FOLD_RANK1_SCOPE'):
        evidence.read_fold(digest)
