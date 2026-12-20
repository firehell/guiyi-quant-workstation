"""Boundary cases for period research's common physical execution clock."""

from datetime import datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest

from newow_period_native import PeriodLeg


END = datetime.fromisoformat("2025-01-02T10:00:00+08:00")
MINUTE = timedelta(minutes=1)
KNOWN = END + timedelta(seconds=2)


def observe_action(action, minutes_to_close):
    leg = object.__new__(PeriodLeg)
    leg.index, leg.contract = 0, "JM2505"
    leg.manager = SimpleNamespace(run_id="timing", strategy=SimpleNamespace(strategy_id="newow_main_rise"))
    leg.witness = SimpleNamespace(quantity=lambda: int(action == "CLEAR"))
    session = SimpleNamespace(end=END + minutes_to_close * MINUTE)
    leg.packet = SimpleNamespace(minutes={END + i * MINUTE: SimpleNamespace(session=session) for i in range(3)})
    leg.exit = leg.pending = None
    leg.previous_quote = (KNOWN, Decimal(100))
    leg.attempts, leg.orders = [], {}
    orders = []
    leg.submit = lambda minute, attempt, opening: orders.append((minute.end, attempt, opening))
    signal = SimpleNamespace(bar=SimpleNamespace(end=END, known=KNOWN), atr=Decimal(2))

    def advance(at, active):
        if at == END + MINUTE and active:
            leg.accept_action(signal, action, at)

    leg.advance_signals = advance
    for i in (1, 2):
        minute = SimpleNamespace(end=END + i * MINUTE, session=session, close=Decimal(100))
        leg.drive(minute, active=True, rolling=False)
    return leg, orders


@pytest.mark.parametrize("action", ["BUILD", "CLEAR"])
def test_order_waits_for_callback_strictly_after_intent(action):
    leg, orders = observe_action(action, minutes_to_close=15)
    [(submitted, attempt, opening)] = orders
    assert attempt["signal_available_at"] == KNOWN.isoformat()
    assert attempt["intent_created_at"] == attempt["ready_after"] == (END + MINUTE).isoformat()
    assert submitted == END + 2 * MINUTE
    assert opening == (action == "BUILD")
    assert len(leg.attempts) == 1


def test_signal_session_must_contain_open_order_and_matching_minute():
    leg, orders = observe_action("BUILD", minutes_to_close=2)
    assert not orders and leg.pending is None
    assert leg.attempts[0]["reason"] == "NO_ELIGIBLE_SAME_SESSION_OPEN"


def test_exit_obligation_survives_last_callback_of_session():
    leg, orders = observe_action("CLEAR", minutes_to_close=2)
    assert not orders and leg.exit is leg.attempts[0]
    first = datetime.fromisoformat("2025-01-02T10:31:00+08:00")
    minute = SimpleNamespace(end=first, session=SimpleNamespace(end=first + 10 * MINUTE), close=Decimal(100))
    leg.drive(minute, active=True, rolling=False)
    assert orders == [(first, leg.exit, False)]
