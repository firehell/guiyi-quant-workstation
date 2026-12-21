from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest

from scripts.research import subing_adaptive_alignment76 as a


def upper(at,slope):
    return dict(end=at-timedelta(minutes=30),known=at-timedelta(minutes=29),
                slope=Decimal(slope),source='upper',previous='prior')


def test_slope_flags_require_strict_prior_and_nonzero_alignment():
    at=datetime(2025,1,9,2,tzinfo=timezone.utc)
    proof={'30m':upper(at,'-0.2'),'60m':upper(at,'+0.1')}
    assert a.upper_alignment(at,'SHORT',proof)=={'30m':'WITH_TRADE','60m':'AGAINST_TRADE'}
    assert a.upper_alignment(at,'LONG',proof)=={'30m':'AGAINST_TRADE','60m':'WITH_TRADE'}
    proof['60m']['known']=at
    assert a.upper_alignment(at,'SHORT',proof)['60m']=='UNPROVEN'
    proof['60m']=upper(at,'0')
    assert a.upper_alignment(at,'SHORT',proof)['60m']=='FLAT'
    assert a.upper_alignment(at,'SHORT',{})=={'30m':'UNPROVEN','60m':'UNPROVEN'}


def test_filter_changes_only_three_fields_for_opening_and_keeps_old_waits():
    row=dict(side='SHORT',action='OPEN_SHORT',before_range='OPEN_SHORT',geometry='NEAR',
             evidence='original',scale_source='source',range_reason='P17_RANGE_EXIT_CONFIRMED',reason='rank59')
    mixed={'30m':'WITH_TRADE','60m':'UNPROVEN'}
    candidate=a.observe_filtered(row,mixed)
    assert candidate['action']==candidate['before_range']=='OBSERVE'
    assert candidate['reason']==a.REASON
    assert {k for k in row if row[k]!=candidate[k]}==a.ALLOWED_DELTA
    assert a.paired.pick(row,candidate,())==row
    assert a.observe_filtered(row,{'30m':'WITH_TRADE','60m':'WITH_TRADE'})==row
    for action in ('WAIT_OPENING_RANGE','WAIT_EVIDENCE','DO_NOT_OPEN','OBSERVE'):
        unchanged=dict(row,action=action)
        assert a.observe_filtered(unchanged,mixed)==unchanged


@pytest.mark.skipif(not (a.gate.OUTPUT/(a.paired.model.GATE_REVIEW+'.json')).is_file(),
                    reason='Requires the fixed opened market archives')
def test_reproduce_signal_and_answered_receipts(tmp_path):
    result=a.study(tmp_path)
    value=a.chain.read(result.parent,result.stem)
    assert value['signals']=='f45bbb5897b9e89416c2dfc60f991dbb70ad5930eb050c46324c7e9b6c5b0f7e'
    assert value['market']=='dd5c447a176515340eb81ec646c70dcbc3a8ce41b6dd3ba580b132654daf96bf'
    assert value['scale']=='76138707b6bb6df5e5000a25235bfcee0515cb4297c5c9b1065499954cfc34d0'
    assert len(value['answered'])==35
    assert sum(r['answers']['original']['equal'] is not None for r in value['answered'])==32
    a31=next(r for r in value['answered'] if r['names']==['A31'])
    assert a31['answers']['original']['actual']=='OPEN_SHORT'
    assert a31['original']=='OPEN_SHORT' and a31['action']=='OBSERVE'
    assert a31['proof']['status']=={'30m':'WITH_TRADE','60m':'AGAINST_TRADE'}
