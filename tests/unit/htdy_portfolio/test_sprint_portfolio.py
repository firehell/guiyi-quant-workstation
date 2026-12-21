"""Native shared-account controls for the 561-day paired research."""

from datetime import datetime, timedelta
from decimal import Decimal as D
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

from app.backtest_center.errors import BacktestError


@pytest.fixture
def adapter(monkeypatch, tmp_path):
    monkeypatch.syspath_prepend(
        str(Path(__file__).resolve().parents[3] / "scripts/research")
    )
    for name in (
        "HTDY_API_LIB",
        "GUIYI_BACKTEST_PLUS_BUNDLE",
        "SPRINT_HT",
        "SPRINT_JM",
    ):
        monkeypatch.setenv(name, str(tmp_path))
    import sprint_portfolio_native

    return sprint_portfolio_native


def test_original_day_count_unchanged(adapter):
    assert adapter.ht.Shared.expected_days == 726
    assert adapter.Portfolio.expected_days == 561
    assert adapter.ht.Shared.lead_product == "al"


def test_dated_tag_and_actual_jm_order(adapter):
    leg = adapter.JMLeg.__new__(adapter.JMLeg)
    ledger = NS(queue=[], snapshot={"slip": 2})
    leg.manager = NS(parent=ledger)
    leg.tick, leg.multiplier = D(".5"), 60
    assert leg.execution_cost_per_lot() == D(60)
    at = datetime.fromisoformat("2025-04-08T09:15:00+08:00")
    attempt = dict(signal_bar_end=at.isoformat(), order_reference_price="1200")
    with pytest.raises(BacktestError, match="JM_QUOTE_AFTER_SUBMISSION"):
        leg.submit_native(NS(end=at), attempt, 4, "SHORT", "OPEN")
    leg.submit_native(NS(end=at + timedelta(minutes=1)), attempt, 4, "SHORT", "OPEN")
    assert ledger.queue[0][:3] == (True, "jm", leg)
    assert ledger.queue[0][-1] == (at, D("1200"))
    assert leg.opening_quantity(at.date(), attempt) == 4
    assert attempt["side"] == -1
    assert (
        adapter.ht.open_risk(
            qty=4,
            exposure=1,
            limit=dict(max_positions=7, max_lots=100, max_margin=".30"),
            rate=D(".15"),
            price=D("1200"),
            units=60,
            capital=D("200000"),
            committed=D(20000),
        )
        == "ESTIMATED_MARGIN_LIMIT"
    )


def test_partial_close_guard_and_rollover_expiry(adapter):
    leg = adapter.JMLeg.__new__(adapter.JMLeg)
    at = datetime.fromisoformat("2025-04-08T09:15:00+08:00")
    day = at.date()
    leg.tick = D(".5")
    leg.packet = NS(
        minutes={at: NS(open=D(1500), volume=2, session=NS(day=day))},
        days={day: NS(limit_down=D(1300), limit_up=D(1700))},
    )
    leg.config = NS(slippage_ticks=0)
    canceled = []
    leg.env = NS(broker=NS(cancel_order=canceled.append))
    child = dict(
        candidate_bar_end=at.isoformat(),
        position_effect="CLOSE",
        side="BUY",
        quantity=4,
    )
    order = NS(is_final=lambda: False)
    leg.orders = {1: (order, child, {})}
    leg.guard(at)
    assert (
        canceled == [order]
        and child["candidate_guard"] == "INSUFFICIENT_VOLUME_FOR_FULL_ORDER"
    )
    with pytest.raises(BacktestError, match="JM_PENDING_NATIVE"):
        leg.expire_failed_exit()


def test_isolated_copy_rejects_mismatched_original_and_alias(adapter, tmp_path):
    src, dest = tmp_path / "s", tmp_path / "d"
    src.write_bytes(b"a")
    adapter.copy_verified(src, dest)
    src.write_bytes(b"b")
    with pytest.raises(BacktestError, match="BUNDLE_MISMATCH"):
        adapter.copy_verified(src, dest)
    alias = tmp_path / "alias"
    alias.symlink_to(src)
    with pytest.raises(BacktestError, match="BUNDLE_PATH"):
        adapter.copy_verified(src, alias)
    assert dest.read_bytes() == b"a"


def test_early_unfilled_retry_excluded(adapter):
    from sprint_portfolio_audit import verify_retries

    a = {
        "orders": [
            {
                "position_effect": "CLOSE",
                "filled": 0,
                "candidate_bar_end": "2025-01-02T10:02:00+08:00",
            },
            {"candidate_open_at": "2025-01-02T10:02:00+08:00"},
        ]
    }
    with pytest.raises(ValueError, match="EXIT_RETRY_CLOCK"):
        verify_retries([a])
    a["orders"][1]["candidate_open_at"] = "2025-01-02T10:03:00+08:00"
    verify_retries([a])


def test_economic_prefix_detects_fee_drift_and_ignores_volatile_ids(adapter):
    from sprint_portfolio_audit import economic

    one = dict(
        contract="JM2505",
        quantity=2,
        direction="LONG",
        position_effect="CLOSE",
        native_order_at="2025-01-02T10:03:00+08:00",
        native_fill_at="2025-01-02T10:04:00+08:00",
        price="1200",
        fee="67.28",
    )
    assert economic([one]) != economic([dict(one, fee="67.29")])
    assert economic([one]) == economic([dict(one, native_order_id="another-native-id")])


@pytest.mark.parametrize("effect", ["CLOSE", "CLOSE_TODAY"])
def test_jm_failed_exit_retry_requires_known_negative_receipt(adapter, effect):
    leg = adapter.JMLeg.__new__(adapter.JMLeg)
    ledger = NS(queue=[])
    leg.manager = NS(parent=ledger)
    at = datetime.fromisoformat("2025-04-08T09:18:00+08:00")
    failed = {
        "candidate_bar_end": at.isoformat(),
        "filled": 0,
        "position_effect": effect,
    }
    attempt = {
        "signal_bar_end": (at - timedelta(minutes=2)).isoformat(),
        "order_reference_price": "1200",
        "orders": [failed],
    }
    leg.submit_native(NS(end=at), attempt, 2, "LONG", effect)
    leg.submit_native(NS(end=at + adapter.ht.AVAILABILITY), attempt, 2, "LONG", effect)
    assert not ledger.queue
    leg.submit_native(NS(end=at + timedelta(minutes=1)), attempt, 2, "LONG", effect)
    assert len(ledger.queue) == 1 and not ledger.queue[0][0]
    assert attempt["ready_after"] == (at + adapter.ht.AVAILABILITY).isoformat()
    failed["filled"] = 1
    with pytest.raises(BacktestError, match="JM_EXIT_RETRY_UNBOUND"):
        leg.submit_native(NS(end=at + timedelta(minutes=1)), attempt, 2, "LONG", effect)


def test_matching_attributes_only_economic_deltas(adapter):
    from sprint_portfolio_attribution import compare, correlation

    def leg(value, identity):
        return dict(entry=identity, net=D(value), path=[1], closed=True)

    def key(k):
        return ("JM2501", "LONG", str(k))

    base = {key(i): leg(v, i) for i, v in enumerate((1, -30, 10, 0, 4))}
    target = {key(i): leg(v, i + 7) for i, v in ((0, 1), (4, 6), (5, -3))}
    lines, changed = compare({}, base, target, {key(1): "ESTIMATED_MARGIN_LIMIT"})
    row = lines[0]
    assert row["scope"] == "ALL" and row["matched"] == 2 and row["changed"] == 1
    assert row["avoided"] == 30 and row["missed"] == 10 and row["flat_n"] == 1
    assert row["new_net"] == -3 and row["matched_delta"] == 2 and row["delta"] == 19
    assert len(changed) == 5 and sum(bool(x["target_rejection"]) for x in changed) == 1
    assert correlation([D(1), D(2)], [D(2), D(1)]) == -1
    assert correlation([D(1), D(1)], [D(2), D(1)]) == ""


def test_multiple_reductions_and_remaining_mark_share_one_entry(adapter):
    from sprint_portfolio_attribution import cohort

    opening = dict(
        contract="JM2501",
        direction="LONG",
        position_effect="OPEN",
        native_trade_id="n1",
        native_fill_at="2024-11-25T09:03:00+08:00",
        signal_available_at="2024-11-25T09:00:02+08:00",
        quantity=4,
        price="1100",
        fee="100",
    )
    closed = dict(
        opening, position_effect="CLOSE", native_trade_id="n2", quantity=3, price="1110"
    )
    leg = dict(
        contract="JM2501",
        direction="LONG",
        native_entry_id="n1",
        status="CLOSED",
        native_exit_id="n2",
        quantity=3,
        net_pnl="1550",
        exit_price="1110",
        fees="250",
    )
    marked = dict(
        leg,
        status="OPEN",
        quantity=1,
        fees="25",
        marked_at="2024-11-25T15:00:00+08:00",
        mark_price="1112",
        unrealized_pnl="720",
    )
    rows = cohort(dict(fills=[opening, closed], trades=[leg, marked]))
    assert len(rows) == 1
    record = next(iter(rows.values()))
    assert not record["closed"] and record["net"] == 2245
    with pytest.raises(ValueError, match="OPEN_SIZE"):
        cohort(dict(fills=[opening, closed], trades=[leg, marked, marked]))


def test_native_cash_failure_archived_before_teardown_and_checked_on_resume(
    adapter, monkeypatch, tmp_path
):
    import json
    import sprint_portfolio_audit as audit

    monkeypatch.setattr(adapter, "OUT", tmp_path)
    monkeypatch.setattr(audit, "OUT", tmp_path)
    calls = []

    def init(run, books, snap, stream):
        run.stream = stream
        run.config = NS(contract="JM2405")
        run.env = NS(
            get_account=lambda contract: NS(
                total_value=99990,
                cash=-10,
                margin=100000,
                frozen_cash=0,
            )
        )
        run.fills = []

    def bar(run, ctx, bars):
        run.stream.write("2024-04-02T10:55:00+08:00|2024-04-02|100000|99000|100|0|al\n")
        run.steps = 2
        run.last_min = datetime.fromisoformat("2024-04-02T10:56:00+08:00")
        run.cash_min = D(-10)
        raise BacktestError("CASH_OR_MARGIN")

    def engine(run):
        calls.append(run)
        try:
            run.handle_bar(None, None)
        finally:
            run.env = None

    monkeypatch.setattr(adapter.Portfolio, "__init__", init)
    monkeypatch.setattr(adapter.ht.Shared, "handle_bar", bar)
    monkeypatch.setattr(adapter.ht, "run_engine", engine)
    inputs = ("ht", 100000, 2, {}, (None,) * 7 + ({},), {})
    adapter.execute(*inputs)
    adapter.execute(*inputs)
    assert len(calls) == 1
    failure = json.loads(next(tmp_path.glob("*.blocked.json")).read_bytes())
    assert D(failure["account"]["cash"]) == -10
    audit.verify_failure(failure, "v2")
    with pytest.raises(ValueError, match="BLOCKED_CAUSE"):
        audit.verify_failure(dict(failure, steps=3), "v2")
    next(tmp_path.glob("*.incomplete.minutes.gz")).write_bytes(b"changed")
    with pytest.raises(BacktestError, match="BLOCKED_DRIFT"):
        adapter.execute(*inputs)


def test_batch_dispatches_full_matrix_in_priority_order(adapter, monkeypatch):
    from contextlib import nullcontext

    calls = []
    monkeypatch.setattr(adapter, "bundle_access", lambda *a, **k: nullcontext())
    monkeypatch.setattr(adapter, "common_jm", lambda: "jm")
    monkeypatch.setattr(adapter, "common_ht", lambda product: product)
    monkeypatch.setattr(adapter.gc, "collect", lambda: None)
    monkeypatch.setattr(adapter, "execute", lambda *args: calls.append(args[:3]))
    adapter.batch([])
    assert calls == [
        (group, capital, tick)
        for capital in (200000, 1000000, 100000, 500000)
        for tick in (1, 2)
        for group in ("jm", "ht", "both", "risk")
    ]


def test_jm_short_requires_prior_confirmed_short_60m(adapter):
    from sprint_portfolio_audit import verify_decisions

    signal = dict(
        at="2024-01-25T03:30:00+00:00",
        known60="2024-01-25T02:15:02+00:00",
        origin="2024-01-25T03:30:00+00:00",
        wait=0,
        v2=True,
        side="SHORT",
        color="SHORT",
    )
    verify_decisions([signal], [dict(signal, status="QUEUED")])
    for wrong in (dict(signal, color="LONG"), dict(signal, known60=signal["at"])):
        with pytest.raises(ValueError, match="JM_V5_DECISION"):
            verify_decisions([wrong], [dict(wrong, status="QUEUED")])
