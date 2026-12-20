from dataclasses import replace

import pytest

from guiyi_quant.subing_original.account import MinuteBatch
from scripts.research import subing_adaptive_second64 as s
from tests.unit.subing_original.test_adaptive_timing61 import book_and_request, timed_row


def account(session_end=25):
    prior,request = book_and_request(session_end=session_end)
    book = s.Account('second64-test',prior.policy,calendar=prior.calendar)
    for cmd in prior.tape:
        book.apply(cmd)
    return book,request


def test_market_compatible_first_quote_fills_without_delay():
    book,request = account()
    row = timed_row(16)
    book.apply(MinuteBatch((row,)))
    fill, = book.fills
    assert fill.fill_at==row.received_at and fill.decision_id==request.decision_id and not book.grants


def test_retry_can_fill_on_final_eligible_minute_without_a_third_bar():
    book,request = account(session_end=17)
    first = timed_row(16,tight=True,session_end=17)
    book.apply(MinuteBatch((first,)))
    assert book.order_events[-1].reason==s.grace.WAIT and not book.fills
    restored = s.Account(book.run_id,book.policy,calendar=book.calendar)
    for cmd in book.tape:
        restored.apply(cmd)
    last = timed_row(17,session_end=17)
    for b in (book,restored):
        b.apply(MinuteBatch((last,)))
        fill, = b.fills
        assert fill.fill_at==last.received_at and fill.decision_id==request.decision_id
        assert len(b.grants)==1 and not b.pending_opens
    assert restored.grants==book.grants and restored.order_events==book.order_events


def test_never_carries_a_first_end_of_session_rejection_to_the_next_session():
    book,_ = account(session_end=16)
    book.apply(MinuteBatch((timed_row(16,session_end=16,tight=True),)))
    assert book.order_events[-1].reason==s.timing.OUTSIDE
    assert not book.pending_opens and not book.grants


@pytest.mark.parametrize('args,reason',[({'volume':3},'SLIPPAGE_OUTSIDE_BAR'),
                                         ({'close':85},'P6_STOP_ALREADY_REACHED')])
def test_quote_reject_cannot_mask_other_ineligible_grant_facts(args,reason):
    book,_ = account()
    book.apply(MinuteBatch((timed_row(16,tight=True,**args),)))
    assert not book.grants and not book.pending_opens and book.order_events[-1].reason==reason


def test_native_streak_during_retry_blocks_even_with_fillable_quote():
    book,_ = account()
    first = timed_row(16,tight=True)
    book.apply(MinuteBatch((first,)))
    book.risk = replace(book.risk,halted_products=(('jm',first.execution.bar.trading_day),))
    book.apply(MinuteBatch((timed_row(17),)))
    assert book.order_events[-1].reason==s.base.p7.STREAK and not book.fills and not book.pending_opens


def test_repeated_quote_rejection_never_retries_a_second_time():
    book,_ = account()
    for m in (timed_row(16,tight=True),timed_row(17,tight=True),timed_row(18)):
        book.apply(MinuteBatch((m,)))
    assert len(book.grants)==1 and not book.fills and not book.pending_opens
    assert book.order_events[-1].reason==s.grace.QUOTE_REJECTED
