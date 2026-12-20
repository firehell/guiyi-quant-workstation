"""Regression coverage for local P1-12 evidence interruption and recovery."""
import json

import pytest

from app.backtest_center.codec import digest
import phase1_paired_index as index
import phase1_paired_native as native
from phase1_paired_run import replay_window, write_json


def test_index_isolates_missing_or_corrupt_artifact_and_ignores_stale_failure(tmp_path, monkeypatch):
    windows = [("scope", product, "2026-11-16", "2026-12-01") for product in ("c", "cf")]
    monkeypatch.setattr(index, "trials", lambda _: iter(windows))
    monkeypatch.setattr(index, "prepare_window", lambda *_: object())

    def verify(folder, input_file, payload, originals, bundle, prepared):
        for item in originals.values():
            json.loads((folder / item["artifact"]).read_bytes())
        return originals, {"days": 12}

    monkeypatch.setattr(index, "verify_pair", verify)
    write_json(tmp_path / "scope-c-60m-eligibility.json", {"status": "verified"})
    payload = {"product": "cf", "frequency": "60m", "since": windows[1][2], "through": windows[1][3], "segments": []}
    write_json(tmp_path / "scope-cf-60m-input.json", {"payload": payload, "sha256": digest(payload)})
    write_json(tmp_path / "scope-cf-60m-execution-eligibility.json", {"reason": "OLD_FAILURE"})
    for tier in range(3):
        ids = (str(tier * 2 + 1) * 64, str(tier * 2 + 2) * 64)
        originals = {side: {"id": run_id, "artifact": run_id + ".json"}
                     for side, run_id in zip(("strategy", "baseline"), ids, strict=True)}
        write_json(tmp_path / f"scope-cf-60m-tier{tier}-originals.json", originals)
        write_json(tmp_path / originals["strategy"]["artifact"], {})
        baseline = tmp_path / originals["baseline"]["artifact"]
        if tier == 0:
            write_json(baseline, {})
        elif tier == 2:
            baseline.write_text("{", encoding="utf-8")

    rows = list(index.rows(tmp_path, None, None))
    assert [r.get("reason", r["status"]) for r in rows] == [
        *(["PAIRED_INPUT_FILE_MISSING"] * 3), "COMPLETE", "PAIRED_ORIGINAL_FILE_MISSING", "PAIRED_ORIGINAL_FILE_INVALID",
    ]


def test_partial_replay_keeps_unselected_same_input_tiers(tmp_path, monkeypatch):
    stem, input_sha = "scope-c-60m", "input-sha"
    state_path = tmp_path / (stem + "-execution-state.json")
    monkeypatch.setattr(native, "prepare_window", lambda *_: object())

    def artifact(incoming, tier, side, label):
        result = {"report": {"label": label}}
        snapshot = {"pair_side": side, "stress": tier, "conditions": {"input_manifest_sha256": incoming}}
        config_id, result_sha = digest(snapshot), digest(result)
        return {"run_id": digest([config_id, result_sha]), "configuration_id": config_id,
                "input_manifest_sha256": incoming, "snapshot": snapshot, "result_sha256": result_sha, "result": result}

    def remember_legacy(tier, input_fingerprint):
        pair = {}
        for side in ("strategy", "baseline"):
            raw = artifact(input_fingerprint, tier, side, "legacy")
            run_id = raw["run_id"]
            write_json(tmp_path / (run_id + ".json"), raw)
            pair[side] = {"id": run_id, "artifact": run_id + ".json"}
        write_json(tmp_path / f"{stem}-tier{tier}-originals.json", pair)
        return pair

    unaffected = remember_legacy(0, input_sha)
    replaced = remember_legacy(1, input_sha)
    remember_legacy(2, "changed-input")
    write_json(tmp_path / (stem + "-execution-eligibility.json"), {"reason": "OLD_FAILURE"})
    originals_file = tmp_path / replaced["strategy"]["artifact"]
    original_bytes = originals_file.read_bytes()

    def current(tier, incoming=input_sha):
        row = {"id": f"{stem}-tier{tier}", "tier": tier}
        return index.tier_originals(tmp_path, stem, row, json.loads(state_path.read_bytes()), incoming)

    def simulate(payload, incoming, bundle, tier, is_trend, prepared):
        assert current(0) == unaffected
        with pytest.raises(index.EvidenceUnavailable, match="PAIRED_EXECUTION_INCOMPLETE"):
            current(1)
        if not is_trend:
            raise RuntimeError("interrupted before baseline")
        return artifact(incoming, tier, "strategy", "fresh")

    monkeypatch.setattr(native, "simulate", simulate)
    with pytest.raises(RuntimeError, match="interrupted before baseline"):
        replay_window(tmp_path, stem, {}, input_sha, None, (1,))
    assert current(0) == unaffected
    with pytest.raises(index.EvidenceUnavailable, match="PAIRED_EXECUTION_INCOMPLETE"):
        current(1)
    with pytest.raises(index.EvidenceUnavailable, match="PAIRED_EXECUTION_TIER_NOT_REPLAYED"):
        current(2)

    monkeypatch.setattr(native, "simulate", lambda _, incoming, __, tier, is_trend, ___:
                        artifact(incoming, tier, "strategy" if is_trend else "baseline", "fresh"))
    replay_window(tmp_path, stem, {}, input_sha, None, (1,))
    assert current(0) == unaffected
    assert current(1) != replaced
    assert original_bytes == originals_file.read_bytes()

    replay_window(tmp_path, stem, {}, "different-input", None, (1,))
    with pytest.raises(index.EvidenceUnavailable, match="PAIRED_EXECUTION_TIER_NOT_REPLAYED"):
        current(0, "different-input")
    assert current(1, "different-input") != replaced
