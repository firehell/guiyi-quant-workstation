"""Small synthetic receipt ledger. The native engine is not invoked here."""
from datetime import datetime, timedelta
from decimal import Decimal as D
import json
from pathlib import Path
from types import SimpleNamespace as Obj

import pytest

from app.backtest_center.plus_costs import DatedCosts
from app.backtest_center.plus_inputs import MINUTE, Session
from scripts.research.subing_course_audit import _filled_orders, audit


def fixture(sign, *, partial=False):
    stamps = [datetime.fromisoformat(f"2023-01-0{d}T09:00:00+08:00") for d in (3, 4, 5)]
    old, new = "JM2305", "JM2309"
    direction = "LONG" if sign > 0 else "SHORT"
    days = [str(t.date()) for t in stamps]
    rank = [dict(trading_day=day, contract=key, first_session_open=at.isoformat())
            for day, key, at in zip(days, (old, new, new), stamps, strict=True)]
    specs, packets = [], {}
    for key in (old, new):
        cfg = Obj(product="jm", contract=key, commission_multiplier=D(1), signal_frequency="15m")
        packet = Obj(minutes={}, paths=[Path(key + ".h5")], days={})
        terms = {s.date(): dict(commission_type="by_volume", open_commission="1", close_commission="1",
                                close_commission_today="1") for s in stamps}
        costs = DatedCosts(Path("fixture"), "", "demo", terms, terms, key, "", (), {},
                           quantity_limits={day: (1, 10, 10) for day in terms})
        specs.append((cfg, packet, costs))
        packets[key] = packet
    fills, applications, attempts, trades, equity, settlements = [], [], [], [], [], []
    held = 0

    def fill(key, i, role, minute, qty, move, *, submitted=None, retry=False):
        nonlocal held
        price = 100 + sign * move
        stamp = stamps[i] + minute * MINUTE
        signal, order_id = stamp - 2 * MINUTE, str(len(fills))
        if retry:
            signal = datetime.fromisoformat(attempts[-1]["signal_bar_end"])
        opening = role == "OPEN"
        side = sign if opening else -sign
        session = Session(stamps[i].date(), stamps[i], stamps[i] + timedelta(hours=1))
        packets[key].minutes[stamp] = Obj(end=stamp, session=session, volume=100, open=D(price) - side * D("0.5"))
        if opening:
            applications.append(dict(origin=signal.isoformat(), at=signal.isoformat(), side=direction,
                                     frequency="30m", status="QUEUED", contract=key))
        common = dict(contract=key, role=role, signal_id=attempts[-1]["signal_id"] if retry else order_id,
                      signal_bar_end=signal.isoformat(),
                      origin=signal.isoformat() if opening else None)
        order = dict(direction=direction, quantity=qty, side="BUY" if side == 1 else "SELL",
                     native_order_id=order_id, native_order_at=(stamp - MINUTE).isoformat(),
                     position_effect="OPEN" if opening else "CLOSE" if i == 1 else "CLOSE_TODAY")
        if not retry:
            attempts.append(dict(**common, orders=[], reasons=[] if opening else ["test_exit"]))
        if submitted:
            packets[key].minutes[stamp].volume = qty
        attempts[-1]["orders"].append(dict(order, quantity=submitted or qty, filled=qty,
                                           status="CANCELLED" if submitted else "FILLED",
                                           candidate_bar_end=stamp.isoformat()))
        before = held
        held += side * qty
        f = dict(**common, **order, trading_day=days[i], native_trade_id=order_id,
                 positions_before={key: before} if before else {}, positions_after={key: held} if held else {},
                 modeled_fill_at=order["native_order_at"], native_fill_at=stamp.isoformat(),
                 signal_available_at=(signal + timedelta(seconds=2)).isoformat(), fee=str(qty), price=str(price))
        fills.append(f)
        return f

    def trade(entry, close, net):
        trades.append(dict(contract=entry["contract"], direction=direction, quantity=1, status="CLOSED",
                           entry_signal_id=entry["signal_id"], exit_signal_id=close["signal_id"],
                           native_entry_id=entry["native_trade_id"], native_exit_id=close["native_trade_id"],
                           entry_at=entry["modeled_fill_at"], entry_price=entry["price"], fees="2",
                           exit_at=close["modeled_fill_at"], exit_price=close["price"], net_pnl=str(net)))

    entry = fill(old, 0, "OPEN", 17, 2, 0, submitted=4 if partial else None)
    if partial:
        trade(entry, fill(old, 0, "CLEAR", 32, 1, 5, submitted=2), 298)
        trade(entry, fill(old, 0, "CLEAR", 33, 1, 8, retry=True), 478)
        roll_exit = None
    else:
        trade(entry, fill(old, 0, "REDUCE", 32, 1, 5), 298)
        roll_exit = fill(old, 1, "ROLL_CLOSE_OLD", 3, 1, 8)
        trade(entry, roll_exit, 478)
    second = fill(new, 2, "OPEN", 32, 2, 10)
    trade(second, fill(new, 2, "REDUCE", 47, 1, 12), 118)
    roll = dict(trading_day=days[1], switch_at=stamps[1].isoformat(), old_contract=old, new_contract=new,
                old_close=roll_exit, old_flat_at=roll_exit["native_fill_at"] if roll_exit else stamps[1].isoformat(),
                new_entry=second, outcome="REOPENED")

    def mark(i, key, prev, last, before, qty, gross, fees):
        previous, settlement = D(100 + sign * prev), D(100 + sign * last)
        packets[key].days[stamps[i].date()] = Obj(previous_settlement=previous, settlement=settlement,
                                                 limit_down=D(50), limit_up=D(150))
        return dict(contract=key, previous_settlement=str(previous), settlement=str(settlement),
                    previous_quantity=sign * before, quantity=sign * qty, fees=str(fees), gross=str(gross),
                    net=str(gross - fees))

    marks = [[mark(0, old, 0, 1, 0, 1, 360, 3)],
             [mark(1, old, 1, 9, 1, 0, 420, 1), mark(1, new, 8, 9, 0, 0, 0, 0)],
             [mark(2, new, 9, 5, 0, 1, -180, 3)]]
    if partial:
        marks[0][0] = mark(0, old, 0, 1, 0, 0, 780, 4)
        marks[1][0] = mark(1, old, 1, 9, 0, 0, 0, 0)
    dd = str(D(183) / 1000776)
    for i, change in enumerate((776, 0, -183) if partial else (357, 419, -183)):
        previous = D(equity[-1]["equity"]) if equity else D(1000000)
        point = dict(at=(stamps[i] + timedelta(hours=6)).isoformat(), trading_day=days[i],
                     equity=str(previous + change))
        equity.append(dict(**point, drawdown=dd if i == 2 else "0"))
        settlements.append(dict(**point, contract=rank[i]["contract"], marks=marks[i],
                                after={"native_equity": {"repr": point["equity"]}},
                                previous_equity=str(previous), settlement_price=marks[i][-1]["settlement"],
                                fees=str(sum(int(m["fees"]) for m in marks[i])),
                                positions={} if i == 1 or (i == 0 and partial) else {rank[i]["contract"]: sign}))
    terminal = dict(contract=new, direction=direction, native_entry_id=second["native_trade_id"],
                    entry_signal_id=second["signal_id"],
                    entry_at=second["modeled_fill_at"], entry_price=second["price"], quantity=1, status="OPEN",
                    mark_price=marks[-1][0]["settlement"], marked_at=equity[-1]["at"], net_pnl=None,
                    unrealized_pnl="-300", fees="1")
    report = dict(native_fills=fills, applications=applications, attempts=attempts,
                  initial_position="FLAT", evaluation_initial_equity="1000000", native_settlements=settlements,
                  money_policy=dict(slippage_ticks=1), evaluation_trading_days=days, rollovers=[roll],
                  dated_cost_profiles={c: dict(cost_rows_sha256="demo") for c in packets}, terminal_position=terminal)
    summary = dict(metrics=dict(trade_count=dict(value=1), win_rate=dict(value="1"),
                                max_drawdown=dict(value=dd), net_return=dict(value="0.000593")))
    return dict(summary=summary, trades=trades + [terminal], report=report, equity=equity), specs, rank


@pytest.mark.parametrize("side,sign", [("LONG", 1), ("SHORT", -1)])
def test_native_close_old_and_partially_realized_terminal_lot(side, sign):
    data = audit(*fixture(sign), 1)
    assert json.loads(json.dumps(data)) == data
    assert data["wins"] == data["closed"] == data["open_qty"] == 1
    assert [D(x) for x in data["thirds"]] == [357, 419, -183]
    assert D(data["net"]) == 593 and D(data["fees"]) == 7
    assert data["by_side"][side] == data["by_frequency"]["30m"]
    assert [(r["closed"], D(r["net"])) for r in data["rounds"]] == [(True, 776), (False, -183)]


@pytest.mark.parametrize("sign", [1, -1])
def test_partial_entry_cancel_and_two_native_clear_receipts_form_one_round(sign, monkeypatch):
    result, specs, rank = fixture(sign, partial=True)
    original = DatedCosts.order_quantity_admitted
    submitted = []

    def admit(self, day, qty, *, opening, opened_today):
        submitted.append(qty)
        return original(self, day, qty, opening=opening, opened_today=opened_today)

    monkeypatch.setattr(DatedCosts, "order_quantity_admitted", admit)
    data = audit(result, specs, rank, 1)
    assert submitted == [4, 2, 1, 2, 1]
    assert data["closed"] == data["wins"] == 1 and data["fills"] == 5
    assert data["rounds"][0]["quantity"] == 2 and D(data["rounds"][0]["net"]) == 776
    assert [D(x) for x in data["thirds"]] == [776, 0, -183]
    assert D(data["fees"]) == 7 and D(data["net"]) == 593


def test_exit_retry_can_requeue_as_a_second_attempt_for_the_same_obligation():
    result, specs, rank = fixture(1, partial=True)
    attempts = result["report"]["attempts"]
    attempts.insert(2, dict(attempts[1], orders=[attempts[1]["orders"].pop()]))
    assert audit(result, specs, rank, 1)["closed"] == 1
    attempts[2]["signal_id"] = result["report"]["native_fills"][2]["signal_id"] = "different"
    with pytest.raises(ValueError, match="COURSE_AUDIT_EXIT_RETRY"):
        audit(result, specs, rank, 1)


def unfilled(status, *, submitted):
    order = dict(quantity=2, filled=0, status=status)
    if submitted:
        order.update(native_order_id="cancelled-child", native_order_at="2023-01-03T09:16:00+08:00")
    return dict(signal_id="signal", role="OPEN", contract="JM2305", orders=[order])


@pytest.mark.parametrize("status,submitted", [
    ("CANCELLED", True), ("REJECTED", True), ("NATIVE_ORDER_REJECTED", False),
])
def test_zero_fill_terminal_state_and_no_second_open_attempt(status, submitted):
    attempt = unfilled(status, submitted=submitted)
    assert _filled_orders({"attempts": [attempt]}) == {}
    retry = unfilled("NATIVE_ORDER_REJECTED", submitted=False)
    with pytest.raises(ValueError, match="COURSE_AUDIT_ENTRY_RETRY"):
        _filled_orders({"attempts": [attempt, retry]})


@pytest.mark.parametrize("status,submitted", [
    (None, True), ("ACTIVE", True), ("FILLED", True), ("PENDING_CANCEL", True),
    ("CANCELLED", False), ("REJECTED", False), ("NATIVE_ORDER_REJECTED", True),
])
def test_zero_fill_without_matching_terminal_evidence_is_rejected(status, submitted):
    with pytest.raises(ValueError, match="COURSE_AUDIT_ORDER_STATUS"):
        _filled_orders({"attempts": [unfilled(status, submitted=submitted)]})


def test_cancelled_zero_fill_exit_can_retry():
    result, specs, rank = fixture(1)
    attempt = result["report"]["attempts"][1]
    attempt["orders"].insert(0, dict(attempt["orders"][0], filled=0, status="CANCELLED",
                                     native_order_id="blocked", candidate_guard="FIRST_CANDIDATE_AT_LIMIT"))
    assert audit(result, specs, rank, 1)["closed"] == 1


@pytest.mark.parametrize("issue,reason", [
    ("open_not_cancelled", "ORDER_STATUS"), ("exit_not_cancelled", "ORDER_STATUS"),
    ("open_retry", "ENTRY_RETRY"), ("over_limit", "QUANTITY"), ("overfill", "ORDER"),
    ("wrong_filled", "ORDER_FILL"), ("over_volume", "QUANTITY"), ("settlement_only", "QUANTITY"),
    ("wrong_retry", "RETRY_QUANTITY"), ("reused_order", "ORDER_ID"), ("missing_retry", "IDENTITY"),
    ("wrong_position", "POSITION_AFTER"), ("roll", "PARTIAL_ROLL"),
])
def test_partial_fill_needs_native_receipt_and_eligible_volume(issue, reason):
    result, specs, rank = fixture(1, partial=issue != "roll")
    attempts = result["report"]["attempts"]
    order = attempts[0]["orders"][0]
    exit_orders = attempts[1]["orders"]
    if issue == "open_not_cancelled":
        order["status"] = "FILLED"
    elif issue == "exit_not_cancelled":
        del exit_orders[0]["status"]
    elif issue == "open_retry":
        attempts[0]["orders"].append(dict(order, native_order_id="extra"))
    elif issue == "over_limit":
        order["quantity"] = 11
    elif issue == "overfill":
        order["quantity"] = 1
    elif issue == "wrong_filled":
        order["filled"] = 1
    elif issue in ("over_volume", "settlement_only"):
        minute = specs[0][1].minutes[datetime.fromisoformat(order["candidate_bar_end"])]
        minute.volume = 1 if issue == "over_volume" else 0
        minute.native_volume = None if issue == "over_volume" else 10
    elif issue == "wrong_retry":
        exit_orders[1]["quantity"] = 2
    elif issue == "reused_order":
        exit_orders[1]["native_order_id"] = exit_orders[0]["native_order_id"]
    elif issue == "missing_retry":
        exit_orders.pop()
    elif issue == "wrong_position":
        result["report"]["native_fills"][1]["positions_after"] = {}
    elif issue == "roll":
        attempts[2]["orders"][0].update(quantity=2, status="CANCELLED")
    with pytest.raises(ValueError, match="COURSE_AUDIT_" + reason + "$"):
        audit(result, specs, rank, 1)


@pytest.mark.parametrize("issue", ["fee", "quantity", "price", "clock", "settlement", "missing_roll",
                                    "wrong_leg", "duplicate", "open", "count"])
def test_disagreement_blocks_publication(issue):
    result, specs, rank = fixture(1)
    report = result["report"]
    entry = report["native_fills"][0]
    if issue in {"fee", "quantity", "price"}:
        entry[issue] = 99
    elif issue == "clock":
        entry["signal_available_at"] = entry["native_order_at"]
    elif issue == "settlement":
        report["native_settlements"][1]["marks"][0]["quantity"] = 1
    elif issue == "missing_roll":
        report["rollovers"].clear()
    elif issue == "wrong_leg":
        report["rollovers"][0]["old_contract"] = "JM2309"
    elif issue == "duplicate":
        result["trades"].append(result["trades"][0])
    elif issue == "open":
        result["trades"][-1]["mark_price"] = "100"
    else:
        result["summary"]["metrics"]["trade_count"]["value"] = 2
    with pytest.raises(ValueError, match="COURSE_AUDIT_"):
        audit(result, specs, rank, 1)
