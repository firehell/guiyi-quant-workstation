from datetime import datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace

import pytest

from app.backtest_center.subing_jm_native import DecisionState, SubingLeg
from app.backtest_center.native_plus import AVAILABILITY


@pytest.mark.parametrize('name', ['_minute_batch', '_try_open', '_try_close', '_fill_open', '_append_fill'])
def test_no_local_matching(name):
    with pytest.raises(RuntimeError, match='NATIVE_RECEIPTS_REQUIRED'):
        getattr(object.__new__(DecisionState), name)(None, None)


@pytest.mark.parametrize("bounds,terminal,expected", [
    ((5, 10, None), None, "DATED_ORDER_QUANTITY_LIMIT"),
    ((1, 10, 5), None, "DATED_ORDER_QUANTITY_LIMIT"),
    ((1, 10, 6), None, "NATIVE_ORDER_REJECTED"),
    ((1, 10, 6), "REJECTED", "NATIVE_ORDER_REJECTED"),
    ((1, 10, 6), "CANCELLED", "NATIVE_UNFILLED"),
])
def test_next_minute_preserves_open_admission_outcome(monkeypatch, tmp_path, bounds, terminal, expected):
    from contextlib import nullcontext
    import sys

    from app.backtest_center.plus_costs import DatedCosts
    from app.backtest_center.plus_inputs import SHANGHAI

    at = datetime(2025, 1, 6, 10, 15, tzinfo=SHANGHAI)
    request = SimpleNamespace(decision_id="entry", quantity=4, side="LONG")
    leg = object.__new__(SubingLeg)
    leg.contract, leg.orders, leg.attempts, leg.pending = "JM2505", {}, [], None
    leg.witness = SimpleNamespace(quantity=lambda: 0)
    leg.fills = [dict(trading_day=str(at.date()), position_effect="OPEN", quantity=2)]
    leg.costs = DatedCosts(tmp_path, "", "", {}, {}, leg.contract, "", (), {}, quantity_limits={at.date(): bounds})
    leg.board = SimpleNamespace(freeze=lambda *args: nullcontext())
    cancellations, calls = [], []
    book = SimpleNamespace(pending_opens={leg.contract: request}, positions={}, day=at.date())
    manager = SimpleNamespace(cancel=cancellations.append)
    policy = SimpleNamespace(book=book, managers={leg.contract: manager})
    leg.manager = SimpleNamespace(identity="test", policy=policy, positions=lambda: {}, schedule={}, changed_at=None)

    def submit(contract, quantity):
        calls.append(quantity)
        if terminal:
            return SimpleNamespace(order_id=7, datetime=at, order_book_id=contract, frozen_price=1295.0)

    monkeypatch.setitem(sys.modules, "rqalpha", SimpleNamespace(api=SimpleNamespace(buy_open=submit)))
    leg.queue(at - timedelta(minutes=1), Decimal("1295"), "OPEN", request)
    session = SimpleNamespace(end=at + timedelta(hours=1), day=at.date())
    leg.drive(SimpleNamespace(end=at, session=session), True, False)
    assert leg.pending.get("submitted", False) is bool(terminal)
    if terminal:
        # The engine reports final status on the next bar in SignedLeg.verify_bar.
        leg.pending["orders"][-1]["status"] = terminal
    assert calls == ([] if expected == "DATED_ORDER_QUANTITY_LIMIT" else [4])
    # The following minute expires the pending open before the rollover branch.
    leg.drive(SimpleNamespace(end=at + timedelta(minutes=1), session=session), True, True)
    assert leg.pending is None and not book.pending_opens
    assert [event.reason for event in cancellations] == [expected]
    assert leg.attempts[0]["reason"] == expected


def test_unavailable_intent_waits_and_keeps_its_reference_across_break():
    leg = object.__new__(SubingLeg)
    at = datetime(2025, 1, 6, 2, 15, tzinfo=timezone.utc)
    request = SimpleNamespace(decision_id='entry', side='SHORT', quantity=4)
    book = SimpleNamespace(pending_opens={'JM2505': request}, positions={}, day=at.date())
    leg.contract, leg.attempts, leg.pending = 'JM2505', [], None
    leg.manager = SimpleNamespace(identity='test', policy=SimpleNamespace(book=book),
                                  schedule={}, changed_at=None)
    leg.queue(at, Decimal('1295'), 'OPEN', request, at.isoformat())
    seen = []
    leg.submit_native = lambda m, a, *args: seen.append((m.end, a['order_reference_price'], *args))
    session = SimpleNamespace(end=at + timedelta(hours=1), day=at.date())
    leg.drive(SimpleNamespace(end=at, session=session), True, False)
    assert not seen
    assert datetime.fromisoformat(leg.pending['signal_available_at']) == at + AVAILABILITY
    later = at + timedelta(minutes=16)
    leg.drive(SimpleNamespace(end=later, session=session), True, False)
    assert seen == [(later, '1295', 4, 'SHORT', 'OPEN')]


@pytest.mark.parametrize("side,effect,method,kwargs", [
    ("LONG", "OPEN", "buy_open", {}),
    ("SHORT", "OPEN", "sell_open", {}),
    ("SHORT", "CLOSE", "buy_close", {"close_today": False}),
    ("LONG", "CLOSE_TODAY", "sell_close", {"close_today": True}),
])
def test_signed_submission_preserves_volume_budget_and_next_minute(monkeypatch, side, effect, method, kwargs):
    from contextlib import nullcontext
    import sys

    from app.backtest_center.plus_inputs import SHANGHAI

    at = datetime(2025, 1, 6, 10, 15, tzinfo=SHANGHAI)
    leg = object.__new__(SubingLeg)
    leg.contract, leg.orders = "JM2505", {}
    leg.fills = [dict(trading_day="2025-01-06", position_effect="OPEN", quantity=2),
                 dict(trading_day="2025-01-06", position_effect="CLOSE", quantity=1)]
    leg.manager = SimpleNamespace(positions=lambda: {})
    leg.board = SimpleNamespace(freeze=lambda contract, price: nullcontext())
    leg.costs = SimpleNamespace(order_quantity_admitted=lambda day, qty, opening, opened_today:
                                day == at.date() and opened_today == 2 and opening == (effect == "OPEN") and qty == 3)
    calls = []

    def submit(contract, quantity, **options):
        calls.append((contract, quantity, options))
        return SimpleNamespace(order_id=7, datetime=at, order_book_id=contract, frozen_price=1295.0)

    api = SimpleNamespace(**{method: submit})
    monkeypatch.setitem(sys.modules, "rqalpha", SimpleNamespace(api=api))
    minute = SimpleNamespace(end=at, session=SimpleNamespace(day=at.date()))
    rejected = dict(orders=[], order_reference_price="1295")
    leg.submit_native(minute, rejected, 4, side, effect)
    assert rejected["reason"] == "DATED_ORDER_QUANTITY_LIMIT" and not calls and not rejected["orders"]
    attempt = dict(orders=[], order_reference_price="1295")
    leg.submit_native(minute, attempt, 3, side, effect)
    assert calls == [(leg.contract, 3, kwargs)]
    child = attempt["orders"][0]
    assert leg.orders[7][1] is child and child["sleeve"] == "anchor"
    assert child["candidate_open_at"] == at.isoformat()
    assert child["candidate_bar_end"] == (at + timedelta(minutes=1)).isoformat()
