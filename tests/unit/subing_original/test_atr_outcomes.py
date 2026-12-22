"""Synthetic path checks for the diagnostic only. No engine fills are generated."""
from datetime import datetime, timedelta
from decimal import Decimal as D
import json
from pathlib import Path
from types import SimpleNamespace as Record

import pytest

from app.backtest_center.plus_inputs import MINUTE, Session
from scripts.research.subing_atr_outcomes import diagnose


def example(sign=1):
    start = datetime.fromisoformat("2022-01-07T09:00:00+08:00")
    day = start.date()
    session = Session(day, start, start + 7 * MINUTE)
    key = "JM2205"
    direction = "LONG" if sign > 0 else "SHORT"
    minutes = {end: Record(end=end, session=session, volume=50, open=D(100), close=D(100))
               for end in session.minute_ends()}
    # Only #2 and #3 are strictly between entry @1 and first exit @4.
    for i, close in enumerate((5, D("0.5"), 0, 8, 10, 11, 20), 1):
        minutes[start + i * MINUTE].close = D(100) + sign * close
    packet = Record(paths=[Path(key + ".h5")], minutes=minutes, sessions=[session],
                    days={day: Record(limit_up=D(200), limit_down=D(20))})
    costs = Record(contract=key, rows_sha256="terms",
                   rows={day: dict(commission_type="by_money", close_commission_today="0.0001")})
    specs = [(Record(contract=key, product="jm", commission_multiplier=1), packet, costs)]

    def fill(i, role, move):
        opening = role == "OPEN"
        side = sign if opening else -sign
        stamp = start + i * MINUTE
        price = D(100) + sign * move
        minutes[stamp + MINUTE].open = price - side * D("0.5")
        return dict(native_trade_id=str(i), modeled_fill_at=stamp.isoformat(), native_order_at=stamp.isoformat(),
                    native_fill_at=(stamp + MINUTE).isoformat(), trading_day=day.isoformat(),
                    signal_bar_end=(stamp - MINUTE).isoformat(),
                    signal_available_at=(stamp - MINUTE + timedelta(seconds=2)).isoformat(),
                    price=str(price), quantity=2 if opening else 1, fee="2" if opening else "1",
                    direction=direction, contract=key, side="BUY" if side == 1 else "SELL",
                    role=role, position_effect="OPEN" if opening else "CLOSE_TODAY")

    opening, partial, final = fill(1, "OPEN", 0), fill(4, "REDUCE", 1), fill(6, "CLEAR", -3)
    trades = [dict(native_entry_id="1", native_exit_id=close["native_trade_id"],
                   contract=key, direction=direction, quantity=1, status="CLOSED",
                   entry_price="100", exit_price=close["price"], fees="2", net_pnl=net,
                   entry_at=opening["modeled_fill_at"], exit_at=close["modeled_fill_at"])
              for close, net in ((final, "-182"), (partial, "58"))]
    report = dict(initial_position="FLAT", terminal_position=None, evaluation_initial_equity="1000000",
                  money_policy=dict(slippage_ticks=1), native_fills=[opening, partial, final],
                  dated_cost_profiles={key: dict(cost_rows_sha256="terms")})
    return dict(trades=trades, equity=[dict(equity="999876")], report=report,
                summary=dict(metrics=dict(trade_count=dict(value=1)))), specs


@pytest.mark.parametrize("sign,side", [(1, "LONG"), (-1, "SHORT")])
def test_partial_profit_can_end_in_loss_and_marks_stop_strictly_before_first_exit(sign, side):
    result, specs = example(sign)
    out = diagnose("holdout", 1, result, specs)
    assert json.loads(json.dumps(out)) == out
    row, = out["rows"]
    assert row["marks"] == 2 and D(row["best_gross"]) == 60 and D(row["best_cost"]) < 0
    s = out["summary"]
    assert s == out["directions"][side]
    assert s["closed"] == s["losses_after_gross"] == s["losses_after_winning_reduction"] == 1
    assert s["wins"] == s["cost_favorable"] == 0
    assert D(s["net"]) == D(s["net_ex_top3"]) == -124


def test_no_traded_closes_are_unknown():
    result, specs = example()
    minutes = list(specs[0][1].minutes.values())
    minutes[1].close = 99
    minutes[2].close = 120
    minutes[2].volume = 0
    row, = diagnose("holdout", 1, result, specs)["rows"]
    assert row["marks"] == 1 and row["gross_favorable"] is False
    # An opening minute must itself be tradable. An immediate exit has no intervening close.
    result["report"]["native_fills"][1]["modeled_fill_at"] = minutes[1].end.isoformat()
    partial = result["report"]["native_fills"][1]
    partial.update(native_order_at=partial["modeled_fill_at"], native_fill_at=minutes[2].end.isoformat(),
                   signal_bar_end=minutes[0].end.isoformat(),
                   signal_available_at=(minutes[0].end + timedelta(seconds=2)).isoformat())
    result["trades"][1]["exit_at"] = partial["modeled_fill_at"]
    minutes[2].open, minutes[2].volume = D("101.5"), 1
    row, = diagnose("holdout", 1, result, specs)["rows"]
    assert row["marks"] == 0 and row["gross_favorable"] is None


@pytest.mark.parametrize("fault", ["missing_minute", "contract", "duplicate", "bad_cost", "clock", "equity"])
def test_mismatched_evidence_is_rejected(fault):
    result, specs = example()
    if fault == "missing_minute":
        minutes = specs[0][1].minutes
        del minutes[list(minutes)[2]]
    elif fault == "contract":
        result["trades"][0]["contract"] = "JM2209"
    elif fault == "duplicate":
        result["trades"].append(result["trades"][0])
    elif fault == "bad_cost":
        specs[0][2].rows_sha256 = "changed"
    elif fault == "clock":
        fill = result["report"]["native_fills"][0]
        fill["native_fill_at"] = fill["modeled_fill_at"]
    else:
        result["equity"][0]["equity"] = "1000000"
    with pytest.raises(ValueError, match="ATR_OUTCOME_"):
        diagnose("holdout", 1, result, specs)
