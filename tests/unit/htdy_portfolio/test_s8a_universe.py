"""Checks for the fixed 8.2 scenario set and paired native readback."""

from decimal import Decimal as D
from pathlib import Path

import pytest


@pytest.fixture
def audit(monkeypatch):
    monkeypatch.syspath_prepend(
        str(Path(__file__).resolve().parents[3] / "scripts/research")
    )
    import s8a_audit

    return s8a_audit


def test_one_constituent_at_a_time_except_joint_add(audit):
    base = set(audit.BASE)
    assert base == set(audit.report.PRODUCTS)
    assert len(audit.CASES) == 10
    for case, products in audit.CASES.items():
        expected = (
            base - {case[5:]}
            if case.startswith("drop_")
            else base | {"pp", "ma"}
            if case == "add_both"
            else base | {case[4:]}
            if case.startswith("add_")
            else base
        )
        assert set(products) == expected and len(products) == len(expected)
        for tick in (1, 2):
            cfg = audit.config(case, tick)
            assert cfg["capital"] == 200000 and cfg["max_positions"] == 6
            assert cfg["slip"] == tick and cfg["delay"] == 2
            assert cfg["modes"] == dict.fromkeys(products, "both")
            assert cfg["frequencies"] == dict.fromkeys(products, "60m")
    with pytest.raises(ValueError):
        audit.config("A", 3)
    with pytest.raises(ValueError):
        audit.config("drop_x", 1)


def test_no_reset_at_segment_boundary(audit):
    rows = [{"equity": D(200000 + i)} for i in range(1, 727)]
    rows[241]["equity"] += 1000
    change = audit.segment_changes(rows)
    assert change["block1"] == 1242 and change["block2"] == -758
    assert change["fold1"] == -879 and change["fold4"] == 121
    with pytest.raises(ValueError, match="PARTIAL_PERIOD"):
        audit.segment_changes(rows[:-1])


def test_priority_requires_both_costs_and_all_tests(audit):
    row = dict(case="add_pp", tick=1, delta=D("0.01"), positive_folds=3, dd_delta_pp=0)
    assert audit.classify([row, dict(row, tick=2)]) == "优先复验"
    for failure in [
        dict(delta=0),
        dict(positive_folds=2),
        dict(dd_delta_pp=D("0.002")),
    ]:
        assert audit.classify([row, dict(row, tick=2, **failure)]) == "未达优先条件"
    with pytest.raises(ValueError, match="NOT_PAIRED"):
        audit.classify([row, row])


def test_rolling_includes_both_endpoints(audit):
    days = [dict(day=i, equity=D(200000 + v)) for i, v in enumerate([9, 4, -1, 12])]
    flat = [dict(day=i, equity=D(200000)) for i in range(4)]
    result = audit.rolling(days, flat, 2)
    assert result["windows"] == 3 and result["ahead"] == 2
    assert result["worst_delta"] == -10 and result["best_delta"] == 8
    assert result["worst_delta_from"] == 1 and result["worst_delta_to"] == 2
    assert audit.rolling(days, days, 4)["tied"] == 1


def test_duplicate_signal_rejected(audit):
    fills = [
        dict(native_trade_id=i, signal_available_at="same", position_effect="OPEN")
        for i in range(2)
    ]
    trade = dict(contract="PP2501", direction="LONG", net=D(1))
    with pytest.raises(ValueError, match="DUPLICATE_SIGNAL"):
        audit.cohort({"fills": fills}, [dict(trade, entry_id=i) for i in range(2)])


def test_displaced_and_incremental_trades_reconcile(audit):
    initial = {"al": D(6)}
    extended = {"al": D(-2), "pp": D(13)}
    original = {"al1": D(8), "al2": D(-2)}
    current = {"al2": D(-2), "pp1": D(14), "pp2": D(-1)}
    add = audit.attribution(initial, extended, original, current)
    drop = audit.attribution(extended, initial, current, original)
    assert add["direct"] == -drop["direct"] == 13
    assert add["spillover"] == -drop["spillover"] == -8
    assert add["delta"] == -drop["delta"] == 5
    assert add["delta_ex_best"] == -9
    assert drop["delta_ex_top5"] == -14
    with pytest.raises(ValueError, match="MARGINAL_DRIFT"):
        audit.attribution(initial, extended, original, dict(current, spurious=D(1)))


def test_control_comparison_changes_clock_and_minute(audit):
    import gzip

    account = dict(
        fills=[dict(native_trade_id="a", native_fill_at="t1")], attempts=[], daily=[]
    )
    minutes = gzip.compress(b"abc")
    original = dict(account, fills=[dict(native_trade_id="b", native_fill_at="t1")])
    audit.verify_control(account, minutes, original, minutes)
    with pytest.raises(ValueError, match="A_CONTROL_DRIFT"):
        audit.verify_control(account, minutes, original, gzip.compress(b"acb"))
    original["fills"][0]["native_fill_at"] = "t2"
    with pytest.raises(ValueError, match="A_CONTROL_DRIFT"):
        audit.verify_control(account, minutes, original, minutes)


def test_extension_keeps_first_night_and_skips_previous_day():
    from scripts.research.s8tail_ht import _active_signals

    source = {
        "history": [
            ["2026-03-31T15:00:00+08:00", "2026-03-31"],
            ["2026-03-31T22:00:00+08:00", "2026-04-01"],
        ],
        "signals": [[0, "AL2605", ["sell"]], [1, "AL2605", ["buy"]]],
    }
    row = dict(
        trading_day="2026-04-01",
        first_session_open="2026-03-31T13:00:00+00:00",
        contract="AL2605",
    )
    assert _active_signals(source, [row]) == [source["signals"][1]]
    assert len(source["signals"]) == 2
    from app.backtest_center.errors import BacktestError

    with pytest.raises(BacktestError):
        _active_signals(source, [dict(row, contract="AL2606")])
    with pytest.raises(BacktestError):
        _active_signals(source, [dict(row, first_session_open=source["history"][1][0])])
