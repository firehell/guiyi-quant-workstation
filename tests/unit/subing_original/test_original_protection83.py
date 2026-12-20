from datetime import datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace

from scripts.research import subing_original_protection83 as audit


START = datetime.fromisoformat('2024-12-03T06:00:00+00:00')


def at(n):
    return START + timedelta(minutes=n)


def setup():
    orders = [
        dict(intent_id='one',position_id='p',contract='JM2501',action='REDUCE',quantity=1,
             confirmed_at=at(15).isoformat(),reasons=[audit.ob.receipts.S1_FILL],evidence_ids=[]),
        dict(intent_id='two',position_id='p',contract='JM2501',action='REDUCE',quantity=2,
             confirmed_at=at(30).isoformat(),reasons=[audit.ob.receipts.KEEP_ONE],evidence_ids=['one']),
    ]
    receipts = tuple(dict(fill_id=f'fill-{n}',decision_id=k,action='REDUCE',quantity=qty,fill_at=at(n).isoformat())
                     for n,k,qty in [(16,'one',1),(31,'two',2)])
    path = audit.ob.replay.Round(dict(decision_id='p',contract='JM2501',side='SHORT',quantity=4,fill_at=at(1).isoformat()),
                                 receipts,START.isoformat(),None)
    old = SimpleNamespace(active_since=at(1),active_frequency='15m')
    approval = dict(known_at=at(45).isoformat(),to_frequency='30m',position_id='p',contract='JM2501')
    ledger = SimpleNamespace(orders={r['decision_id']:[dict(at=r['fill_at'],status='FILLED')] for r in receipts},
                             approvals={'p':[dict(approval=approval,target=dict(confirmed_at=at(30).isoformat()))]},
                             period=lambda path,stamp: old)
    row = dict(at=at(60),known_at=at(60)+audit.TICK,basis_since=at(45),frequency='30m',quantity=1,
               close=Decimal('1090'),ema=Decimal('1091'),cross=None,status='WAIT_EVIDENCE',
               reasons=['S1_FIRST_REDUCTION_NOT_SETTLED'])
    return row,path,ledger,orders


def test_only_a_fully_receipted_prior_s1_1_plus_2_sequence_proves_last_lot():
    row,path,ledger,orders = setup()
    result = audit.proven_last_short(row,path,ledger,orders)
    assert (result['disposition'],result['quantity'],result['order'])==('HOLD',1,None)
    assert result['first']['own_receipts']==['fill-16']
    assert result['second']['own_receipts']==['fill-31']
    broken = [orders[0],dict(orders[1],evidence_ids=[])]
    assert audit.proven_last_short(row,path,ledger,broken) is None
    ledger.period = lambda path,stamp: SimpleNamespace(active_since=stamp-audit.TICK,active_frequency='15m')
    assert audit.proven_last_short(row,path,ledger,orders) is None


def test_special_last_lot_proof_does_not_override_same_clock_or_other_rules():
    row,path,ledger,orders = setup()
    assert audit.proven_last_short(dict(row,close=Decimal('1091.5')),path,ledger,orders) is None
    assert audit.proven_last_short(dict(row,close=Decimal('1091')),path,ledger,orders)['disposition']=='HOLD'
    alternate = dict(row,reasons=[*row['reasons'],'UNCONFIRMED_STRUCTURE'])
    assert audit.proven_last_short(alternate,path,ledger,orders) is None
    orders.append(dict(orders[0],intent_id='clear',action='CLEAR',confirmed_at=row['known_at'].isoformat()))
    ledger.orders['clear'] = []
    assert audit.proven_last_short(row,path,ledger,orders) is None


def test_retaining_a_hold_requires_an_actual_handover_outside_the_s4_scope():
    row,path,ledger,orders = setup()
    ledger.approvals['p'] = []
    assert audit.proven_last_short(row,path,ledger,orders) is None


def test_removing_one_confirmed_root_preserves_subsequent_and_earlier_gaps():
    left = [dict(at=at(10),technical=audit.ob.GAP),dict(at=at(11),technical=audit.ob.GAP),
            dict(at=at(12),technical=audit.ob.PENDING)]
    removed, remaining = audit.reclassify_gaps(left,{at(11):dict(disposition='HOLD')})
    assert [x['previous'] for x in removed]==[left[1]]
    assert remaining==[left[0],left[2]]
