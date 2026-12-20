from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal as D

import pytest

from guiyi_quant.paper import FeeSchedule
from guiyi_quant.subing_inputs import ExecutionBar, ExecutionFacts, StrategyBar
from guiyi_quant.subing_original.account import (
    ExecutionMinute, MinuteBatch, OpenRequest, OriginalAccount, ResearchPolicy,
    SubmitExit, SubmitOpenings, replay_account,
)
from guiyi_quant.subing_original.exits import ExitObligation

START = datetime(2026, 2, 4, 1, tzinfo=UTC)


def minute(number, *, product="jm", contract="JM2605", day=0, active=True,
           close="100", volume=9, maximum=1000, lag=0, capture=0):
    session = START + timedelta(days=day)
    end = session + timedelta(minutes=number)
    close = D(close)
    date = session.date()
    fee = FeeSchedule(D(0), D(1), D(0), D(2), D(0), D(3), "archived-fact")
    bar = StrategyBar(product, contract, "1m", end, date, close, close + 4, close - 4,
                      close, D(volume), None, "real-source-fixture", end,
                      session_open_at=session, session_close_at=session + timedelta(minutes=10))
    terms = ExecutionFacts(contract, date, D(1), D(10), D(100), D(".1"), D(".1"),
                           D(200), D(10), fee, "terms")
    return ExecutionMinute(ExecutionBar(bar, terms), end + timedelta(seconds=lag),
                           end - timedelta(seconds=60) + timedelta(seconds=capture), active, 1, maximum)


def open_request(row, *, identity="first", qty=4, protective_stop=False):
    b = row.execution.bar
    return OpenRequest(identity, b.product, b.physical_contract, "LONG", qty, row.received_at,
                       b.close - D(2), "case-test", protective_stop)


def clear(account, time, *, quantity=4, name="close", action="CLEAR"):
    return SubmitExit(ExitObligation(name, "first", "JM2605", action, quantity, quantity,
                                    time, ("fixture",), ("test",)))


def test_partial_open_is_rejected_and_partial_exit_is_retained_across_day_and_duplicate():
    a = OriginalAccount("case", ResearchPolicy(("jm",)))
    first = minute(1)
    a.apply(MinuteBatch((first,)))
    a.apply(SubmitOpenings(first.received_at, (open_request(first, identity="volume-rejected"),)))
    thin = minute(2, volume=2)
    a.apply(MinuteBatch((thin,)))
    assert not a.fills and a.order_events[-1].reason == "INSUFFICIENT_VOLUME_FOR_OPEN"
    request = SubmitOpenings(thin.received_at, (open_request(thin),))
    a.apply(request)
    a.apply(MinuteBatch((minute(3),)))
    exit_order = clear(a, minute(3).received_at)
    a.apply(exit_order)
    a.apply(MinuteBatch((minute(4, volume=2),)))
    a.apply(request)
    a.apply(exit_order)
    assert a.pending_exits["JM2605"].remaining == 2
    assert a.positions["JM2605"].quantity == 2
    assert [x.quantity for x in a.fills] == [4, 2]
    a.apply(MinuteBatch((minute(1, day=1),)))
    assert [(f.fee_kind, f.quantity, f.fee) for f in a.fills] == [
        ("open", 4, D(4)), ("close_today", 2, D(6)), ("close", 2, D(4)),
    ]
    restored = replay_account(a.run_id, a.policy, a.tape)
    assert (restored.cash, restored.fills, restored.order_events) == (a.cash, a.fills, a.order_events)
    assert not restored.positions and not restored.pending_exits
    assert all(f.fill_at > (thin.received_at if f.action == "OPEN" else exit_order.obligation.confirmed_at)
               for f in restored.fills)


def test_roll_preserves_old_leg_unknown_valuation_and_executes_only_the_old_contract_when_proven():
    a = OriginalAccount("roll", ResearchPolicy(("jm",)))
    first = minute(1)
    a.apply(MinuteBatch((first,)))
    a.apply(SubmitOpenings(first.received_at, (open_request(first),)))
    a.apply(MinuteBatch((minute(2),)))
    a.apply(clear(a, minute(2).received_at))
    new = minute(1, day=1, contract="JM2609")
    a.apply(MinuteBatch((new,)))
    assert a.valuation()["equity"] is None and a.unproven_marks == {"JM2605"}
    assert a.pending_exits["JM2605"].remaining == 4 and len(a.fills) == 1
    old = minute(2, day=1, active=False)
    a.apply(MinuteBatch((minute(2, day=1, contract="JM2609"), old)))
    assert a.fills[-1].contract == "JM2605"
    assert a.fills[-1].fee_kind == "close"
    assert not a.pending_exits and not a.unproven_marks


def test_same_minute_competition_and_unknown_quantity_bounds():
    a = OriginalAccount("shared", ResearchPolicy(("rb", "jm"), initial_cash=D(1000)))
    jm, rb = minute(1), minute(1, product="rb", contract="RB2605")
    a.apply(MinuteBatch((jm, rb)))
    a.apply(SubmitOpenings(jm.received_at, (
        open_request(jm, identity="jm"), open_request(rb, identity="rb"),
    )))
    a.apply(MinuteBatch((minute(2), minute(2, product="rb", contract="RB2605"))))
    assert [f.contract for f in a.fills] == ["RB2605"]
    assert a.order_events[-1].reason == "SHARED_MARGIN_LIMIT"

    a = OriginalAccount("bounds", ResearchPolicy(("jm",)))
    a.apply(MinuteBatch((jm,)))
    a.apply(SubmitOpenings(jm.received_at, (open_request(jm),)))
    a.apply(MinuteBatch((minute(2, maximum=None),)))
    assert not a.fills and a.order_events[-1].reason == "ORDER_BOUNDS_UNPROVEN"


def test_protective_stop_and_execution_fact_capture_never_backdate_a_fill():
    a = OriginalAccount("risk", ResearchPolicy(("jm",)))
    start = minute(1)
    a.apply(MinuteBatch((start,)))
    a.apply(SubmitOpenings(start.received_at, (open_request(start, protective_stop=True),)))
    late = minute(2, lag=15, capture=70)
    a.apply(MinuteBatch((late,)))
    assert not a.fills
    a.apply(MinuteBatch((minute(3),)))
    trigger = minute(4, close="97")
    a.apply(MinuteBatch((trigger,)))
    assert a.pending_exits["JM2605"].confirmed_at == trigger.received_at
    assert len(a.fills) == 1
    a.apply(MinuteBatch((minute(5, close="97"),)))
    assert a.fills[-1].fill_at > trigger.received_at
    assert not a.positions


def test_late_conflicting_identity_is_rejected_before_partial_admission():
    a = OriginalAccount("id", ResearchPolicy(("jm",)))
    start = minute(1)
    request = open_request(start)
    a.apply(MinuteBatch((start,)))
    with pytest.raises(ValueError, match="IDENTITY_CONFLICT"):
        a.apply(SubmitOpenings(start.received_at, (request, replace(request, quantity=8))))
    assert not a.pending_opens and not a.order_events


def test_openings_and_minutes_share_a_causal_watermark_with_idempotent_retries():
    a = OriginalAccount("watermark", ResearchPolicy(("jm",)))
    first = minute(1)
    a.apply(MinuteBatch((first,)))
    future = minute(4)
    fourth = SubmitOpenings(future.received_at, (open_request(future, identity="fourth"),))
    a.apply(fourth)
    before = a.tape, tuple(a.order_events)
    third = minute(3)
    with pytest.raises(ValueError, match="TIME_REGRESSION"):
        a.apply(SubmitOpenings(third.received_at, (open_request(third, identity="third"),)))
    with pytest.raises(ValueError, match="BATCH_REGRESSION"):
        a.apply(MinuteBatch((minute(2),)))
    assert (a.tape, tuple(a.order_events)) == before
    a.apply(fourth)
    assert tuple(a.order_events) == before[1]


@pytest.mark.parametrize("next_trading_day", [False, True])
def test_minimum_lot_applies_to_a_new_order_not_to_same_day_working_remainder(next_trading_day):
    a = OriginalAccount("working-remainder", ResearchPolicy(("jm",)))
    start = replace(minute(1), minimum_order=3)
    a.apply(MinuteBatch((start,)))
    a.apply(SubmitOpenings(start.received_at, (open_request(start),)))
    a.apply(MinuteBatch((replace(minute(2), minimum_order=3),)))
    a.apply(clear(a, minute(2).received_at))
    a.apply(MinuteBatch((replace(minute(3, volume=3), minimum_order=3),)))
    assert a.pending_exits["JM2605"].remaining == 1
    follow = minute(1, day=1) if next_trading_day else minute(4)
    a.apply(MinuteBatch((replace(follow, minimum_order=3),)))
    if next_trading_day:
        assert a.pending_exits["JM2605"].remaining == 1
        assert a.order_events[-1].reason == "ORDER_VOLUME_OUT_OF_BOUNDS"
    else:
        assert [f.quantity for f in a.fills] == [4, 3, 1]
        assert not a.pending_exits and not a.working_exit_days
