from decimal import Decimal as D

import pytest

from scripts.research import subing_original_protection88 as audit


def check(**changes):
    proof = dict(close=D('1547.5'), previous_low=D('1570'), ema=D('1460'), quantity=4, ordinal=1)
    return audit.assess_low(**(proof | changes))


def test_60m_full_size_first_break_retains_conditional_p3_only():
    result = check()
    assert result.reason == '60M_FIRST_PREVIOUS_LOW_SIZE_UNPROVEN'
    assert result.original_action is result.original_quantity is None
    assert result.conditional_ordinary_p3 == 1
    for quantity in (1, 2, 3):
        small = check(quantity=quantity)
        assert small.conditional_ordinary_p3 == 0 and small.original_action is None
    assert check(ordinal=2, quantity=3).reason == '60M_LATER_PREVIOUS_LOW_ACTION_UNPROVEN'
    assert check(ordinal=2, quantity=3).conditional_ordinary_p3 is None


def test_b19_and_pending_obligations_precede_unproved_low_reduction():
    assert check(pending_actions=('CLEAR',)).reason == 'EXISTING_CLEAR_PRIORITY'
    assert check(pending_actions=('REDUCE',)).reason == 'PRESERVE_PENDING_REDUCTION'
    strict = check(ema=D('1547.500001'), quantity=3, pending_actions=('REDUCE',))
    assert (strict.original_action, strict.original_quantity) == ('CLEAR', 3)
    equal = check(ema=D('1547.5'))
    assert equal.original_action is None and equal.conditional_ordinary_p3 is None
    touching = check(previous_low=D('1547.5'), ordinal=0)
    assert touching.reason == 'NO_STRICT_PREVIOUS_LOW_BREAK'
    with pytest.raises(ValueError, match='LOW_ORDINAL'):
        check(ordinal=0)


def test_invalid_price_and_inventory_fail_closed():
    for changes in ({'close': D('NaN')}, {'quantity': 0}, {'pending_actions': ('UNKNOWN',)}):
        with pytest.raises(ValueError, match='LOW_INPUT'):
            check(**changes)
