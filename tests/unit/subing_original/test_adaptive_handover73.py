from dataclasses import replace
from datetime import timedelta

import pytest

from guiyi_quant.subing_original.account import _quote
from scripts.research import subing_adaptive_handover73 as candidate
from scripts.research import subing_original_receipts72 as receipt

AT, D, TICK, ORIGINAL = receipt.AT, receipt.D, receipt.TICK, candidate.original
SHORT30 = '2024-06-20T01:30:00+00:00'
SHORT60 = '2024-11-27T03:30:00+00:00'
LONG60 = '2024-10-29T02:00:00+00:00'
LONG_A20 = '2025-07-15T03:30:00+00:00'
P3_TARGETS = (
    '2023-07-11T06:00:00+00:00', '2024-08-22T01:30:00+00:00', '2025-01-14T13:30:00+00:00',
    '2025-03-13T13:30:00+00:00', '2025-06-24T01:30:00+00:00',
)
ONE = timedelta(minutes=1)


@pytest.fixture(scope='module')
def frozen():
    return receipt.history.prepare(market_only=True),receipt.archive.read(receipt.SOURCE,receipt.ACCOUNTS[1])


def view(frozen, stamp, *, kind=candidate.ManagementReplay):
    (ex,physical,_), book = frozen
    at = AT(stamp)
    target, = (x for x in book['management'] if x['at']==stamp and x['status']!='TIME_CLEAR')
    contract = target['contract']
    raw_fills = {x['fill_id']:x for x in book['fills']}
    episode, = (x for x in book['closed'] if x['contract']==contract and
                AT(x['entry'])<at<AT(x['exit']))
    original_legs = tuple(receipt.typed_fill(raw_fills[k]) for k in episode['legs'])
    opening = original_legs[0]
    legs = {x.fill_at:x for x in original_legs if x.fill_at<at}
    before = {AT(x['at']):x for x in book['management']
              if x['contract']==contract and opening.fill_at<=AT(x['at'])<at}
    tape = physical[contract]
    manager = kind('jm',contract,[session for day in ex.calendar if day.contract==contract
                                  for session in day.sessions], require_p9_handover=True)
    signal, = (x for x in book['attempts'] if x.get('request_id')==opening.decision_id)
    manager.queue(ORIGINAL.physical.EntryIntent(opening.decision_id,'jm',contract,opening.side,
                                               AT(signal['known_at']),'15m',AT(signal['at']),opening.trading_day))
    minutes = [x for x in ex.minutes if x.active_rank1 and x.execution.bar.physical_contract==contract and
               opening.fill_at<=x.execution.bar.bar_end<=at+timedelta(hours=6)]
    target_minute = None
    for minute in minutes:
        t = minute.execution.bar.bar_end
        if t==at:
            target_minute = minute
            break
        if fill := legs.get(t):
            manager.receive(fill)
        if mark := before.get(t):
            freq = manager.state.period.active_frequency
            prev,cur = tape.pair(freq,t)
            gross = D(1 if opening.side=='LONG' else -1)*manager.state.quantity*(
                minute.execution.bar.close-opening.price)*minute.execution.facts.multiplier
            step = manager.completed(prev,cur,gross_floating=gross,upper=tape.upper(freq,t,opening.side))
            assert step['status']==mark['status'] and list(step['reasons'])==mark['reasons']
    assert target_minute is not None and manager.state.period.active_frequency==target['frequency']
    prev,cur = tape.pair(target['frequency'],at)
    assert cur.close==target_minute.execution.bar.close
    return manager, prev, cur, minutes, opening


@pytest.mark.parametrize('kind', [candidate.ManagementReplay,candidate.NarrowManagementReplay])
@pytest.mark.parametrize(('stamp','reason','quantity'),[
    (SHORT30,candidate.SHORT_REASON,3),(SHORT60,candidate.SHORT_REASON,2),(LONG60,candidate.LONG_REASON,3),
])
def test_new_basis_real_receipts_enable_exactly_one_lot(frozen,stamp,reason,quantity,kind):
    manager,prev,cur,minutes,opening = view(frozen,stamp,kind=kind)
    control,cprev,ccur,_,_ = view(frozen,stamp,kind=ORIGINAL.ManagementReplay)
    assert control.completed(cprev,ccur)['exit'] is None
    order = manager.completed(prev,cur)['exit']
    assert order.quantity==order.remaining==1 and order.reasons==(reason,)
    assert kind.candidate_policy in order.intent_id and kind.candidate_policy in order.evidence_ids
    assert manager.state.quantity==quantity and manager.pending==order
    assert order.confirmed_at==cur.known_at==cur.end+TICK and prev.known_at<cur.end
    assert any(x.fill_id in order.evidence_ids and x.period<manager.state.period.active_since
               for x in manager._prior_reductions)
    for minute in minutes:
        at = minute.execution.bar.bar_end
        if cur.end<at:
            price, rejection = _quote(minute,opening.side,False,1)
            if rejection is None and minute.execution.bar.volume>=1:
                break
    else:
        pytest.fail('no physical next quote in the opened market prefix')
    fees = minute.execution.facts.fees
    fee_kind = 'close_today' if opening.trading_day==minute.execution.bar.trading_day else 'close'
    multiplier = minute.execution.facts.multiplier
    receipt_fill = replace(opening,decision_id=order.intent_id,action='REDUCE',quantity=1,price=price,
                           fee=price*multiplier*getattr(fees,fee_kind+'_rate'),fee_kind=fee_kind,
                           gross=D(1 if opening.side=='LONG' else -1)*(price-opening.price)*multiplier,
                           bar_end=at,fill_at=at,trading_day=minute.execution.bar.trading_day,
                           bar_source=minute.execution.bar.source_identity,execution_source=minute.execution.facts.source_id,
                           fee_source=fees.source_id,fill_id=opening.fill_id+':candidate-proof')
    manager.receive(receipt_fill)
    assert manager.state.quantity==quantity-1 and manager.pending is None
    if opening.side=='SHORT':
        assert manager.cursor.first_high_fills==(receipt_fill.fill_id,)
    if opening.side!='SHORT':
        return
    next_end = min(t for t in manager.endpoints[cur.frequency] if t>cur.end)
    another = replace(cur,end=next_end,known_at=next_end+TICK,close=cur.high+D(1),
                      high=cur.high+D(2),ema=cur.high+D(3))
    assert manager.completed(cur,another)['exit'] is None
    assert manager.state.quantity==quantity-1


def test_no_old_extreme_receipt_or_same_clock_receipt_cannot_qualify(frozen):
    manager,prev,cur,_,_ = view(frozen,LONG_A20)
    assert manager.state.quantity==3 and manager._prior_reductions==()
    assert manager.completed(prev,cur)['exit'] is None
    manager,prev,cur,_,_ = view(frozen,SHORT30)
    manager._prior_reductions = tuple(replace(x,known_at=manager.state.period.active_since)
                                      for x in manager._prior_reductions)
    assert manager.completed(prev,cur)['exit'] is None


def test_ema_clear_and_existing_obligation_keep_priority_at_first_break(frozen):
    manager,prev,cur,_,_ = view(frozen,SHORT30)
    ema_bar = replace(cur,ema=cur.close-D('.000001'))
    clear = manager.completed(prev,ema_bar)['exit']
    assert clear.quantity==3 and ORIGINAL.rules.B19 in clear.reasons
    assert candidate.SHORT_REASON not in clear.reasons

    manager,prev,cur,_,opening = view(frozen,SHORT30)
    protect = candidate.ExitObligation('existing',opening.decision_id,opening.contract,'CLEAR',3,3,
                                       max(prev.known_at,manager.state.as_of)+TICK,('EXISTING_P9',),('proof',))
    manager.protect(protect)
    assert manager.completed(prev,cur)['exit']==protect


@pytest.mark.parametrize('stamp', P3_TARGETS)
def test_narrow_preserves_all_five_original_p3_zero_lot_actions(frozen,stamp):
    broad,p,c,_,_ = view(frozen,stamp)
    narrowed,np,nc,_,_ = view(frozen,stamp,kind=candidate.NarrowManagementReplay)
    held = narrowed.state.quantity
    wide_order = broad.completed(p,c)['exit']
    keep = narrowed.completed(np,nc)
    assert wide_order.reasons==(candidate.LONG_REASON,) and wide_order.quantity==1
    assert keep['status']=='HOLD' and keep['reasons']==('FIRST_REDUCTION_RECORDED_WITHOUT_WHOLE_LOT',)
    assert keep['exit'] is None and narrowed.state.quantity==held


def test_pending_candidate_is_not_resubmitted_on_same_basis_second_break(frozen):
    manager,prev,cur,_,_ = view(frozen,SHORT30)
    order = manager.completed(prev,cur)['exit']
    next_end = min(t for t in manager.endpoints[cur.frequency] if t>cur.end)
    second = replace(cur,end=next_end,known_at=next_end+TICK,close=cur.high+D(1),
                     high=cur.high+D(2),ema=cur.high+D(3))
    step = manager.completed(cur,second)
    assert step['status']=='EXIT_PENDING' and step['exit']==order
    assert manager.state.quantity==3
