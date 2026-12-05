from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from datetime import date, timedelta
from pathlib import Path
import sqlite3
from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from app.api.backtest_luyao_blind import router
from app.backtest_center import luyao_blind as blind
from app.backtest_center.store import RunStore


def request():
    windows = []
    for index, product in enumerate(("rb", "cu", "i", "ma", "ta", "y")):
        start = date(2024, 4, 1) + timedelta(days=index)
        windows.append(dict(product=product, since=start.isoformat(), cutoff=f"{start}T14:30:00+08:00",
                            through=(start+timedelta(days=2)).isoformat(),
                            cohort="discovery" if index < 3 else "replication"))
    return {"request_key": "study.1", "windows": windows}


@pytest.fixture
def env(tmp_path, monkeypatch):
    calls = []
    def prepare(windows):
        calls.append("prepare")
        return [{"bars": [{"close": str(i+100)}], "_visible_since": w["since"]} for i, w in enumerate(windows)]

    def reveal(windows, prefixes, labels):
        calls.append("reveal")
        return {"matches": 3, "scored": list(labels), "cases": [p["case_id"] for p in prefixes]}

    market = SimpleNamespace(prepare=prepare, reveal=reveal, PROTOCOL={"horizon": "fixed"}, __file__=__file__)
    monkeypatch.setattr(blind, "_market", lambda: market)
    store = RunStore(tmp_path / "backtests.sqlite")
    app = FastAPI()
    app.include_router(router)
    app.state.backtest_store = store
    return TestClient(app), store, market, calls


URL = "/api/v1/backtests/luyao-blind"


def decisions(study, side="LONG"):
    return dict(prefix_digest=study["prefix_digest"], labels=[
        dict(case_id=p["case_id"], direction=side, anchor="101", pressure="107", take=side != "NEUTRAL",
             reason="此前六根的高低点") for p in study["prefixes"]
    ])


def test_full_blind_lifecycle_is_sealed_and_idempotent(env):
    client, store, market, calls = env
    assert client.get(URL).json() == {"items": [], "total": 0}
    req = request()
    assert client.post(URL, json=req, headers={"origin":"https://unrelated.example"}).status_code == 403
    res = client.post(URL, json=req)
    assert res.status_code == 201, res.text
    study = res.json()
    url = f'{URL}/{study["study_id"]}'
    assert study["status"] == "OPEN" and study["windows"] is None and study["labels"] is None
    assert client.post(URL, json=req).json() == study
    assert client.post(url+"/reveal").status_code == 409
    a, b = decisions(study), decisions(study, "NEUTRAL")
    missing = deepcopy(a)
    missing["labels"].pop()
    assert client.post(url+"/labels/A", json=missing).status_code == 409
    assert client.post(url+"/labels/A", json={**a, "prefix_digest": "0"*64}).status_code == 409
    def submit(pass_):
        return client.post(url+"/labels/"+pass_, json=a if pass_ == "A" else b).json()
    first = submit("A")
    assert first["locked_reviewers"] == ["A"] and first["labels"] is None and first["result"] is None
    assert client.post(url+"/labels/A", json=b).status_code == 409
    assert submit("A") == first
    with ThreadPoolExecutor(2) as pool:
        locked = list(pool.map(submit, ["B", "B"]))
    assert all(x["status"] == "READY_TO_REVEAL" and x["labels"] is None for x in locked)
    assert calls == ["prepare"]
    market.PROTOCOL = {"horizon": "changed"}
    assert client.post(url+"/reveal").status_code == 409
    market.PROTOCOL = {"horizon": "fixed"}
    completed = client.post(url+"/reveal").json()
    assert completed["status"] == "REVEALED" and completed["result"]["cases"][-1] == "W06"
    assert completed["labels"]["A"] == a["labels"] and completed["labels"]["B"] == b["labels"]
    assert completed["windows"] == req["windows"]
    assert client.post(url+"/reveal").json() == completed
    assert calls == ["prepare", "reveal"]
    assert blind.read_study(RunStore.open_reader(store.path), study["study_id"]) == completed
    assert client.get(URL).json()["items"][0]["status"] == "REVEALED"


def test_reject_known_windows_before_query_and_other_request_retry(env):
    client, store, market, calls = env
    req = request()
    w = req["windows"][0]
    w.update(product="ap", since="2025-11-10", cutoff="2025-11-12T10:00:00+08:00", through="2025-11-13")
    assert client.post(URL, json=req).json()["detail"]["code"] == "BLIND_PREVIOUSLY_USED_WINDOW"
    assert not calls
    req = request()
    with store.connection(write=True) as db:
        db.execute("""INSERT INTO bt_runs
            (run_id,request_key,request_digest,created_at,updated_at,status,phase,config)
            VALUES ('fixture','run.key','abc','','','SUCCEEDED','PUBLISHED',?)""",
            (blind.encode(dict(product="RB", warmup_start="2024-03-01", start="2024-04-04", end="2024-04-15")),))
    assert client.post(URL, json=req).json()["detail"]["code"] == "BLIND_PRIOR_BACKTEST_OVERLAP"
    req["windows"][0]["product"] = "c"
    assert client.post(URL, json=req).status_code == 201
    new_req = deepcopy(req)
    new_req["request_key"] = "study.2"
    assert client.post(URL, json=new_req).json()["detail"]["code"] == "BLIND_PREVIOUSLY_USED_WINDOW"
    req["windows"][0]["product"] = "m"
    assert client.post(URL, json=req).json()["detail"]["code"] == "BLIND_REQUEST_KEY_CONFLICT"
    assert calls == ["prepare"]


def test_disjoint_cohorts_and_readonly_archive_validation(env):
    client, store, market, calls = env
    req = request()
    req["windows"][-1]["product"] = req["windows"][0]["product"].upper()
    assert client.post(URL, json=req).status_code == 422
    study = client.post(URL, json=request()).json()
    with store.connection(write=True) as db:
        db.execute("UPDATE bt_luyao_blind SET prefixes='[]'")
    assert client.get(f'{URL}/{study["study_id"]}').json()["detail"]["code"] == "BLIND_ARCHIVE_DIGEST_MISMATCH"


def test_daily_prefix_overlap_closes_cross_case_leak(env):
    client, store, market, calls = env
    req = request()
    req["windows"][1].update(product="rb", since="2024-04-12", cutoff="2024-04-15T15:00:00+08:00",
                             through="2024-04-16")
    prepare = market.prepare
    def extended(windows):
        rows = prepare(windows)
        rows[1]["_visible_since"] = "2024-03-25"
        return rows
    market.prepare = extended
    assert client.post(URL, json=req).json()["detail"]["code"] == "BLIND_PREVIOUSLY_USED_WINDOW"
    assert client.get(URL).json()["total"] == 0


def test_formal_store_checks_checkout_preview_and_preserves_sealed_studies(env, monkeypatch, tmp_path):
    client, isolated, market, calls = env
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.setattr(blind, "__file__", str(tmp_path / "services/quant-api/app/backtest_center/luyao_blind.py"))
    formal = RunStore(tmp_path / ".local/state/guiyi/backtest-center/research.sqlite3")
    client.app.state.backtest_store = formal
    req = request()
    sealed = client.post(URL, json=req).json()
    preview = RunStore(tmp_path / ".run/backtest-preview/runs.sqlite3")
    with preview.connection(write=True) as db:
        db.executemany("""INSERT INTO bt_runs
            (run_id,request_key,request_digest,created_at,updated_at,status,phase,config)
            VALUES (?,?,'abc','','','SUCCEEDED','PUBLISHED',?)""",
            [(p, p, blind.encode(dict(product=p, warmup_start="2024-03-15", start="2024-04-02", end="2024-04-15")))
             for p in ("C", "RB")])
    with blind._preview_reader(formal) as db:
        assert db.execute("SELECT count(*) FROM bt_runs").fetchone()[0] == 2
        with pytest.raises(sqlite3.OperationalError, match="readonly"):
            db.execute("DELETE FROM bt_runs")
    req2 = deepcopy(req)
    req2["request_key"] = "study.2"
    req2["windows"][0]["product"] = "c"
    assert client.post(URL, json=req2).json()["detail"]["code"] == "BLIND_PRIOR_BACKTEST_OVERLAP"
    assert calls == ["prepare"]
    assert client.post(URL, json=req).json() == sealed
    url = f'{URL}/{sealed["study_id"]}'
    for reviewer in ("A", "B"):
        assert client.post(f"{url}/labels/{reviewer}", json=decisions(sealed)).status_code == 200
    assert client.post(url+"/reveal").json()["status"] == "REVEALED"
    client.app.state.backtest_store = isolated
    assert client.post(URL, json=req2).status_code == 201


def test_develop_view_reads_actual_annotation_store_without_mutation(env, monkeypatch, tmp_path):
    client, preview, _market, _calls = env
    from app.api import backtest_luyao_blind as api

    official = RunStore(tmp_path / "official.sqlite")
    monkeypatch.setattr(api, "default_store_path", lambda: official.path)
    client.app.state.backtest_store = official
    sealed = client.post(URL, json=request()).json()
    client.app.state.backtest_store = preview
    client.app.state.develop_readonly = True
    assert client.get(URL).json()["items"][0]["study_id"] == sealed["study_id"]
    assert client.post(URL, json=request()).status_code == 405
    assert blind.list_studies(preview)["total"] == 0
