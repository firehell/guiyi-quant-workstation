"""Boundary tests for the shared-account experiment and read-only reconciliation."""

from dataclasses import replace
from datetime import date, timedelta
from decimal import Decimal as D
import gzip
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

from guiyi_quant.subing_original_risk22 import SizingReview
from scripts.research import s8b_capital as capital


@pytest.fixture
def audit(monkeypatch):
    monkeypatch.syspath_prepend(
        str(Path(__file__).resolve().parents[3] / "scripts/research")
    )
    import s8b_audit

    return s8b_audit


PLAN = SizingReview(
    status="P6_RISK_ESTIMATED",
    target_lots=4,
    loss_per_lot=D("295.125"),
    target_loss=D("1180.5"),
    formula_price=D("1200.4"),
    execution_protection=D("1200"),
    exit_with_slippage=D("1199.5"),
    required_margin=D("40203.04"),
)
TERMS = NS(minimum_order=1, maximum_order=4)


def test_grid_and_protection():
    assert set(capital.grid()) == {
        (n, cap, tick)
        for n in (1, 2, 3, 4)
        for cap in (20, 25, 30, 35, 40, 100)
        for tick in (1, 2)
    }
    assert len(capital.grid()) == 48
    for lots in (1, 2, 3, 4):
        assert capital.size(PLAN, TERMS, lots) == replace(
            PLAN,
            target_lots=lots,
            target_loss=D("295.125") * lots,
            required_margin=D("10050.76") * lots,
        )
    assert capital.size(PLAN, TERMS, 4) == PLAN
    blocked = SizingReview(status="WAIT_TICK_OR_DAILY_LIMIT_EVIDENCE")
    assert capital.size(blocked, TERMS, 1) is blocked


@pytest.mark.parametrize("bad", [True, 0, 5, D(1), 1.5])
def test_integer_only(bad):
    with pytest.raises(ValueError, match="JM_SIZE"):
        capital.size(PLAN, TERMS, bad)


def test_reject_unknown_original_terms():
    for terms in (
        NS(minimum_order=2, maximum_order=10),
        NS(minimum_order=1, maximum_order=3),
    ):
        with pytest.raises(ValueError, match="JM_ORIGINAL_LOT_BOUNDS"):
            capital.size(PLAN, terms, 2)
    with pytest.raises(ValueError, match="JM_ORIGINAL_PROTECTION"):
        capital.size(replace(PLAN, target_loss=D(1)), TERMS, 1)


def test_quarter_rounding_preserves_ema_priority():
    from scripts.research.subing_original_protection88 import assess_low

    for n in range(1, 5):
        params = dict(quantity=n, ordinal=1, ema=D(10), previous_low=D(12))
        low = assess_low(close=D(11), **params)
        assert low.conditional_ordinary_p3 == int(n == 4)
        stop = assess_low(close=D(9), **params)
        assert (stop.original_action, stop.original_quantity) == ("CLEAR", n)


def test_cap_only_blocks_over_budget(audit):
    from scripts.research.htdy_portfolio import open_risk

    terms = dict(
        qty=4,
        exposure=1,
        rate=D(".15"),
        price=D("1200"),
        units=60,
        capital=D("200000"),
        limit=dict(max_margin=".30", max_lots=100, max_positions=7),
    )
    assert open_risk(committed=D("16800"), **terms) is None
    assert open_risk(committed=D("16800.01"), **terms) == "ESTIMATED_MARGIN_LIMIT"
    reject = dict(
        prior_equity="200000",
        committed="16800.01",
        estimated_margin="43200",
        reason="ESTIMATED_MARGIN_LIMIT",
        orders=[],
    )
    assert audit.verify_margin([reject], 30) == 1
    with pytest.raises(ValueError, match="BAD_MARGIN_REJECTION"):
        audit.verify_margin([dict(reject, committed="16800")], 30)
    terms["limit"]["max_margin"] = "1"
    assert open_risk(committed=D("190000"), **terms) is None
    with pytest.raises(ValueError, match="BAD_MARGIN_REJECTION"):
        audit.verify_margin([reject], 100)


def test_fills_preserve_integers_and_identity(audit):
    opening = dict(
        native_trade_id="open",
        signal_available_at="2026-01-06T09:00:02+08:00",
        native_order_at="2026-01-06T09:01:00+08:00",
        native_fill_at="2026-01-06T09:02:00+08:00",
        contract="JM2605",
        direction="SHORT",
        quantity=3,
        fee="4",
        commission="1",
        execution_cost="3",
        position_effect="OPEN",
        role="OPEN",
    )
    reduce = dict(
        opening,
        native_trade_id="first",
        quantity=1,
        position_effect="CLOSE",
        role="REDUCE",
    )
    clear = dict(reduce, native_trade_id="last", quantity=2, role="CLEAR")
    assert audit.check_fills([opening, reduce, clear], 3) == 1
    roll = dict(clear, role="ROLL_CLOSE_OLD", trading_day="2026-04-17")
    assert (
        audit.check_fills(
            [opening, reduce, roll], 3, roll_days={"JM2605": "2026-04-17"}
        )
        == 1
    )
    for days in (None, {"JM2605": "2026-04-16"}, {"JM2609": "2026-04-17"}):
        with pytest.raises(ValueError, match="JM_ROLL_EXIT"):
            audit.check_fills([opening, reduce, roll], 3, roll_days=days)
    with pytest.raises(ValueError, match="JM_ROLL_EXIT"):
        audit.check_fills([opening, roll], 3, roll_days={"JM2605": "2026-04-17"})
    with pytest.raises(ValueError, match="JM_REDUCE_OR_CLEAR"):
        audit.check_fills([opening, dict(reduce, quantity=3)], 3)
    with pytest.raises(ValueError, match="JM_QUANTITY"):
        audit.check_fills([opening, dict(reduce, quantity=0)], 3)
    with pytest.raises(ValueError, match="JM_EXIT_SIZE"):
        audit.check_fills([opening, dict(reduce, contract="JM2609")], 3)
    with pytest.raises(ValueError, match="FILL_CLOCK"):
        audit.check_fills([dict(opening, native_fill_at=opening["native_order_at"])], 3)


def test_second_short_high_must_keep_one_from_four_lot_origin(audit):
    attempt = dict(
        signal_id="s",
        contract="JM2405",
        role="REDUCE",
        side=-1,
        requested=2,
        reasons=["S1_SECOND_PREVIOUS_HIGH_KEEP_ONE"],
    )
    fill = dict(
        signal_id="s",
        contract="JM2405",
        role="REDUCE",
        direction="SHORT",
        quantity=2,
        positions_before={"JM2405": -3},
        positions_after={"JM2405": -1},
    )
    result = dict(attempts=[attempt], fills=[fill])
    assert audit.reduction_groups(result, 4) == {
        ("SHORT", attempt["reasons"][0], 3, 2, 1): 1
    }
    with pytest.raises(ValueError, match="SECOND_HIGH"):
        audit.reduction_groups(result, 3)


def test_loss_intervals_and_all_days(audit):
    days = [(date(2023, 12, 4) + timedelta(days=n)).isoformat() for n in range(561)]
    spans = [(s, e) for k, s, e in audit.periods(days) if not k.startswith("year_")]
    assert spans == [(0, 242), (242, 363), (363, 484), (484, 561)]
    actual = audit.drawdown(map(D, (-10, -5, 14, 2, -1)), D(100))
    assert actual == dict(
        net=0,
        dd_pct=15,
        trough_index=2,
        longest_underwater=3,
        terminal_underwater=1,
        loss_day_streak=2,
    )
    with pytest.raises(ValueError, match="NONPOSITIVE_EQUITY"):
        audit.drawdown([D(-100)], D(100))


def test_rolling_preserves_start_and_last_window(audit):
    values = list(map(D, (100, 120, 115, 110, 90)))
    assert audit.rolling(["a", "b", "c", "d"], values, 2) == dict(
        width=2,
        windows=3,
        positive=1,
        worst=-25,
        worst_start="c",
        worst_end="d",
        median=-10,
        best=15,
    )
    with pytest.raises(ValueError, match="ROLLING_SPAN"):
        audit.rolling(["a", "b", "c", "d"], values, 0)


def test_minute_mark_and_failure_cutoff(tmp_path, audit):
    stream = tmp_path.resolve() / "stream.gz"
    stream.write_bytes(gzip.compress(b"09:10|2023-12-04|180000|36000|144000|0|jm\n"))
    expected = dict(
        minute_sha=audit.sha(stream), steps=1, min_cash="144000", max_frozen="0"
    )
    record = audit.minutes(stream, expected, ["2023-12-04"])
    assert record["minute_dd_pct"] == 10 and record["peak_margin_pct"] == 20
    failure = dict(
        account=dict(cash="-1", margin="144001", frozen_cash="0", total_value="144000"),
        at="09:11",
        min_cash="-1",
        steps=2,
    )
    assert audit.minutes(stream, expected, None, failure) is None
    with pytest.raises(ValueError, match="BLOCKED_CLOCK"):
        audit.minutes(stream, expected, None, dict(failure, at="09:10"))
    with pytest.raises(ValueError, match="MINUTES_DIGEST"):
        audit.minutes(stream, dict(expected, minute_sha="changed"), ["2023-12-04"])


def test_size_comparison_separates_timing(audit):
    def entry(size, net, exit_at):
        return dict(
            entry=f"id{size}",
            net=D(net),
            closed=True,
            path=[("09:01", size), (exit_at, size)],
        )

    a, b = ("JM2605", "SHORT", "09:00"), ("JM2609", "LONG", "09:00")
    base = (
        dict(run_id="prior", net=D(120)),
        {a: entry(4, 80, "09:03"), b: entry(4, 40, "09:08")},
        {},
    )
    current = (
        dict(run_id="new", net=D(50), lots=2, cap=30, tick=1),
        {a: entry(2, 40, "09:03"), b: entry(2, 10, "09:09")},
        {},
    )
    tables = dict(size_comparison=[], size_affected=[])
    audit.compare_runs(tables, "size_", base, current)
    combined = tables["size_comparison"][0]
    assert (combined["delta"], combined["changed"], combined["timing_changed"]) == (
        -70,
        2,
        1,
    )
    assert [r["timing_changed"] for r in tables["size_affected"]] == [False, True]
