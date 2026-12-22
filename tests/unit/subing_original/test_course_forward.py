import json
from types import SimpleNamespace

import pytest

from scripts.research import subing_course_forward as forward


def proof():
    segments = [
        {"contract": "JM2405", "start": "2023-12-01", "end": "2024-04-10"},
        {"contract": "JM2409", "start": "2024-04-11", "end": "2024-08-16"},
        {"contract": "JM2501", "start": "2024-08-19", "end": "2026-08-30"},
    ]
    legs = [dict(config=dict(segment, end=end, warmup_start=prefix))
            for segment, end, prefix in zip(segments, ("2024-04-11", "2024-08-19", "2026-08-31"),
                                            ("2023-11-01", "2024-04-01", "2024-08-09"), strict=True)]
    return dict(segments=segments, rollover=dict(legs=legs))


def test_trim_window_keeps_original_warmup_and_outgoing_contract_on_roll():
    source = proof()
    rows = forward.plan(source)
    assert len(rows) == 2
    (first, cfg), (last, final) = rows
    assert first["start"] == cfg["start"] == forward.START
    assert cfg["warmup_start"] == "2024-04-01"
    assert first["end"] < cfg["end"] == last["start"]
    assert last["end"] == final["end"] == forward.END
    assert source["segments"][1]["start"] == "2024-04-11"
    source["rollover"]["legs"][1]["config"]["end"] = first["end"]
    with pytest.raises(ValueError, match="LEG_COVERAGE"):
        forward.plan(source)


def test_cost_archive_rejects_stale_profile_and_restores_scoped_reader(monkeypatch, tmp_path):
    from scripts.research import subing_v5_transfer as transfer

    old = transfer.OUT
    stale = tmp_path / "old.json"
    stale.write_bytes(b"old")

    def registered(contract):
        return stale

    def fail(*args):
        assert transfer.reviewed_cost_path("JM2409") is None
        assert transfer.OUT == tmp_path
        raise ValueError("STOP")

    monkeypatch.setattr(forward, "OUTPUT", tmp_path)
    monkeypatch.setattr(transfer, "reviewed_cost_path", registered)
    monkeypatch.setattr(transfer, "terms", fail)
    with pytest.raises(ValueError, match="STOP"):
        forward.terms(SimpleNamespace(contract="JM2409"), None, dict(cost_artifact_sha256="0" * 64))
    assert transfer.OUT == old and transfer.reviewed_cost_path is registered


def test_attention_and_bundle_are_separate_from_previous_window(tmp_path, monkeypatch):
    from scripts.research import subing_course_market as previous

    monkeypatch.setattr(forward, "OUTPUT", tmp_path)
    assert forward.bundle_for("i", tmp_path / "bundle") != previous.bundle_for("i", tmp_path / "bundle")
    with pytest.raises(ValueError, match="PREPARE_ATTENTION_FIRST"):
        forward.attention("i")
    (tmp_path / (forward.ATTENTION_PIN + ".json")).write_text(json.dumps({"i": {}}))
    with pytest.raises(ValueError, match="ATTENTION_IDENTITY"):
        forward.attention("i")
