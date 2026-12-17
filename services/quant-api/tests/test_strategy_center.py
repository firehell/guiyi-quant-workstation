from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from threading import Barrier, Event
from types import SimpleNamespace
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
    assert result["version"] == "0.1.12"
    assert [row["strategy_id"] for row in result["items"]] == [
        "newow_trend", "newow_oscillation", "newow_main_rise", "newow_dual_fusion",
        "htdy_60m", "subing_v5", "bd_luyao",
    ]
    assert [row["lifecycle"] for row in result["items"]] == ["ACTIVE"] * 5 + ["RESEARCH"] * 2
    assert result["items"][3]["kind"] == "COMPOSITE"
    assert result["items"][3]["dependencies"] == ["newow_trend", "newow_oscillation"]
    assert client.get(f"{PREFIX}/not-active").status_code == 404
    assert client.post(f"{PREFIX}/newow_trend").status_code == 405

    original = client.get(f"{PREFIX}/htdy_60m").json()
    assert original["capability"] == {"60m": None}
    assert set(original["allowed_uses"]) == {
        "retrospective_repainting_observation", "offline_simnow_validation",
    }
    assert len({ref["value"] for ref in original["references"]}) == 2
    from guiyi_quant import bd_luyao
    from app.backtest_center.luyao_intraday import FLOW_PROFILE_ID
    from guiyi_quant.luyao_strategy import FORMULA_VERSION, PATTERN_VERSION, PROFILE_ID

    for retired in ("bd_dual_tranche", "luyao_price_action", "luyao_mechanical"):
        for suffix in ("", "/runtime", "/bindings", "/evidence"):
            assert client.get(f"{PREFIX}/{retired}{suffix}").status_code == 404
    url = f"{PREFIX}/bd_luyao"
    fused = client.get(url).json()
    assert fused["strategy"]["lifecycle"] == "RESEARCH"
    assert fused["strategy"]["name"] == "BD 路遥趋势策略"
    assert fused["capability"] == {"30m": ["rb", "ur", "i", "jm"]}
    assert fused["allowed_uses"] == ["historical_research"]
    assert {ref["kind"]: ref["value"] for ref in fused["references"]} == {
        "formula": "bd_luyao_trend_30m_v1", "profile": "bd_luyao_v1", "pattern_engine": PATTERN_VERSION,
        "risk_policy": bd_luyao.RISK_VERSION, "position_policy": bd_luyao.POSITION_VERSION,
        "decision_policy": "bd_luyao_dual_risk_v1",
    }
    for path in ("runtime", "bindings"):
        assert client.get(f"{url}/{path}").json()["status"] == "RESEARCH_ONLY"
    evidence = client.get(f"{url}/evidence").json()
    assert evidence["run_id"] is None and "samples" not in evidence
    sample = client.get(f"{url}/archive/luyao").json()
    assert sample["status"] == "RESEARCH_SAMPLE" and "run_id" not in sample
    assert sample["formula_version"] == FORMULA_VERSION
    assert sample["profile_id"] == PROFILE_ID and sample["pattern_version"] == PATTERN_VERSION
    assert {s["physical_contract"]: (s["bars"], len(s["setups"])) for s in sample["samples"]} == {
        "AP2701": (168, 2), "SA2701": (252, 5), "FU2601": (24, 0), "AP2605": (16, 0),
    }
    flow = sample["intraday_research"]
    assert flow["status"] == "RESEARCH_SAMPLE"
    assert flow["sample"]["profile_id"] == FLOW_PROFILE_ID
    assert flow["sample"]["frequency"] == "1m"
    assert flow["sample"]["count"] == sum(flow["sample"]["counts_by_side"].values())
    assert (flow["sample"]["physical_contract"], flow["sample"]["bars"], flow["sample"]["count"]) == ("AP2605", 450, 2)
    assert client.get(f"{url}/evidence?product=rb&frequency=30m").status_code == 422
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
            assert len(client.get(PREFIX).json()["items"]) == 7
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


def test_v5_is_the_only_subing_definition_and_has_no_account_binding(client):
    rows = [item for item in client.get(PREFIX).json()["items"] if item["domain"] == "subing"]
    assert [(r["strategy_id"], r["name"], r["lifecycle"]) for r in rows] == [("subing_v5", "苏冰 V5", "RESEARCH")]
    for suffix in ("", "/bindings", "/runtime", "/evidence", "/research-records"):
        assert client.get(f"{PREFIX}/subing_portfolio_16{suffix}").status_code == 404
    root = f"{PREFIX}/subing_v5"
    detail = client.get(root).json()
    assert detail["allowed_uses"] == ["historical_research"] and "policy" not in detail
    assert detail["capability"] == {"15m": None}
    assert detail["backtest"] == dict(primary_slippage_ticks=1, stress_slippage_ticks=2, per_side=True,
                                       initial_capital="1000000", commission="dated", execution_frequency="1m",
                                       shared_capital=False)
    for resource in ("runtime", "bindings"):
        facts = client.get(f"{root}/{resource}").json()
        assert facts["status"] == "RESEARCH_ONLY" and "run_id" not in facts
    assert client.get(f"{root}/runtime").json()["authorization"] == {"auto_order": False}
    assert client.get(f"{root}/evidence?product=jm&frequency=15m").status_code == 422


def test_retired_reference_trade_link_is_no_longer_dispatched(client):
    assert client.get("/api/v1/reference-trading/newow/trade-endpoint").status_code == 404


def test_v5_archive_preserves_original_window_cost_and_run_identity(client, tmp_path, monkeypatch):
    import csv
    import json
    from pathlib import Path

    root = Path(__file__).resolve().parents[3] / "docs/research"
    with (root / "subing-v5-universe.csv").open(encoding="utf-8-sig") as source:
        pins = {r["product"]: [r["tick1"], r["tick2"]] for r in csv.DictReader(source) if r["status"] == "COMPLETE"}
    for product, ids in json.loads((root / "subing-v5-revision.json").read_bytes()).items():
        pins[product] = [ids["1"], ids["2"]]
    url = f"{PREFIX}/subing_v5/evidence"
    data = client.get(url).json()
    assert data["status"] == "HISTORICAL_RESULT" and data["decision_policy"] == "subing15_V5"
    assert len(data["items"]) == len({r["product"] for r in data["items"]}) == 43
    completed = [r for r in data["items"] if r["status"] == "COMPLETE"]
    assert len(completed) == len(pins) == 21
    for r in completed:
        assert (r["start"], r["end"]) == (("2025-01-08", "2026-04-08") if r["product"] == "ps"
                                          else ("2023-01-03", "2024-03-29"))
        assert [r[k]["slippage_ticks"] for k in ("primary", "stress")] == [1, 2]
        assert [r[k]["run_id"] for k in ("primary", "stress")] == pins[r["product"]]
    assert all("primary" not in r and "stress" not in r for r in data["items"] if r["status"] != "COMPLETE")
    assert completed[0]["product"] == "lh" and completed[-1]["product"] == "ps"
    jm, = (r for r in completed if r["product"] == "jm")
    assert (jm["primary"]["net_pnl"], jm["primary"]["max_drawdown_pct"]) == ("36261.31", "2.37")
    path = tmp_path / "changed.json"
    monkeypatch.setattr(subing, "ARCHIVE", path)
    assert client.get(url).json()["diagnostic"] == "V5_ARCHIVE_UNAVAILABLE"
    path.write_text("{}")
    rejected = client.get(url).json()
    assert rejected["diagnostic"] == "V5_ARCHIVE_CHANGED" and "items" not in rejected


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


def test_retired_luyao_studies_are_archive_only(client):
    for family in ("luyao-blind", "luyao-pair"):
        path = f"/api/v1/backtests/{family}"
        assert client.get(path).status_code == 200
        assert client.post(path, json={}).status_code == 405
        assert not any(key.startswith(path) and "post" in endpoints
                       for key, endpoints in client.app.openapi()["paths"].items())

def test_fusion_links_only_exact_experiment_and_isolates_historical(monkeypatch, tmp_path):
    from app.backtest_center.store import RunStore
    from app.services.strategy_center import bd_luyao

    dates = dict(start="2025-11-01", end="2026-10-31")
    config = dict(**dates, strategy_id="bd_luyao", sample_type="experiment", product="jm", slippage_ticks=1,
                  formula_version="bd_luyao_trend_30m_v1", profile_id="bd_luyao_study_F_BOTH_v1")
    row = dict(stage="F", direction="BOTH", status="COMPLETE", product="jm", slippage_ticks=1, result_digest="a"*64)
    snapshot = dict(fusion_stage="F", direction="BOTH")
    run = dict(status="SUCCEEDED", config=config, snapshot=snapshot, result_digest="a"*64)
    assert bd_luyao._linked(row, dates, run)
    for change in ({"stage": "C"}, {"direction": "SHORT"}, {"product": "i"}, {"result_digest": "b"*64},
                   {"slippage_ticks": 2}, {"status": "BLOCKED"}):
        assert not bd_luyao._linked({**row, **change}, dates, run)
    assert not bd_luyao._linked(row, dates, {**run, "snapshot": dict(snapshot, fusion_stage="A")})
    assert not bd_luyao._linked(row, dates, {**run, "config": dict(config, strategy_id="bd_dual_tranche")})

    def historical(**filters):
        assert filters["strategy_id"] == "bd_luyao" and filters["sample_type"] == "historical"
        return {"latest_success": None}

    monkeypatch.setattr(RunStore, "open_reader", lambda path: SimpleNamespace(list=historical))
    monkeypatch.setattr(bd_luyao, "ARCHIVE", tmp_path / "none.json")
    assert bd_luyao.evidence(tmp_path)["status"] == "NOT_PUBLISHED"


def test_fusion_archive_is_pinned_and_local_run_links_are_optional(monkeypatch, tmp_path):
    from app.services.strategy_center import bd_luyao

    result = bd_luyao.evidence(tmp_path / "missing.sqlite3")
    assert result["status"] == "HISTORICAL_RESULT"
    rows = result["study"]["items"]
    assert len(rows) == 64 and all(r["status"] == "COMPLETE" for r in rows)
    assert len({r["run_id"] for r in rows}) == 64
    assert len({r["code_sha256"] for r in rows}) == 1
    expected = {(stage, "BOTH") for stage in "ABCDEF"} | {("F", "LONG"), ("F", "SHORT")}
    for product in ("rb", "ur", "i", "jm"):
        cohort = [r for r in rows if r["product"] == product]
        assert len({r["source_sha256"] for r in cohort}) == 1
        for ticks in (1, 2):
            assert {(r["stage"], r["direction"]) for r in cohort if r["slippage_ticks"] == ticks} == expected
    assert not any(r["linked"] for r in rows)
    path = tmp_path / "changed.json"
    path.write_bytes(bd_luyao.ARCHIVE.read_bytes() + b" ")
    monkeypatch.setattr(bd_luyao, "ARCHIVE", path)
    assert bd_luyao.evidence(tmp_path / "missing.sqlite3")["status"] == "UNAVAILABLE"


def test_htdy_endpoint_archive_is_independent_and_pinned(client, monkeypatch, tmp_path):
    path = f"{PREFIX}/htdy_60m/archive/prefix32"
    report = client.get(path).json()
    assert report["status"] == "HISTORICAL_RESULT"
    assert (report["start"], report["first_settlement"], report["end"]) == ("2023-12-03", "2023-12-04", "2026-12-02")
    assert len(report["items"]) == 43
    complete = [r for r in report["items"] if r["status"] == "COMPLETE"]
    assert len(complete) == 36
    assert len({r[k]["run_id"] for r in complete for k in ("primary", "stress")}) == 72
    silver = next(r for r in complete if r["product"] == "ag")
    assert silver["primary"]["net_pnl"] == "-109415.56"
    assert silver["stress"]["closed"] == 166
    assert all("primary" not in r for r in report["items"] if r["status"] != "COMPLETE")
    monkeypatch.setattr(htdy, "ARCHIVE", tmp_path / "changed.json")
    assert client.get(path).json()["diagnostic"] == "HTDY_STUDY_UNAVAILABLE"
    htdy.ARCHIVE.write_text("{}")
    assert client.get(path).json()["diagnostic"] == "HTDY_STUDY_CHANGED"
