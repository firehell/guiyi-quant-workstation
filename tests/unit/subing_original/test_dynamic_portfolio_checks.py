"""Readback invariants using synthetic signed receipts and an adverse-tick stop."""
from datetime import datetime, timedelta
from decimal import Decimal as D

import pytest

from scripts.research import subing_dynamic_portfolio_checks as checks

DAY, NEXT = "2026-04-20", "2026-04-21"
KEY = "JM2609"


def stamp(minutes):
    return (datetime.fromisoformat("2026-04-20T09:00:00+08:00") + timedelta(minutes=minutes)).isoformat()


def admission(minute=30, *, adding=False, day=DAY):
    quote = "110" if adding else "100"
    oid = "add" if adding else "first"
    child = dict(native_order_at=stamp(minute + 1), native_order_id=oid, direction="LONG", quantity=2,
                 filled=2, candidate_open_at=stamp(minute + 1), candidate_bar_end=stamp(minute + 2))
    a = dict(role="OPEN", contract=KEY, trading_day=day, orders=[child], decision=oid, signal_id=oid,
             signal_bar_end=stamp(minute), signal_available_at=stamp(minute + .04), portfolio_at=stamp(minute + 1),
             priority_day=day, priority=1, occupied=["jm"] if adding else [], committed="1200" if adding else "0",
             available_equity="1000000", order_reference_price=quote, estimated_margin="1326" if adding else "1206",
             budget_start="1000000", risk_budget="5000", add_to="first" if adding else None)
    return "jm", a, child


def receipt(minute, *, adding=False):
    oid = "add" if adding else "first"
    return dict(native_order_id=oid, contract=KEY, trading_day=DAY, direction="LONG", quantity=2, side="BUY",
                position_effect="OPEN", signal_id=oid, price="110.5" if adding else "100", fee="2",
                native_fill_at=stamp(minute), positions_before={KEY: 2} if adding else {})


def timeline():
    snap = dict(capital=1000000, rank={DAY: {"jm": 1}, NEXT: {"jm": 1}})
    event = dict(day=DAY, at=stamp(45), reason="PORTFOLIO_DAY_LOSS", start="1000000", equity="950000",
                 margin="1000", positions={KEY: 2})
    first = dict(day=DAY, at=stamp(390), changes=dict(jm="-50000"),
                 after=dict(equity="950000", margin="1000", positions={KEY: 2}))
    second = dict(day=NEXT, at=stamp(1830), changes=dict(jm="250"),
                  after=dict(equity="950250", margin="0", positions={}))
    close = dict(trading_day=NEXT, contract=KEY, native_fill_at=stamp(1445), position_effect="CLOSE",
                 side="SELL", quantity=2, role="CLEAR")
    result = dict(daily=[first, second], fills=[receipt(32), close], attempts=[admission()[1]],
                  stops=[event], peak_positions=1)
    return snap, result


def test_day_loss_at_equality_and_release_only_after_flat_fill():
    snap, result = timeline()
    starts, _, audit = checks._timeline(snap, result)
    assert starts == {DAY: D(1000000), NEXT: D(950000)}
    assert audit["settlement_breaches"] == audit["stops"] == 1 and not audit["protected_at_end"]
    assert audit["protective_exit_receipts"] == 1
    result["attempts"].append(admission(1444, day=NEXT)[1])
    assert len(checks._timeline(snap, result)[1]) == 2
    result["attempts"][-1] = admission(1443, day=NEXT)[1]
    with pytest.raises(ValueError, match="ORDER_DURING_HALT"):
        checks._timeline(snap, result)


@pytest.mark.parametrize("change,code", [
    (lambda r: r["stops"].clear(), "MISSING_CLOSE_STOP"),
    (lambda r: r["stops"][0].update(positions={}), "STOP"),
    (lambda r: r["stops"][0].update(equity="950001"), "STOP"),
    (lambda r: r["attempts"].append(admission(44)[1]), "ORDER_DURING_HALT"),
    (lambda r: r["fills"].append(receipt(46)), "OPEN_DURING_HALT"),
    (lambda r: r["fills"][1].update(role="REDUCE", native_order_at=stamp(1444)), "EXIT_DURING_HALT"),
    (lambda r: r["daily"][0]["after"].update(positions={}), "DAILY"),
    (lambda r: r["attempts"][0].update(occupied=["jm"]), "DISPATCH"),
    (lambda r: r["attempts"][0].update(priority=2), "RANK"),
])
def test_stops_and_dispatch_drift(change, code):
    snap, result = timeline()
    change(result)
    with pytest.raises(ValueError, match=code):
        checks._timeline(snap, result)


def test_exact_margin_limit_is_admitted_and_product_ranking_uses_reserved_balances():
    assert checks._reason(D(1000), D(1000), D(700)) is None
    assert checks._reason(D(1000), D(1000), D("700.01")) == "PORTFOLIO_MARGIN_BREACH"
    snap, result = timeline()
    snap["rank"][DAY]["sa"] = 2
    other = dict(admission()[1], contract="SA2609", occupied=["jm"], priority=2, committed="1206")
    result["attempts"].insert(0, other)
    assert [p for p, _, _ in checks._timeline(snap, result)[1]] == ["jm", "sa"]
    other.update(committed="0")
    with pytest.raises(ValueError, match="RESERVATION"):
        checks._timeline(snap, result)


@pytest.fixture
def orders(monkeypatch):
    row = dict(commission_type="by_volume", open_commission="1", close_commission="2",
               close_commission_today="3", long_margin_ratio="0.1")
    bar = dict(phase="OWNED", factor_ready=True, completed=True, quality="VERIFIED", source="source",
               bar_end=stamp(30), confirmed_at=stamp(30.01), trading_day=DAY, close="100", ema="100.1")
    packet = dict(frequencies={"30m": dict(owned_status="VERIFIED", bars=[bar])})
    monkeypatch.setattr(checks.behavior, "_physical", lambda *args: packet)
    monkeypatch.setattr(checks, "_terms", lambda *args: ({DAY: row}, {}))
    monkeypatch.setattr(checks, "_minimum_order_bounds", lambda *args: (1, 1, 500))
    snap = dict(variant="portfolio_staged", slip=1, sleeves=dict(jm=dict(files=[[KEY, "slice", "cost", "days"]])))
    app = dict(at=stamp(30), source="source", contract=KEY, status="QUEUED", frequency="30m", side="LONG")
    result = dict(fills=[receipt(32), receipt(62, adding=True)], applications=dict(jm=[app]))
    admissions = [admission(), admission(60, adding=True)]
    return snap, result, {DAY: D(1000000)}, admissions, {"jm": {"pins": {KEY: "pin"}}}


def test_uses_adverse_grid_both_fees_aggregate_risk_and_full_requested_quantity(orders):
    report = checks._orders(*orders)
    assert report["budget_checks"] == 2 and report["additions"] == 1
    # EMA 100.1 -> protective grid 85 -> 84.5 after slippage. 2 * (934 + 1564).
    assert D(report["max_planned_risk_pct"]) == D("0.4996")
    orders[1]["fills"][1].update(price="111", quantity=1, fee="1")
    orders[3][1][2].update(filled=1)
    with pytest.raises(ValueError, match="TRADE_BUDGET"):
        checks._orders(*orders)


@pytest.mark.parametrize("change,code", [
    (lambda t: t[1]["fills"][1].update(price="100.5"), "ADD_SCOPE"),
    (lambda t: t[1]["fills"][1].update(positions_before={}), "ADD_SCOPE"),
    (lambda t: t[3][1][1].update(risk_budget="5001"), "TRADE_BUDGET"),
    (lambda t: t[3][1][1].update(add_to="ghost"), "ADD_OWNER"),
    (lambda t: t[3][1][1].update(estimated_margin="0"), "MARGIN"),
    (lambda t: t[3][0][1].update(committed="699000"), "DISPATCH_LIMIT"),
    (lambda t: t[1]["applications"]["jm"][0].update(source="changed"), "ENTRY_BAR"),
])
def test_forged_budget_metadata_or_missing_receipt_cannot_certify(orders, change, code):
    change(orders)
    with pytest.raises(ValueError, match=code):
        checks._orders(*orders)


def test_short_exit_buys_with_slippage_and_monetary_fees():
    row = dict(commission_type="by_money", open_commission=".0001",
               close_commission=".0002", close_commission_today=".0003")
    assert checks._risk(row, D(100), D(115), -1, 60, D(1)) == D("962.688")
