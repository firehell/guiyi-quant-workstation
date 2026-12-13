from dataclasses import replace
from datetime import timedelta
from decimal import Decimal as D

import pytest

from guiyi_quant.subing_original_discipline import SessionProof
from guiyi_quant.subing_original_entry27 import management_reverse_action
from scripts.research import subing_adaptive_exits71 as paired
from scripts.research import subing_adaptive_priority78 as candidate
from scripts.research import subing_original_direct78 as audit


local_books = pytest.mark.skipif(
    not all((candidate.OUTPUT/'accounts'/(pin+'.json')).is_file() for pin in candidate.ACCOUNTS.values()),
    reason='Requires local sealed 78 accounts and physical JM inputs',
)


@pytest.fixture(scope='module')
def evidence():
    report = audit.report(candidate.ACCOUNTS)
    assert audit.payload_hash(report)=='527b45fdd9b1358be22454f244d96b4887a9bee645d4e3b5ad33731b15c09c41'
    return report


def test_direct_60_schedule_preserves_verified_short_session_completion():
    start = audit.AT('2024-12-03T09:00:00+08:00')
    close = start+timedelta(minutes=75)
    spec = SessionProof(start.date(),start,close,start-timedelta(minutes=1),'clock')
    ends = audit.schedule((spec,))
    assert list(ends)==[start+timedelta(hours=1),close]
    assert [row['length_minutes'] for row in ends.values()]==[60,15]
    with pytest.raises(ValueError,match='DIRECT78_SESSION'):
        audit.schedule((replace(spec,known_at=start+timedelta(minutes=1)),))


def test_p11_uses_current_remaining_gross_with_known_clear_priority():
    assert audit.duration_status(5,D(-1),False)=='P8_SIX_ENDS_NOT_REACHED'
    assert audit.duration_status(6,D(-1),False)==audit.p11.SIXTY_REASON
    assert audit.duration_status(7,D(-1),False)==audit.p11.SIXTY_REASON
    assert audit.duration_status(6,D(0),False)=='CURRENT_GROSS_NONNEGATIVE'
    assert audit.duration_status(6,D(-1),True)=='EXISTING_CLEAR_OWNS_ENDPOINT'
    opts = dict(quantity=1,position_side='SHORT',active_frequency='60m',completed_frequency='60m',cross_side='LONG')
    assert management_reverse_action(existing_exit=False,**opts)=='WAIT_MANAGEMENT_EMA'
    assert management_reverse_action(existing_exit=True,**opts)=='KEEP_EXISTING_EXIT'


@local_books
def test_frozen_qualification_and_actual_receipts_for_two_costs(evidence):
    assert {r['contract'] for r in evidence['eligibility']}=={'JM2309','JM2501'}
    qualified = {r['contract']:r['frequencies'] for r in evidence['eligibility']}
    assert set(qualified['JM2309'])=={'15m','60m'}
    assert qualified['JM2501']['30m']['independent_technical_qualification']
    one,two = evidence['account']
    early,occupied = one['cases']
    denied,late = two['cases']
    assert early['contract']=='JM2309' and late['contract']=='JM2501'
    assert occupied['path'] is None and occupied['block_evidence']['existing_positions'][0]['quantity']==2
    assert denied['path'] is None and denied['first_quote']['reason']=='SLIPPAGE_OUTSIDE_BAR'
    assert D(denied['first_quote']['price'])==1274 and D(denied['first_quote']['low'])==D('1274.5')
    fast, duration = early['path'],late['path']
    assert [r['count'] for r in fast['roots']]==[1,2,3,4]
    assert fast['roots'][-1]['first_high_cross'] and audit.proof.B19 in fast['roots'][-1]['technical']['reasons']
    assert [r['count'] for r in duration['roots']]==[1,2,3,4,5,6]
    assert [r['endpoint']['length_minutes'] for r in duration['roots']]==[30,60,60,60,15,60]
    assert D(duration['roots'][-1]['gross'])==-270 and duration['roots'][-1]['quantity']==3
    assert duration['roots'][-1]['technical']['status']=='HOLD'
    assert duration['roots'][-1]['duration_order']['reasons']==[audit.p11.SIXTY_REASON]
    assert [(r['fill']['action'],r['fill']['quantity']) for r in duration['receipts']]==[('OPEN',4),('REDUCE',1),('CLEAR',3)]
    assert D(duration['p14_checks'][0]['gross'])==-1200
    assert all(r['quantity_after']==0 for r in (fast['receipts'][-1],duration['receipts'][-1]))


@local_books
def test_same_clock_technical_and_p11_projections_require_owned_size_and_clock():
    original = audit.proof.replay.read(audit.PRIORITY_OUTPUT/'accounts',candidate.ACCOUNTS[2])
    ledger = audit.proof.replay.Ledger(original)
    at = audit.AT('2024-12-03T11:30:00+08:00')
    rows = [r for r in original['management'] if r['contract']=='JM2501' and audit.AT(r['at'])==at]
    states = paired.manager_stamps(rows,ledger)
    assert states['JM2501',at,False]['status']=='HOLD'
    assert states['JM2501',at,True]['reasons']==[audit.p11.SIXTY_REASON]
    with pytest.raises(ValueError,match='EXITS71_DURATION_ORDER'):
        paired.manager_stamps([dict(rows[0],quantity=4),rows[1]],ledger)
