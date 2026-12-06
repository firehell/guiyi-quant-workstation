from datetime import datetime
from types import SimpleNamespace

import pytest

from app.backtest_center import ao_delivery, native_plus
from app.backtest_center.errors import BacktestError
from app.backtest_center.plus_inputs import MINUTE, Session
from app.backtest_center.rollover_native import NativeRollover
from guiyi_quant.newow.product_contracts import ActionKind


def clock(hour: int, minute: int) -> datetime:
    return datetime.fromisoformat(f"2025-01-27T{hour:02d}:{minute:02d}:00+08:00")


def test_ao2502_open_cutoff_and_delivery_multiples():
    contract, day = ao_delivery.CONTRACT, ao_delivery.ADJUSTMENT_DAY
    assert not ao_delivery.opening_prohibited(contract, day, clock(11, 29))
    assert ao_delivery.opening_prohibited(contract, day, clock(13, 30))
    assert not ao_delivery.opening_prohibited("AO2505", day, clock(13, 30))
    assert ao_delivery.adjustment_required(contract, day, 1)
    assert not ao_delivery.adjustment_required(contract, day, 15)
    assert ao_delivery.order_quantity_valid(contract, day, 1)
    assert not ao_delivery.order_quantity_valid(contract, ao_delivery.DELIVERY_MONTH_FIRST_DAY, 16)
    assert ao_delivery.order_quantity_valid(contract, ao_delivery.DELIVERY_MONTH_FIRST_DAY, 15)


def test_delivery_clear_requires_confirmed_same_session_reference_and_candidate(monkeypatch):
    at = clock(13, 32)
    session = Session(ao_delivery.ADJUSTMENT_DAY, clock(13, 30), clock(15, 0))
    reference = SimpleNamespace(end=at - MINUTE, session=session)
    candle = SimpleNamespace(end=at, session=session)
    candidate = SimpleNamespace(end=at + MINUTE, session=session)
    payload = SimpleNamespace(available_at=reference.end + native_plus.AVAILABILITY)
    orders = []
    monkeypatch.setattr(native_plus, "_bar_input", lambda rows, *_: payload if rows == [reference] else None)
    run = SimpleNamespace(
        contract=ao_delivery.CONTRACT, config=None, owner="owner", execution_identity="run",
        witness=SimpleNamespace(open_fill={"quantity": 1}), outstanding=None, awaiting_submission=None,
        packet=SimpleNamespace(minutes={reference.end: reference, at: candle}, dataset_revision="data"),
        attempts=[], submit=lambda *args: orders.append(args),
    )
    native_plus.NativeRun.close_for_delivery(run, at, candle)
    assert not orders
    run.packet.minutes[candidate.end] = candidate
    run.awaiting_submission = object()
    native_plus.NativeRun.close_for_delivery(run, at, candle)
    assert not orders
    run.awaiting_submission = None
    native_plus.NativeRun.close_for_delivery(run, at, candle)
    assert orders == [(ActionKind.CLEAR, payload, at, run.attempts[0])]
    attempt = run.attempts[0]
    assert attempt["role"] == ao_delivery.CLOSE_ROLE
    assert datetime.fromisoformat(attempt["signal_bar_end"]) < payload.available_at < at < candidate.end


def test_delivery_clear_keeps_active_rollover_ownership(monkeypatch):
    orders = []
    monkeypatch.setattr(native_plus.NativeRun, "submit", lambda *args: orders.append(args))
    contract, day = ao_delivery.CONTRACT, ao_delivery.ADJUSTMENT_DAY
    leg = SimpleNamespace(contract=contract, index=0, witness=SimpleNamespace(open_fill={"quantity": 1}))
    owner = SimpleNamespace(active=0, days={day: leg}, positions=lambda: {contract: 1})
    payload = SimpleNamespace(bar=SimpleNamespace(bar=SimpleNamespace(trading_day=day)))
    attempt = {"role": ao_delivery.CLOSE_ROLE}
    NativeRollover.submit_leg(owner, leg, ActionKind.CLEAR, payload, clock(13, 32), attempt)
    assert orders[0][-1] == {"role": ao_delivery.CLOSE_ROLE, "positions_before": {contract: 1}}
    assert owner.active == 0


def test_delivery_settlement_stops_when_noncompliant_position_remains():
    run = SimpleNamespace(
        contract=ao_delivery.CONTRACT, ao_dated_orders=True, publication_signals=True,
        awaiting_submission=None, outstanding=None, env=SimpleNamespace(trading_dt=clock(15, 0)),
        witness=SimpleNamespace(open_fill={"quantity": 1}),
    )
    with pytest.raises(BacktestError, match="PLUS_AO_DELIVERY_POSITION_UNADJUSTED"):
        native_plus.NativeRun.settle_signal_clock(run, clock(15, 0))
    run.witness.open_fill = None
    native_plus.NativeRun.settle_signal_clock(run, clock(15, 0))
