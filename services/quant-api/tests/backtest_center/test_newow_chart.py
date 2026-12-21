"""Native Newow workstation projections use the recorded Run, never a paired signal."""
from copy import deepcopy
from datetime import datetime

import pytest

from app.backtest_center.native_strategy import strategy_for
from app.backtest_center.newow_chart import _execution_files, chart_account, compare_runs

DAY = "2026-11-30"
LAST = "2026-12-01"
PIN = dict(run_id="abc", result_digest="a" * 64, source="published")
STUDY = dict(strategy="trend", frequency="60m", through=DAY, physical_contract="JM2701")


def publication(strategy="newow_trend", period="60m"):
    rule = strategy_for(strategy)
    entry, exit_at = "2026-11-27T21:01:00+08:00", "2026-12-01T09:01:00+08:00"
    trade = dict(trade_id="t", direction="LONG", contract="JM2701", quantity=1, status="CLOSED",
                 entry_at=entry, exit_at=exit_at, entry_price="100", exit_price="102", fees="2",
                 net_pnl="118", native_entry_id="1", native_exit_id="2")
    common = dict(quantity=1, contract="JM2701", direction="LONG", fee="1")
    fills = [
        dict(common, trading_day=DAY, modeled_fill_at=entry, native_fill_at="2026-11-27T21:02:00+08:00",
             price="100", native_trade_id="1", side="BUY", position_effect="OPEN"),
        dict(common, trading_day=LAST, modeled_fill_at=exit_at, native_fill_at="2026-12-01T09:02:00+08:00",
             price="102", native_trade_id="2", side="SELL", position_effect="CLOSE"),
    ]
    return dict(
        PIN, config=dict(product="jm", signal_frequency=period, strategy_id=strategy, parameters={},
                         formula_version=rule.formula_version, profile_id=rule.profile_id, contract="JM2701",
                         contract_selection="physical", start=DAY, end=LAST, initial_capital="100000",
                         slippage_ticks=1, commission_multiplier="1", sample_type="historical", rollover_policy="interrupt"),
        snapshot=dict(input_sha256="b" * 64, data_revision="c" * 64, physical_contract="JM2701",
                      data_files={"JM2701.h5": "e" * 64, "dated_cost_profile.json": "d" * 64},
                      decision_policy=rule.decision_policy, execution_policy_version="e", money_policy="cny"),
        trades=[trade], report=dict(native_fills=fills, evaluation_initial_position="FLAT", evaluation_trading_days=[DAY, LAST],
                                   dated_cost_profile=dict(cost_artifact_sha256="d" * 64, cost_rows_sha256="f" * 64)),
        equity=[dict(trading_day=LAST, at=LAST+"T15:30:00+08:00")],
        summary=dict(metrics=dict(trade_count=dict(value=1), net_return=dict(value="0.00118"),
                                  max_drawdown=dict(value="0.009"), win_rate=dict(value="1"))),
    )


def account(source, at, day=DAY, **changes):
    return chart_account(source, PIN, "jm", {**STUDY, "through": day, **changes}, datetime.fromisoformat(at))


def test_native_clock_night_session_cutoff_and_valuation():
    pub = publication()
    original = deepcopy(pub)
    assert not account(pub, "2026-11-27T21:01:00+08:00")["opened"]
    row = account(pub, "2026-11-27T21:02:00+08:00")
    assert row["opened"]["entry"]["day"] == DAY
    assert row["opened"]["fees"] == "1" and row["opened"]["exit"] is None
    assert row["opened"]["net_pnl"] is None and not row["closed"] and row["summary"] is None
    before = account(pub, LAST + "T09:01:00+08:00", LAST)
    assert before["opened"] == row["opened"]
    after = account(pub, LAST + "T09:02:00+08:00", LAST)
    assert after["opened"] is None and after["summary"] is None
    assert after["closed"][0]["net_pnl"] == "118" and after["closed"][0]["fees"] == "2"
    assert account(pub, LAST + "T15:30:00+08:00", LAST)["summary"]["net_return"] == "0.00118"
    assert account(pub, LAST+"T09:03:00+08:00", LAST, physical_contract="JM2705")["status"] == "contract_mismatch"
    assert account(pub, "2026-12-02T09:03:00+08:00", "2026-12-02")["status"] == "outside_window"
    assert pub == original


@pytest.mark.parametrize("issue", ["digest", "formula", "contract", "clock", "id", "pnl", "duplicate"])
def test_corrupt_or_mixed_run_rejected(issue):
    pub = publication()
    if issue == "digest":
        pub["result_digest"] = "d" * 64
    if issue == "formula":
        pub["config"]["formula_version"] = "other"
    if issue == "contract":
        pub["report"]["native_fills"][1]["contract"] = "JM2705"
    if issue == "clock":
        pub["report"]["native_fills"][0]["native_fill_at"] = "2026-11-27T21:00:00"
    if issue == "id":
        pub["trades"][0]["native_exit_id"] = "other"
    if issue == "pnl":
        pub["trades"][0]["net_pnl"] = "NaN"
    if issue == "duplicate":
        pub["trades"].append(pub["trades"][0])
    with pytest.raises((ValueError, KeyError)):
        account(pub, LAST+"T15:30:00+08:00", LAST)


def test_six_combinations_only_rank_comparable_settled_samples():
    def compare(when, ticks=1, minute="e" * 64):
        def load(run):
            pub = publication(run["strategy"], "60m")
            pub["summary"]["metrics"]["trade_count"]["value"] = 4
            if run["strategy"] == "newow_oscillation":
                pub["config"]["slippage_ticks"] = ticks
                pub["snapshot"]["data_files"]["JM2701.h5"] = minute
                pub["summary"]["metrics"]["net_return"]["value"] = "0.02"
            return pub

        return compare_runs("jm", LAST, datetime.fromisoformat(LAST+when+"+08:00"),
                            lambda _, s, f: dict(PIN, strategy=s) if f == "60m" else None,
                            load, lambda: False)["combos"]

    assert all(row["summary"] is None for row in compare("T15:00:00"))
    assert all(row["score"] is None for row in compare("T15:30:00", ticks=2))
    for minute in (None, "a" * 64):
        changed = compare("T15:30:00", minute=minute)
        assert all(row["score"] is None for row in changed)
        assert sum(bool(row["summary"]) for row in changed) == 2
    rows = compare("T15:30:00")
    assert len(rows) == 6 and sum(row["reason"] == "no_run" for row in rows) == 4
    assert [row["strategy"] for row in rows if row["is_best"]] == ["oscillation"]


def test_rolling_cost_proof_covers_every_contract():
    contracts = ["JM2701", "JM2705"]
    snap = dict(data_files={name: "c" * 64 for c in contracts for name in (c+".h5", c+".dated_cost_profile.json")})
    report = dict(dated_cost_profiles={c: dict(cost_artifact_sha256="c" * 64, cost_rows_sha256="d" * 64)
                                       for c in contracts})
    proof = _execution_files(snap, report, contracts)
    assert proof
    report["dated_cost_profiles"]["JM2705"]["cost_rows_sha256"] = "a" * 64
    assert _execution_files(snap, report, contracts) != proof
    del report["dated_cost_profiles"]["JM2705"]
    assert _execution_files(snap, report, contracts) is None
