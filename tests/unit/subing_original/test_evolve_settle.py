"""Controlled native callbacks only. No broker, matching engine or study data."""
from dataclasses import replace
from datetime import timedelta
from decimal import Decimal as D
from types import SimpleNamespace as NS

import pytest

from app.backtest_center.errors import BacktestError
from app.backtest_center.plus_inputs import local
from app.backtest_center.signed_account import SignedWitness
from scripts.research import subing_evolve_settle as settle
from tests.unit.subing_original.test_relearn_execution import (
    DAY, KEY, Study, case, continuation, opening_receipt, stamp,
)


def holding(side='LONG'):
    c = case(side)
    continuation(c)
    opening_receipt(c, n=107)
    # The first adverse completed minute after the add creates a real two-lot obligation.
    mark = 100 + 8 * c.sign
    c.leg.manager.minutes[KEY, stamp(108)] = Study().point(108, mark)
    c.leg.drive(NS(end=stamp(108), session=c.leg.packet.sessions[0], close=D(mark)), True, False)
    assert c.owner.pending.action == 'REDUCE' and c.owner.pending.remaining == 2
    leg = object.__new__(settle.Leg)
    vars(leg).update(vars(c.leg))
    c.leg = leg
    leg.tick, leg.fills, leg.markers = D(1), [], []
    leg.rates[DAY]['CLOSE_TODAY'] = D(2)
    leg.witness = SignedWitness(leg.config.initial_capital, KEY, leg.multiplier)
    for fill in c.book.round_legs[KEY]:
        entry = dict(quantity=fill.quantity, native_trade_id=fill.fill_id, signal_id=fill.decision_id,
                     modeled_fill_at=fill.fill_at.isoformat())
        leg.witness.open(entry, DAY, fill.fee, fill.price, 'anchor', c.sign)
    leg.manager.positions = lambda: {KEY: leg.witness.quantity() * c.sign} if leg.witness.quantity() else {}
    assert leg.witness.quantity() == c.owner.state.quantity == 4
    return c


def submitted(c, n, filled):
    """Arrange a previously submitted child and its native callback, leaving receipt handling intact."""
    leg = c.leg
    attempt = leg.pending
    order = c.book.pending_exits[KEY]
    if attempt['role'] == 'REDUCE':
        leg.reduction = order
    sent, end = local(stamp(n)), local(stamp(n+1))
    child = dict(direction=c.signal['side'], side='SELL' if c.sign > 0 else 'BUY', sleeve='anchor',
                 position_effect='CLOSE_TODAY', quantity=order.remaining, filled=0,
                 candidate_open_at=sent.isoformat(), candidate_bar_end=end.isoformat(),
                 native_order_at=sent.isoformat(), native_order_id=str(n))
    attempt.update(positions_before=leg.manager.positions(), trading_day=DAY.isoformat())
    attempt['orders'].append(child)
    leg.orders[n] = NS(order_id=n), child, attempt
    leg.packet.minutes[end] = NS(end=end, session=leg.packet.sessions[0], open=D(100), volume=10)
    return NS(trade=NS(order_id=n, exec_id=f'exit-{n}', datetime=end, trading_datetime=end, order_book_id=KEY,
                       side=NS(name=child['side']), position_effect=NS(name=child['position_effect']),
                       position_direction=NS(name=child['direction']), close_today_amount=filled,
                       last_quantity=filled, last_price=100-c.sign, transaction_cost=2*filled, commission=2*filled, tax=0))


def supersede(c):
    at = stamp(109)
    c.book._protect(c.book.positions[KEY], at + timedelta(microseconds=1), 'ACCOUNT_CLEAR')
    c.policy.sync_exit(KEY)
    clear = c.book.pending_exits[KEY]
    c.leg.queue(at, D(100), clear.action, clear)
    assert c.owner.pending == clear and clear.remaining == 4 and c.leg.pending['role'] == 'CLEAR'
    return clear


@pytest.mark.parametrize('side', ['LONG', 'SHORT'])
@pytest.mark.parametrize('filled', [1, 2])
def test_submitted_reduction_keeps_native_fifo_identity_then_clears_only_residual(side, filled):
    c = holding(side)
    leg = c.leg
    old, attempt = c.owner.pending, leg.pending
    event = submitted(c, 109, filled)
    clear = supersede(c)
    queued = leg.pending
    before = dict(queued)
    receipt = leg.record_fill(event)
    remaining = 4 - filled
    assert receipt is leg.fills[-1] and receipt['signal_id'] == attempt['signal_id']
    assert receipt['role'] == 'REDUCE' and receipt['native_order_id'] == '109'
    assert receipt['quantity'] == filled and D(receipt['fee']) == 2 * filled
    assert receipt['positions_before'] == {KEY: 4*c.sign} and receipt['positions_after'] == {KEY: remaining*c.sign}
    assert c.book.fills[-1].decision_id == old.intent_id and c.book.fills[-1].gross == -60 * filled
    assert leg.witness.trades[0]['native_entry_id'] == 'native-77'
    assert leg.manager.changed_at == stamp(110) and c.owner._addition is None
    assert c.book.positions[KEY].quantity == c.owner.state.quantity == leg.witness.quantity() == remaining
    assert c.owner.pending == c.book.pending_exits[KEY] == replace(clear, remaining=remaining)
    assert leg.pending is queued and queued == dict(before, prior_reduction=dict(
        signal=attempt['signal_id'], order='109', filled=filled, initial=4, remaining=remaining))
    assert attempt['orders'][0]['quantity'] == 2 and attempt['orders'][0]['filled'] == filled
    # The original child expires. No unfilled REDUCE can be submitted again ahead of CLEAR.
    leg.orders.clear()
    closing = leg.record_fill(submitted(c, 110, remaining))
    assert closing['role'] == 'CLEAR' and closing['signal_id'] == queued['signal_id']
    assert closing['positions_before'] == receipt['positions_after'] and closing['positions_after'] == {}
    assert not leg.pending and not c.owner.pending and not c.book.pending_exits and not c.book.positions
    assert not c.owner.state.quantity and not leg.witness.quantity() and len(c.book.closed_rounds) == 1
    assert [f.action for f in c.book.fills] == ['OPEN', 'OPEN', 'REDUCE', 'CLEAR']
    assert c.book.fills[-1].decision_id == clear.intent_id
    assert sum(t['quantity'] for t in leg.witness.trades) == 4
    assert sum(D(t['fees']) for t in leg.witness.trades) == 10


def test_normal_reduction_still_uses_unmodified_receipt_path():
    c = holding()
    old = c.owner.pending
    receipt = c.leg.record_fill(submitted(c, 109, 1))
    assert receipt['role'] == 'REDUCE' and not c.leg.pending
    assert c.owner.pending == c.book.pending_exits[KEY] == replace(old, remaining=1)
    assert c.owner.state.quantity == 3 and 'prior_reduction' not in c.leg.attempts[-1]


def test_partial_clear_keeps_only_outstanding_lots_under_original_protection():
    c = holding()
    leg = c.leg
    event = submitted(c, 109, 1)
    clear = supersede(c)
    leg.record_fill(event)
    leg.orders.clear()
    leg.record_fill(submitted(c, 110, 2))
    assert c.owner.pending == c.book.pending_exits[KEY] == replace(clear, remaining=1)
    assert c.owner.state.quantity == leg.witness.quantity() == 1
    leg.orders.clear()
    leg.queue(stamp(111), D(100), 'CLEAR', c.owner.pending)
    receipt = leg.record_fill(submitted(c, 112, 1))
    assert receipt['quantity'] == 1 and receipt['positions_after'] == {}
    assert [f.decision_id for f in c.book.fills[-2:]] == [clear.intent_id] * 2
    assert not c.book.pending_exits and not c.owner.pending and not leg.witness.quantity()


@pytest.mark.parametrize('bad', [dict(order_book_id='RB2609'), dict(last_quantity=3, close_today_amount=3),
                                 dict(datetime=stamp(109)), dict(position_direction=NS(name='SHORT'))])
def test_native_trade_cannot_claim_another_contract_side_quantity_or_time(bad):
    c = holding()
    event = submitted(c, 109, 1)
    supersede(c)
    vars(event.trade).update(bad)
    with pytest.raises(BacktestError, match='NATIVE_TRADE_IDENTITY_OR_TIME_MISMATCH'):
        c.leg.record_fill(event)
    assert len(c.book.fills) == 2 and not c.leg.fills and not c.leg.witness.trades
    assert c.owner.state.quantity == c.leg.witness.quantity() == 4


@pytest.mark.parametrize('damage', ['quantity', 'intent'])
def test_cannot_submit_a_different_or_oversized_reduction(damage):
    c = holding()
    attempt = dict(c.leg.pending)
    if damage == 'intent':
        attempt['decision'] = 'someone-else'
    with pytest.raises(ValueError, match='REDUCE_SUBMISSION'):
        c.leg.submit_native(None, attempt, 3 if damage == 'quantity' else 2, 'LONG', 'CLOSE_TODAY')
    assert not c.leg.orders and not hasattr(c.leg, 'reduction')


@pytest.mark.parametrize('damage', ['missing', 'two_children', 'owner', 'filled', 'clock', 'position'])
def test_ambiguous_or_stale_child_cannot_displace_clear(damage):
    c = holding()
    event = submitted(c, 109, 1)
    clear = supersede(c)
    leg = c.leg
    _, child, _ = leg.orders[109]
    if damage == 'missing':
        leg.pending = None
    elif damage == 'two_children':
        leg.orders[999] = leg.orders[109]
    elif damage == 'owner':
        c.book.pending_exits[KEY] = replace(clear, intent_id='foreign-clear')
    elif damage == 'filled':
        child['filled'] = 1
    elif damage == 'clock':
        leg.pending['signal_bar_end'] = stamp(108).isoformat()
    else:
        leg.reduction = replace(leg.reduction, position_id='previous-round')
    saved = c.book.pending_exits[KEY]
    with pytest.raises(ValueError, match='REDUCE_OWNER|REDUCE_CLEAR_CLOCK'):
        leg.record_fill(event)
    assert c.book.pending_exits[KEY] == saved and c.owner.pending == clear
    assert c.owner.state.quantity == leg.witness.quantity() == 4
    assert len(c.book.fills) == 2 and not leg.fills and not leg.witness.trades


@pytest.mark.parametrize('target,field,value', [
    ('old', 'contract', 'RB2609'), ('old', 'confirmed_at', stamp(109)), ('old', 'remaining', 3),
    ('clear', 'position_id', 'stale'), ('clear', 'action', 'REDUCE'), ('clear', 'remaining', 3),
    ('clear', 'confirmed_at', stamp(108)), ('clear', 'confirmed_at', stamp(110)),
    ('order', 'quantity', 4), ('order', 'direction', 'SHORT'), ('order', 'position_effect', 'OPEN'),
    ('order', 'candidate_open_at', stamp(108).isoformat()), ('order', 'candidate_bar_end', stamp(109).isoformat()),
    ('attempt', 'decision', 'stale'), ('attempt', 'role', 'CLEAR'),
    ('attempt', 'signal_available_at', stamp(109).isoformat()), ('queued', 'decision', 'unrelated'),
    ('queued', 'role', 'ROLL_CLOSE_OLD'), ('queued', 'orders', [{}]),
    ('queued', 'signal_available_at', stamp(110).isoformat()),
])
def test_reconcile_rejects_mismatched_position_effect_time_or_ownership(target, field, value):
    c = holding()
    submitted(c, 109, 1)
    clear = supersede(c)
    _, order, attempt = c.leg.orders[109]
    args = dict(old=c.leg.reduction, clear=clear, position=c.book.positions[KEY], order=order, attempt=attempt,
                queued=c.leg.pending, key=KEY)
    settle.reconcile(**args)
    if target in ('old', 'clear'):
        args[target] = replace(args[target], **{field: value})
    else:
        args[target][field] = value
    with pytest.raises(ValueError, match='REDUCE_CLEAR_CLOCK'):
        settle.reconcile(**args)
