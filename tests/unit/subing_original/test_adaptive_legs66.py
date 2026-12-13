from dataclasses import asdict, replace
from decimal import Decimal as D

import pytest

from guiyi_quant.subing_original.account import MinuteBatch
from scripts.research import subing_adaptive_legs66 as l
from tests.unit.subing_original.test_account import clear
from tests.unit.subing_original.test_adaptive_timing61 import book_and_request, timed_row


def seed(ent,exit_):
    original,request = book_and_request()
    book = l.Account('legs66-test',l.Policy(**dict(asdict(original.policy),slippage_ticks=ent,exit_ticks=exit_)),
                     calendar=original.calendar)
    for command in original.tape:
        book.apply(command)
    return book,request


@pytest.mark.parametrize(('entry','exit_'),[(1,1),(1,2),(2,1),(2,2)])
def test_entry_and_exit_ticks_are_independent_and_restart_restores_mixed_book(entry,exit_):
    book,request = seed(entry,exit_)
    _,plan = book.plans[request.decision_id]
    assert plan.formula_price==request.risk_stop==D('85.25')
    assert plan.execution_protection==D(85) and plan.exit_with_slippage==D(85)-exit_
    first = timed_row(16)
    book.apply(MinuteBatch((first,)))
    [opened] = book.fills
    assert opened.price==D(100)+entry
    book.apply(clear(book,first.received_at+l.base.p9.TICK))
    second = timed_row(17,close=101)
    book.apply(MinuteBatch((second,)))
    a,b = book.fills
    assert b.price==D(101)-exit_ and b.gross==(b.price-a.price)*40
    assert book.policy.slippage_ticks==entry and book.policy.exit_ticks==exit_ and not book.positions
    restored = l.Account(book.run_id,book.policy,calendar=book.calendar)
    for command in book.tape:
        restored.apply(command)
    assert restored.fills==book.fills and restored.order_events==book.order_events
    assert l.base.journal.projection(restored)==l.base.journal.projection(book)


@pytest.mark.parametrize('exit_',[1,2])
def test_a_second_exit_tick_can_delay_only_the_exit_without_rewriting_quote(exit_):
    book,_ = seed(1,exit_)
    first = timed_row(16)
    book.apply(MinuteBatch((first,)))
    book.apply(clear(book,first.received_at+l.base.p9.TICK))
    row = timed_row(17)
    narrowed = replace(row.execution.bar,low=D(99))
    row = replace(row,execution=replace(row.execution,bar=narrowed))
    book.apply(MinuteBatch((row,)))
    if exit_==2:
        assert len(book.fills)==1 and book.order_events[-1].reason=='SLIPPAGE_OUTSIDE_BAR'
        assert book.pending_exits and book.policy.slippage_ticks==1
        book.apply(MinuteBatch((timed_row(18),)))
        assert book.fills[-1].price==98
    else:
        assert book.fills[-1].price==99
    assert not book.pending_exits and not book.positions


def test_four_corners_conserve_both_single_changes_and_interaction():
    assert l.effects(list(map(D,(10,1,5,-1))))==dict(open_only=D(-9),exit_only=D(-5),interaction=D(3),
        open_allocated=D('-7.5'),exit_allocated=D('-3.5'),combined=D(-11))
