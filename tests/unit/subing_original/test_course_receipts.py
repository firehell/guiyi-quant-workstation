"""Controlled native callbacks for the offline receipt bridge. No synthetic return test."""
from decimal import Decimal as D
from types import SimpleNamespace as Obj

import pytest

from guiyi_quant.subing_original.account import OpenRequest
from scripts.research.subing_course_receipts import ReceiptState
from tests.unit.subing_original import test_course_holding as holding

KEY, DAY = holding.KEY, holding.DAY


def receipt(case, n, requested, filled, before, *, child_id=None):
    at = holding.START + n * holding.MINUTE
    opening = before == 0
    decision = 'open' if opening else case.book.pending_exits[KEY].intent_id
    remaining = filled if opening else before - filled
    lot = Obj(day=DAY, price=D(100), quantity=remaining)
    trade = dict(native_exit_id=str(n), net_pnl='-2', fees='2')
    leg = Obj(contract=KEY, config=Obj(product='rb'), costs=Obj(rows_sha256='fee'),
              packet=Obj(slice_hash='native', minutes={at: Obj(session=Obj(day=DAY))}),
              witness=Obj(realized_cash=D(999990), lots=[lot] if remaining else [], trades=[trade]))
    row = dict(native_fill_at=at.isoformat(), position_effect='OPEN' if opening else 'CLOSE_TODAY',
               native_order_id=str(n), contract=KEY, native_trade_id=str(n), quantity=filled,
               price='100', fee='1', direction='LONG')
    attempt = dict(decision=decision, orders=[dict(quantity=requested, native_order_id=child_id or str(n),
                                                   filled=filled)])
    case.m.receive(case.book.receipt(leg, row, attempt))


def setup(monkeypatch):
    monkeypatch.setattr(holding, 'DecisionState', ReceiptState)
    case = holding.Study(open_position=False)
    case.book.pending_opens[KEY] = OpenRequest('open', 'rb', KEY, 'LONG', 8, holding.START, D(85), 'proof', True)
    return case


def test_native_partial_open_is_not_chased_and_clear_residual_survives(monkeypatch):
    case = setup(monkeypatch)
    receipt(case, 2, 8, 6, 0)
    assert case.m.state.quantity == case.book.positions[KEY].quantity == 6
    assert not case.book.pending_opens
    case.book._protect(case.book.positions[KEY], holding.START + 3 * holding.MINUTE, 'TAIL')
    case.sync_exit(KEY)
    receipt(case, 5, 6, 4, 6)
    assert case.m.state.quantity == case.book.positions[KEY].quantity == 2
    assert case.m.pending == case.book.pending_exits[KEY] and case.m.pending.remaining == 2
    assert case.m.pending.quantity == 6 and not case.book.closed_rounds
    receipt(case, 7, 2, 2, 2)
    assert not case.m.pending and not case.book.pending_exits and not case.book.positions
    assert len(case.book.closed_rounds) == 1 and [f.quantity for f in case.book.fills] == [6, 4, 2]


@pytest.mark.parametrize('requested,filled,child', [(8, 9, None), (7, 2, None), (8, 2, 'wrong'), (8, 0, None)])
def test_invalid_receipt_does_not_resize_target(monkeypatch, requested, filled, child):
    case = setup(monkeypatch)
    with pytest.raises(ValueError, match='RECEIPT'):
        receipt(case, 2, requested, filled, 0, child_id=child)
    assert not case.book.fills and case.book.pending_opens[KEY].quantity == 8


def test_leg_rebinds_tick_on_exchange_day_without_changing_contract():
    from datetime import date

    from scripts.research.subing_course_receipts import DatedLeg
    leg = DatedLeg.__new__(DatedLeg)
    leg.config = Obj(product='p', slippage_ticks=1)
    leg.contract = 'P2609'
    for day, expected in [(date(2026, 4, 9), 2), (date(2026, 4, 10), 1)]:
        at = holding.START
        leg.packet = Obj(minutes={at: Obj(session=Obj(day=day), volume=5, open=D('9000'))},
                         days={day: Obj(limit_down=D(8000), limit_up=D(10000))})
        leg.orders = {1: (Obj(), dict(position_effect='CLOSE', side='BUY', candidate_bar_end=at.isoformat()), {})}
        leg.guard(at)
        assert leg.tick == expected
