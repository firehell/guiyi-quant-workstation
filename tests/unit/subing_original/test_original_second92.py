from decimal import Decimal as D

import pytest

from scripts.research import subing_original_second92 as second


def judge(**changes):
    frame = dict(frequency='15m',opened=4,remaining=3,close=D('1126'),previous_high=D('1121'),ema=D('1143.9'),
                 adjacent=True,pullback=False,first_receipted=True)
    return second.assess_second(**(frame | changes))


def test_adjacent_second_action_requires_its_confirmed_supervisory_period():
    assert judge().reason == '15M_ADJACENT_SECOND_ACTION_UNPROVEN'
    for frequency, reason in [('30m',second.short.s5.S5_SECOND),('60m',second.short.s3.S3)]:
        known = judge(frequency=frequency)
        assert (known.reason,known.action,known.quantity) == (reason,'REDUCE',1)
        assert judge(frequency=frequency,remaining=2).action is None
        assert judge(frequency=frequency,first_receipted=False).reason == 'SAME_BASIS_S1_FIRST_RECEIPT_UNPROVEN'


def test_intervening_guard_without_pullback_does_not_authorize_s1():
    assert judge(adjacent=False).reason == 'GAP_WITHOUT_PRICE_PULLBACK_UNPROVEN'
    assert judge(adjacent=False,frequency='60m').action is None
    original = judge(adjacent=False,pullback=True)
    assert (original.reason,original.quantity) == (second.short.s1.SHORT_SECOND,2)
    with pytest.raises(ValueError,match='SCOPE'):
        judge(adjacent=True,pullback=True)


def test_strict_ema_and_live_earlier_order_preserve_priority():
    assert judge(close=D('1144'),covering_action='REDUCE').quantity == 3
    assert judge(close=D('1143.9'),frequency='15m').action is None
    assert judge(close=D('1144'),covering_action='CLEAR').reason == 'KEEP_EXISTING_CLEAR'
    assert judge(frequency='60m',earlier_reduction_pending=True).reason == 'KEEP_EXISTING_REDUCTION'
    assert judge(close=D('1121')).reason == 'NO_STRICT_PREVIOUS_HIGH_BREAK'
