from decimal import Decimal as D

import pytest

from scripts.research import subing_original_transfer79 as audit


def test_p3_preserves_zero_in_covered_scope_and_never_authorizes_extra_lot():
    assert audit.interpretations('LONG','30m',3)==dict(status='EXISTING_P3',ordinary_p3=0,new_basis_one=None)
    assert audit.interpretations('LONG','30m',4)['ordinary_p3']==1
    assert audit.interpretations('SHORT','30m',3)==dict(status='NEW_BASIS_FIRST_SIZE_UNPROVEN',ordinary_p3=0,new_basis_one=1)
    assert audit.interpretations('SHORT','60m',2)['ordinary_p3']==0
    assert audit.interpretations('LONG','60m',4)==dict(status='ORDINARY_60M_TRIGGER_SCOPE_UNPROVEN',
                                                     ordinary_p3=1,original_count_only=0)
    with pytest.raises(ValueError,match='FULL_SIZE_SCOPE'):
        audit.interpretations('SHORT','60m',4)


def test_first_different_obligation_is_earlier_than_its_later_receipt():
    earlier = audit.AT('2024-01-10T03:20:00.000001+00:00')
    later = audit.AT('2024-01-10T03:21:00+00:00')
    reference = {earlier:[('MANAGEMENT','WAIT')],later:[('RECEIPT','UNCHANGED')]}
    narrower = {earlier:[('MANAGEMENT','WAIT'),('EXIT_OBLIGATION','REDUCE')],later:[('RECEIPT','REDUCE')]}
    assert audit.first_difference(reference,narrower)['at']==earlier
    assert audit.first_difference(reference,reference) is None


@pytest.fixture(scope='module')
def evidence():
    return audit.report()


def test_narrow_reductions_share_actual_local_prefix_and_retry_quotes(evidence):
    one,two = evidence['accounts']
    for run,count,rejections in ((one,16,2),(two,14,9)):
        assert run['totals']=={'MATCHING_LOCAL_PREFIX':count}
        assert sum(len(r['earlier_unfilled']) for r in run['direct'])==rejections
        for case in run['direct']:
            assert case['same_position_prefix'] and not case['original_order_before_alternate_receipt']
            assert case['original_lots_at_alternate_receipt']==case['lots']
            assert case['alternate_lots_after']==case['lots']-1
            assert case['alternate_receipt']['quantity']==1
            assert audit.AT(case['alternate_receipt']['fill_at'])>audit.AT(case['at'])
            assert all(row['verdict']=='SLIPPAGE_OUTSIDE_BAR' and row['executable_lots']==0 for row in case['earlier_unfilled'])


def test_full_size_hour_has_a_feasible_quote_without_an_account_fill(evidence):
    for run,price in zip(evidence['accounts'],(D(1427),D('1426.5')),strict=True):
        case = run['full_size_60_long']
        assert case['anchor'][0]=='JM2309' and audit.AT(case['root']['known'])==audit.AT('2023-05-18T10:00:00.000001+08:00')
        quote, = case['physical_quote_checks']
        assert audit.AT(quote['at'])==audit.AT('2023-05-18T10:01:00+08:00')
        assert D(quote['price'])==price and case['proven_quote_lots']==1
        assert case['original_receipt_for_alternate'] is None and not case['original_order_at_root']
        assert case['narrow_position_present'] and case['narrow_prior_difference'] is None and not case['narrow_order_at_root']
        assert case['book_next']['order']['reasons']==['A20_ACTIVE_MACD_REVERSE_REDUCE_ONE']
