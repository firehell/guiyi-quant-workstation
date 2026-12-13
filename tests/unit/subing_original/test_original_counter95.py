from dataclasses import replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal as D
from types import SimpleNamespace

import pytest

from scripts.research import subing_original_counter95 as counter


def reverse(**changes):
    values = dict(quantity=3,active_frequency='30m',completed_frequency='30m',
                  cross='GOLDEN',close=D('1130'),ema=D('1140'))
    return counter.assess_reverse(**(values | changes))


def test_standalone_cross_exact_size_and_active_clock():
    assert reverse()==counter.Reverse(counter.A20,'REDUCE',1,1)
    assert reverse(completed_frequency='15m').reason=='NON_MANAGING_CLOCK'
    assert reverse(cross='DEATH').reason=='NO_MANAGING_GOLDEN_CROSS'
    assert reverse(close=D('1140'))==reverse()
    assert reverse(ema=None).reason=='EMA_PRIORITY_UNPROVEN'
    with pytest.raises(ValueError,match='COUNTER95_SCOPE'):
        reverse(quantity=True)


def test_full_exit_and_last_lot_have_precedence():
    result = reverse(close=D('1140.5'),existing='REDUCE',unresolved_same=True)
    assert result==counter.Reverse('S1_STRICT_MANAGING_EMA','CLEAR',3)
    assert reverse(existing='CLEAR',close=D('1140.5')).reason=='KEEP_EXISTING_CLEAR'
    assert reverse(existing='REDUCE',unresolved_before=True).reason=='KEEP_EXISTING_REDUCTION'
    assert reverse(quantity=1,unresolved_before=True).reason=='A20_LAST_LOT_WAITS_EMA'


def test_conflict_keeps_known_standalone_size_without_creating_order():
    earlier = reverse(unresolved_before=True)
    assert earlier==counter.Reverse('EARLIER_PROTECTION_UNRESOLVED',standalone_a20_lots=1)
    assert reverse(unresolved_before=True,unresolved_same=True)==replace(earlier,reason='SAME_CLOSE_B7_PRIORITY_UNRESOLVED')


def test_0_1_interpretations_never_assume_a_second_break_or_other_exit_is_resolved():
    qualified = dict(opened=4,quantity=3,only_one_prior_break=True,old_s1_only=True,no_other_protection=True)
    assert counter.tested_interpretations(**qualified)=={
        'zero':dict(remaining=3,a20_lots=1),'one':dict(remaining=2,a20_lots=1)}
    for override in (dict(quantity=2),dict(only_one_prior_break=False),dict(old_s1_only=False),dict(no_other_protection=False)):
        assert counter.tested_interpretations(**(qualified | override)) is None


def test_partial_receipt_and_same_clock_supersession_are_causal():
    known = datetime(2025,1,3,6,0,tzinfo=timezone.utc)
    prior = (known-timedelta(minutes=1)).isoformat()
    now = known.isoformat()
    later = (known+timedelta(minutes=1)).isoformat()
    path = SimpleNamespace(exits=(dict(decision_id='old',quantity=1,fill_at=prior),
                                   dict(decision_id='new',quantity=2,fill_at=later)))
    orders = [dict(intent_id='old',action='REDUCE',confirmed_at=prior,quantity=2),
              dict(intent_id='new',action='CLEAR',confirmed_at=now,quantity=2)]
    ledger = SimpleNamespace(orders={'old':[dict(status='SUPERSEDED',at=now)],
                                     'new':[dict(status='FILLED',at=later)]})
    assert list(counter.current_position(path,orders,ledger,known-timedelta(microseconds=1)))==[
        orders[0] | dict(outstanding=1)]
    assert list(counter.current_position(path,orders,ledger,known))==[orders[1] | dict(outstanding=2)]
