from datetime import datetime,timedelta
from decimal import Decimal as D

import pytest

from scripts.research import subing_adaptive_opening53 as s


def sample():
    at = datetime.fromisoformat('2025-11-03T14:15:00+00:00')
    op = dict(at=at,known_at=at+s.opening.TICK,contract='JM2601',side='LONG',
              reason='STILL_IN_RANGE_WITHOUT_STRENGTH',price_delta=D(1),allow=False,
              vwap_delta=D('0.04'),p17_reason='P18_UNPROVEN',checked=(at-timedelta(minutes=15),at),
              source='proof',turnover_gaps=[])
    row = dict(at=at,contract='JM2601',side='LONG',confirmed_at=op['known_at'],action='WAIT_OPENING_RANGE',
               before_range='OPEN_LONG',range_reason=op['p17_reason'],aligned=True,geometry='NEAR',evidence='origin')
    return row,op


def test_differentiates_without_changing_veto_or_existing_exit():
    row,op = sample()
    assert s.overlay(row,op,s.RISE)['action']=='OPEN_LONG'
    assert s.overlay(row,op,s.BOTH) is row
    strong = dict(op,reason='VWAP_STRENGTH_RECHECK',allow=True)
    assert s.overlay(row,strong,s.BOTH)['action']=='OPEN_LONG'
    denied = dict(row,action='DO_NOT_OPEN',before_range='DO_NOT_OPEN',aligned=False)
    assert s.overlay(denied,strong,s.RISE) is denied
    known = dict(row,action='OPEN_LONG',range_reason='P17_RANGE_EXIT_CONFIRMED')
    decision = dict(op,reason=known['range_reason'],p17_reason=known['range_reason'],allow=True,price_delta=None)
    assert s.overlay(known,decision,s.BOTH) is known


def test_missing_proof_and_invalid_changes():
    row,op = sample()
    for delta in (dict(turnover_gaps=[op['at']]),dict(contract='JM2501'),dict(source=''),
                  dict(vwap_delta=None),dict(checked=()),dict(known_at=op['at'])):
        with pytest.raises(ValueError,match='OPENING53'):
            s.overlay(row,dict(op,**delta),s.RISE)
    assert s.overlay(row,dict(op,reason='WAIT_VERIFIED_VWAP',price_delta=None),s.RISE) is row
    with pytest.raises(ValueError,match='FOLDS'):
        s.evaluate({})


def test_late_or_different_contract_fill_fails():
    row,_ = sample()
    r = dict(attempts=[dict(at=row['at'],known_at=row['confirmed_at'],status='QUEUED',
                            contract=row['contract'],request_id='a')],
             fills=[dict(action='OPEN',decision_id='a',side='LONG',fill_at=row['at'],contract=row['contract'])])
    with pytest.raises(ValueError,match='CAUSAL_FILL'):
        s.new_attempts(r,[row['at']])
    r['fills']=[]
    assert s.new_attempts(r,[row['at']])[0]['quantity']==0
