from decimal import Decimal as D

from guiyi_quant.subing_original.account import MinuteBatch, SubmitOpenings
from scripts.research import subing_adaptive_joint62 as joint
from tests.unit.subing_original.test_account import minute
from tests.unit.subing_original.test_adaptive_timing61 import book_and_request, timed_row
from tests.unit.subing_original.test_original_risk24 import example


def test_new_policy_allows_a_last_same_session_minute_without_adjacent_market():
    old,request = book_and_request(session_end=16)
    fresh = joint.SameSession('last-minute',old.policy,calendar=old.calendar)
    for command in old.tape:
        fresh.apply(command)
    first = timed_row(16,session_end=16)
    window = fresh.calendar[-1].sessions[0]
    signal = timed_row(15,session_end=16).received_at
    assert joint.same_session(window,signal,first.received_at)
    assert not joint.timing.fits(window,signal,first.received_at)
    fresh.apply(MinuteBatch((first,)))
    opened, = fresh.fills
    assert opened.decision_id==request.decision_id and opened.fill_at==first.received_at


def test_native_price_protection_keeps_priority_over_boundary():
    old,_ = book_and_request(session_end=16)
    fresh = joint.SameSession('protected',old.policy,calendar=old.calendar)
    for command in old.tape:
        fresh.apply(command)
    fresh.apply(MinuteBatch((timed_row(16,session_end=16,close=85),)))
    assert fresh.order_events[-1].reason=='P6_STOP_ALREADY_REACHED' and not fresh.fills


def test_next_trading_day_expires_without_a_retry():
    source,basis,request = example()
    book = joint.SameSession('new-session',source.policy,calendar=source.calendar)
    book.apply(source.tape[0])
    book.apply(basis)
    book.apply(SubmitOpenings(request.confirmed_at,(request,)))
    book.apply(MinuteBatch((minute(1,day=1),)))
    book.apply(MinuteBatch((minute(2,day=1),)))
    assert book.order_events[-1].reason==joint.timing.OUTSIDE
    assert not book.pending_opens and not book.fills


def test_interaction_is_not_assigned_to_either_single_factor():
    outcome = joint.effects([D(10),D(15),D(12),D(13)])
    assert outcome==dict(session_only=D(5),box_only=D(2),interaction=D(-4),
                         session_allocated=D(3),box_allocated=D(0),joint=D(3))
