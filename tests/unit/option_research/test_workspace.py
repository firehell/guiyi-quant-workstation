from hashlib import sha256
import json
from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest
from app.api.simulation_center import router
from app.simulation_center import option_workspace as ws
from app.simulation_center.option_paper import ACCOUNTS, commit


@pytest.fixture
def view(tmp_path, monkeypatch):
    stable = tmp_path / "oeb-stable-20261220"
    watch = tmp_path / "oeb-watch-20261220"
    (stable / "前瞻").mkdir(parents=True)
    (stable / "冻结.json").write_bytes(b"profile")
    monkeypatch.setenv("GUIYI_OPTION_STUDY_ROOT", str(tmp_path))
    monkeypatch.setattr(ws, "LOCK", sha256(b"profile").hexdigest())
    profile = dict(
        version="oeb-local-account-v1",
        mode="实测",
        start=ws.START,
        lock=ws.LOCK,
        auto_order=False,
        initial="100000",
        accounts=list(ACCOUNTS),
    )
    empty = {
        k: dict(
            权益="100000",
            平仓净额="0",
            完整组=0,
            成交=[],
            未平手数=0,
            逐笔=[],
            盘中回撤="0",
        )
        for k in ACCOUNTS
    }
    state = dict(profile, accounts=empty, days=[], through=None)
    (stable / "前瞻/实测进度.json").write_text(json.dumps(state))
    folder = watch / "模拟账户"
    report = commit(folder / "ledger.sqlite", profile, [("profile", profile)], empty)
    (folder / "账户.json").write_text(json.dumps(report))
    app = FastAPI()
    app.include_router(router)
    with TestClient(app) as client:
        yield client, watch, stable, report


URL = "/api/v1/simulations/option-paper"


def test_readonly(view):
    client, watch, _, report = view
    path = watch / "模拟账户/ledger.sqlite"
    before = path.read_bytes()
    r = client.get(URL).json()
    assert r["sha"] == report["sha"] and r["days"] == 0 and r["through"] is None
    assert [a["key"] for a in r["accounts"]] == list(ACCOUNTS)
    assert not r["auto_order"] and not r["broker_enabled"] and not r["halted"]
    (watch / "暂停新仓").touch()
    assert all("MANUAL_HALT" in a["alerts"] for a in client.get(URL).json()["accounts"])
    assert client.post(URL).status_code == 405 and path.read_bytes() == before


@pytest.mark.parametrize("kind", ["exercise", "mismatch", "newer", "tamper", "sha"])
def test_invalid(view, kind):
    client, watch, stable, report = view
    if kind == "exercise":
        report["identity"]["mode"] = "演练"
    if kind == "mismatch":
        report["accounts"]["B1"]["cash"] = "99999"
    if kind == "newer":
        report["through"] = "2026-12-21"
    if kind == "tamper":
        (stable / "冻结.json").write_bytes(b"bad")
    if kind == "sha":
        report["sha"] = "a" * 64
    (watch / "模拟账户/账户.json").write_text(json.dumps(report))
    r = client.get(URL)
    assert r.status_code == 503 and r.json() == {
        "detail": {"code": "OPTION_PAPER_UNVERIFIED"}
    }
