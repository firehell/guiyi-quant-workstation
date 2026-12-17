from datetime import datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace as NS

import pytest

from app.backtest_center.bd_account import BDWitness
from app.backtest_center.bd_luyao_native import AnchorBaseline, FusionLeg, FusionRun, select_run
from app.backtest_center.errors import BacktestError
from app.backtest_center.store import verify_fusion_messages
from guiyi_quant.bd_strategy import BDDecision

NOW = datetime.fromisoformat("2026-03-06T21:30:00+08:00")
STEP = timedelta(minutes=1)


def test_order_message_ceiling_groups_friday_night_and_monday_and_accounts_for_both_sleeves():
    sessions = {"2026-03-09": [["2026-03-06T13:00:00Z", "2026-03-06T15:00:00Z"],
                               ["2026-03-09T01:00:00Z", "2026-03-09T02:15:00Z"]]}
    orders = [{"candidate_open_at": NOW.isoformat()}] * 200 + [
        {"candidate_open_at": "2026-03-09T09:01:00+08:00"}] * 317
    report = {"attempts": [{"contract": "JM2605", "orders": orders}]}
    assert verify_fusion_messages(report, sessions) == 1034
    orders.append(orders[0])
    with pytest.raises(BacktestError, match="ORDER_REPORT_FEE"):
        verify_fusion_messages(report, sessions)
    orders[-1] = {"candidate_open_at": "2026-03-09T10:15:00+08:00"}
    with pytest.raises(BacktestError, match="ORDER_CLOCK"):
        verify_fusion_messages(report, sessions)


def test_study_is_not_an_ordinary_selection():
    snapshot = {}
    assert select_run(snapshot, None, NS(sample_type="historical")) is FusionRun
    assert (snapshot["fusion_stage"], snapshot["direction"]) == ("F", "BOTH")
    study = dict(stage="B", direction="BOTH")
    with pytest.raises(BacktestError, match="PROFILE_INVALID"):
        select_run({}, study, NS(sample_type="historical"))
    assert select_run({}, study, NS(sample_type="experiment")) is AnchorBaseline
    with pytest.raises(BacktestError, match="PROFILE_INVALID"):
        select_run({}, dict(stage="C", direction="LONG"), NS(sample_type="experiment"))


def test_exit_waits_until_available_then_closes_sleeves_by_actual_trading_day():
    leg = object.__new__(FusionLeg)
    day = NOW.date() + timedelta(days=3)
    leg.witness = BDWitness(Decimal(1_000_000), "JM2605", 60)
    for sleeve, opening, qty in (("core", NOW.date(), 4), ("tactical", day, 2)):
        leg.witness.open({"quantity": qty}, opening, Decimal(3), Decimal(1000), sleeve, -1)
    leg.strategy = NS(submission_snapshot=lambda: None)
    sent = []
    leg.submit_native = lambda minute, attempt, qty, side, effect, *, sleeve: sent.append((qty, side, effect, sleeve))
    leg.pending = ({"signal_available_at": (NOW + timedelta(seconds=2)).isoformat()},
                   BDDecision(0, 0, 0, "STRUCTURE_STOP"))
    minute = NS(end=NOW, session=NS(day=day, end=NOW + 15 * STEP))
    leg.dispatch(minute)
    assert not sent
    minute.end += STEP
    leg.dispatch(minute)
    assert sent == [(2, "SHORT", "CLOSE_TODAY", "tactical"), (4, "SHORT", "CLOSE", "core")]
    assert leg.pending and leg.witness.quantity() == 6
    # A real partial fill changes the quantity of the retry, submitting an order does not.
    leg.witness.lots[0].entry.update(native_trade_id="1", signal_id="entry", modeled_fill_at=NOW.isoformat())
    leg.witness.close(dict(quantity=1, position_effect="CLOSE", native_trade_id="2", signal_id="exit",
                           modeled_fill_at=minute.end.isoformat()), day, Decimal(1), Decimal(1005), "core")
    minute.end += STEP
    leg.dispatch(minute)
    assert sent[-1] == (3, "SHORT", "CLOSE", "core")


def test_no_new_protection_from_zero_volume_and_pending_exit_keeps_priority():
    leg = object.__new__(FusionLeg)
    leg.completed, leg.orders, leg.pending = {}, {}, None
    leg.witness = NS(quantity=lambda: 1)
    leg.account_at = lambda *_: NS(side=1)
    leg.strategy = NS(on_minute=lambda *_: pytest.fail("carried price cannot create a stop"))
    leg.drive(NS(end=NOW, session=NS(day=NOW.date()), close=Decimal(10), volume=0), True, False)
    assert leg.pending is None
