from datetime import datetime, timezone
from decimal import Decimal as D
from types import SimpleNamespace

import pytest

from scripts.research import subing_adaptive_width63 as w


def test_only_a_geometry_dependent_admission_may_change():
    at = datetime(2025,1,3,2,tzinfo=timezone.utc)
    orig = dict(contract='JM2505',at=at,side='LONG',source='abc',higher=[],range_exit=None,
                range_reason='P17_RANGE_EXIT_CONFIRMED',action='DO_NOT_OPEN',reason='RANK59_ABOVE_MEDIAN')
    rule = dict(orig,at=at.isoformat(),gap='D3',action='WAIT_EVIDENCE')
    new = dict(orig,action='OPEN_LONG')
    w.validate_row(orig,new,rule)
    with pytest.raises(ValueError,match='VETO'):
        w.validate_row(orig,new,dict(rule,action='DO_NOT_OPEN'))
    with pytest.raises(ValueError,match='OPENING'):
        w.validate_row(orig,new,dict(rule,gap='D3_AND_OPENING'))
    with pytest.raises(ValueError,match='NESTING'):
        w.validate_row(new,orig,rule)
    with pytest.raises(ValueError,match='SIGNAL_ID'):
        w.validate_row(orig,dict(new,source='other'),rule)


def test_direct_indirect_and_same_path_reconciliation():
    old = SimpleNamespace(shape=(1,2),realized=D('1.2'),floating=D('0.5'))
    assert w.contribution(None,old,True)=='DIRECT'
    assert w.contribution(None,None,True)=='UNFILLED'
    assert w.contribution(None,old,False)=='UNLOCKED'
    assert w.contribution(old,None,False)=='LOST'
    assert w.contribution(old,old,False)=='SAME'
    with pytest.raises(ValueError,match='MATCHED_PATH'):
        w.contribution(old,SimpleNamespace(shape=old.shape,realized=D('1.2'),floating=D('0')),False)
    with pytest.raises(ValueError,match='OLD_ROUND'):
        w.contribution(old,None,True)


def test_partial_year_and_quarter_deletion_are_signed_differences():
    left = [dict(end=f'{2023+i//4}-{3*(1+i%4):02d}-30',net='0') for i in range(13)]
    right = [dict(row,net=str(i-5)) for i,row in enumerate(left)]
    out = w.quarter_deltas(left,right)
    assert (out['early'],out['late'],out['improved'])==(-15,28,7)
    assert out['without_year']['2023']==27 and out['without_year']['2026']==6
    assert out['without_best_quarter']==6
    with pytest.raises(ValueError,match='QUARTER_END'):
        w.quarter_deltas(left,right[::-1])
