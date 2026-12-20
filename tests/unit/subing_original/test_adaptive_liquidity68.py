from dataclasses import asdict, replace
from decimal import Decimal as D

import pytest

from guiyi_quant.subing_original.account import MinuteBatch
from scripts.research import subing_adaptive_liquidity68 as m
from tests.unit.subing_original.test_account import clear
from tests.unit.subing_original.test_adaptive_timing61 import book_and_request, timed_row


@pytest.mark.parametrize('ticks',[1,2])
def test_delayed_open_preserves_intent_and_exit_stays_at_one_tick(ticks):
    template, request = book_and_request()
    policy = m.l.Policy(**dict(asdict(template.policy),slippage_ticks=ticks,exit_ticks=1))
    book = m.Account('liquidity68-test',policy,calendar=template.calendar)
    for command in template.tape:
        book.apply(command)
    assert book.plans[request.decision_id][1].exit_with_slippage==D(84)
    first, second = timed_row(16,tight=True), timed_row(17)
    book.apply(MinuteBatch((first,)))
    assert book.pending_opens[request.contract]==request and not book.fills
    restored = m.Account(book.run_id,policy,calendar=book.calendar)
    for command in book.tape:
        restored.apply(command)
    assert restored._timing_pending==book._timing_pending
    close = timed_row(18,close=101)
    close = replace(close,execution=replace(close.execution,bar=replace(close.execution.bar,low=D(100))))
    for account in (book,restored):
        account.apply(MinuteBatch((second,)))
        account.apply(clear(account,second.received_at+m.base.p9.TICK))
        account.apply(MinuteBatch((close,)))
        opened,exited = account.fills
        assert (opened.decision_id,opened.fill_at,opened.price)==(request.decision_id,second.received_at,D(100)+ticks)
        assert exited.price==D(100) and not account.positions and account.policy==policy
    assert restored.fills==book.fills and restored.order_events==book.order_events


@pytest.mark.parametrize(('side','expected'),[('LONG',D('-240.2')),('SHORT',D('239.8'))])
def test_opening_effect_uses_signed_actual_prices_and_actual_fee(side,expected):
    original = dict(quantity=4,price='101',fee='1')
    later = dict(quantity=4,price='103',fee='1.2')
    assert m.opening_change(original,later,side,D(30))['net']==expected
    assert m.opening_change(original,dict(later,quantity=3),side,D(30)) is None


def test_first_five_quarters_include_the_last_trading_day_of_march():
    ends = ['2023-03-31','2023-06-30','2023-09-28','2023-12-29','2024-03-29','2024-06-28',
            '2024-09-30','2024-12-31','2025-03-31','2025-06-30','2025-09-30','2025-12-31','2026-03-31']
    q = [dict(end=end,net=D(k)) for k,end in enumerate(ends,1)]
    assert m.stratified(dict(test=dict(quarters=q,net=D(91))))==dict(test=dict(early=D(15),late=D(76)))
