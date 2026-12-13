from dataclasses import replace
from decimal import Decimal as D

import pytest

from scripts.research import subing_original_reductions77 as scan


def short(**options):
    base = scan.Evidence('SHORT','30m',2,4,3,D(106),D(102),D(110),first_receipted=True)
    return replace(base,**options)


def long(**options):
    base = scan.Evidence('LONG','15m',2,4,3,D(108),D(106),D(105),first_receipted=True)
    return replace(base,**options)


def test_consecutive_short_handoff_depends_on_period_and_receipted_size():
    assert scan.assess(short()).reason==scan.s5.S5_SECOND
    assert scan.assess(short(period='60m')).reason==scan.s3.S3
    assert scan.assess(short(period='15m')).action is None
    assert scan.assess(short(between=1,pulled_back=True)).lots==2
    assert scan.assess(short(between=1,pulled_back=False)).action is None
    assert scan.assess(short(lots=2)).reason=='S1_SECOND_ACTUAL_SIZE_UNPROVEN'
    assert scan.assess(short(first_receipted=False)).reason=='SAME_BASIS_FIRST_RECEIPT_UNPROVEN'


def test_new_manager_resets_count_but_not_lots_or_order_priority():
    assert scan.assess(short(ordinal=1,lots=3)).action is None
    assert scan.assess(short(ordinal=1,lots=4)).lots==1
    assert scan.assess(short(ordinal=1,lots=1,last_lot_from_s1=True)).reason=='S1_RECEIPTED_LAST_LOT_WAIT_EMA'
    assert scan.assess(short(ordinal=1,lots=1,last_lot_from_s1=False)).action is None
    assert scan.assess(long(ordinal=1,period='30m')).reason=='P3_ZERO_WHOLE_LOTS'
    assert scan.assess(long(ordinal=1,period='30m',lots=4)).lots==1
    assert scan.assess(long(ordinal=1,period='60m',lots=4)).action is None
    assert scan.assess(short(waiting_order=True)).action is None
    assert scan.assess(short(waiting_order=True,close=D('110.000001'))).lots==3
    assert scan.assess(short(clear_owned=True,close=D(111))).reason=='ALREADY_OWED_CLEAR'
    assert scan.assess(short(close=D(110))).reason==scan.s5.S5_SECOND


def test_previous_low_distinguishes_one_three_four_and_same_basis_fill():
    assert scan.assess(long(between=4)).reason==scan.LONG_GAP
    assert scan.assess(long(between=3)).reason==scan.s5.B15_CLEAR
    assert scan.assess(long(between=1)).reason=='B16_CLEAR_SEPARATION_SCALE_UNPROVEN'
    assert scan.assess(long(between=1,low=D(104))).reason=='B16_WHOLE_BAR_ABOVE_EMA_NOT_MET'
    assert scan.assess(long(between=3,first_receipted=False)).action is None
    assert scan.assess(long(between=3,lots=2)).action is None
    assert scan.assess(long(between=3,close=D(105))).reason=='B19_EQUAL_EMA_NO_STRICT_CLEAR'


def test_third_break_needs_receipted_version_and_actual_remainder():
    assert scan.assess(short(ordinal=3,lots=2,second_reason=scan.s5.S5_SECOND)).lots==2
    assert scan.assess(short(ordinal=3,lots=1,second_reason=scan.SHORT_GAP)).reason==scan.s3.S4
    assert scan.assess(short(ordinal=3,lots=2)).action is None
    assert scan.assess(long(ordinal=3,lots=2,second_reason=scan.b16.B16,immediately_after_second=True)).reason==scan.b20.B20_CLEAR
    assert scan.assess(long(ordinal=3,lots=2,second_reason=scan.b16.B16)).action is None


@pytest.fixture(scope='module')
def report():
    return scan.report()


def test_actual_account_pairs_and_given_cases(report):
    a,b = report['observed']
    assert (len(a['rows']),len(b['rows']),report['shared'],report['union'])==(388,310,274,424)
    assert not a['discrepancies'] and not b['discrepancies']
    assert set(report['given'])=={'S3','S5','B15','B16_given','B16_unlabelled'}
    for book in (a,b):
        ordinary = [r for r in book['rows'] if r['anchor'][0]=='JM2501' and
                    scan.AT(r['at'])==scan.AT('2024-10-23T22:15:00+08:00')]
        row, = ordinary
        assert row['scope']['between']==1 and row['scope']['first_receipted'] and not row['scope']['pulled_back']
        assert row['proposed']['action'] is None
        for r in book['rows']:
            assert all(scan.AT(f['fill_at'])<scan.AT(r['known']) for f in r['first_received'])
