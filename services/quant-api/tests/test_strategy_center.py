from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from threading import Barrier, Event
import asyncio

from fastapi.testclient import TestClient
import pytest

from app.api import strategy_center as api
from app.main import app
from app.services.strategy_center import htdy, subing
from app.services.strategy_center.reads import DomainReads, projection


PREFIX = "/api/v1/strategies"


@pytest.fixture
def client(monkeypatch, tmp_path):
    monkeypatch.setenv("GUIYI_BACKTEST_STORE", str(tmp_path / "runs.db"))
    monkeypatch.setattr(api, "_reads", DomainReads(timeout=0.25))
    with TestClient(app) as test_client:
        yield test_client


def test_active_directory_uses_existing_public_entrypoints(client):
    result = client.get(PREFIX).json()
    assert result["version"] == "0.1.8"
    assert [row["strategy_id"] for row in result["items"]] == [
        "newow_trend", "newow_oscillation", "newow_main_rise", "newow_dual_fusion",
        "htdy_60m", "subing_portfolio_16", "bd_dual_tranche", "luyao_price_action", "luyao_mechanical",
    ]
    assert [row["lifecycle"] for row in result["items"]] == ["ACTIVE"] * 6 + ["RESEARCH"] * 3
    assert client.get(f"{PREFIX}/not-active").status_code == 404
    assert client.post(f"{PREFIX}/newow_trend").status_code == 405

    original = client.get(f"{PREFIX}/htdy_60m").json()
    assert original["capability"] == {"60m": None}
    assert set(original["allowed_uses"]) == {
        "retrospective_repainting_observation", "offline_simnow_validation",
    }
    assert len({ref["value"] for ref in original["references"]}) == 2
    bd = client.get(f"{PREFIX}/bd_dual_tranche").json()
    assert bd["strategy"]["lifecycle"] == "RESEARCH"
    assert bd["capability"] == {"30m": ["rb", "i", "ur"]}
    assert client.get(f"{PREFIX}/bd_dual_tranche/runtime").json()["status"] == "RESEARCH_ONLY"
    assert client.get(f"{PREFIX}/bd_dual_tranche/evidence").json()["status"] == "NOT_PUBLISHED"
    paper = client.get(f"{PREFIX}/subing_portfolio_16").json()
    assert len(paper["policy"]["products"]) == 15
    assert "pr" not in paper["policy"]["products"]
    assert paper["policy"]["version"] == "subing_portfolio_one_lot_v3"
    assert paper["policy"]["initial_cash"] == "1000000"
    assert paper["policy"]["max_lots"] == 1
    assert client.get(f"{PREFIX}/htdy_60m/evidence?product=jm&frequency=60m").status_code == 422
    assert client.get(f"{PREFIX}/newow_trend/bindings?product=jm").status_code == 422
    for product in ("bz", "pb", "pf", "pl", "pr", "px", "sn", "ss", "rs"):
        response = client.get(f"{PREFIX}/newow_trend/bindings?product={product}&frequency=60m")
        assert response.status_code == 410
        assert response.json()["detail"]["code"] == "PRODUCT_RETIRED"



def test_runtime_fanout_times_out_one_owner_and_prioritizes_the_directory(client, monkeypatch):
    stalled = Event()
    entered = Event()
    other_reads = Barrier(2)

    def stall():
        entered.set()
        assert stalled.wait(timeout=4)
        return projection(htdy.SOURCE, "AVAILABLE")

    def read_other():
        other_reads.wait(timeout=1)
        return projection("verified source", "AVAILABLE")

    monkeypatch.setattr(htdy, "runtime", stall)
    monkeypatch.setattr(api.newow.Newow, "runtime", staticmethod(read_other))
    monkeypatch.setattr(subing, "runtime", read_other)
    with ThreadPoolExecutor(max_workers=1) as executor:
        first = executor.submit(client.get, f"{PREFIX}/runtime")
        try:
            assert entered.wait(timeout=2)
            assert len(client.get(PREFIX).json()["items"]) == 9
            assert "60m" in client.get(f"{PREFIX}/htdy_60m").json()["capability"]
            value = first.result(timeout=2).json()["domains"]
            assert value["htdy"]["diagnostic"] == "SOURCE_TIMEOUT"
            assert [value[domain]["status"] for domain in ("newow", "subing")] == ["AVAILABLE", "AVAILABLE"]
            assert client.get(f"{PREFIX}/htdy_60m/runtime").json()["diagnostic"] == "SOURCE_BUSY"
        finally:
            stalled.set()


def test_cancelled_client_does_not_admit_duplicate_source_work():
    stalled = Event()
    entered = Event()

    def stall():
        entered.set()
        assert stalled.wait(timeout=3)
        return projection("source", "AVAILABLE")

    async def exercise():
        reader = DomainReads()
        pending = asyncio.create_task(reader.run("newow", "source", stall))
        try:
            assert await asyncio.to_thread(entered.wait, 1)
            pending.cancel()
            with pytest.raises(asyncio.CancelledError):
                await pending
            assert (await reader.run("newow", "source", stall))["diagnostic"] == "SOURCE_BUSY"
        finally:
            stalled.set()

    asyncio.run(exercise())


def test_paper_stale_heartbeat_preserves_one_run_and_journal(monkeypatch):
    ts = datetime.now(UTC) - timedelta(minutes=1)
    monkeypatch.setattr(subing, "read_status", lambda **_: dict(
        status="STALE_OR_STOPPED", worker_status="RUNNING", worker_at=ts, run_id="shared-run",
        sequence=250, observed_at=ts.isoformat(), auto_order=False,
    ))
    value = subing.runtime()
    assert value["status"] == "STALE"
    assert value["domain_status"] == "STALE_OR_STOPPED"
    assert value["heartbeat_status"] == "RUNNING"
    assert value["source_as_of"] == ts
    assert value["run_id"] == "shared-run"
    assert value["sequence"] == 250
    assert value["authorization"]["auto_order"] is False


def test_retired_reference_trade_link_is_no_longer_dispatched(client):
    assert client.get("/api/v1/reference-trading/newow/trade-endpoint").status_code == 404


def test_paper_performance_uses_committed_daily_marks_and_exact_product_pnl():
    account = {"daily": {
        "2026-11-26": {"day_start": "1000000.00", "equity": "1010000.00"},
        "2026-11-27": {"day_start": "1010000.00", "equity": "999900.00"},
    }}
    products = [{"product": "jm", "accounts": [
        {"contract": "JM2701", "summary": {"net_pnl": "-100.00"}},
    ]}]
    data = subing.performance(account, products)
    assert data["net_pnl"] == "-100.00"
    assert Decimal(data["max_drawdown_pct"]) == Decimal("1")
    assert data["contributions"] == [{"product": "jm", "net_pnl": "-100.00"}]
    rejected = subing.performance({**account, "valuation_unproven": ["JM2701"]}, products)
    assert rejected["status"] == "UNAVAILABLE"
    assert rejected["contributions"][0]["net_pnl"] is None
    assert "max_drawdown_pct" not in rejected


def test_research_records_keep_candidate_decisions_and_shadow_identity(client, tmp_path, monkeypatch):
    import json

    from app.services.strategy_center import research_records

    strategy = "newow_trend"
    path = tmp_path / "strategy-research-records.json"
    monkeypatch.setattr(research_records, "runtime_directory", lambda: tmp_path)
    url = f"{PREFIX}/{strategy}/research-records"
    assert client.get(url).json()["reviews"] == []
    experiment = "a" * 32
    member = f"{experiment}:0:comparison:2"
    records = {
        "reviews": [{
            "review_id": "review1", "strategy_id": strategy, "experiment_id": experiment, "member_id": member,
            "reviewed_at": "2026-11-20T09:00:00+08:00", "reviewer": "owner",
            "decision": "CONTINUE_RESEARCH", "reason": "等待更长验证区间",
        }],
        "shadow": [{
            "strategy_id": strategy, "evidence_id": "obs1", "run_id": "run1",
            "formula_version": "formula1", "profile_id": "profile1", "source": "archive",
            "source_sha256": "b" * 64, "since": "2026-11-01", "through": "2026-11-12",
            "recorded_at": "2026-11-20T09:00:00+08:00", "outcome": "INSUFFICIENT", "note": "记录示例",
        }],
    }
    path.write_text(json.dumps(records))
    path.chmod(0o600)
    response = client.get(url)
    assert response.status_code == 200
    assert response.json()["reviews"][0]["member_id"] == member
    assert response.json()["shadow"][0]["run_id"] == "run1"
    assert client.get(f"{PREFIX}/newow_oscillation/research-records").json()["shadow"] == []
    assert client.post(url).status_code == 405
    records["reviews"][0]["member_id"] = "unrelated"
    path.write_text(json.dumps(records))
    assert client.get(url).status_code == 503


@pytest.mark.parametrize(("status", "current", "expected"), [
    ("WAITING_SESSION", True, "WAITING_SESSION"), ("WAITING_SESSION", False, "UNVERIFIED"),
    ("MANUAL_REQUIRED", True, "UNVERIFIED"), ("STALE", True, "STALE"),
    ("RECONNECTING", True, "UNVERIFIED"), ("OBSERVING", True, "AVAILABLE"),
])
def test_htdy_simnow_break_is_not_running(monkeypatch, status, current, expected):
    at = datetime.now(UTC)
    account = dict(status=status, observed_at=at, deployment=None,
                   pilot=dict(strategies=["htdy_60m"], current=current,
                              status="RUNNING" if status == "OBSERVING" else status))
    monkeypatch.setenv("GUIYI_SIMULATION_READER_DSN", "fixture")
    monkeypatch.setattr(htdy, "read_workstation", lambda *_: {"accounts": [account]})
    result = htdy.runtime()
    assert result["status"] == expected
    assert result["source_as_of"] == (at if expected in {"AVAILABLE", "WAITING_SESSION"} else None)
