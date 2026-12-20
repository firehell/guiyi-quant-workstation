from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
import json
from threading import Barrier, Event
import asyncio

from fastapi.testclient import TestClient
import pytest

from app.api import strategy_center as api
from app.main import app
from app.services.strategy_center import htdy, subing
from app.services.strategy_center.reads import DomainReads, projection
from guiyi_quant.htdy_paper.execution import INDEPENDENT


PREFIX = "/api/v1/strategies"


@pytest.fixture
def client(monkeypatch, tmp_path):
    monkeypatch.setenv("GUIYI_BACKTEST_STORE", str(tmp_path / "runs.db"))
    monkeypatch.setattr(api, "_reads", DomainReads(timeout=0.25))
    with TestClient(app) as test_client:
        yield test_client


def test_active_directory_uses_existing_public_entrypoints(client):
    result = client.get(PREFIX).json()
    assert result["version"] == "0.1.17"
    assert [row["strategy_id"] for row in result["items"]] == [
        "newow_trend", "newow_oscillation", "newow_main_rise", "newow_dual_fusion",
        "htdy_60m", "subing_v5",
    ]
    assert [row["lifecycle"] for row in result["items"]] == ["ACTIVE"] * 5 + ["RESEARCH"]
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
    for retired in ("bd_dual_tranche", "luyao_price_action", "luyao_mechanical", "bd_luyao"):
        for suffix in ("", "/runtime", "/bindings", "/evidence", "/research-records"):
            response = client.get(f"{PREFIX}/{retired}{suffix}")
            assert response.status_code == 410 and response.json()["detail"]["code"] == "STRATEGY_ARCHIVED"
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
            assert len(client.get(PREFIX).json()["items"]) == 6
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


@pytest.fixture
def paper_heartbeat(monkeypatch, tmp_path):
    from app import runtime_bindings, runtime_market_cohort_host, runtime_retention

    root = tmp_path / "htdy-forward/accounts"
    root.mkdir(parents=True)
    path = root / "heartbeat.json"
    profile = dict(id="c" * 32, revision="a" * 40, policy=dict(auto_order=False))
    monkeypatch.setattr(htdy, "runtime_directory", lambda: tmp_path)
    monkeypatch.setattr(htdy, "identity", lambda _: profile)
    monkeypatch.setattr(runtime_retention, "_read_standalone_launchd", lambda *a, **kw: "job\n\tpid = 123")
    arguments = (str(tmp_path / "services/quant-api/.venv/bin/python"), "-B", "-u",
                 str(tmp_path / "scripts/research/htdy_forward.py"), "run", profile["id"], profile["revision"], "b" * 40)
    monkeypatch.setattr(runtime_retention, "_standalone_loaded_definition",
                        lambda *a: (arguments, {}, {"working directory": str(tmp_path)}))
    monkeypatch.setattr(runtime_retention, "_simulation_paths", lambda *a: None)
    monkeypatch.setattr(runtime_bindings, "_git", lambda *a: "b" * 40)
    monkeypatch.setattr(runtime_market_cohort_host, "_pid_has_lock", lambda pid, lock:
                        pid == 123 and lock == tmp_path / "htdy-forward/owner.lock")

    def write(**overrides):
        hb = dict(id=profile["id"], activated_revision=profile["revision"], pid=123, revision="b" * 40,
                  execution_policies=dict.fromkeys("AB", INDEPENDENT), status="RUNNING", at=datetime.now(UTC).isoformat())
        path.write_text(json.dumps(hb | overrides))
        path.chmod(0o600)

    return write


@pytest.mark.parametrize("state,age,expected", [
    ("RUNNING_WAITING_DAY_SESSION", 0, "WAITING_SESSION"), ("RUNNING", 0, "AVAILABLE"),
    ("STOPPED", 0, "UNVERIFIED"), ("RUNNING", 100, "STALE"), ("SETTLED", 0, "WAITING_SESSION"),
    ("BLOCKED:ROLL_BARRIER", 0, "UNVERIFIED"), ("RUNNING", -60, "STALE"),
])
def test_htdy_runtime_uses_paper_only(paper_heartbeat, state, age, expected):
    at = datetime.now(UTC) - timedelta(seconds=age)
    paper_heartbeat(status=state, at=at.isoformat())
    result = htdy.runtime()
    assert result["status"] == expected and result["source_status"] == state and result["source_as_of"] == at
    if expected == "UNVERIFIED":
        assert result["diagnostic"] == state
    assert htdy.bindings()["paper_groups"] == ["A", "B"]


def test_unexpected_heartbeat_text_is_not_exposed(paper_heartbeat):
    paper_heartbeat(status="BLOCKED:/private/untrusted")
    result = htdy.runtime()
    assert result["source_status"] == result["diagnostic"] == "UNKNOWN"
    assert result["status"] == "UNVERIFIED"


@pytest.mark.parametrize("drift", [
    dict(execution_policies={"A": "old", "B": INDEPENDENT}),
    dict(execution_policies={"A": INDEPENDENT, "B": "old"}),
    dict(execution_policies={"A": INDEPENDENT}), dict(execution_policies=["A", "B"]),
    dict(activated_revision="b" * 40), dict(revision="a" * 40), dict(id="other"), dict(pid=321),
])
def test_htdy_fresh_heartbeat_cannot_hide_drift(paper_heartbeat, drift, monkeypatch):
    paper_heartbeat(**drift)
    monkeypatch.setattr(htdy, "read_paper", lambda group: pytest.fail("unverified owner"))
    for read in (htdy.runtime, htdy.bindings, htdy.evidence):
        value = read()
        assert value["status"] == "UNVERIFIED" and value["source_as_of"] is not None
        assert value["source_status"] == "RUNNING"


def test_htdy_evidence_requires_both_bound_ledgers(paper_heartbeat, monkeypatch):
    from app import runtime_market_cohort_host

    paper_heartbeat()
    ledgers = {g: dict(account=g, run_id="c" * 32, execution_policy=INDEPENDENT, fill_count=n)
               for g, n in (("A", 0), ("B", 2))}
    monkeypatch.setattr(htdy, "read_paper", ledgers.__getitem__)
    assert "ledger_fill_counts" not in htdy.runtime()
    assert htdy.evidence()["ledger_fill_counts"] == {"A": 0, "B": 2}
    ledgers["B"]["run_id"] = "other"
    assert htdy.evidence()["diagnostic"] == "HTDY_PAPER_LEDGER_MISMATCH"
    monkeypatch.setattr(runtime_market_cohort_host, "_pid_has_lock", lambda *a: False)
    assert htdy.runtime()["diagnostic"] == "HTDY_PAPER_OWNER_MISMATCH"


def test_retired_studies_have_no_application_routes(client):
    paths = client.app.openapi()["paths"]
    assert not any("luyao" in path for path in paths)
    assert client.get(f"{PREFIX}/bd_luyao/archive/luyao").status_code == 404
    for family in ("luyao-blind", "luyao-pair"):
        path = f"/api/v1/backtests/{family}"
        assert client.get(path).status_code == 404
        assert client.post(path, json={}).status_code == 404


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
