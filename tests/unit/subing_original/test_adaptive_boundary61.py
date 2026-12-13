from dataclasses import replace

from guiyi_quant.subing_original.account import MinuteBatch
from scripts.research import subing_adaptive_boundary61 as b
from tests.unit.subing_original.test_adaptive_timing61 import book_and_request, timed_row


def setup(*, session_end=25):
    source,request = book_and_request(session_end=session_end)
    book = b.Account('boundary-test',source.policy,calendar=source.calendar)
    for command in source.tape:
        book.apply(command)
    return book,request


def test_first_valid_quote_fills_now_and_does_not_require_later_bar():
    book,request = setup()
    first = timed_row(16)
    book.apply(MinuteBatch((first,)))
    fill, = book.fills
    assert fill.fill_at==first.received_at and fill.decision_id==request.decision_id


def test_first_outside_quote_is_rejected_even_if_next_minute_could_fill():
    book,_ = setup()
    book.apply(MinuteBatch((timed_row(16,tight=True),)))
    book.apply(MinuteBatch((timed_row(17),)))
    assert not book.fills and not book.pending_opens
    assert book.order_events[-1].reason=='SLIPPAGE_OUTSIDE_BAR'


def test_authoritative_session_end_expires_valid_quote():
    book,_ = setup(session_end=16)
    book.apply(MinuteBatch((timed_row(16,session_end=16),)))
    assert not book.fills and book.order_events[-1].reason==b.timing.OUTSIDE


def test_original_protection_and_streak_reasons_precede_session_boundary():
    book,_ = setup(session_end=16)
    book.apply(MinuteBatch((timed_row(16,close=85,session_end=16),)))
    assert book.order_events[-1].reason=='P6_STOP_ALREADY_REACHED'

    book,_ = setup(session_end=16)
    first = timed_row(16,session_end=16)
    book.risk = replace(book.risk,halted_products=(('jm',first.execution.bar.trading_day),))
    book.apply(MinuteBatch((first,)))
    assert book.order_events[-1].reason==b.base.p7.STREAK and not book.fills


def test_cancelled_old_contract_must_end_at_the_rank_change():
    from datetime import datetime, timezone, timedelta
    from types import SimpleNamespace
    import pytest

    signal = datetime(2023,8,11,7,tzinfo=timezone.utc)
    switched = signal + timedelta(hours=6,minutes=1)
    old, new = 'JM2309','JM2401'
    attempt = dict(contract=old,side='LONG',at=signal.isoformat(),status='QUEUED',request_id='id')
    event = dict(at=switched.isoformat(),status='CANCELLED',reason='NO_LONGER_RANK1',contract=old,decision_id='id')
    request = dict(decision_id='id',confirmed_at=(signal+timedelta(microseconds=1)).isoformat())
    order = dict(kind='SubmitOpenings',value=dict(requests=[request]))
    report = dict(attempts=[attempt],order_events=[event],ledger_commands=[dict(command=order)],fills=[],
                  switches=[dict(previous=old,current=new,at=switched.isoformat())])
    def active(day):
        bar = SimpleNamespace(trading_day=day,source_identity='verified')
        return SimpleNamespace(active_rank1=True,execution=SimpleNamespace(bar=bar))
    market = SimpleNamespace(candidate_after=lambda *_:None,active={old:[signal],new:[switched]},
                             rows={(old,signal):active(1),(new,switched):active(2)},
                             execution=SimpleNamespace(rank1_by_day={1:old,2:new}))
    proof, = b.boundary_check(report,market,{})
    assert proof['next_contract']==new and proof['cancelled_at']==switched and proof['first'] is None
    market.execution.rank1_by_day[2]=old
    with pytest.raises(ValueError,match='CANCELLED_RANK'):
        b.boundary_check(report,market,{})
    with pytest.raises(ValueError,match='CANCELLED_CLOCK'):
        b.boundary_check(dict(report,switches=[]),market,{})
    pending = dict(report,order_events=[],pending=[dict(intent_id='exit')])
    with pytest.raises(ValueError,match='MISSING_TERMINAL'):
        b.boundary_check(pending,market,{})
    pending['pending'].append(request)
    proof, = b.boundary_check(pending,market,{})
    assert proof['result']=='PENDING'
