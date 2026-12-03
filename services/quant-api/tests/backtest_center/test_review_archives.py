"""Regression coverage for archived baselines and fixed holdout requests."""

from datetime import date
from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from app.api import backtest_center as api
from app.api import backtest_experiments as experiments_api
from app.backtest_center.codec import digest
from app.backtest_center.contracts import BacktestError, BacktestSelection, RunConfig
from app.backtest_center.selection import SelectionBlocked
from app.backtest_center.store import RunStore
from test_experiments import BASE, FOLD, publish

WINDOW = {"start": FOLD["test_start"], "end": FOLD["test_end"]}
ENGINE = {"name": "rqalpha-plus", "version": "pinned"}


@pytest.fixture
def workspace(tmp_path):
    store = RunStore(tmp_path / "runs.sqlite3")
    run_id = store.submit("baseline", BASE)["run_id"]
    publish(store, "103", engine=ENGINE)
    app = FastAPI()
    app.state.backtest_store = store
    app.include_router(api.router)
    app.include_router(experiments_api.router)
    with TestClient(app) as client:
        yield store, run_id, client


def test_holdout_preflight_preserves_day_and_does_not_enqueue(workspace, monkeypatch):
    store, run_id, client = workspace
    endpoint = f"/api/v1/backtests/runs/{run_id}/holdout"
    blocked_day = date.fromisoformat(WINDOW["start"])

    def blocked(*args, **kwargs):
        raise SelectionBlocked("POINT_IN_TIME_RANK1_EVIDENCE_MISSING", blocked_day, contract="FU2701")

    monkeypatch.setattr(api, "prepare_selection", blocked)
    reply = client.post(f"{endpoint}/preflight", json=WINDOW)
    diagnostic = {"code": "POINT_IN_TIME_RANK1_EVIDENCE_MISSING",
                  "trading_day": WINDOW["start"], "contract": "FU2701"}
    assert reply.status_code == 200
    assert reply.json() == {"status": "BLOCKED", "diagnostic": diagnostic, "segments": []}
    rejected = client.post(endpoint, json={**WINDOW, "request_key": "blocked-holdout"})
    assert rejected.status_code == 409
    assert rejected.json()["detail"] == {**diagnostic, "segments": []}
    assert store.list(offset=0, limit=10)["total"] == 1


def test_holdout_does_not_queue_a_cross_main_window(workspace, monkeypatch):
    store, run_id, client = workspace
    day = WINDOW["end"]
    segments = ({"contract": "FU2603", "start": WINDOW["start"], "end": WINDOW["start"]},
                {"contract": "FU2604", "start": day, "end": day})
    monkeypatch.setattr(api, "prepare_selection", lambda *args, **kwargs: (
        SimpleNamespace(segments=segments), {"rollover": {"policy": "verified"}}
    ))
    endpoint = f"/api/v1/backtests/runs/{run_id}/holdout"
    result = client.post(f"{endpoint}/preflight", json=WINDOW).json()
    assert result["status"] == "BLOCKED"
    assert result["diagnostic"] == {"code": "BACKTEST_ROLLOVER_HOLDOUT_UNAVAILABLE",
                                   "trading_day": day, "contract": "FU2604"}
    assert client.post(endpoint, json={**WINDOW, "request_key": "cross-holdout"}).status_code == 409
    assert store.list(offset=0, limit=10)["total"] == 1


def test_holdout_preflight_does_not_initialize_a_missing_store(tmp_path, monkeypatch):
    missing = tmp_path / "missing.sqlite3"
    monkeypatch.setenv("GUIYI_BACKTEST_STORE", str(missing))
    app = FastAPI()
    app.include_router(api.router)
    with TestClient(app) as client:
        response = client.post("/api/v1/backtests/runs/source/holdout/preflight", json=WINDOW)
    assert response.status_code == 503
    assert not hasattr(app.state, "backtest_worker")
    assert not missing.exists()


def test_holdout_rechecks_the_preview_identity_and_keeps_accepted_retries(workspace, monkeypatch):
    store, run_id, client = workspace
    revision = "a" * 64

    def prepare(selection, *, holdout_source):
        config = holdout_source.model_copy(update={"start": selection.start, "end": selection.end, "sample_type": "oos"})
        start = selection.start.isoformat()
        plan = SimpleNamespace(
            config=config, segments=({"start": start, "end": selection.end.isoformat(), "contract": config.contract},),
            sessions={start: [["2026-02-04T00:00:00+00:00", "2026-02-04T07:00:00+00:00"]]},
        )
        return plan, {"preflight_id": revision, "code_sha256": "test-code-sha", "bundle_signature": "c" * 64,
                      "input_sha256": "d" * 64, "data_revision": revision}

    monkeypatch.setattr(api, "prepare_selection", prepare)
    endpoint = f"/api/v1/backtests/runs/{run_id}/holdout"
    preview = client.post(f"{endpoint}/preflight", json=WINDOW).json()
    assert preview["status"] == "READY" and store.list(offset=0, limit=10)["total"] == 1
    old_preview_id = preview["preflight_id"]
    revision = "b" * 64
    body = {**WINDOW, "request_key": "accepted-holdout", "preflight_id": old_preview_id}
    rejected = client.post(endpoint, json=body)
    assert rejected.status_code == 409
    assert rejected.json()["detail"]["code"] == "BACKTEST_PREFLIGHT_INPUT_CHANGED"
    assert store.list(offset=0, limit=10)["total"] == 1

    body["preflight_id"] = client.post(f"{endpoint}/preflight", json=WINDOW).json()["preflight_id"]
    accepted = client.post(endpoint, json=body)
    assert accepted.status_code == 202
    proof = accepted.json()["submission_identity"]["selection_proof"]
    assert proof["holdout"]["source_result_digest"] == store.research_publication(run_id)["result_digest"]
    assert proof["preflight_id"] == body["preflight_id"]
    revision = "e" * 64
    assert client.post(endpoint, json=body).json()["run_id"] == accepted.json()["run_id"]


def test_corrupted_archive_blocks_holdout_and_anchored_experiment(workspace, monkeypatch):
    store, run_id, client = workspace
    with store.connection(write=True) as db:
        db.execute("""UPDATE bt_rows SET payload=json_set(payload, '$.equity', '200')
                      WHERE run_id=? AND kind='equity' AND seq=(SELECT MAX(seq) FROM bt_rows
                      WHERE run_id=? AND kind='equity')""", (run_id, run_id))
        db.execute("""UPDATE bt_runs SET report=json_set(report, '$.native_settlements[#-1].after.native_equity.repr', '200')
                      WHERE run_id=?""", (run_id,))

    monkeypatch.setattr(api, "prepare_selection", lambda *a, **kw: pytest.fail("corrupted source reached preflight"))
    holdout = client.post(f"/api/v1/backtests/runs/{run_id}/holdout", json={**WINDOW, "request_key": "holdout"})
    assert holdout.status_code == 409
    assert holdout.json()["detail"]["code"] == "BACKTEST_RESULT_DIGEST_MISMATCH"
    response = client.post("/api/v1/backtests/experiments", json={
        "request_key": "compare", "baseline_run_id": run_id, "kind": "comparison", "axes": ["parameters"],
        "configs": [BASE, {**BASE, "parameters": {"execution_delay_minutes": 1}}],
    })
    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "BACKTEST_RESULT_DIGEST_MISMATCH"
    assert store.list(offset=0, limit=10)["total"] == 1


def test_fixed_oos_filter_applies_before_limit_and_counts(workspace):
    store, run_id, client = workspace
    fixed_config = RunConfig.model_validate({**BASE, **WINDOW, "sample_type": "oos"})
    expected = set()
    for key in ["older", "newer"]:
        row = store.submit_holdout(run_id, key, fixed_config, {
            "selection": {"start": WINDOW["start"], "end": WINDOW["end"]},
            "preflight_id": "a" * 64, "code_sha256": "b" * 64, "bundle_signature": "c" * 64,
            "holdout": {"source_run_id": run_id, "previously_reviewed": False},
        })
        expected.add(row["run_id"])
    for index in range(31):
        row = store.submit(f"rolling-{index}", fixed_config.model_dump(mode="json"))
        store.cancel(row["run_id"])
    path = "/api/v1/backtests/runs?sample_type=fixed_oos&limit=1"
    first = client.get(path).json()
    second = client.get(f"{path}&offset=1").json()
    assert first["total"] == second["total"] == first["counts"]["QUEUED"] == 2
    assert {first["items"][0]["run_id"], second["items"][0]["run_id"]} == expected
    assert first["items"][0]["config"]["sample_type"] == "oos"


@pytest.mark.parametrize("legacy_digest", [False, True])
def test_selection_retry_identity_survives_a_changed_preflight(workspace, legacy_digest):
    store, _, _ = workspace
    selection = BacktestSelection.model_validate({**WINDOW, "product": "FU", "strategy_id": "newow_trend",
                                                 "signal_frequency": "5m"}).model_dump(mode="json")
    config = RunConfig.model_validate({**BASE, **WINDOW})
    proof = {"selection": selection, "preflight_id": "a" * 64, "code_sha256": "b" * 64, "bundle_signature": "c" * 64}
    chosen = store.submit_selection("selection-retry", config, proof)
    if legacy_digest:
        old_digest = digest({"source_run_id": None, "selection": selection, "preflight_id": proof["preflight_id"]})
        with store.connection(write=True) as db:
            db.execute("UPDATE bt_runs SET request_digest=? WHERE run_id=?", (old_digest, chosen["run_id"]))
    retry = {**proof, "preflight_id": "d" * 64}
    assert store.selection_retry("selection-retry", retry) == chosen
    assert store.submit_selection("selection-retry", config, retry) == chosen
    conflict = {**retry, "selection": {**selection, "end": "2026-02-06"}}
    with pytest.raises(BacktestError, match="BACKTEST_REQUEST_KEY_CONFLICT"):
        store.selection_retry("selection-retry", conflict)
    with pytest.raises(BacktestError, match="BACKTEST_REQUEST_KEY_CONFLICT"):
        store.submit_selection("selection-retry", config, conflict)
    assert store.list(offset=0, limit=10)["total"] == 2
