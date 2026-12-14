from copy import deepcopy
from datetime import date
import json
import os
from pathlib import Path

import pytest

from app.research_center.inputs import backtest_input, comparison_differences
from app.research_center.journal import execution_path


def test_partial_close_with_native_trading_day_and_costs():
    def fill(native_id, quantity, action, day):
        return {"native_id": native_id, "source": "SIMNOW", "scope": "account", "trading_day": day,
                "occurred_at": day.isoformat(),
                "evidence": {"direction": "LONG", "contract": "FU2603", "action": action,
                             "quantity": quantity, "price": "2500", "fee": "1.2"}}
    first, second = date(2026, 1, 6), date(2026, 1, 7)
    evidence = [fill("A", 2, "OPEN", first), fill("B", 1, "CLOSETODAY", first),
                fill("C", 1, "CLOSEYESTERDAY", second)]
    rows, reason = execution_path(evidence, "LONG", "FU2603")
    assert reason is None
    assert [row["remaining"] for row in rows] == ["2", "1", "0"]
    assert rows[-1]["trading_day"] == second
    assert rows[-1]["fees_to_date"] == "3.6"
    assert execution_path([evidence[0]] * 2, "LONG", "FU2603")[1] == "EXECUTION_LINKS_INCOMPLETE"


def test_settlement_gap_leaves_closed_trade_statistics_from_actual_run():
    path = os.environ.get("GUIYI_RESEARCH_TEST_EXPORT")
    if path is None:
        pytest.skip("frozen Plus publication required")
    publication = json.loads(Path(path).read_text())
    copy = deepcopy(publication)
    copy["equity"].pop()
    data = backtest_input(copy)
    assert data["coverage"]["reason"] == "EVALUATION_COVERAGE_UNPROVEN"
    assert data["trades"]["closed"] == 78
    assert all(row["record_type"] == "trade" for row in data["samples"])


def test_excursion_keeps_realized_gains_after_partial_exit():
    from datetime import datetime, timedelta, timezone
    from decimal import Decimal
    from types import SimpleNamespace

    from app.research_center.journal import excursions

    opened = datetime(2026, 1, 6, 1, 0, tzinfo=timezone.utc)
    rows = [
        {"at": opened + timedelta(minutes=clock), "remaining": quantity,
         "remaining_average_price": "100", "gross_realized_points_contracts": realized}
        for clock, quantity, realized in ((0, "2", "0"), (10, "1", "10"), (20, "0", "20"))
    ]
    bars = [
        SimpleNamespace(bar_end=opened + timedelta(minutes=clock), high=Decimal(high),
                        low=Decimal(low), is_strict_no_trade=False)
        for clock, high, low in ((5, "110", "97"), (15, "120", "110"))
    ]
    path = excursions(rows, bars, "LONG")
    assert path["mfe"] == "30"
    assert path["mae"] == "-6"
    assert path["used_bars"] == 2


def test_comparison_rejects_hidden_cost_and_execution_parameter_changes():
    left = {"source": {}, "policy": {}, "performance": {"cumulative": .1},
            "comparison_identity": {"commission_multiplier": "1", "slippage_ticks": 0, "execution_frequency": "1m"}}
    right = {**left, "comparison_identity": {"commission_multiplier": "2", "slippage_ticks": 1}}
    result = comparison_differences(left, right)
    assert {"commission_multiplier", "slippage_ticks", "execution_frequency"} <= set(result)


def test_build_alignment_uses_one_exact_contract_per_period_and_keeps_exclusions():
    from copy import deepcopy
    from datetime import date, datetime, timedelta
    from app.research_center.trend_alignment import classify

    day = date(2026, 1, 9)
    end = datetime.fromisoformat("2026-01-09T15:00:00+08:00")
    build = {"action":"BUILD", "signal_id":"build", "signal_available_at":"2026-01-12T10:00:00+08:00",
             "contract":"FU2603", "trading_day":"2026-01-12"}
    fill = {"position_effect":"OPEN", "native_trade_id":"fill", "signal_id":"build",
            "modeled_fill_at":"2026-01-12T10:01:00+08:00", "contract":"FU2603"}
    trade = {"status":"CLOSED", "trade_id":"t", "native_entry_id":"fill", "entry_signal_id":"build",
             "contract":"FU2603", "fees":"3", "net_pnl":"-5"}
    pub = {"config":{"contract":"FU2603"}, "trades":[trade], "report":{"attempts":[build], "native_fills":[fill]}}
    frame = dict(contract="FU2603", availability="ready", state="HOLD", source_hash="a"*64,
                 bar_end=end.isoformat(), archive_observed_at=(end + timedelta(minutes=1)).isoformat())
    period = [dict(frame, contract="FU2605"), frame]
    def analyze(weekly, cost=True):
        indexed = {freq:{day.isoformat(): rows} for freq, rows in (("1d", period), ("1w", weekly))}
        analysis = {"source":{"cost_revision":"cost" if cost else None}, "samples":[], "trades":{"closed":1}}
        classify(deepcopy(pub), analysis, lambda freq, day, at: indexed[freq].get(day.isoformat(), []), lambda *_:{f:(day, end + timedelta(microseconds=1)) for f in indexed})
        return analysis
    actual = analyze(period)
    assert actual["alignment"]["aligned_losses"] == ["t"]
    assert analyze([dict(frame, archive_observed_at=build["signal_available_at"])])["samples"][0]["reasons"] == [
        "1w_AS_OF_REVISION_UNVERIFIED"]
    assert actual["samples"][0]["features"]["1w"]["contract"] == "FU2603"
    for weekly, cost, reason in ((None, True, "1w_AS_OF_REVISION_UNVERIFIED"),
                                 ([], True, "1w_FEATURE_UNVERIFIED"), (period[:1], True, "1w_CONTRACT_MISMATCH"),
                                 (period+[frame], True, "1w_FEATURE_UNVERIFIED"), (period, False, "COST_UNVERIFIED")):
        excluded = analyze(weekly, cost)
        assert excluded["alignment"]["excluded"] == 1
        assert excluded["samples"][0]["reasons"] == [reason]


def test_alignment_experiment_preserves_the_strategy_and_requires_a_separate_holdout(tmp_path):
    from app.backtest_center.contracts import RunConfig
    from app.backtest_center.experiments import create_experiment
    from app.backtest_center.store import RunStore
    from app.research_center.advanced import alignment_request, alignment_member_origin, run_binding
    from app.research_center.inputs import publication_identity, ResearchError

    base = RunConfig.model_validate(dict(product="fu", contract="FU2603", warmup_start="2025-12-22",
                                         start="2026-01-06", end="2026-01-23", initial_capital="100000"))
    snapshot = {"input_sha256": "input", "data_revision": "revision", "code_sha256": "code", "cost_rows_sha256": "cost"}
    native = {"run_id": "base", "config": base.model_dump(mode="json"), "snapshot": snapshot, "result_digest": "source"}
    path = tmp_path / "research.sqlite"
    source = {"run_id": "base", "cost_revision": "cost", "digest": "source", "run_binding": run_binding(path, native),
              "publication_identity": publication_identity(native)}
    groups = {"alignment_long": {"closed": 2}, "alignment_other": {"closed": 1}}
    alignment = {"method": "newow_build_completed_dw_long_v3", "groups": groups}
    task = {"id": "research", "result_digest": "analysis", "result": {"source": source, "alignment": alignment}}
    holdout = (date(2026,1,26), date(2026,1,30))
    plan = alignment_request(task, native, *holdout, "confirmed")
    store = RunStore(path)
    experiment = create_experiment(store, plan)
    assert create_experiment(store, plan)["experiment_id"] == experiment["experiment_id"]
    assert experiment["definition"]["configs"] == [native["config"]]
    assert experiment["definition"]["research_origin"]["run_budget"] == 2
    with pytest.raises(ResearchError, match="HOLDOUT_OVERLAPS"):
        alignment_request(task, native, date(2026,1,23), holdout[1], "invalid")
    with pytest.raises(ResearchError, match="MEMBER_UNVERIFIED"):
        alignment_member_origin(task, native, experiment)
    groups.pop("alignment_long")
    with pytest.raises(ResearchError, match="COHORTS_INSUFFICIENT"):
        alignment_request(task, native, *holdout, "invalid")


def test_trade_archive_requires_exact_contract_leg_and_unique_owner():
    from app.research_center.inputs import archive_evidence, ResearchError
    trade = dict(contract="JM2701", trade_id="round", direction="LONG", status="CLOSED",
                 native_entry_id="A", native_exit_ids=["B", "C"], net_pnl="10.05")
    fills = [dict(contract="JM2701", native_trade_id=key, trading_day="2026-12-01",
                  position_effect="OPEN" if key == "A" else "CLOSE") for key in "ABC"]
    pub = dict(run_id="archive", result_digest="original", trades=[trade],
               config=dict(contract_selection="physical", contract="JM2701", strategy_id="luyao_mechanical",
                           formula_version="example"), snapshot={},
               report=dict(native_analysis_source="rqalpha-plus/sys_analyser", native_fills=fills))
    result = archive_evidence(pub, 0, 1)
    assert result["groups"][0]["net_closed_pnl"] == "10.05"
    assert result["items"][0]["complete"]
    assert [leg["native_id"] for leg in result["items"][0]["legs"]] == list("ABC")
    assert not archive_evidence(pub, 1, 1)["items"]
    fills[0]["contract"] = "JM2705"
    assert not archive_evidence(pub, 0, 1)["items"][0]["complete"]
    pub["trades"].append({**trade, "trade_id": "other"})
    assert not archive_evidence(pub, 0, 1)["items"][0]["legs"]
    trade["contract"] = "JM2705"
    with pytest.raises(ResearchError, match="TRADE_CONTRACT_MISMATCH"):
        archive_evidence(pub, 0, 1)
