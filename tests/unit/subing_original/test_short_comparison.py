"""Coverage and tamper checks. No answer or individual prediction is printed."""
from copy import deepcopy
from dataclasses import replace
from datetime import UTC, datetime
import json

import pytest

from scripts.research import subing_original_short_comparison as run
from scripts.research import subing_original_short_review as screen


@pytest.fixture(scope='module')
def replay():
    return run.build()


def test_declared_cohorts_and_six_columns(replay):
    body, events = replay
    assert len(body['events']) == 265
    assert len(body['selected']) + len(body['missing']) == 9
    assert not body['missing'] or len(body['missing']) == 1
    for key, row in body['events'].items():
        assert row['input_sha256'] == run.digest(run.encoded(events[key]))
        assert set(row['predictions']) == {x + '_' + y for x in ('confirmed', 'research', 'mirror')
                                           for y in ('actual', 'equal')}
        for mode in ('confirmed', 'research', 'mirror'):
            actual, equal = [row['predictions'][mode + '_' + s] for s in ('actual', 'equal')]
            assert actual['mode'] == equal['mode']
            a, b = actual['evidence'], equal['evidence']
            assert a['cross'] == b['cross']
            assert a['actual_volume'] == a['evaluated_volume'] == b['actual_volume']
            assert a['previous_volume'] == b['evaluated_volume']
            assert a['volume_scenario'] == 'ACTUAL' and b['volume_scenario'] == 'EQUAL_PREVIOUS'


def test_deterministic_sampling_excludes_old_days_and_predictions(replay):
    body, events = replay
    anchors, excluded = run.original_anchors(events)
    obs = {k: run.observation(v) for k, v in reversed(events.items())}
    assert run.select(events, obs, anchors, excluded) == (body['selected'], body['missing'])
    selected = [events[k] for k in body['selected']]
    identities = {(e['product'], e['trading_day']) for e in selected}
    assert len(identities) == len(selected) and not identities & excluded
    assert selected == sorted(selected, key=lambda e: (e['product'], run.DT(e['observed_at']), e['event_id']))


def test_wrong_leg_expired_daily_and_future_upper(replay):
    _, events = replay
    original = next(e for e in events.values() if e['frequency'] == '30m')
    e = deepcopy(original)
    e['context'][-2]['contract'] = 'JM9999'
    with pytest.raises(ValueError, match='CLOCK_OR_CONTRACT'):
        run.observation(e)
    e = deepcopy(original)
    e['higher']['60m'][-1]['confirmed_at'] = e['observed_at']
    with pytest.raises(ValueError, match='CLOCK_OR_CONTRACT'):
        run.observation(e)
    e = deepcopy(original)
    e['prior_trading_day'] = None
    assert run.observation(e).daily is None
    e = deepcopy(original)
    e['facts']['height_points'] = '0'
    with pytest.raises(ValueError, match='FACT_DIFFERENCE'):
        run.observation(e)


def test_sampling_independent_of_later_realized_paths_and_volume_scenario(replay):
    _, events = replay
    cuts = {k: run.observation(e) for k, e in events.items()}
    anchors, excluded = run.original_anchors(events)
    for e in events.values():
        assert 'returns' not in e and 'decisions' not in e
    empty = {k: replace(o, previous_volume=None) for k, o in cuts.items()}
    chosen, missing = run.select(events, empty, anchors, excluded)
    assert not chosen and len(missing) == 9


def test_prediction_drift_is_rejected_before_display(tmp_path, monkeypatch, replay):
    body, _ = replay
    edited = dict(body, selected=list(reversed(body['selected'])))
    path = tmp_path / 'broken.json'
    path.write_bytes(run.encoded({'body': edited, 'sealed_at': datetime.now(UTC).isoformat()}))
    monkeypatch.setattr(run, 'LOCK', path)
    with pytest.raises(ValueError, match='REPLAY_DIFFERENCE'):
        run.verify()


@pytest.mark.skipif(not run.LOCK.exists(), reason='only render after the local batch is sealed')
def test_public_payload_only_contains_cutoff_market_cards():
    lock, _, ordered = run.verify()
    page = screen.build(lock, ordered).decode()
    for forbidden in ('OPEN_SHORT', 'WAIT_EVIDENCE', 'MIRROR_', 'predictions', 'geometry_source_ids', 'review_source_id'):
        assert forbidden not in page
    cards, _ = json.JSONDecoder().raw_decode(page.partition('const cards=')[2])
    assert len(cards) == len(ordered)
    for card in cards:
        assert set(card) == {'title', 'end', 'day', 'backgrounds', 'cross', 'ratio', 'image'}
        assert card['image'].startswith('data:image/svg+xml;base64,')
    assert 'checked="checked"' not in page
