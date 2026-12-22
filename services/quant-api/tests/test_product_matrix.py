from decimal import Decimal
from fastapi import FastAPI
from fastapi.testclient import TestClient
import json
import pytest

from app.api import statistics_research as research
from app.backtest_center.codec import digest
from app.research_center.product_matrix import DAYS, products
from scripts.research import sprint_matrix as study


def test_split_exits_are_not_separate_observations():
    def close(key, day, net):
        return dict(
            contract="JM2601",
            native_entry_id=key,
            exit_at=day,
            status="CLOSED",
            net_pnl=net,
        )

    trades = [
        close(1, "01", "30"),
        close(2, "02", "7"),
        close(1, "03", "-31"),
        close(3, "04", "20"),
        dict(
            contract="JM2601",
            native_entry_id=3,
            status="OPEN",
            unrealized_pnl="-9",
            fees="2",
        ),
    ]
    assert study.lifecycle(trades) == ([Decimal(7), Decimal(-1)], 1, Decimal(15))


def test_do_not_count_hindsight_or_early_partial_window():
    rows = [
        dict(
            trading_day="2025-01-" + str(i).zfill(3),
            previous_equity=str(1000000 + i),
            after={"native_margin": {"repr": "1000"}},
            fees="0",
            equity=str(1000001 + i),
        )
        for i in range(726)
    ]
    result = dict(
        report=dict(native_settlements=rows, native_fills=[], attempts=[]),
        equity=rows,
        trades=[
            dict(
                status="CLOSED",
                contract="AL2601",
                native_entry_id="x",
                quantity=1,
                exit_at="725",
                net_pnl="726",
            )
        ],
    )
    result1 = study.stats(result, 726)
    assert len(result1["folds"]) == 4
    assert result1["folds"][0] == dict(
        train_start="2025-01-000",
        start="2025-01-242",
        end="2025-01-362",
        train_net="242",
        test_net="121",
    )
    assert result1["folds"][-1]["end"] == "2025-01-725"
    assert Decimal(result1["without_best"]) == 0
    rows[210]["previous_equity"] = "0"
    with pytest.raises(ValueError, match="DAILY_MISMATCH"):
        study.stats(result, 726)


def test_paired_decision():
    base = dict(
        status="COMPLETED",
        days=300,
        closed=30,
        net_pnl="20",
        without_best="5",
        first_half="1",
        second_half="19",
    )
    assert study.label([base, base]) == "优先复验"
    for change, expected in [
        ({"net_pnl": "-1"}, "成本敏感"),
        ({"status": "BLOCKED"}, "缺证"),
        ({"first_half": "0"}, "观察"),
        ({"closed": 29}, "样本少"),
    ]:
        assert study.label([base, base | change]) == expected


def test_wrong_scope_refuses_publish(monkeypatch):
    monkeypatch.setattr(study, "records", lambda s: [dict(product="JM", ticks=1)] * 2)
    with pytest.raises(ValueError, match="SCOPE"):
        list(study.build("subing", ["JM"]))


def test_api_rejects_incomplete_stale_or_unbound(tmp_path, monkeypatch):
    url = "/api/v1/statistics-research/product-matrix"
    monkeypatch.setattr(research, "artifact_root", lambda: tmp_path)
    api = FastAPI()
    api.include_router(research.router)
    client = TestClient(api)
    assert client.get(url).status_code == 422
    path = tmp_path / "sprint43" / "matrix.json"
    path.parent.mkdir()
    rows = [
        dict(
            product=p,
            strategy=s,
            ticks=t,
            status="BLOCKED",
            assessment="缺证",
            reason="missing",
        )
        for p in products()
        for s in DAYS
        for t in (1, 2)
    ]

    def save():
        path.write_text(
            json.dumps(
                dict(items=rows, sha256=digest(rows), version="native_matrix_v1")
            )
        )

    save()
    assert len(client.get(url).json()["items"]) == 258
    assert client.get(url + "/bad").status_code == 422
    assert client.get(url + "/portfolios").status_code == 422
    path.write_bytes(path.read_bytes().replace(b"missing", b"altered"))
    assert client.get(url).status_code == 422
    rows[0]["net_pnl"] = "0"
    save()
    assert client.get(url).status_code == 422
    rows[0] = rows[1]
    save()
    assert client.get(url).status_code == 422
    path.unlink()
    path.symlink_to("no-result")
    assert client.get(url).status_code == 422


def test_paired_train_choice_ignores_future_and_needs_both_costs():
    from scripts.research.sprint_factors import folds

    curves = {(k, t): [Decimal(0)] * 364 for k in (0, 1) for t in (1, 2)}
    for t in (1, 2):
        curves[1, t][242] = Decimal(1)
        curves[1, t][-1] = Decimal(-100)
    windows = list(folds(list(range(363)), curves, 242))
    assert len(windows) == 2 and all(
        f["choice"] == "filtered" and f["test_delta"] == -101 for f in windows
    )
    curves[1, 2][242] = Decimal(0)
    assert all(f["choice"] == "base" for f in folds(list(range(363)), curves, 242))


def test_supplement_cannot_use_ps_or_replace_one_leg(tmp_path, monkeypatch):
    monkeypatch.setattr(study, "EXTRA", tmp_path)
    file = tmp_path / "summary.csv"
    header = "product,ticks,status,start,end\n"
    for p, ticks in [("PS", [1, 2]), ("A", [2]), ("A", [1, 1])]:
        file.write_text(
            header
            + "".join(f"{p},{t},COMPLETED,2023-12-04,2026-12-02\n" for t in ticks)
        )
        with pytest.raises(ValueError, match="SUPPLEMENT"):
            study.additional_pairs()


def test_batch_readback_has_no_engine():
    from scripts.run_strategy_batch import steps

    scripts = list(steps("all", True))
    assert ("htdy_universe.py", "--audit") in scripts
    assert ("sprint_matrix.py",) in scripts
    assert ("sprint_donchian.py",) not in scripts
    assert ("sprint_portfolio.py",) not in scripts
    assert ("sprint_stress.py",) not in scripts


def test_reporting_fee_is_deducted_exactly_once():
    day = dict(
        trading_day="2024-04-01",
        previous_equity="1000000",
        equity="999999",
        fees="1",
        order_reporting_fees="1",
        after={"native_margin": {"repr": "0"}},
    )
    result = dict(
        report=dict(native_settlements=[day], native_fills=[], attempts=[]),
        equity=[day],
        trades=[],
    )
    stats = study.stats(result, 1)
    assert (
        stats["net_pnl"] == "-1"
        and stats["order_reporting_fees"] == "1"
        and stats["commission"] == "0"
    )
    day["fees"] = "0"
    with pytest.raises(ValueError, match="FEE_MISMATCH"):
        study.stats(result, 1)


def test_aggregate_quantity_by_original_entry():
    rows = [
        dict(
            contract="EB2401",
            native_entry_id="a",
            status="CLOSED",
            net_pnl="10",
            exit_at="2024-01-01",
            quantity=3,
        ),
        dict(
            contract="EB2401",
            native_entry_id="a",
            status="OPEN",
            unrealized_pnl="-5",
            fees="2",
            quantity=5,
        ),
    ]
    assert study.lot_summary(rows) == [
        dict(lots=8, closed=0, open=1, closed_net="0", net="3")
    ]


def test_cost_risk_scenarios_and_impact():
    from scripts.research.sprint_stress import impact, plan

    cases = plan()
    assert len(cases) == 20 and all(s["capital"] == 200000 for _, s in cases)
    assert {p["slip"] for c, p in cases if c == "fee200"} == {3}
    row = impact(
        {"gone": Decimal(-3), "missed": Decimal(8), "kept": Decimal(9)},
        {"kept": Decimal(7), "new": Decimal(1)},
    )
    assert (
        row["avoided"] == 3
        and row["missed"] == 8
        and row["delta"] == -6
        and row["new_net"] == 1
    )


def test_reduced_loss_counted_once_at_final_exit():
    base = dict(
        contract="JM2601", native_entry_id="o", direction="LONG", status="CLOSED"
    )
    trades = [
        dict(base, exit_at="2025-12-01", native_exit_id="a", net_pnl="7"),
        dict(base, exit_at="2025-12-02", native_exit_id="b", net_pnl="-10"),
    ]
    fills = [
        dict(
            native_trade_id="b",
            role="ROLL_CLOSE_OLD",
            position_effect="CLOSE",
            contract="JM2601",
        )
    ]
    assert study.loss_summary(trades, fills) == [
        dict(direction="LONG", role="ROLL_CLOSE_OLD", count=1, amount="-3")
    ]


def test_avoided_and_missed_cannot_be_inflated_together():
    from app.research_center.product_matrix import check_effects

    keys = dict(
        capital="200000", tick="1", target="risk", baseline="both", target_run_id="test"
    )
    summary = dict(
        keys,
        scope="ALL",
        delta="3",
        avoided="3",
        missed="0",
        avoided_n="1",
        missed_n="0",
        new_n="0",
        new_net="0",
        changed="0",
        matched_delta="0",
    )
    event = dict(
        keys,
        contract="JM2601",
        direction="LONG",
        signal_available_at="t",
        kind="absent",
        base_entry="1",
        target_entry="",
        base_net="-3",
        target_net="",
        delta="3",
    )
    check_effects([event], [summary])
    with pytest.raises(ValueError):
        check_effects([event], [dict(summary, avoided="8", missed="5")])
    with pytest.raises(ValueError):
        check_effects([event, event], [summary])


def test_identity_change_cannot_hide_changed_unfilled_order():
    from scripts.research.sprint_compare import submissions

    def attempt(oid, side="LONG", reason="LIMIT"):
        return dict(
            attempts=[
                dict(
                    signal_id=oid,
                    requested=1,
                    orders=[
                        dict(
                            native_order_id=oid,
                            filled=0,
                            side=side,
                            candidate_guard=reason,
                        )
                    ],
                )
            ]
        )

    assert submissions(attempt("one")) == submissions(attempt("two"))
    assert submissions(attempt("one")) != submissions(attempt("two", "SHORT"))
    assert submissions(attempt("one")) != submissions(attempt("two", reason="CASH"))


def test_v5_archive_preserves_original_window_cost_and_run_identity(tmp_path, monkeypatch):
    import csv
    from app.research_center import subing_v5_archive as subing
    from pathlib import Path

    root = Path(__file__).resolve().parents[3] / "docs/research"
    with (root / "subing-v5-universe.csv").open(encoding="utf-8-sig") as source:
        pins = {r["product"]: [r["tick1"], r["tick2"]] for r in csv.DictReader(source) if r["status"] == "COMPLETE"}
    for product, ids in json.loads((root / "subing-v5-revision.json").read_bytes()).items():
        pins[product] = [ids["1"], ids["2"]]
    data = subing.load()
    assert data["study"] == "subing-v5-universe-v1" and data["decision_policy"] == "subing15_V5"
    assert len(data["items"]) == len({r["product"] for r in data["items"]}) == 43
    completed = [r for r in data["items"] if r["status"] == "COMPLETE"]
    assert len(completed) == len(pins) == 21
    for r in completed:
        assert (r["start"], r["end"]) == (("2025-01-08", "2026-04-08") if r["product"] == "ps"
                                          else ("2023-01-03", "2024-03-29"))
        assert [r[k]["slippage_ticks"] for k in ("primary", "stress")] == [1, 2]
        assert [r[k]["run_id"] for k in ("primary", "stress")] == pins[r["product"]]
    assert all("primary" not in r and "stress" not in r for r in data["items"] if r["status"] != "COMPLETE")
    ranked = sorted(completed, key=lambda r: (r["start"], r["end"], -Decimal(r["primary"]["net_pnl"]), r["product"]))
    assert ranked[0]["product"] == "lh" and ranked[-1]["product"] == "ps"
    assert len(list(study.records("subing"))) == 86
    jm, = (r for r in completed if r["product"] == "jm")
    assert (jm["primary"]["net_pnl"], jm["primary"]["max_drawdown_pct"]) == ("36261.31", "2.37")
    path = tmp_path / "changed.json"
    monkeypatch.setattr(subing, "ARCHIVE", path)
    with pytest.raises(ValueError, match="RESULT_UNAVAILABLE"):
        subing.load()
    path.write_text("{}")
    with pytest.raises(ValueError, match="V5_CATALOG_CHANGED"):
        list(study.records("subing"))
