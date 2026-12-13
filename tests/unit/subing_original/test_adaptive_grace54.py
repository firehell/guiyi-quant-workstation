from dataclasses import replace
from datetime import timedelta

import pytest

from guiyi_quant.subing_original.account import MinuteBatch, SubmitOpenings
from scripts.research import subing_adaptive_grace54 as g
from tests.unit.subing_original.test_account import minute
from tests.unit.subing_original.test_original_risk24 import example


CONTRACT = 'JM2605'


def account(*, cash='1000000', session_minutes=10):
    original, basis, request = example(cash=cash)
    prior, current = original.calendar
    session, = current.sessions
    close = session.start + timedelta(minutes=session_minutes)
    calendar = (prior, replace(current, sessions=(replace(session, end=close),)))
    book = g.Account('grace-test', original.policy, calendar=calendar)
    book.apply(original.tape[0])
    book.apply(basis)
    book.apply(SubmitOpenings(request.confirmed_at, (request,)))
    return book, request


def row(offset, *, tight=False, **kwargs):
    r = minute(offset, day=1, **kwargs)
    if tight:
        bar = replace(r.execution.bar, high=r.execution.bar.close)
        return replace(r, execution=replace(r.execution, bar=bar))
    return r


def test_retention_keeps_original_order_and_restarts_through_native_retry():
    book, request = account()
    first, second = row(1, tight=True), row(2)
    book.apply(MinuteBatch((first,)))
    assert book.pending_opens[CONTRACT] is request
    assert book.order_events[-1].reason == g.WAIT
    restored = g.Account(book.run_id, book.policy, calendar=book.calendar)
    for command in book.tape:
        restored.apply(command)
    assert restored.pending_opens[CONTRACT] == request and restored.grants == book.grants
    for target in (book, restored):
        target.apply(MinuteBatch((second,)))
        assert len(target.fills) == 1
        assert target.fills[0].decision_id == request.decision_id
        assert target.fills[0].fill_at == second.received_at
        assert not target.pending_opens and not target._grace_pending
    assert restored.order_events == book.order_events and restored.grants == book.grants


@pytest.mark.parametrize('changes,cash', [({'volume': 3}, '1000000'),
                                        ({'maximum': 3}, '1000000'), ({}, '50')])
def test_quote_cannot_hide_other_bar_or_financial_blocks(changes, cash):
    book, _ = account(cash=cash)
    book.apply(MinuteBatch((row(1, tight=True, **changes),)))
    assert not book.pending_opens and not book.grants
    assert book.order_events[-1].reason == g.QUOTE_REJECTED


@pytest.mark.parametrize('retry_options,reason', [({'tight': True}, g.QUOTE_REJECTED),
                                                 ({'close': 85}, 'P6_STOP_ALREADY_REACHED'),
                                                 ({'volume': 1}, 'INSUFFICIENT_VOLUME_FOR_OPEN')])
def test_retry_rechecks_conditions_and_never_extends_to_third_minute(retry_options, reason):
    book, _ = account()
    book.apply(MinuteBatch((row(1, tight=True),)))
    book.apply(MinuteBatch((row(2, **retry_options),)))
    assert book.order_events[-1].reason == reason and not book.pending_opens
    book.apply(MinuteBatch((row(3),)))
    assert not book.fills
    assert sum(event.reason == g.WAIT for event in book.order_events) == 1


def test_same_session_cutoff_prevents_grace_at_the_last_minute():
    book, _ = account(session_minutes=1)
    first = row(1, tight=True)
    bar = replace(first.execution.bar, session_close_at=first.received_at)
    book.apply(MinuteBatch((replace(first, execution=replace(first.execution, bar=bar)),)))
    assert not book.grants and not book.pending_opens
    assert book.order_events[-1].reason == g.QUOTE_REJECTED


def test_risk_pause_takes_precedence_over_a_valid_next_quote():
    book, _ = account()
    first = row(1, tight=True)
    book.apply(MinuteBatch((first,)))
    book.risk = replace(book.risk, halted_products=(('jm', first.execution.bar.trading_day),))
    book.apply(MinuteBatch((row(2),)))
    assert book.order_events[-1].reason == g.walk.base.p7.STREAK
    assert not book.pending_opens and not book.fills


def test_a_missing_contiguous_minute_cannot_move_grace_to_the_next_session():
    book, _ = account()
    current = book.calendar[-1].sessions[0]
    later = timedelta(days=1)
    following = replace(current, start=current.start+later, end=current.end+later,
                        trading_day=current.trading_day+later)
    book._windows[CONTRACT, following.trading_day] = (following,)
    book.apply(MinuteBatch((row(1, tight=True),)))
    book.apply(MinuteBatch((minute(1, day=2),)))
    assert book.order_events[-1].reason == g.EXPIRED
    assert not book.pending_opens and not book.fills and not book._grace_pending


def test_a_rejected_input_batch_leaves_the_pending_order_for_its_authorized_minute():
    book, request = account()
    book.apply(MinuteBatch((row(1, tight=True),)))
    with pytest.raises(ValueError, match='ORIGINAL_EXECUTION_BATCH_IDENTITY_OR_GAP'):
        book.apply(MinuteBatch((row(3),)))
    assert book.pending_opens[CONTRACT] == request
    assert request.decision_id in book._grace_pending
    book.apply(MinuteBatch((row(2),)))
    assert book.fills[0].decision_id == request.decision_id
