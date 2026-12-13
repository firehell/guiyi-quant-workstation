from dataclasses import replace
from datetime import timedelta
from decimal import Decimal as D
import json

import pytest

from guiyi_quant import subing_original_risk24 as p6
from guiyi_quant.subing_original.account import MinuteBatch, ResearchPolicy, SubmitOpenings
from guiyi_quant.subing_original_discipline import SessionProof
from scripts.research import subing_original_risk24 as ledger
from tests.unit.subing_original.test_account import START, minute, open_request


def example(side='LONG', minimum=1, cash='1000000'):
    row = replace(minute(10), minimum_order=minimum)
    session = SessionProof(START.date(), START, row.received_at, START, 'fixture')
    next_day = SessionProof(START.date() + timedelta(days=1), START + timedelta(days=1),
                            row.received_at + timedelta(days=1), START, 'fixture')
    calendar = tuple(p6.InstrumentDay('JM2605', (s,)) for s in (session, next_day))
    book = p6.Account('offline-P6', ResearchPolicy(('jm',), initial_cash=D(cash)), calendar=calendar)
    book.apply(MinuteBatch((row,)))
    basis = p6.Basis('JM2605', side, '15m', row.received_at, D('100.25'), 'ema-source')
    request = replace(open_request(row, qty=minimum*4, protective_stop=True), side=side,
                      risk_stop=D('85.25' if side == 'LONG' else '115.25'))
    return book, basis, request


def restore(book):
    tape = json.loads(json.dumps([ledger.record(c) for c in book.tape]))
    restored = ledger.restore(book.run_id, book.policy, tape, calendar=book.calendar)
    assert ledger.projection(restored) == ledger.projection(book)
    return restored


@pytest.mark.parametrize('side,touch,legal', [('LONG', 85, 85), ('SHORT', 116, 116)])
def test_p6_off_tick_minimum_times_four_protection_survives_partial_fills_and_restart(side, touch, legal):
    book, basis, req = example(side, 2)
    plan = book.estimate(basis)
    assert plan.status == 'P6_RISK_ESTIMATED' and plan.formula_price == req.risk_stop
    assert plan.execution_protection == legal and plan.target_lots == 8
    assert plan.target_loss == ((abs(100 - legal) + 2) * 10 + 1 + 3) * 8
    book.apply(basis)
    book = restore(book)
    command = SubmitOpenings(req.confirmed_at, (req,))
    book.apply(command)
    assert not book.fills
    book = restore(book)
    book.apply(MinuteBatch((replace(minute(1, day=1), minimum_order=2),)))
    assert book.positions['JM2605'].protective_stop == req.risk_stop
    book.apply(command)
    assert len(book.fills) == 1 and book.fills[0].fill_at > req.confirmed_at
    book.apply(MinuteBatch((minute(2, day=1, close=touch),)))
    assert book.pending_exits['JM2605'].reasons == ('RESEARCH_EXPLICIT_PRICE_STOP',)
    assert len(book.fills) == 1
    for i, volume in enumerate((0, 2, 6), 3):
        book = restore(book)
        book.apply(MinuteBatch((minute(i, day=1, close=touch, volume=volume),)))
    assert not book.positions and not book.pending_exits
    assert [x.quantity for x in book.fills] == [8, 2, 6]
    assert len(book.closed_rounds) == 1 and book.closed_rounds[0].fees == D(32)
    restore(book)


@pytest.mark.parametrize('changes', [dict(protective_stop=False), dict(quantity=1), dict(risk_stop=D('85')),
                                     dict(side='SHORT'), dict(product='rb')])
def test_unbound_or_mismatched_opening_never_submitted(changes):
    book, basis, req = example()
    with pytest.raises(ValueError, match='P6_OPENING_BASIS'):
        book.apply(SubmitOpenings(req.confirmed_at, (req,)))
    book.apply(basis)
    with pytest.raises(ValueError, match='P6_OPENING_'):
        book.apply(SubmitOpenings(req.confirmed_at, (replace(req, **changes),)))
    assert not book.plans and not book.pending_opens


def test_bar_identity_and_basis_replay():
    book, basis, req = example()
    for key in (dict(bar_end=START), dict(contract='JM2609'), dict(frequency='2m'), dict(source_identity='')):
        with pytest.raises(ValueError):
            book.apply(replace(basis, **key))
    book.apply(basis)
    with pytest.raises(ValueError, match='CONFLICTING'):
        book.apply(replace(basis, ema=D(100)))
    book.apply(MinuteBatch((minute(1, day=1),)))
    with pytest.raises(ValueError, match='P6_OPENING_BASIS'):
        book.apply(SubmitOpenings(req.confirmed_at, (req,)))
    with pytest.raises(ValueError, match='WAIT_CURRENT_AVERAGE'):
        book.apply(replace(basis, bar_end=book.last_at))


@pytest.mark.parametrize('row,reason', [(replace(minute(1, day=1), minimum_order=2), 'P6_EXECUTION_TERMS_CHANGED'),
                                        (minute(1, day=1, close=85), 'P6_STOP_ALREADY_REACHED'),
                                        (minute(1, day=1, volume=0), 'ZERO_VOLUME')])
def test_next_minute_cannot_open_on_changed_terms_or_stale_direction(row, reason):
    book, basis, req = example()
    book.apply(basis)
    book.apply(SubmitOpenings(req.confirmed_at, (req,)))
    book.apply(MinuteBatch((row,)))
    assert book.order_events[-1].reason == reason and not book.fills
    restore(book)


def test_p7_obligation_survives_a_simultaneous_price_stop():
    book, basis, req = example(cash='10000')
    book.apply(basis)
    book.apply(SubmitOpenings(req.confirmed_at, (req,)))
    book.apply(MinuteBatch((minute(1, day=1),)))
    book.apply(MinuteBatch((minute(2, day=1, close=85),)))
    assert book.day_halted and book.pending_exits['JM2605'].reasons == (p6.p7.DAILY,)
    book = restore(book)
    book.apply(MinuteBatch((minute(3, day=1, close=85),)))
    assert len(book.fills) == 2 and not book.positions and len(book.closed_rounds) == 1
