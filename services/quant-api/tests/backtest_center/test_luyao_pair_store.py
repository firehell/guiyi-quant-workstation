from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from typing import Annotated, Literal

import pytest
from fastapi import APIRouter, Depends, FastAPI, HTTPException, Request
from fastapi.testclient import TestClient

from app.api.backtest_center import Writes
from app.api.backtest_luyao_blind import StudyId, _call
from app.api.backtest_luyao_pair import router
from app.backtest_center import luyao_pair as pair
from app.backtest_center.errors import BacktestError
from app.backtest_center.luyao_blind import Reviewer, _check_unseen
from app.backtest_center.luyao_pair import PairSheet, Stage, create, lock, open_close
from app.backtest_center.store import RunStore

BASE = "/api/v1/backtests/luyao-pair"


# Exercise the archived study lifecycle on an isolated test store only.
writes = APIRouter(prefix=router.prefix)


def _test_store(request: Request):
    if getattr(request.app.state, "develop_readonly", False):
        raise HTTPException(405)
    return request.app.state.backtest_store


Store = Annotated[RunStore, Depends(_test_store)]


@writes.post("", status_code=201, dependencies=Writes)
def sample(store: Store, design: Literal["paired", "anchor_pressure"] = "paired"):
    return _call(create, store, design)


@writes.post("/{study_id}/close", dependencies=Writes)
def resume_close(study_id: StudyId, store: Store):
    return _call(open_close, store, study_id)


@writes.post("/{study_id}/labels/{stage}/{reviewer}", dependencies=Writes)
def submit(
    study_id: StudyId, stage: Stage, reviewer: Reviewer, body: PairSheet, store: Store
):
    return _call(lock, store, study_id, stage, reviewer, body)


@pytest.fixture
def env(monkeypatch, tmp_path):
    w = dict(
        case_id="W01",
        product="c",
        contract="C2505",
        route="ANCHOR",
        since="2025-02-01",
        _visible_since="2025-01-20",
        through="2025-02-20",
        trigger_at="2025-02-20T10:00:00+08:00",
        cutoff="2025-02-20T15:00:00+08:00",
        direction="LONG",
    )
    p = dict(
        case_id="W01",
        route="ANCHOR",
        direction="LONG",
        current="100",
        tick="1",
        bars=[{"i": 0, "h": "102", "l": "98", "c": "100"}],
        pivots=[],
        observations=[],
        daily=[],
        minute_bars=[{"oi": "100000"}],
        risk_distance={"LONG": "4"},
        reward_distance={"LONG": "8"},
    )
    store = RunStore(tmp_path / "store.sqlite3")
    calls = []

    def select(store):
        calls.append("trigger")
        return [w], [p], {"source": "audit"}

    def close(windows, packets):
        with store.connection() as db:
            assert (
                db.execute(
                    "SELECT count(*) FROM bt_luyao_pair_reviews WHERE stage='trigger'"
                ).fetchone()[0]
                == 2
            )
        calls.append("close")
        return [{**p, "current": "106"}]

    source = SimpleNamespace(
        DESIGN="v1", __file__=__file__, select_pairs=select, close_packets=close
    )
    monkeypatch.setattr(pair, "_source", lambda: source)
    app = FastAPI()
    app.include_router(router)
    app.include_router(writes)
    app.state.backtest_store = store
    return TestClient(app), store, calls, source, w


def sheet(study, take):
    return {
        "prefix_digest": study["prefix_digest"],
        "labels": [
            dict(
                case_id="W01",
                direction="LONG",
                take=take,
                anchor="99",
                pressure="110",
                invalidation="98",
                structure_ok=True,
                trigger_valid=True,
                reason="锚线已确认",
            )
        ],
    }


def test_two_committed_locks_before_close_and_no_early_answers(env):
    client, store, calls, source, w = env
    assert client.get(BASE).json() == {"items": [], "total": 0}
    assert (
        client.post(BASE, headers={"origin": "https://external.example"}).status_code
        == 403
    )
    original = client.post(BASE).json()
    assert calls == ["trigger"] and client.post(BASE).json() == original
    url = BASE + "/" + original["study_id"]
    assert (
        original["status"] == "TRIGGER"
        and original["cases"] is None
        and original["sampling_audit"] is None
    )
    with (
        store.connection() as db,
        pytest.raises(BacktestError, match="BLIND_PREVIOUSLY_USED_WINDOW"),
    ):
        _check_unseen(
            db,
            [
                {
                    **w,
                    "since": "2025-01-21",
                    "_visible_since": "2025-01-21",
                    "through": "2025-01-21",
                }
            ],
            None,
        )
    assert client.post(url + "/close").status_code == 409
    a = sheet(original, True)
    assert client.post(url + "/labels/close/A", json=a).status_code == 409
    first = client.post(url + "/labels/trigger/A", json=a).json()
    assert (
        first["status"] == "TRIGGER"
        and first["labels"] is None
        and first["packets"] == original["packets"]
    )
    with ThreadPoolExecutor(2) as pool:
        results = list(
            pool.map(lambda _: client.post(url + "/labels/trigger/B", json=a), range(2))
        )
    assert all(r.status_code == 200 for r in results)
    second = results[0].json()
    assert (
        second["status"] == "CLOSE"
        and second["packets"][0]["current"] == "106"
        and second["labels"] is None
    )
    assert (
        client.post(url + "/labels/trigger/A", json=sheet(original, False)).status_code
        == 409
    )
    assert client.post(url + "/labels/close/A", json=a).status_code == 409
    assert (
        client.post(url + "/labels/close/A", json=sheet(second, True)).status_code
        == 409
    )
    changed = sheet(second, False)
    assert client.post(url + "/labels/close/A", json=changed).json()["labels"] is None
    done = client.post(url + "/labels/close/B", json=changed).json()
    assert done["status"] == "REVEALED" and done["sampling_audit"] == {
        "source": "audit", "design": pair.PAIRED_ENROLLMENT_DESIGN,
    }
    assert (
        done["cases"][0]["close"]["current"] == "106"
        and done["labels"]["close"]["A"] == changed["labels"]
    )
    assert client.post(url + "/labels/close/B", json=changed).json() == done
    assert pair.read(RunStore.open_reader(store.path), original["study_id"]) == done


def test_source_failure_keeps_both_trigger_locks_and_allows_restart(env):
    client, store, calls, source, w = env
    j = client.post(BASE).json()
    url = BASE + "/" + j["study_id"]
    close = source.close_packets

    def unavailable(*args):
        raise BacktestError("PAIR_CLOSE_COVERAGE_MISSING")

    source.close_packets = unavailable
    body = sheet(j, False)
    assert client.post(url + "/labels/trigger/A", json=body).status_code == 200
    assert client.post(url + "/labels/trigger/B", json=body).status_code == 409
    pending = client.get(url).json()
    assert (
        pending["status"] == "CLOSE_PENDING"
        and len(pending["locks"]["trigger"]) == 2
        and pending["packets"] == []
    )
    source.close_packets = close
    assert client.post(url + "/close").json()["status"] == "CLOSE"


def test_changed_closing_prefix_stays_sealed_and_bad_trigger_risk_rejected(env):
    client, _, calls, source, _ = env
    study = client.post(BASE).json()
    url = BASE + "/" + study["study_id"]
    bad = sheet(study, True)
    bad["labels"][0]["pressure"] = "101"
    assert (
        client.post(url + "/labels/trigger/A", json=bad).json()["detail"]["code"]
        == "PAIR_ENTRY_RISK_OR_LIQUIDITY"
    )
    first = sheet(study, True)
    assert client.post(url + "/labels/trigger/A", json=first).status_code == 200
    close = source.close_packets

    def changed(windows, packets):
        value = close(windows, packets)
        value[0]["bars"] = [{"i": 8}]
        return value

    source.close_packets = changed
    assert (
        client.post(url + "/labels/trigger/B", json=first).json()["detail"]["code"]
        == "PAIR_TRIGGER_PREFIX_CHANGED"
    )
    sealed = client.get(url).json()
    assert sealed["status"] == "CLOSE_PENDING" and not sealed["packets"]


def test_anchor_design_is_opt_in_and_idempotent(env):
    client, store, calls, source, window = env
    source.ANCHOR_DESIGN = "anchor_v1"
    original = client.post(BASE).json()

    def expanded(store):
        _, packets, audit = source.select_pairs(store)
        return [{**window, "product": "rb"}], packets, audit

    source.select_anchors = expanded
    new = client.post(BASE, params={"design": "anchor_pressure"}).json()
    assert new["status"] == "TRIGGER" and original["study_id"] != new["study_id"]
    assert client.post(BASE, params={"design": "anchor_pressure"}).json() == new
    assert client.post(BASE).json() == original
    assert client.post(BASE, params={"design": "unknown"}).status_code == 422


@pytest.mark.parametrize("design", ["paired", "anchor_pressure"])
def test_new_pair_enrollment_skips_old_design_and_old_study_still_reveals(env, monkeypatch, design):
    from app.backtest_center import luyao_blind, luyao_pair_market

    client, _, _, source, window = env
    source.DESIGN = luyao_pair_market.DESIGN
    source.ANCHOR_DESIGN = luyao_pair_market.ANCHOR_DESIGN
    enrollment_key = "ANCHOR_ENROLLMENT_DESIGN" if design == "anchor_pressure" else "PAIRED_ENROLLMENT_DESIGN"
    archived_key = source.ANCHOR_DESIGN if design == "anchor_pressure" else source.DESIGN
    old_select = source.select_pairs

    def selection(store):
        _, packets, _ = old_select(store)
        return [window.copy()], packets, {"products": ["sn", "pp"]}

    source.select_pairs = source.select_anchors = selection
    source.close_packets = lambda _windows, packets: [{**packets[0], "current": "106"}]
    with monkeypatch.context() as historical:
        historical.setattr(pair, enrollment_key, archived_key)
        historical.setattr(pair, "backtest_product_retired", lambda _product: False)
        historical.setattr(luyao_blind, "require_backtest_product", lambda _product: None)
        window.update(product="sn", contract="SN2505")
        old = client.post(BASE, params={"design": design}).json()
    window.update(product="pp", contract="PP2505")
    current = client.post(BASE, params={"design": design}).json()
    assert current["study_id"] != old["study_id"]
    assert client.post(BASE, params={"design": design}).json() == current
    assert client.get(f'{BASE}/{old["study_id"]}').json() == old
    for study, product, key, scope in (
        (old, "sn", archived_key, ["sn", "pp"]),
        (current, "pp", getattr(pair, enrollment_key), ["pp"]),
    ):
        path = f'{BASE}/{study["study_id"]}'
        for stage in ("trigger", "close"):
            first = sheet(study, False)
            assert client.post(f"{path}/labels/{stage}/A", json=first).status_code == 200
            response = client.post(f"{path}/labels/{stage}/B", json=first)
            assert response.status_code == 200, response.json()
            study = response.json()
        assert study["status"] == "REVEALED"
        assert study["cases"][0]["product"] == product
        assert study["sampling_audit"] == {"design": key, "products": scope}
