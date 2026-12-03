from datetime import date, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest

from app.backtest_center.errors import BacktestError
from app.backtest_center.native_plus import NativeRun
from app.backtest_center.rollover_native import NativeRollover
from guiyi_quant.newow.product_contracts import ActionKind


def _engine():
    day = date(2026, 5, 18)
    opening = datetime.fromisoformat("2026-05-15T21:00:00+08:00")
    run = object.__new__(NativeRollover)
    run.active = 0
    run.legs = [
        SimpleNamespace(index=index, contract=contract, pending=None,
                        witness=SimpleNamespace(cash_basis=Decimal(cash)))
        for index, contract, cash in ((0, "FU2606", "99800.09"), (1, "FU2609", "100000"), (2, "FU2606", "100000"))
    ]
    run.rollovers = [{"new_entry": None, "switch_at": opening.isoformat()},
                     {"new_entry": None, "switch_at": (opening + timedelta(days=1)).isoformat()}]
    run.days = {day: run.legs[1]}
    run.positions = dict
    return run, day, opening


def test_new_leg_needs_confirmed_old_flat_then_strictly_later_build(monkeypatch):
    sent = []
    monkeypatch.setattr(NativeRun, "submit", lambda leg, action, payload, opening, attempt: sent.append(attempt))
    run, day, switch = _engine()
    old, new, _ = run.legs
    close_at = switch + timedelta(minutes=2)
    payload = SimpleNamespace(bar=SimpleNamespace(bar=SimpleNamespace(trading_day=day)), available_at=close_at)
    attempt = {}
    run.submit_leg(old, ActionKind.BUILD, payload, close_at, attempt)
    assert attempt["reason"] == "ROLLOVER_OLD_CONTRACT_REVOKED"
    attempt = {}
    run.submit_leg(new, ActionKind.BUILD, payload, close_at, attempt)
    assert attempt["reason"] == "ROLLOVER_WAITING_FOR_OLD_CLOSE"
    run._release_roll(new, close_at, close={"native_fill_at": close_at.isoformat()})
    attempt = {}
    run.submit_leg(new, ActionKind.BUILD, payload, close_at + timedelta(minutes=1), attempt)
    assert attempt["reason"] == "ROLLOVER_WAITING_FOR_FRESH_BUILD"
    assert not sent

    payload.available_at += timedelta(seconds=2)
    run.positions = lambda: {old.contract: 1}
    with pytest.raises(BacktestError, match="ROLLOVER_ORDER_POSITION_MISMATCH"):
        run.submit_leg(new, ActionKind.BUILD, payload, close_at + timedelta(minutes=1), {})
    run.positions = dict
    run.submit_leg(new, ActionKind.BUILD, payload, close_at + timedelta(minutes=1), {})
    assert [attempt["role"] for attempt in sent] == ["ROLL_OPEN_NEW"]


def test_flat_handoffs_keep_single_account_cash_when_a_physical_contract_reappears():
    run, _, switch = _engine()
    old, new, third = run.legs
    run._release_roll(new, switch)
    assert new.witness.cash_basis == old.witness.cash_basis == Decimal("99800.09")
    assert run.rollovers[0]["old_close"] is None
    new.witness.cash_basis += Decimal("102.53")
    run._release_roll(third, switch + timedelta(days=1))
    assert third.contract == old.contract
    assert run.active == 2 and third.witness.cash_basis == Decimal("99902.62")


@pytest.mark.parametrize("eligible", [False, True])
def test_handoff_drains_prior_signal_before_moving_account_clock(eligible):
    run, _, switch = _engine()
    successor = run.legs[1]
    raw = SimpleNamespace(observation_eligible=eligible)
    successor.pending = SimpleNamespace(bar=SimpleNamespace(bar=raw), available_at=switch - timedelta(seconds=1))
    successor.account_as_of = switch - timedelta(days=1)
    warmup_clock = successor.account_as_of
    consumed = []

    def drain(at, *, trading):
        consumed.append((at, trading, successor.account_as_of))
        successor.pending = None

    successor.advance = drain
    run._release_roll(successor, switch)
    assert consumed == [(switch, eligible, warmup_clock)]
    assert successor.account_as_of == switch and successor.pending is None
