import sqlite3
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from datetime import date, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Annotated

import pytest
from fastapi import APIRouter, Depends, FastAPI, HTTPException, Request
from fastapi import Path as ApiPath
from fastapi.testclient import TestClient

from app.api.backtest_center import Writes
from app.api.backtest_luyao_blind import StudyId, _call, router
from app.backtest_center import luyao_blind as blind
from app.backtest_center.luyao_blind import (
    CreateStudy,
    Reviewer,
    ReviewSheet,
    create_study,
    lock_review,
    reveal_study,
)
from app.backtest_center.luyao_management import ManagementDecision, lock_management
from app.backtest_center.store import RunStore


def request():
    windows = []
    for index, product in enumerate(("rb", "cu", "i", "ma", "ta", "p")):
        start = date(2024, 4, 1) + timedelta(days=index)
        windows.append(dict(product=product, since=start.isoformat(), cutoff=f"{start}T14:30:00+08:00",
                            through=(start+timedelta(days=2)).isoformat(),
                            cohort="discovery" if index < 3 else "replication"))
    return {"request_key": "study.1", "windows": windows}


# Exercise the archived study lifecycle on an isolated test store only.
writes = APIRouter(prefix=router.prefix)


def _test_store(request: Request):
    if getattr(request.app.state, "develop_readonly", False):
        raise HTTPException(405)
    return request.app.state.backtest_store


Store = Annotated[RunStore, Depends(_test_store)]


@writes.post("", status_code=201, dependencies=Writes)
def create(body: CreateStudy, store: Store):
    return _call(create_study, store, body)


@writes.post("/sampling/entry-v1", status_code=201, dependencies=Writes)
def sample_entries(store: Store):
    from app.backtest_center.luyao_enrollment import create_sampled_study
    return _call(create_sampled_study, store)


@writes.post("/{study_id}/labels/{reviewer}", dependencies=Writes)
def submit(study_id: StudyId, reviewer: Reviewer, body: ReviewSheet, store: Store):
    return _call(lock_review, store, study_id, reviewer, body)


@writes.post("/{study_id}/reveal", dependencies=Writes)
def reveal(study_id: StudyId, store: Store):
    return _call(reveal_study, store, study_id)


@writes.post("/{study_id}/management/{case_id}/{reviewer}", dependencies=Writes)
def manage(study_id: StudyId, case_id: Annotated[str, ApiPath(pattern=r"^W[0-9]{2}$")], reviewer: Reviewer,
           body: ManagementDecision, store: Store):
    return _call(lock_management, store, study_id, case_id, reviewer, body)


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
    app.include_router(writes)
    app.state.backtest_store = store
    return TestClient(app), store, market, calls


URL = "/api/v1/backtests/luyao-blind"


def decisions(study, side="LONG"):
    return dict(prefix_digest=study["prefix_digest"], labels=[
        dict(case_id=p["case_id"], direction=side, anchor="101", pressure="107", take=side != "NEUTRAL",
             reason="此前六根的高低点") for p in study["prefixes"]
    ])


def test_retired_blind_window_is_rejected_before_market_preparation(env):
    client, _, _, calls = env
    payload = request()
    payload["windows"][0]["product"] = "SN"
    response = client.post(URL, json=payload)
    assert response.status_code == 409
    assert response.json() == {"detail": {"code": "PRODUCT_RETIRED"}}
    assert calls == []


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


def test_locked_entry_and_stepwise_management_survive_restart(env):
    client, store, market, calls = env
    req = {**request(), "review_mode": "ENTRY_MANAGEMENT"}
    original = market.prepare
    def prepare(windows):
        return [{**row, "current": "100", "bars": [{"i": 0}], "minute_bars": [{"i": 7}]} for row in original(windows)]
    market.prepare = prepare
    def reveal(windows, prefixes, labels):
        return {"cases": [{"case_id": p["case_id"], "status": "SCORED", "risk_reference_path": "private",
                           "future_bars": [{"i": i, "c": str(200+i), "at":"secret_date"} for i in range(3)]}
                          for p in prefixes]}
    market.reveal = reveal
    study = client.post(URL, json=req).json()
    url = f'{URL}/{study["study_id"]}'
    a = decisions(study)
    for i, label in enumerate(a["labels"]):
        label.update(route="ABSOLUTE_REVERSAL", anchor=None, invalidation="95", trigger_i=7, take=i == 0)
    invalid = deepcopy(a)
    invalid["labels"][0]["trigger_i"] = 8
    assert client.post(url+"/labels/A", json=invalid).status_code == 409
    for r in ("A","B"):
        assert client.post(url+"/labels/"+r, json=a).status_code == 200
    managing = client.post(url+"/reveal").json()
    assert managing["status"] == "MANAGING" and managing["result"] is None
    assert "private" not in str(managing) and "secret_date" not in str(managing)
    assert client.post(url+"/reveal").json() == managing
    step_url = url+"/management/W01/"
    hold = dict(step=0, action="PROTECT", reason="研究员标记保护")
    first = client.post(step_url+"A", json=hold).json()
    assert first["management"]["W01"]["direction"] == "LONG"
    assert first["management"]["W01"]["reference_price"] == "100"
    assert client.get(step_url+"A").json()["decisions"] == []
    assert client.get(step_url+"B").json()["decisions"] == []
    assert first["management"]["W01"]["visible_bars"] == []
    assert first["management"]["W01"]["decisions"] is None
    assert client.post(step_url+"A", json={**hold, "action":"EXIT"}).status_code == 409
    assert client.post(step_url+"B", json={**hold, "step":1}).status_code == 409
    client.app.state.backtest_store = RunStore(store.path)
    assert client.post(step_url+"A", json=hold).json() == first
    second = client.post(step_url+"B", json={**hold, "action":"EXIT"}).json()
    assert second["management"]["W01"]["visible_bars"] == [{"i":0,"c":"200"}]
    assert second["management"]["W01"]["active"] == ["A"]
    own = client.get(step_url+"A").json()
    assert own["protected"] and [r["action"] for r in own["decisions"]] == ["PROTECT"]
    assert all(r["reviewer"] == "A" for r in own["decisions"])
    assert client.get(step_url+"B").json()["protected"] is False
    assert client.post(step_url+"B", json={**hold, "step":1}).status_code == 409
    close = dict(step=1, action="EXIT", reason="失效位已破")
    finished = client.post(step_url+"A", json=close).json()
    assert finished["status"] == "REVEALED"
    assert [d["action"] for d in finished["management"]["W01"]["decisions"]] == ["PROTECT","EXIT","EXIT"]
    assert finished["management"]["W01"]["step"] == 1
    assert client.post(step_url+"A", json=close).json() == finished
    assert client.get(url).json() == finished


def test_standard_selection_audit_is_atomic_and_secret_until_revealed(env, monkeypatch):
    from app.backtest_center import luyao_sampling as sample
    from app.backtest_center.codec import digest
    from app.backtest_center.native_products import backtest_product_retired
    client, store, _market, _calls = env
    req = request()
    counts = []
    for j, (cohort, (_, products, _)) in enumerate(sample.COHORTS.items()):
        eligible = [product for product in products.split() if not backtest_product_retired(product)]
        for row, product in zip(req["windows"][3*j:3*j+3], eligible[:3], strict=True):
            row.update(sampling_arm="natural", product=product)
        for arm, route in (("natural", None), ("opportunity", "ANCHOR"), ("opportunity", "ABSOLUTE_REVERSAL")):
            counts.append(dict(cohort=cohort,arm=arm,route=route,selected=3 if route is None else 0,
                               requested=3,skipped={} if route is None else {"screen_miss":2}))
    windows = req["windows"]
    req["request_key"] = sample.DESIGN
    assert client.post(URL, json=req).status_code == 409
    audit = sample.selection_audit(windows, counts, provenance="AT_ENROLLMENT")
    broken = {**audit, "windows_digest":"x"}
    with pytest.raises(blind.BacktestError, match="AUDIT_WINDOW_MISMATCH"):
        blind.create_study(store, blind.CreateStudy(**req), sampling_audit=broken)
    assert blind.list_studies(store)["total"] == 0
    sealed = blind.create_study(store, blind.CreateStudy(**req), sampling_audit=audit)
    url = f'{URL}/{sealed["study_id"]}'
    assert "sampling_audit" not in client.get(url).json()
    for r in ("A", "B"):
        assert "sampling_audit" not in client.post(f"{url}/labels/{r}", json=decisions(sealed)).json()
    revealed = client.post(url+"/reveal").json()
    assert revealed["sampling_audit"]["attempts"] == 14
    assert revealed["sampling_audit"]["screens"][0]["selected_case_ids"] == ["W01", "W02", "W03"]
    assert digest(revealed["result"]) == revealed["result_digest"]
    with store.connection(write=True) as db:
        row = blind._study(db, sealed["study_id"])
        sample.store_sampling_audit(db,row,audit,expected_prefix=sealed["prefix_digest"])
        with pytest.raises(blind.BacktestError, match="AUDIT_CONFLICT"):
            sample.store_sampling_audit(db,row,{**audit,"provenance":"altered"},expected_prefix=sealed["prefix_digest"])


def test_new_entry_sampling_uses_current_key_and_the_historical_cohort_still_reveals(env, monkeypatch):
    from app.backtest_center import luyao_enrollment, luyao_sampling
    from app.backtest_center.native_products import backtest_product_retired

    client, store, market, _ = env
    market.reveal = lambda _windows, prefixes, _labels: {
        "cases": [{"case_id": prefix["case_id"], "status": "UNSCORED"} for prefix in prefixes]
    }
    counts = []
    windows = request()["windows"]
    for i, (cohort, (_, natural, _)) in enumerate(luyao_sampling.COHORTS.items()):
        eligible = [product for product in natural.split() if not backtest_product_retired(product)]
        for window, product in zip(windows[3*i:3*i+3], eligible[:3], strict=True):
            window.update(product=product, sampling_arm="natural")
        for arm, route in (("natural", None), ("opportunity", "ANCHOR"), ("opportunity", "ABSOLUTE_REVERSAL")):
            counts.append({"cohort": cohort, "arm": arm, "route": route, "requested": 3,
                           "selected": 3 if arm == "natural" else 0, "skipped": {}})
    legacy_counts = deepcopy(counts)
    legacy_counts[3]["selected"] = 2
    legacy_counts[4]["selected"] = 1
    legacy_windows = [{**window, "since": f"2023{window['since'][4:]}",
                       "through": f"2023{window['through'][4:]}", "cutoff": f"2023{window['cutoff'][4:]}"}
                      for window in windows]
    legacy_windows[-1].update(product="sn", sampling_arm="opportunity")
    legacy_audit = luyao_sampling.selection_audit(legacy_windows, legacy_counts, provenance="AT_ENROLLMENT")
    with monkeypatch.context() as archived:
        archived.setattr(blind, "require_backtest_product", lambda _product: None)
        historic = blind.create_study(
            store, blind.CreateStudy(request_key=luyao_sampling.DESIGN, windows=legacy_windows,
                                     review_mode="ENTRY_MANAGEMENT"), sampling_audit=legacy_audit,
        )

    monkeypatch.setattr(luyao_enrollment, "select_windows", lambda _store: (windows, counts))
    sample_url = URL + "/sampling/entry-v1"
    response = client.post(sample_url)
    assert response.status_code == 201, response.json()
    current = response.json()
    assert current["study_id"] != historic["study_id"]
    assert client.post(sample_url).json() == current
    for study, design, has_tin in (
        (historic, luyao_sampling.DESIGN, True),
        (current, luyao_enrollment.DESIGN, False),
    ):
        path = f'{URL}/{study["study_id"]}'
        labels = decisions(study, "NEUTRAL")
        for label in labels["labels"]:
            label["route"] = "UNRESOLVED"
        for reviewer in ("A", "B"):
            response = client.post(f"{path}/labels/{reviewer}", json=labels)
            assert response.status_code == 200, response.json()
        response = client.post(f"{path}/reveal")
        assert response.status_code == 200, response.json()
        revealed = response.json()
        assert revealed["sampling_audit"]["design"] == design
        assert ("sn" in {window["product"] for window in revealed["windows"]}) is has_tin
        assert ("sn" in revealed["sampling_audit"]["screens"][4]["products"]) is has_tin
        if not has_tin:
            assert all(not backtest_product_retired(product)
                       for screen in revealed["sampling_audit"]["screens"] for product in screen["products"])
