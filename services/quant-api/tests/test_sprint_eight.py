import json

import pytest
from app.research_center import sprint_eight as eight


def test_reject_wrong_evidence(tmp_path):
    target = tmp_path / "sprint8"
    target.mkdir()
    path = target / "results.json"
    payload = {"coverage": []}
    packet = dict(version="s8_results_v1", payload=payload, sha256=eight.digest(payload))
    path.write_text(json.dumps(packet))
    with pytest.raises(ValueError):
        eight.results(tmp_path)
    packet["payload"]["coverage"].append("drift")
    path.write_text(json.dumps(packet))
    with pytest.raises(ValueError):
        eight._read(tmp_path, "results")
    (target / "paper.json").symlink_to(path)
    with pytest.raises(ValueError):
        eight.retired(tmp_path)


def test_empty_shared_cannot_substitute_a_settlement(monkeypatch, tmp_path):
    monkeypatch.setattr(eight, "_read", lambda *args: {"archive": {"shared": {"days": [{}]}}})
    monkeypatch.setattr(eight, "validate", lambda a: a)
    with pytest.raises(ValueError):
        eight.retired(tmp_path)
