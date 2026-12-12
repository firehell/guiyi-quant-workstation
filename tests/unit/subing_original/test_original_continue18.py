"""Use released development prefixes only. No new answers, live data or future blind candles."""
from datetime import date, datetime, UTC
from importlib.util import find_spec
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from scripts.research import subing_original_continue18 as follow


def test_unanswered_seals_neither_branch_and_never_fetches(tmp_path, monkeypatch):
    monkeypatch.setattr(follow.owner, 'RECEIPTS', ())
    monkeypatch.setattr(follow, 'OUT', tmp_path / 'no_side_effects')
    monkeypatch.setattr(follow.w.blind, 'read_case', lambda *a, **k: pytest.fail('next date requested'))
    monkeypatch.setattr(follow.h, 'readonly_source', lambda *a, **k: pytest.fail('next minute requested'))
    assert follow.capture() == {'status': 'WAIT_FOR_INDEPENDENT_N2', 'sha256': None}
    with pytest.raises(ValueError, match='RENDER_LOCK'):
        follow.render(None)
    assert not follow.OUT.exists()


def test_incomplete_replay_cannot_create_a_new_commitment(tmp_path):
    packet = dict(identity={}, first_management={'status': 'AWAITING_ANSWER'},
                  opening={'status': 'OPEN_FILLED'}, model_commit=follow.h.MODEL,
                  execution_version='test-only', risk_probe_points='10', status='AWAITING_ANSWER')
    with pytest.raises(ValueError, match='NOT_SEALED'):
        follow._store_holding(tmp_path, packet, replay_only=True)
    assert not list(tmp_path.iterdir())
    status, digest = follow._store_holding(tmp_path, packet)
    assert follow._store_holding(tmp_path, packet, replay_only=True) == (status, digest)
    marker = tmp_path / 'locks/step-0001.sha256'
    marker.rename(tmp_path / 'held-marker')
    with pytest.raises(ValueError, match='NOT_SEALED'):
        follow._store_holding(tmp_path, packet, replay_only=True)
    assert not marker.exists()
    (tmp_path / 'answer-0001.json').write_bytes(b'invalid-fixture')
    with pytest.raises(ValueError, match='ALREADY_ANSWERED'):
        follow._holding(tmp_path, replay_only=True)


def test_archived_development_gap_and_first_cross(tmp_path, monkeypatch):
    check = follow.owner.first.check
    assert check.verify('development', check.DEVELOPMENT_LAST)
    model, _ = check._model(follow.w.OUTPUT)
    days = tuple(date(2026, 3, d) for d in range(18, 28))
    folder = tmp_path / 'blind'
    folder.mkdir()
    received = datetime.now(UTC)
    calls = []

    def source(day, **kwargs):
        calls.append(day)
        assert day <= '2026-03-25'
        return json.loads((follow.w.OUTPUT / 'development' / f'{day}.json').read_bytes())['input']

    args = folder, days, model, 'a' * 64, received, source
    with pytest.raises(ValueError, match='NOT_SEALED'):
        follow._next_signal(*args, replay_only=True)
    assert not calls
    status, digest, body = follow._next_signal(*args, replay_only=False)
    assert calls == [str(d) for d in days[:8]]
    assert status == 'ENTRY' and body['case'] == '2026-03-25'
    assert follow._next_signal(*args, replay_only=True) == (status, digest, body)
    assert follow._next_signal(*args, replay_only=False) == (status, digest, body)
    assert len(calls) == 8
    assert follow._next_signal(folder, days[:7], *args[2:], replay_only=True)[0] == 'NO_FURTHER_SIGNAL'
    with pytest.raises(ValueError, match='SEAL_ORDER'):
        follow._next_signal(*args[:4], datetime.now(UTC), source, replay_only=True)
    with pytest.raises(ValueError, match='SEAL_DRIFT'):
        follow._next_signal(*args[:3], 'b' * 64, received, source, replay_only=True)
    record = folder / '2026-03-25.json'
    assert digest == follow.h.digest(record.read_bytes())
    def previous(*, replay_only):
        assert replay_only
        return follow._next_signal(*args, replay_only=True)

    # The renderer receives a historical development seal. No N2 response is supplied.
    monkeypatch.setattr(follow, '_next', previous)
    monkeypatch.setattr(follow, 'OUT', tmp_path.parent)
    monkeypatch.setattr(follow.owner, '_archive', lambda: {'N2': (None, SimpleNamespace(digest=tmp_path.name))})
    with pytest.raises(ValueError, match='RENDER_LOCK'):
        follow.render('0' * 64)
    assert not (tmp_path / 'public').exists()
    if find_spec('matplotlib') is not None and Path('/System/Library/Fonts/Hiragino Sans GB.ttc').is_file():
        image = follow.render(digest)
        assert image.read_bytes().startswith(b'\x89PNG\r\n\x1a\n')
        assert follow.render(digest) == image
        proof = image.with_suffix('.receipt.json')
        doc = json.loads(proof.read_bytes())
        doc['rendered_at'] = received.isoformat()
        proof.write_bytes(follow.h.encoded(doc))
        with pytest.raises(ValueError, match='RENDER_RECEIPT'):
            follow.render(digest)
    archive = json.loads(record.read_bytes())
    archive['forecasts'] = None
    record.write_bytes(follow.h.encoded(archive))
    with pytest.raises(ValueError, match='SEAL_DRIFT'):
        follow._next_signal(*args, replay_only=True)
