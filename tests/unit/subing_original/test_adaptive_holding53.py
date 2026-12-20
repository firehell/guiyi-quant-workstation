from datetime import datetime, timedelta, timezone
from decimal import Decimal as D
from types import SimpleNamespace

import pytest

from scripts.research import subing_adaptive_holding53 as audit


def _classify(reasons, **options):
    state = dict(prior=[], new=[], handover=None, side='SHORT', close=D('101'), ema=D('103'),
                 previous_high=D('100'), previous_low=D('98'), cross=None, quantity=3)
    return audit.classify(reasons, **(state | options))


def test_wait_rebreak_and_active_uncertainty_do_not_share_a_reason():
    assert _classify([audit.exits49.S1_INHERITED]) == ('PASSIVE_CARRY', 'REBREAK_WHILE_CARRIED')
    assert _classify([audit.exits49.S1_SECOND]) == ('ACTION_UNRESOLVED', 'SHORT_SECOND_HIGH_UNSIGNED_QUANTITY')


def test_b19_protection_and_existing_orders_take_precedence():
    with pytest.raises(ValueError, match='B19_CLEAR_MISSING'):
        _classify([audit.exits49.S1_INHERITED], close=D('104'))
    assert _classify([audit.exits49.S1_INHERITED], close=D('104'), new=[{'action': 'CLEAR'}]) == (
        'ORDER_ALREADY_OWED', 'SAME_ROOT_ORDER')


def test_a20_last_lot_requires_the_verified_adverse_cross():
    with pytest.raises(ValueError, match='A20_LAST_LOT_FACTS'):
        _classify([audit.A20_WAIT], quantity=1)
    assert _classify([audit.A20_WAIT], quantity=1, cross='GOLDEN') == ('SIGNED_WAIT', 'A20_LAST_LOT_WAIT_EMA')


def test_second_high_proof_excludes_same_clock_or_different_first_order():
    mark = datetime(2025, 5, 13, 2, 30, tzinfo=timezone.utc)
    previous = SimpleNamespace(end=mark, known_at=mark+audit.TICK)
    known = mark+timedelta(minutes=15)+audit.TICK
    period = SimpleNamespace(active_since=mark-timedelta(minutes=10))
    leg = dict(decision_id='exit-first', quantity=1, fill_at=(mark+timedelta(minutes=1)).isoformat())
    path = SimpleNamespace(opening={'quantity': 4}, exits=(leg,))
    order = dict(confirmed_at=previous.known_at.isoformat(), reasons=[audit.base.management.original_long.SHORT_FIRST])
    ledger = SimpleNamespace(exits={'exit-first': order})
    assert audit.consecutive_first_receipt(ledger, path, previous, known, period, []) is leg
    assert audit.consecutive_first_receipt(ledger, path, previous, known, period, [{'action': 'REDUCE'}]) is None
    leg['fill_at'] = known.isoformat()
    assert audit.consecutive_first_receipt(ledger, path, previous, known, period, []) is None
    leg['fill_at'] = (mark+timedelta(minutes=1)).isoformat()
    order['reasons'] = ['A20_MANAGING_REVERSE_CROSS_REDUCE_ONE']
    assert audit.consecutive_first_receipt(ledger, path, previous, known, period, []) is None
