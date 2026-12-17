from datetime import date, datetime, timedelta
from decimal import Decimal, localcontext
from types import SimpleNamespace

import pytest

from app.backtest_center.errors import BacktestError
from app.backtest_center.plus_inputs import SHANGHAI, Minute, Session
from app.backtest_center.plus_reconcile import MONEY_CONTEXT
from app.backtest_center.signed_account import SignedWitness, fee_per_lot
from app.backtest_center.signed_futures import SignedLeg, SignedRollover

D = Decimal


def fill(identity, qty, price, effect="OPEN", minute=0):
    at = datetime(2026, 1, 9, 10, minute, tzinfo=SHANGHAI)
    return {
        "native_trade_id": identity,
        "signal_id": "s" + identity,
        "quantity": qty,
        "price": str(price),
        "modeled_fill_at": at.isoformat(),
        "position_effect": effect,
    }


def test_short_sleeves_fees_netting_and_settlement():
    day, after = date(2026, 1, 9), date(2026, 1, 12)
    w = SignedWitness(D(100000), "I2605", 100)
    w.open(fill("c", 3, 760), day, D(12), D(760), "core", -1)
    w.open(fill("t", 1, 750), after, D(4), D(750), "tactical", -1)
    assert w.equity(D(740)) == 106984
    w.close(fill("x", 1, 745, "CLOSE_TODAY"), after, D(7), D(745), "tactical")
    assert w.quantity("tactical") == 0 and w.quantity("core") == 3
    assert w.trades[0]["net_pnl"] == "489.00000000"
    assert w.trades[0]["native_entry_id"] == "t"
    assert w.equity(D(740)) == 106477
    position = SimpleNamespace(
        order_book_id="I2605",
        direction=SimpleNamespace(name="SHORT"),
        quantity=3,
        today_quantity=0,
        old_quantity=3,
        last_price=740.0,
        avg_price=740.0,
        equity=0.0,
    )
    account = SimpleNamespace(
        get_positions=lambda: [position], cash=79837.0, total_value=106477.0, margin=26640.0, frozen_cash=0.0
    )
    snapshot, equity = w.reconcile(account, after, D(740), D(".12"), settled=True)
    assert equity == 106477 and snapshot["native_position"]["quantity"] == 3
    account.cash += 1
    with pytest.raises(BacktestError, match="PLUS_DECIMAL_RECONCILIATION_FAILED"):
        w.reconcile(account, after, D(740), D(".12"), settled=True)


def test_partial_close_splits_fees_and_links_exact_fill_legs():
    day = date(2026, 1, 9)
    w = SignedWitness(D(10000), "RB2605", 10)
    w.open(fill("a", 2, 100), day, D(2), D(100), "core", 1)
    w.open(fill("b", 2, 102), day, D(2), D(102), "core", 1)
    w.close(fill("x", 3, 110, "CLOSE_TODAY"), day, D(6), D(110), "core")
    assert [(r["native_entry_id"], r["quantity"], r["fees"], r["net_pnl"]) for r in w.trades] == [
        ("a", 2, "6.00000000", "194.00000000"),
        ("b", 1, "3.00000000", "77.00000000"),
    ]
    assert w.quantity() == 1 and w.equity(D(110)) == 10350
    w.close(fill("y", 1, 109, "CLOSE_TODAY"), day, D(2), D(109), "core")
    assert w.quantity() == 0 and w.side == 0
    assert len({r["trade_id"] for r in w.trades}) == 3
    assert sum(D(r["net_pnl"]) for r in w.trades) == w.equity(D(109)) - 10000


def test_by_money_fees_use_tick_price_and_contract_multiplier():
    with localcontext(MONEY_CONTEXT):
        assert fee_per_lot({"OPEN": D(".0001"), "scheme": "BY_MONEY"}, "OPEN", D("778.5"), 100, D("1.2")) == D("9.342")


@pytest.mark.parametrize("direction,price,sign", [("LONG", 101, 1), ("SHORT", 99, -1)])
def test_native_fill_binds_side_minute_fee_and_quantity(direction, price, sign):
    leg = SignedLeg()
    leg.contract, leg.tick, leg.multiplier = "I2605", D(1), 100
    leg.witness = SignedWitness(D(100000), leg.contract, leg.multiplier)
    leg.fills, leg.markers = [], []
    leg.config = SimpleNamespace(slippage_ticks=1, commission_multiplier=D(1))
    start = datetime(2026, 1, 9, 9, tzinfo=SHANGHAI)
    day, end = start.date(), start + timedelta(minutes=1)
    session = Session(day, start, end)
    minute = Minute(end, session, D(100), D(101), D(99), D(100), 10, D(1000), 6)
    leg.packet = SimpleNamespace(minutes={end: minute}, days={day: SimpleNamespace(limit_down=D(80), limit_up=D(120))})
    leg.rates = {day: {"scheme": "BY_VOLUME", "OPEN": D(2)}}
    child = dict(direction=direction, side="BUY" if sign > 0 else "SELL", position_effect="OPEN",
                 quantity=2, filled=0, sleeve="main", candidate_bar_end=end.isoformat(),
                 candidate_open_at=start.isoformat(), native_order_at=start.isoformat())
    attempt = dict(signal_id="entry", trading_day=day.isoformat())
    leg.orders = {1: (SimpleNamespace(order_id=1), child, attempt)}
    trade = SimpleNamespace(order_id=1, order_book_id=leg.contract, exec_id=2, datetime=start,
                            trading_datetime=end, side=SimpleNamespace(name=child["side"]),
                            position_direction=SimpleNamespace(name=direction),
                            position_effect=SimpleNamespace(name="OPEN"), close_today_amount=0,
                            last_quantity=2, last_price=float(price), transaction_cost=4., commission=4., tax=0.)
    event = SimpleNamespace(trade=trade)
    with pytest.raises(BacktestError, match="PLUS_NATIVE_TRADE_IDENTITY_OR_TIME_MISMATCH"):
        leg.record_native_fill(event)
    assert not leg.fills and not leg.witness.quantity()
    trade.datetime = end
    row = leg.record_native_fill(event)
    assert row["native_trade_id"] == "2" and D(row["price"]) == price
    assert leg.witness.side == sign and leg.witness.quantity() == child["filled"] == 2
    assert leg.witness.equity(D(price)) == 99996
    with pytest.raises(BacktestError, match="PLUS_NATIVE_TRADE_IDENTITY_OR_TIME_MISMATCH"):
        leg.record_native_fill(event)


def test_rollover_requires_flat_old_contract_and_transfers_only_realized_cash():
    run = object.__new__(SignedRollover)
    run.positions = lambda: {}
    run.active, run.rollovers = 0, [{}]
    old = SignedWitness(D(10000), "RB2601", 10)
    new = SignedWitness(D(10000), "RB2605", 10)
    run.legs = [SimpleNamespace(witness=old, pending="old"), SimpleNamespace(witness=new)]
    at = datetime(2025, 12, 8, 9, tzinfo=SHANGHAI)
    old.open(fill("s", 1, 100), at.date(), D(2), D(100), "main", -1)
    with pytest.raises(BacktestError, match="ROLLOVER_HANDOFF_INVALID"):
        run.handoff(at)
    assert run.active == 0 and new.realized_cash == 10000
    old.close(fill("b", 1, 95, "CLOSE_TODAY"), at.date(), D(3), D(95), "main")
    run.handoff(at)
    assert run.active == 1 and run.legs[0].pending is None
    assert new.realized_cash == 10045 and not new.lots and not new.trades
