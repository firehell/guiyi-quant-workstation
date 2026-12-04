from pathlib import Path
from runpy import run_path
from urllib.parse import parse_qs, urlsplit

import pytest


@pytest.fixture
def runner(monkeypatch):
    scripts = Path(__file__).resolve().parents[4] / "scripts"
    monkeypatch.syspath_prepend(str(scripts))
    return run_path(str(scripts / "newow_history_backfill.py"))


@pytest.fixture
def published():
    run_id = "a" * 32
    day = "2026-12-01"
    scope = {"rank1": [["rb", day, "RB2701"]], "sessions": {"rb": {
        day: [[f"{day}T01:00:00+00:00", f"{day}T07:00:00+00:00"]],
    }}}
    selection = {"product": "rb", "strategy_id": "newow_trend", "signal_frequency": "5m", "start": day, "end": day}
    identity = {"input_sha256": "b" * 64, "result_digest": "c" * 64, "data_revision": "d" * 64}
    run = {
        "run_id": run_id, "status": "SUCCEEDED", "result_digest": identity["result_digest"],
        "config": {**selection, "sample_type": "historical"},
        "snapshot": {"physical_contracts": ["RB2701"], "contract_segments": [
            {"contract": "RB2701", "start": day, "end": day},
        ], "continuation_policy": "plus_settled_physical_timeline_v1", **identity},
        "submission_identity": {"selection_proof": {"selection": selection.copy(), **identity}},
    }
    fill = {
        "contract": "RB2701", "native_trade_id": "1", "native_order_id": "2", "trading_day": day,
        "quantity": 1, "signal_id": "signal", "fee": "1.25",
        "signal_available_at": f"{day}T01:05:02+00:00", "modeled_fill_at": f"{day}T01:06:00+00:00",
        "native_fill_at": f"{day}T01:07:00+00:00",
    }
    report = {"native_fills": [fill], "evaluation_trading_days": [day],
              "native_analysis_source": "rqalpha-plus/sys_analyser",
              "native_settlements": [{"trading_day": day, "fees": "1.25"}],
              "attempts": [{**fill, "reason": "NATIVE_FILLED", "signal_bar_end": f"{day}T01:05:00+00:00"}]}
    indexed = [fill.copy()]

    def api(path):
        if path == f"/runs/{run_id}":
            return run
        if path == f"/runs/{run_id}/report":
            return report
        if path == f"/runs/{run_id}/settlements/{day}":
            return {"run_id": run_id, "trading_day": day, "settlement": report["native_settlements"][-1],
                    "fees": report["native_settlements"][-1]["fees"], **identity}
        assert urlsplit(path).path == f"/runs/{run_id}/fills"
        query = {key: value[0] for key, value in parse_qs(urlsplit(path).query).items()}
        return {"run_id": run_id, "after": query["after"], "through": query["through"], "contract": query["contract"],
                "items": indexed, "total": len(indexed), "signal_frequency": "5m", **identity}

    return {"verify_args": (api, scope, selection, run_id), "run": run, "report": report, "indexed": indexed}


def test_complete_member_accepts_matching_native_fills_or_explicit_zero(runner, published):
    args = published["verify_args"]
    assert runner["verify_run"](*args)["fills"] == 1
    published["report"]["native_fills"].clear()
    published["report"]["attempts"].clear()
    published["report"]["native_settlements"][0]["fees"] = "0"
    published["indexed"].clear()
    assert runner["verify_run"](*args)["fills"] == 0


@pytest.mark.parametrize("corruption", ("shorter_window", "extra_fill", "missed_signal", "fee_difference", "index_difference"))
def test_readback_rejects_partial_scope_or_inconsistent_history(runner, published, corruption):
    if corruption == "shorter_window":
        published["run"]["config"]["start"] = "2026-12-02"
    elif corruption == "extra_fill":
        published["indexed"].append({**published["indexed"][0], "native_trade_id": "unknown"})
    elif corruption == "missed_signal":
        published["report"]["attempts"].clear()
    elif corruption == "fee_difference":
        published["report"]["native_settlements"][0]["fees"] = "1.24"
    else:
        published["indexed"][0]["fee"] = "1.24"
    with pytest.raises(runner["Rejected"], match="BACKTEST_HISTORY_READBACK_INVALID"):
        runner["verify_run"](*published["verify_args"])


def test_formal_write_preflight_refuses_a_runtime_without_guided_selection(runner, tmp_path):
    def api(path):
        assert path == "/eligibility"
        return {"version": "old", "items": []}

    journal = tmp_path / "journal.json"
    scope = {"through": runner["END"], "rank1": [[f"p{i}", "2023-01-03", "RB2701"] for i in range(57)]}
    with pytest.raises(runner["Rejected"], match="BACKTEST_HISTORY_RUNTIME_NOT_READY"):
        runner["execute"](api, scope, journal, origin="http://127.0.0.1:8000", apply=True)
    assert not journal.exists()
