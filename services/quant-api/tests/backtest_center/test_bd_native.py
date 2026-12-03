from datetime import date, datetime, timedelta
from decimal import Decimal, localcontext
from types import SimpleNamespace

import pytest

from app.backtest_center.bd_account import BDWitness, fee_per_lot
from app.backtest_center.bd_native import BDRun
from app.backtest_center.errors import BacktestError
from app.backtest_center.plus_inputs import SHANGHAI, Minute, Session
from app.backtest_center.plus_reconcile import MONEY_CONTEXT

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
    w = BDWitness(D(100000), "I2605", 100)
    w.open(fill("c", 3, 760), day, D(12), D(760), "core", -1)
    w.open(fill("t", 1, 750), after, D(4), D(750), "tactical", -1)
    rates = {
        "OPEN": D(4),
        "CLOSE": D(2),
        "CLOSE_TODAY": D(7),
        "margin": D(".10"),
        "short_margin": D(".12"),
        "scheme": "BY_VOLUME",
    }
    a = w.strategy_account(after, D(740), rates, D(1))
    assert a.equity == 106984
    assert a.core_net_profit == 5982
    assert a.trade_net_profit == 6971
    assert a.trade_start_equity == 100000
    assert a.short_margin_per_lot == 8880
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
    w = BDWitness(D(10000), "RB2605", 10)
    w.open(fill("a", 2, 100), day, D(2), D(100), "core", 1)
    w.open(fill("b", 2, 102), day, D(2), D(102), "core", 1)
    w.close(fill("x", 3, 110, "CLOSE_TODAY"), day, D(6), D(110), "core")
    assert [(r["native_entry_id"], r["quantity"], r["fees"], r["net_pnl"]) for r in w.trades] == [
        ("a", 2, "6.00000000", "194.00000000"),
        ("b", 1, "3.00000000", "77.00000000"),
    ]
    assert w.quantity() == 1 and w.equity(D(110)) == 10350
    w.close(fill("y", 1, 109, "CLOSE_TODAY"), day, D(2), D(109), "core")
    assert w.quantity() == 0 and w.side == 0 and w.start_equity is None
    assert len({r["trade_id"] for r in w.trades}) == 3
    assert sum(D(r["net_pnl"]) for r in w.trades) == w.equity(D(109)) - 10000


def test_research_session_tail_completes_without_leaking_into_next_session():
    day = date(2026, 1, 9)
    start = datetime(2026, 1, 9, 9, 0, tzinfo=SHANGHAI)
    session = Session(day, start, start + timedelta(minutes=75))
    minutes = {
        end: Minute(end, session, D(100), D(101), D(99), D(100), 10, D(1000), 6) for end in session.minute_ends()
    }
    packet = SimpleNamespace(minutes=minutes, days={day: None}, sessions=[session])
    config = SimpleNamespace(contract="I2605", initial_capital=D(100000), start=day)
    run = BDRun(packet, config, "run", None, None)
    stamps = []

    def capture(rows):
        stamps.append((rows[0].end, rows[-1].end, len(rows)))

    run.completed = lambda: capture(run.rows)
    run.env = SimpleNamespace(calendar_dt=start, trading_dt=start)
    for stamp in minutes:
        run.env.calendar_dt = stamp
        bar = SimpleNamespace(datetime=stamp, open=100, high=101, low=99, close=100, volume=10)
        run.handle_bar(None, {"I2605": bar})
    assert [qty for *_, qty in stamps] == [30, 30, 15]
    assert stamps[-1][1] == session.end and not run.rows


def test_by_money_fees_use_tick_price_and_contract_multiplier():
    with localcontext(MONEY_CONTEXT):
        assert fee_per_lot({"OPEN": D(".0001"), "scheme": "BY_MONEY"}, "OPEN", D("778.5"), 100, D("1.2")) == D("9.342")


def test_strictly_later_candidate_and_cross_session_expiry():
    from guiyi_quant.bd_strategy import BDDecision

    start = datetime(2026, 1, 9, 9, tzinfo=SHANGHAI)
    session = Session(start.date(), start, start + timedelta(minutes=75))
    minutes = {
        end: Minute(end, session, D(100), D(101), D(99), D(100), 10, D(1000), 6) for end in session.minute_ends()
    }
    packet = SimpleNamespace(minutes=minutes, days={start.date(): None}, sessions=[session])
    config = SimpleNamespace(
        contract="RB2605",
        initial_capital=D(100000),
        start=start.date(),
        execution_delay_minutes=0,
        commission_multiplier=D(1),
    )
    run = BDRun(packet, config, "fixed", None, None)
    run.witness = BDWitness(D(100000), config.contract, 10)
    run.rates = {start.date(): {"scheme": "BY_VOLUME", "OPEN": D(2), "margin": D(".1"), "short_margin": D(".15")}}
    run.strategy = SimpleNamespace(on_bar=lambda *_: BDDecision(1, 2, 0, "CROSS_LOWER"))
    run.warmup_bars = 40
    run.rows = list(minutes.values())[:30]
    run.completed()
    opening, attempt, *_ = run.awaiting
    assert datetime.fromisoformat(attempt["signal_confirmed_at"]) == start + timedelta(minutes=30, seconds=2)
    assert opening == start + timedelta(minutes=31)
    run.awaiting = None
    run.rows = list(minutes.values())[-15:]
    run.completed()
    assert run.actions[-1]["reason"] == "NO_SAME_SESSION_CANDIDATE" and run.awaiting is None


def test_candidate_open_gap_respects_first_sleeve_half_of_total_budget():
    start = datetime(2026, 1, 9, 9, tzinfo=SHANGHAI)
    day, end = start.date(), start + timedelta(minutes=1)
    session = Session(day, start, end)
    minute = Minute(end, session, D(120), D(120), D(120), D(120), 100, D(12000), 0)
    packet = SimpleNamespace(
        minutes={end: minute}, days={day: SimpleNamespace(limit_down=D(60), limit_up=D(130))}, sessions=[session]
    )
    config = SimpleNamespace(
        contract="RB2605", initial_capital=D(10000), start=day, commission_multiplier=D(1), slippage_ticks=0
    )
    run = BDRun(packet, config, "budget", None, None)
    run.multiplier, run.tick = 10, D(1)
    run.witness = BDWitness(config.initial_capital, config.contract, run.multiplier)
    run.rates = {day: {"scheme": "BY_VOLUME", "margin": D(".1"), "short_margin": D(".1"), "OPEN": D(0)}}
    canceled = []
    run.env = SimpleNamespace(calendar_dt=end, broker=SimpleNamespace(cancel_order=canceled.append))
    child = {
        "candidate_bar_end": end.isoformat(),
        "side": "BUY",
        "direction": "LONG",
        "sleeve": "core",
        "position_effect": "OPEN",
        "quantity": 10,
    }
    order = SimpleNamespace(is_final=lambda: False)
    run.orders["o"] = order, child, {}
    run.guard(None)
    assert canceled == [order] and child["candidate_guard"] == "BD_CORE_HALF_BUDGET_AT_OPEN"
    assert 10 * D(120) * 10 * D(".1") < config.initial_capital * D(".2")
