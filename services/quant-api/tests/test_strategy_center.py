from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
import json
from threading import Barrier, Event
import asyncio

from fastapi.testclient import TestClient
import pytest

from app.api import strategy_center as api
from app.main import app
from app.services.strategy_center import htdy
from guiyi_quant.subing_one_lot import EXPANDED_PORTFOLIO_PRODUCTS, portfolio_policy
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
    assert result["version"] == "0.1.19"
    assert [row["strategy_id"] for row in result["items"]] == [
        "newow_trend", "newow_oscillation", "newow_main_rise", "newow_dual_fusion",
        "htdy_60m", "subing_portfolio",
    ]
    assert [row["lifecycle"] for row in result["items"]] == ["ACTIVE"] * 6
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
    for retired in ("bd_dual_tranche", "luyao_price_action", "luyao_mechanical", "bd_luyao", "subing_v5"):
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
    monkeypatch.setattr(api, "_subing_read", read_other)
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


def test_only_subing_strategy_matches_the_committed_paper_snapshot(client, monkeypatch):
    rows = [item for item in client.get(PREFIX).json()["items"] if item["domain"] == "subing"]
    assert [(r["strategy_id"], r["name"], r["lifecycle"]) for r in rows] == [("subing_portfolio", "苏冰", "ACTIVE")]
    for suffix in ("", "/bindings", "/runtime", "/evidence", "/research-records"):
        assert client.get(f"{PREFIX}/subing_portfolio_16{suffix}").status_code == 404
    root = f"{PREFIX}/subing_portfolio"
    detail = client.get(root).json()
    policy = portfolio_policy(EXPANDED_PORTFOLIO_PRODUCTS)
    assert detail["policy"] == policy and len(policy["products"]) == 15
    focus = detail["research_focus"]
    assert (focus["research_id"], focus["product"], focus["frequency"]) == ("subing_jm_v5_atr", "jm", "15m")
    assert set(focus["runs"]) == {"holdout", "development"}
    assert len({uid for pair in focus["runs"].values() for uid in pair}) == 4
    assert "18 笔" in focus["qualification"]
    assert client.get(f"{PREFIX}/{focus['research_id']}").status_code == 404
    assert detail["allowed_uses"] == ["paper"] and "backtest" not in detail
    assert detail["capability"] == {f: policy["products"] for f in ("1m", "30m", "60m")}
    assert detail["references"][0]["value"] == "subing_portfolio_one_lot_v3"
    assert client.get(f"{root}/evidence?product=jm&frequency=15m").status_code == 422

    def read(*, include_charts, simulation_days):
        assert include_charts is False and simulation_days == 5
        return dict(status="SESSION_BREAK", worker_at="2026-12-22T04:00:00Z", worker_status="SESSION_BREAK",
                    run_id="shared", sequence=100, trading_day="2026-12-22", auto_order=False, day_net="0.00",
                    account=dict(policy=policy, equity="996300.35"),
                    simulation=dict(positions=[{}], intents=[], fills=[{"fill_id": "recent"}, {"fill_id": "old"}]))

    monkeypatch.setattr(api.subing_portfolio, "read_status", read)
    for resource in ("runtime", "bindings", "evidence"):
        facts = client.get(f"{root}/{resource}").json()
        assert "research_focus" not in facts
        assert facts["status"] == "WAITING_SESSION" and facts["domain_status"] == "SESSION_BREAK"
        assert facts["authorization"] == {"auto_order": False} and "items" not in facts
        assert (facts["run_id"], facts["sequence"], facts["account_policy"]) == ("shared", 100, policy["version"])
        if resource == "bindings":
            assert facts["products"] == policy["products"] and "paper" not in facts
        else:
            assert facts["paper"] == dict(equity="996300.35", day_net="0.00", position_count=1,
                                           pending_count=0, last_fill={"fill_id": "recent"})


@pytest.mark.parametrize("raw, run_id, status", [
    ("NOT_STARTED", None, "NOT_REGISTERED"), ("WAITING_EXECUTION_FACTS", None, "WAITING"),
    ("SCOPE_HANDOFF_PENDING", "old", "BLOCKED"), ("STALE_OR_STOPPED", "shared", "STALE"),
    ("BLOCKED", "shared", "BLOCKED"), ("RUNNING", None, "UNVERIFIED"), ("UNKNOWN", "shared", "UNVERIFIED"),
])
def test_subing_never_displays_unverified_balances(client, monkeypatch, raw, run_id, status):
    snapshot = dict(status=raw, run_id=run_id, auto_order=False, sequence=5,
                    worker_code="PORTFOLIO_BACKLOG_REVIEW_REQUIRED" if raw == "BLOCKED" else "unsafe text",
                    account=dict(policy=portfolio_policy(EXPANDED_PORTFOLIO_PRODUCTS), equity="123"))
    monkeypatch.setattr(api.subing_portfolio, "read_status", lambda **kwargs: snapshot)
    facts = client.get(f"{PREFIX}/subing_portfolio/runtime").json()
    assert facts["status"] == status and "paper" not in facts
    if raw == "BLOCKED":
        assert facts["diagnostic"] == "PORTFOLIO_BACKLOG_REVIEW_REQUIRED"
    assert "unsafe text" not in str(facts)
    if run_id != "shared":
        assert "run_id" not in facts


def test_subing_rejects_wrong_account_and_preserves_unproven_valuation(client, monkeypatch):
    policy = portfolio_policy(EXPANDED_PORTFOLIO_PRODUCTS)
    snapshot = dict(status="RUNNING", run_id="shared", auto_order=False, sequence=1,
                    account=dict(policy=policy, equity=None), day_net=None,
                    simulation=dict(positions=[], intents=[], fills=[]))
    monkeypatch.setattr(api.subing_portfolio, "read_status", lambda **kwargs: snapshot)
    url = f"{PREFIX}/subing_portfolio/runtime"
    facts = client.get(url).json()
    assert facts["status"] == "AVAILABLE"
    assert facts["paper"]["day_net"] is facts["paper"]["equity"] is facts["paper"]["last_fill"] is None
    for override in (dict(account={"policy": dict(policy, products=policy["products"][:-1])}),
                     dict(sequence=None), dict(sequence=-1), dict(run_id=" "), dict(auto_order=True)):
        monkeypatch.setattr(api.subing_portfolio, "read_status", lambda **kwargs: {**snapshot, **override})
        facts = client.get(url).json()
        assert facts["status"] == "UNVERIFIED" and "run_id" not in facts and "paper" not in facts


def test_retired_reference_trade_link_is_no_longer_dispatched(client):
    assert client.get("/api/v1/reference-trading/newow/trade-endpoint").status_code == 404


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

    root = tmp_path / "htdy-four-forward/accounts"
    root.mkdir(parents=True)
    path = root / "heartbeat.json"
    profile = dict(id="c" * 32, revision="a" * 40, policy=dict(auto_order=False))
    monkeypatch.setattr(htdy, "runtime_directory", lambda: tmp_path)
    monkeypatch.setattr(htdy, "identity", lambda _, *, four: profile if four else None)
    monkeypatch.setattr(runtime_retention, "_read_standalone_launchd", lambda *a, **kw: "job\n\tpid = 123")
    arguments = (str(tmp_path / "services/quant-api/.venv/bin/python"), "-B", "-u",
                 str(tmp_path / "scripts/research/htdy_forward.py"), "four-run")
    monkeypatch.setattr(runtime_retention, "_standalone_loaded_definition",
                        lambda *a: (arguments, {}, {"working directory": str(tmp_path)}))
    monkeypatch.setattr(runtime_retention, "_simulation_paths", lambda *a: None)
    monkeypatch.setattr(runtime_bindings, "_git", lambda *a: "a" * 40)
    monkeypatch.setattr(runtime_market_cohort_host, "_pid_has_lock", lambda pid, lock:
                        pid == 123 and lock == tmp_path / "htdy-four-forward/owner.lock")

    def write(**overrides):
        hb = dict(id=profile["id"], activated_revision=profile["revision"], pid=123, revision="a" * 40,
                  execution_policies={"FOUR644": INDEPENDENT}, status="RUNNING", at=datetime.now(UTC).isoformat())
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
    assert htdy.bindings()["paper_groups"] == ["FOUR644"]


def test_unexpected_heartbeat_text_is_not_exposed(paper_heartbeat):
    paper_heartbeat(status="BLOCKED:/private/untrusted")
    result = htdy.runtime()
    assert result["source_status"] == result["diagnostic"] == "UNKNOWN"
    assert result["status"] == "UNVERIFIED"


@pytest.mark.parametrize("drift", [
    dict(execution_policies={"FOUR644": "old"}),
    dict(execution_policies={"A": INDEPENDENT, "B": "old"}),
    dict(execution_policies={"A": INDEPENDENT}), dict(execution_policies=["A", "B"]),
    dict(activated_revision="b" * 40), dict(revision="b" * 40), dict(id="other"), dict(pid=321),
])
def test_htdy_fresh_heartbeat_cannot_hide_drift(paper_heartbeat, drift, monkeypatch):
    paper_heartbeat(**drift)
    monkeypatch.setattr(htdy, "read_paper", lambda group: pytest.fail("unverified owner"))
    for read in (htdy.runtime, htdy.bindings, htdy.evidence):
        value = read()
        assert value["status"] == "UNVERIFIED" and value["source_as_of"] is not None
        assert value["source_status"] == "RUNNING"


def test_htdy_evidence_requires_bound_four_ledger(paper_heartbeat, monkeypatch):
    from app import runtime_market_cohort_host

    paper_heartbeat()
    ledgers = {g: dict(account=g, run_id="c" * 32, execution_policy=INDEPENDENT, fill_count=n)
               for g, n in (("FOUR644", 2),)}
    monkeypatch.setattr(htdy, "read_paper", ledgers.__getitem__)
    assert "ledger_fill_counts" not in htdy.runtime()
    assert htdy.evidence()["ledger_fill_counts"] == {"FOUR644": 2}
    ledgers["FOUR644"]["run_id"] = "other"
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
