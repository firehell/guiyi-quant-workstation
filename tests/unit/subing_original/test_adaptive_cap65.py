from dataclasses import replace
from decimal import Decimal as D

import pytest

from guiyi_quant.subing_original.account import MinuteBatch, SubmitOpenings
from scripts.research import subing_adaptive_cap65 as c
from tests.unit.subing_original.test_adaptive_timing61 import book_and_request, timed_row


def seeded(side):
    source,request = book_and_request(session_end=17)
    book = c.Account('cap65',source.policy,calendar=source.calendar)
    for command in source.tape:
        if isinstance(command,c.base.p9.Basis):
            command = replace(command,side=side)
        elif isinstance(command,SubmitOpenings):
            request = replace(request,side=side,risk_stop=request.risk_stop+(30 if side=='SHORT' else 0))
            command = replace(command,requests=(request,))
        book.apply(command)
    first = timed_row(16,session_end=17)
    bar = first.execution.bar
    change = {'high':bar.close} if side=='LONG' else {'low':bar.close}
    rejected = replace(first,execution=replace(first.execution,bar=replace(bar,**change)))
    book.apply(MinuteBatch((rejected,)))
    assert book.order_events[-1].reason==c.grace.WAIT and not book.fills
    return book,request


@pytest.mark.parametrize(('side','retry_close','fills'),[
    ('LONG',99,True),('LONG',100,True),('LONG',101,False),
    ('SHORT',101,True),('SHORT',100,True),('SHORT',99,False),
])
def test_better_equal_or_worse_retry_for_both_sides(side,retry_close,fills):
    book,request = seeded(side)
    restored = c.Account(book.run_id,book.policy,calendar=book.calendar)
    for command in book.tape:
        restored.apply(command)
    assert restored.grants==book.grants and restored._grace_pending==book._grace_pending
    due = timed_row(17,close=retry_close,session_end=17)
    for candidate in (book,restored):
        candidate.apply(MinuteBatch((due,)))
        assert not candidate.pending_opens and not candidate._grace_pending
        assert len(candidate.grants)==1 and bool(candidate.fills)==fills
        end = candidate.order_events[-1]
        if fills:
            fill, = candidate.fills
            assert fill.decision_id==request.decision_id and fill.fill_at==due.received_at
        else:
            assert (end.status,end.reason)==('REJECTED',c.LIMIT)
            assert not candidate.positions and candidate.cash==D(1_000_000)
    assert restored.fills==book.fills and restored.order_events==book.order_events


def test_native_volume_rejection_takes_precedence_over_the_cap():
    book,_ = seeded('LONG')
    due = timed_row(17,close=101,volume=3,session_end=17)
    book.apply(MinuteBatch((due,)))
    assert book.order_events[-1].reason=='INSUFFICIENT_VOLUME_FOR_OPEN'
    assert not book.fills and not book.pending_opens


def test_native_p7_pause_takes_precedence_over_the_cap():
    book,_ = seeded('SHORT')
    due = timed_row(17,close=99,session_end=17)
    book.risk = replace(book.risk,halted_products=(('jm',due.execution.bar.trading_day),))
    book.apply(MinuteBatch((due,)))
    assert book.order_events[-1].reason==c.base.p7.STREAK
    assert not book.fills and not book.pending_opens
