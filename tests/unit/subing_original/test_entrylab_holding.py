"""Exercise the callback and its receipt audit without invoking a matcher."""
from dataclasses import replace
from decimal import Decimal as D

import pytest

from guiyi_quant.subing_original.account import Lot
from scripts.research import subing_entrylab_holding as policy
from tests.unit.subing_original.test_evolve_management import KEY, evidence, held, stamp
from tests.unit.subing_original.test_evolve_receipts import bars_for


def receipt(p):
    body = evidence(p)
    body['applications'][0]['target'] = '5'
    body['native_fills'][0]['price'] = '100'
    return body


@pytest.mark.parametrize('side', ('LONG', 'SHORT'))
@pytest.mark.parametrize('freq,width', [('15m', 15), ('30m', 30), ('60m', 60)])
def test_completed_trigger_locks_fraction_without_early_fill(side, freq, width):
    p = held(policy.Trail, side, freq)
    p.context['target'] = '50'  # queued threshold was frozen
    p.step(width)
    assert p.m.trail is None
    p.step(width * 2, close=str(100 + p.sign * 5))
    assert p.m.trail == 100 + p.sign * 3 and not p.m.pending
    p.step(width * 3, close=str(100 + p.sign * 10))
    assert p.m.trail == 100 + p.sign * 6 and not p.m.pending
    p.step(width * 4, close=str(100 + p.sign * 7))
    assert p.m.trail == 100 + p.sign * 6 and 'locked_profit' not in p.managed[-1]
    p.step(width * 5, close=str(100 + p.sign * 6))
    assert p.m.pending.reasons == ('TRAILING_CLOSE',)
    assert p.m.state.quantity == 4 and p.m.pending.quantity == 4
    assert policy.verify(receipt(p), bars_for(p), 'trail') == 2


def test_tighter_prior_stop_and_hard_priority_preserved():
    p = held(policy.Trail)
    p.m.trail = D(104)
    p.step(15, close='105')
    assert p.m.trail == 104 and 'locked_profit' not in p.managed[-1]
    p.step(30, close='85', low='84')
    assert p.m.pending.reasons == (policy.holding.base.p9.REASON,)


def test_quick_and_missing_target_keep_existing_policy():
    p = held(policy.Trail, quick=True)
    p.step(15, close='105')
    assert p.m.pending.reasons == (policy.holding.CASH,) and p.m.trail is None
    p = held(policy.Trail, target=None)
    p.step(15, close='105')
    assert not p.m.pending and p.m.trail is None


def test_transfer_inherits_line_without_reusing_entry_width_on_new_period():
    p = held(policy.Trail)
    for n in range(15, 91, 15):
        p.step(n, close='105')
    assert p.managed[-1]['handover'] and p.m.trail == 103
    p.step(120, close='110')
    assert p.m.trail == 103 and 'locked_profit' not in p.managed[-1]
    p.step(150, close='102')
    assert p.m.pending.reasons == ('TRAILING_CLOSE',)
    assert policy.verify(receipt(p), bars_for(p), 'trail') == 1


def test_added_lots_use_actual_weighted_mean_and_receipt_balance():
    p = held(policy.Trail)
    first = p.book.round_legs[KEY][0]
    add = replace(first, fill_id='second', decision_id='add', price=D(103), quantity=2,
                  bar_end=stamp(2), fill_at=stamp(2))
    p.book.positions[KEY].lots.append(Lot(add.quantity, add.price, first.trading_day))
    p.book.round_legs[KEY].append(add)
    p.m.queued_add = 'add'
    p.m.receive(add)
    p.step(15, close='105')
    assert p.m.trail is None
    p.step(30, close='106')
    assert p.m.trail == 104 and D(p.managed[-1]['locked_profit']['fill_mean']) == 101
    body = receipt(p)
    body['native_fills'].append(dict(body['native_fills'][0], quantity=2, price='103',
                                     native_fill_at=stamp(2).isoformat()))
    assert policy.verify(body, bars_for(p), 'trail') == 1
    body['native_fills'][1]['price'] = '104'
    with pytest.raises(ValueError, match='LOCK_PRICE'):
        policy.verify(body, bars_for(p), 'trail')


@pytest.mark.parametrize('field,value', [('source', 'other'), ('previous', '95'), ('close', '108'),
                                         ('through', stamp(30).isoformat()), ('level', '105'), ('target', '1')])
def test_proof_pins_prior_price_close_target_and_clock(field, value):
    p = held(policy.Trail)
    p.step(15, close='105')
    body = receipt(p)
    with pytest.raises(ValueError, match='LOCK_CONTEXT'):
        policy.verify(body, bars_for(p), 'rules')
    body['management'][0]['locked_profit'][field] = value
    with pytest.raises(ValueError, match='LOCK_'):
        policy.verify(body, bars_for(p), 'trail')
