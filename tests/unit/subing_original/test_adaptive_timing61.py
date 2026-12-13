from dataclasses import replace
from datetime import timedelta

import pytest

from guiyi_quant.subing_original.account import MinuteBatch, SubmitOpenings
from scripts.research import subing_adaptive_timing61 as t
from tests.unit.subing_original.test_account import minute
from tests.unit.subing_original.test_adaptive_grace54 import row
from tests.unit.subing_original.test_original_risk24 import example


CONTRACT = 'JM2605'


def timed_row(offset, *, session_end=25, **kwargs):
    seed = row(1,**kwargs)
    original = seed.execution.bar
    shift = timedelta(minutes=offset-1)
    close = original.session_open_at + timedelta(minutes=session_end)
    bar = replace(original,bar_end=original.bar_end+shift,confirmed_at=original.confirmed_at+shift,session_close_at=close)
    return replace(seed,execution=replace(seed.execution,bar=bar),received_at=seed.received_at+shift,
                   facts_known_at=seed.facts_known_at+shift)


def book_and_request(session_end=25):
    template,basis,request = example()
    old,current = template.calendar
    session, = current.sessions
    new = replace(session,end=session.start+timedelta(minutes=session_end))
    calendar = old,replace(current,sessions=(new,))
    book = t.Account('timing61-test',template.policy,calendar=calendar)
    signal = timed_row(15,session_end=session_end)
    book.apply(MinuteBatch((signal,)))
    basis = replace(basis,bar_end=signal.received_at)
    request = replace(request,confirmed_at=signal.received_at+t.base.p9.TICK)
    book.apply(basis)
    book.apply(SubmitOpenings(request.confirmed_at,(request,)))
    return book,request


@pytest.mark.parametrize('tight',[False,True])
def test_fixed_delay_never_selects_from_the_first_quote_and_restores_pending(tight):
    book,request = book_and_request()
    first = timed_row(16,tight=tight)
    book.apply(MinuteBatch((first,)))
    assert book.pending_opens[CONTRACT] is request and not book.fills
    assert book.order_events[-1].reason==t.TIMING_WAIT
    restored = t.Account(book.run_id,book.policy,calendar=book.calendar)
    for command in book.tape:
        restored.apply(command)
    assert restored._timing_pending==book._timing_pending
    next_row = timed_row(17)
    for target in (book,restored):
        target.apply(MinuteBatch((next_row,)))
        fill, = target.fills
        assert fill.decision_id==request.decision_id and fill.fill_at==next_row.received_at
        assert not target.pending_opens and not target._timing_pending
    assert restored.order_events==book.order_events and restored.fills==book.fills


@pytest.mark.parametrize('arguments,why',[
    ({'tight':True},'SLIPPAGE_OUTSIDE_BAR'),
    ({'close':85},'P6_STOP_ALREADY_REACHED'),
    ({'volume':3},'INSUFFICIENT_VOLUME_FOR_OPEN'),
    ({'maximum':3},'ORDER_VOLUME_OUT_OF_BOUNDS'),
])
def test_target_minute_reuses_native_gates_and_does_not_retry(arguments,why):
    book,_ = book_and_request()
    book.apply(MinuteBatch((timed_row(16),)))
    book.apply(MinuteBatch((timed_row(17,**arguments),)))
    book.apply(MinuteBatch((timed_row(18),)))
    assert book.order_events[-1].reason==why
    assert not book.fills and not book.pending_opens


def test_skipped_minute_protection_touch_does_not_resurrect_on_recovery():
    book,_ = book_and_request()
    book.apply(MinuteBatch((timed_row(16,close=85),)))
    book.apply(MinuteBatch((timed_row(17),)))
    assert book.order_events[-1].reason=='P6_STOP_ALREADY_REACHED' and not book.fills


def test_streak_cancel_and_session_boundary():
    book,_ = book_and_request()
    first = timed_row(16)
    book.apply(MinuteBatch((first,)))
    book.risk = replace(book.risk,halted_products=(('jm',first.execution.bar.trading_day),))
    book.apply(MinuteBatch((timed_row(17),)))
    assert book.order_events[-1].reason==t.base.p7.STREAK and not book.fills

    book,_ = book_and_request(session_end=16)
    end = replace(first.execution.bar,session_close_at=first.received_at)
    book.apply(MinuteBatch((replace(first,execution=replace(first.execution,bar=end)),)))
    assert book.order_events[-1].reason==t.OUTSIDE and not book.pending_opens


def test_close_from_previous_trading_day_never_reaches_candidate_fill():
    template,basis,request = example()
    book = t.Account('timing61-close',template.policy,calendar=template.calendar)
    book.apply(template.tape[0])
    book.apply(basis)
    book.apply(SubmitOpenings(request.confirmed_at,(request,)))
    book.apply(MinuteBatch((minute(1,day=1),)))
    assert book.order_events[-1].reason==t.OUTSIDE and not book.fills
