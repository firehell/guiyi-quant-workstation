from decimal import Decimal as D

import pytest

from scripts.research import subing_original_short90 as audit


def review(**changes):
    earlier = dict(opened=4,remaining=4,close=D(1132),previous_high=D(1130),ema=D(1144),ordinal=1)
    return audit.assess_first(**(earlier | changes))


def test_full_size_original_and_partial_scope_are_distinct():
    signed = review()
    assert (signed.reason,signed.action,signed.lots) == (audit.s1.SHORT_FIRST,'REDUCE',1)
    for remaining in (2,3):
        missing = review(remaining=remaining)
        assert missing.reason == 'FIRST_SIZE_UNPROVEN'
        assert missing.action is missing.lots is None
        assert missing.conditional_ordinary_p3 == 0
    assert review(remaining=3,reverse=True).reason == 'FIRST_SIZE_AND_ADVERSE_CROSS_UNPROVEN'
    assert review(remaining=3,handover=False).reason == 'FIRST_NEW_BASIS_UNPROVEN'
    assert review(remaining=3,ordinal=2).reason == 'FIRST_NEW_BASIS_UNPROVEN'


def test_strict_ema_and_existing_obligation_take_priority():
    assert review(close=D(1144), remaining=3).action is None
    assert review(close=D('1144.000001'),remaining=3,covering_action='REDUCE').action == 'CLEAR'
    assert review(close=D('1144.000001'),remaining=3,covering_action='REDUCE').lots == 3
    assert review(covering_action='CLEAR').reason == 'EXISTING_CLEAR_PRIORITY'
    assert review(covering_action='REDUCE').reason == 'KEEP_INDEPENDENT_REDUCTION'
    assert review(close=D(1130),ordinal=0).reason == 'NO_STRICT_PREVIOUS_HIGH_BREAK'
    with pytest.raises(ValueError,match='INPUT'):
        review(close=D('NaN'))


def test_final_lot_requires_an_old_same_basis_s1_first_and_second_receipt():
    first = dict(older_basis=True,basis_since='old',known=audit.AT('2024-06-11T04:00:00+00:00'),
                 reasons=[audit.s1.SHORT_FIRST],order='first',
                 leg=dict(fill_at='2024-06-11T04:01:00+00:00',quantity=1))
    second = dict(older_basis=True,basis_since='old',known=audit.AT('2024-06-11T04:30:00+00:00'),
                  reasons=[audit.s1.SHORT_SECOND],order='second',
                  leg=dict(fill_at='2024-06-11T04:31:00+00:00',quantity=2))
    assert audit.exact_last_lot([first,second])
    assert not audit.exact_last_lot([first,second | dict(basis_since='another')])
    assert not audit.exact_last_lot([first,second | dict(reasons=[audit.s3.S3])])
    assert not audit.exact_last_lot([first,second | dict(older_basis=False)])
    assert not audit.exact_last_lot([first,second | dict(known=first['known'])])
    assert review(remaining=1,protected_last_lot=True).reason == audit.LAST_HOLD
    assert review(remaining=1,protected_last_lot=False).action is None
