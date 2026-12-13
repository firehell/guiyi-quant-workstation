from datetime import timedelta
from types import SimpleNamespace

from scripts.research import subing_original_duties90 as duties


NOW = duties.AT('2024-01-02T03:00:00+00:00')
MINUTE = timedelta(minutes=1)


def event(when, status):
    return dict(at=when.isoformat(),status=status)


def fill(order, when, quantity):
    return dict(decision_id=order,fill_at=when.isoformat(),quantity=quantity,fill_id=order)


def obligation(order, when, quantity, action, reasons=(), evidence_ids=()):
    return dict(intent_id=order,confirmed_at=when.isoformat(),quantity=quantity,action=action,
                reasons=reasons,evidence_ids=evidence_ids)


def test_later_clear_does_not_cover_earlier_decision_and_needs_own_receipts():
    known=NOW+duties.TICK
    prior=obligation('old',known,2,'CLEAR')
    future=obligation('future',known+MINUTE,1,'CLEAR')
    fills=[fill('old',NOW+MINUTE,1), fill('future',NOW+2*MINUTE,1)]
    path=SimpleNamespace(exits=fills)
    trace=SimpleNamespace(orders={'old':[event(known,'PENDING')], 'future':[event(known+MINUTE,'PENDING')]})
    received,=duties.order_witness(path,trace,[prior,future],NOW,known)
    assert received['order']=='old' and received['filled']==1 and not received['settled']
    trace.orders['old'].append(event(known,'SUPERSEDED'))
    assert duties.order_witness(path,trace,[prior,future],NOW,known)==[]


def test_protection_has_priority_but_p9_cannot_hide_an_open_question():
    mark=SimpleNamespace(known_at=NOW+duties.TICK,contract='JM2405',end=NOW,frequency='60m')
    path=SimpleNamespace(side='SHORT',quantity=lambda _: 3,contract='JM2405')
    ctx=dict(path=path,ledger=None,orders=[],marks={})
    row=dict(reasons=['P9_HANDOVER_NONPOSITIVE_FLOATING'],handover=None)
    physical=(None, mark, -1, None, None, None)
    market=SimpleNamespace(factors={'JM2405':None})
    disposition,why,_=duties.handover_duty(ctx,row,NOW,market,{},[],physical)
    assert (disposition,why)==(duties.KNOWN,'P9_NONPOSITIVE_FLOATING')
    live=[dict(action='CLEAR',expected=3,settled=False)]
    disposition,why,_=duties.handover_duty(ctx,row,NOW,market,{},live,physical)
    assert (disposition,why)==(duties.PENDING,'FULL_PROTECTION_HAS_PRIORITY')
    live[0]['settled']=True
    assert duties.handover_duty(ctx,row,NOW,market,{},live,physical)[0]==duties.CLEAR


def test_final_lot_requires_the_exact_prior_linked_s1_receipts():
    first=obligation('first',NOW-5*MINUTE,1,'REDUCE',(duties.OUT.receipts.S1_FILL,))
    second=obligation('second',NOW-3*MINUTE,2,'REDUCE',(duties.OUT.receipts.KEEP_ONE,),('first',))
    path=SimpleNamespace(side='SHORT',quantity=lambda _: 1,opening=dict(quantity=4),
                         exits=[fill('first',NOW-4*MINUTE,1),fill('second',NOW-2*MINUTE,2)])
    period=SimpleNamespace(handover_evidence_id='known',active_since=NOW-MINUTE)
    assert duties.receipted_short_last_lot(path,[first,second],NOW,period)
    assert not duties.receipted_short_last_lot(path,[first,dict(second,evidence_ids=())],NOW,period)
    period.handover_evidence_id=None
    assert not duties.receipted_short_last_lot(path,[first,second],NOW,period)


def test_s1_already_executed_one_lot_covers_a20_but_not_an_independent_s1_gap():
    known=NOW+duties.TICK
    pending=obligation('first',known,1,'REDUCE',(duties.OUT.receipts.S1_FILL,))
    path=SimpleNamespace(side='SHORT',quantity=lambda _: 4,exits=[fill('first',NOW+MINUTE,1)])
    ledger=SimpleNamespace(orders={'first':[event(known,'PENDING')]})
    ctx=dict(path=path,ledger=ledger,orders=[pending])
    physical=(SimpleNamespace(high=99),SimpleNamespace(close=100,ema=101,known_at=known),
              None,'GOLDEN',None,None)
    reasons=[duties.OUT.receipts.S1_FILL,duties.OUT.FAR,duties.OUT.KEEP_EXIT]
    row=dict(status='EXIT_INTENT',reasons=reasons)
    assert duties.classify(ctx,row,NOW,None,{},physical)[0]==duties.ONE
    row['reasons']=[duties.OUT.S1_SECOND,*reasons]
    verdict,reason,_=duties.classify(ctx,row,NOW,None,{},physical)
    assert (verdict,reason)==(duties.GAP,duties.OUT.S1_SECOND)


def test_frozen_89_accounts_reconcile_and_separate_coverage_from_first_gaps():
    report=duties.study()
    assert report['common']['groups']==dict(BOTH_NO_ACTION_GAP=134,ONLY_ONE_ACTION_GAP=2,SAME_FIRST_GAP=32)
    for key,rounds,gaps,clears,ones,approve,overrides in [('one',235,51,68,24,91,9),('two',191,35,56,18,71,5)]:
        book=report[key]
        summary=book['summary']
        assert len(book['paths'])==rounds and sum(summary['first_by_frequency'].values())==gaps
        assert summary['all_flags'][duties.CLEAR]==clears and summary['all_flags'][duties.TRANSFER]==approve
        assert summary['all_flags'][duties.ONE]==ones
        assert summary['s2_and_p9'][duties.MACD]==overrides
        assert summary['s2_and_p9']['P9_FIRST_UPPER_BUCKET_UNPROVEN']==2
        # Both final open positions still have executed management evidence and no unresolved first root.
        final,=[p for p in book['paths'] if not p['closed']]
        assert final['first'] is None and final['records']
