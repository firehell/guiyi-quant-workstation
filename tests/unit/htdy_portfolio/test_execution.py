"""HTDY shared-account matching and settlement invariants without a Plus login."""

from collections import deque, namedtuple
from datetime import datetime, timedelta
from decimal import Decimal as D
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

from app.backtest_center.errors import BacktestError
from app.backtest_center.signed_account import SignedWitness
from guiyi_quant.htdy_paper import ExecutionMinute, _priced_fill
from guiyi_quant.htdy_paper.execution import INDEPENDENT
from guiyi_quant.paper import FeeSchedule

END = datetime.fromisoformat("2026-12-18T13:56:00+08:00")
MIN = timedelta(minutes=1)


@pytest.fixture
def native(monkeypatch, tmp_path):
    monkeypatch.syspath_prepend(
        str(Path(__file__).resolve().parents[3] / "scripts/research")
    )
    monkeypatch.setenv("HTDY_API_LIB", str(tmp_path))
    monkeypatch.setenv("GUIYI_BACKTEST_PLUS_BUNDLE", str(tmp_path))
    import htdy_portfolio_native

    return htdy_portfolio_native


def make_leg(native):
    leg = native.Leg.__new__(native.Leg)
    leg.manager = NS(parent=NS(snapshot={"slip": 2}, queue=[]))
    leg.config = NS(product="zn", slippage_ticks=0, commission_multiplier=D(1))
    leg.contract, leg.multiplier, leg.env = "ZN2701", 5, NS(trading_dt=END)
    leg.fills, leg.markers = [], []
    leg.rates = {
        END.date(): dict(
            scheme="BY_VOLUME",
            OPEN=D(3),
            CLOSE_TODAY=D(4),
            margin=D(".1"),
            short_margin=D(".1"),
        )
    }
    leg.witness = SignedWitness(D(200000), leg.contract, 5)
    leg.packet = NS(
        minutes={}, days={END.date(): NS(limit_down=D(20000), limit_up=D(25000))}
    )
    return leg


@pytest.mark.parametrize("effect", ["OPEN", "CLOSE_TODAY"])
def test_both_centers_reject_partial_volume(native, effect):
    leg = make_leg(native)
    cancelled = []
    leg.env.broker = NS(cancel_order=cancelled.append)
    price = D(23695)
    leg.packet.minutes[END] = NS(
        session=NS(day=END.date()), open=price, high=price, low=price, volume=1
    )
    order = NS(is_final=lambda: False)
    child = dict(candidate_bar_end=END.isoformat(), position_effect=effect,
                 side="BUY", quantity=2, free_cash_before="200000")
    leg.orders = {0: (order, child, {"side": 1})}
    leg.guard(END)
    assert cancelled == [order]
    assert child["candidate_guard"] == "INSUFFICIENT_VOLUME_FOR_FULL_ORDER"
    bar = ExecutionMinute(leg.contract, END.date(), END, END + native.AVAILABILITY,
                          price, price, price, D(1), D(20000), D(25000), leg.tick,
                          2, D(5), True, "minute", "terms")
    assert _priced_fill(bar, 2, "signal", FeeSchedule(D(0), D(3), D(0), D(3), D(0), D(4), "schedule"),
                        None if effect == "OPEN" else END.date(), INDEPENDENT) is None


@pytest.mark.parametrize("direction", ["LONG", "SHORT"])
def test_unshifted_flat_minute_with_commission_and_cost_on_both_legs(native, direction):
    leg = make_leg(native)
    base = namedtuple("Base", "commission other_fees")
    original = NS(calc=lambda args: base(args.commission, 0))
    decider = native.CostDecider(original, {leg.contract: leg}, 2)
    for i, effect in enumerate(("OPEN", "CLOSE_TODAY")):
        at = END + i * MIN
        price = D(23695)
        leg.packet.minutes[at] = NS(
            session=NS(day=at.date()), open=price, high=price, low=price, volume=10
        )
        buying = (direction == "LONG") == (effect == "OPEN")
        child = dict(
            direction=direction,
            side="BUY" if buying else "SELL",
            position_effect=effect,
            quantity=2,
            filled=0,
            sleeve="htdy",
            candidate_bar_end=at.isoformat(),
            candidate_open_at=(at - MIN).isoformat(),
            native_order_at=(at - MIN).isoformat(),
            free_cash_before="200000",
        )
        attempt = dict(
            signal_id=str(i),
            trading_day=at.date().isoformat(),
            side=1 if direction == "LONG" else -1,
        )
        leg.orders = {i: (NS(order_id=i), child, attempt)}
        leg.guard(at)
        assert "candidate_guard" not in child
        args = NS(
            instrument=NS(order_book_id=leg.contract), quantity=2, commission=6 + 2 * i
        )
        cost = decider.calc(args)
        assert cost.other_fees == 100
        trade = NS(
            order_id=i,
            order_book_id=leg.contract,
            exec_id=i,
            datetime=at,
            trading_datetime=at,
            side=NS(name=child["side"]),
            position_direction=NS(name=direction),
            position_effect=NS(name=effect),
            close_today_amount=2 * i,
            last_quantity=2,
            last_price=float(price),
            commission=cost.commission,
            transaction_cost=cost.commission,
            tax=0.0,
        )
        with pytest.raises(BacktestError, match="PLUS_DECIMAL_RECONCILIATION_FAILED"):
            leg.record_native_fill(NS(trade=trade))
        trade.transaction_cost += cost.other_fees
        row = leg.record_native_fill(NS(trade=trade))
        assert D(row["price"]) == price and D(row["execution_cost"]) == 100
        assert D(row["commission"]) == cost.commission and D(row["fee"]) == 106 + 2 * i
        minute = ExecutionMinute(
            leg.contract,
            at.date(),
            at,
            at + native.AVAILABILITY,
            price,
            price,
            price,
            D(10),
            D(20000),
            D(25000),
            leg.tick,
            2,
            D(5),
            True,
            "minute",
            "terms",
        )
        paper = _priced_fill(
            minute,
            2 if buying else -2,
            "signal",
            FeeSchedule(D(0), D(3), D(0), D(3), D(0), D(4), "schedule"),
            None if i == 0 else at.date(),
            INDEPENDENT,
        )
        for key in ("price", "commission", "execution_cost", "fee"):
            assert D(row[key]) == paper[key]
    assert not leg.witness.quantity() and leg.witness.realized_cash == 200000 - 214
    assert D(leg.witness.trades[0]["net_pnl"]) == -214
    leg.config.slippage_ticks = 1
    with pytest.raises(BacktestError, match="DOUBLE_CHARGE"):
        decider.calc(args)


@pytest.mark.parametrize("role", ["ROLL_CLOSE_OLD", "REVERSE_CLOSE"])
def test_retry_waits_for_receipt_and_in_session_callback(native, role):
    leg = make_leg(native)
    leg.stream, leg.previous_quote, leg.flat_at = deque(), None, None
    leg.witness = NS(side=-1, quantity=lambda: 1)
    leg.pending = None
    leg.exit = dict(role=role, intent_created_at=(END - 3 * MIN).isoformat(), orders=[])

    def drive(at, end):
        leg.drive(
            NS(end=at, close=D(23695), session=NS(end=end)),
            True,
            role == "ROLL_CLOSE_OLD",
        )

    queue = leg.manager.parent.queue
    drive(END - MIN, END + 4 * MIN)
    assert len(queue) == 1  # unchanged first submission
    queue.clear()
    leg.exit["orders"].append(dict(candidate_bar_end=END.isoformat(), filled=0))
    drive(END, END + 4 * MIN)
    assert not queue
    drive(END + MIN, END + 4 * MIN)
    assert queue[0][3].end + MIN == END + 2 * MIN
    assert leg.exit["ready_after"] == (END + timedelta(seconds=2)).isoformat()
    queue.clear()
    leg.exit["orders"].append(
        dict(candidate_bar_end=(END + 2 * MIN).isoformat(), filled=0)
    )
    drive(END + 2 * MIN, END + 3 * MIN)
    drive(END + 3 * MIN, END + 3 * MIN)
    assert not queue
    drive(END + 20 * MIN, END + 30 * MIN)
    assert queue[0][3].end + MIN == END + 21 * MIN
    leg.pending = {}
    attempt = leg.exit
    if role == "ROLL_CLOSE_OLD":
        with pytest.raises(BacktestError, match="HTDY_EXIT_UNRESOLVED"):
            leg.expire_failed_exit()
    else:
        leg.expire_failed_exit()
        assert leg.pending is leg.exit is None and attempt["reason"] == "EXIT_UNFILLED"
    assert leg.witness.quantity() == 1
