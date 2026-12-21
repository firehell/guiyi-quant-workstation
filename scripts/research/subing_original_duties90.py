"""Bind management waits to actual decisions and same-owner protection in the 89 accounts."""
from bisect import bisect_right
from collections import Counter
from dataclasses import asdict, replace
from decimal import Decimal as D
from hashlib import sha256
import json
import sys

from app.market_data.research_inputs import _wire, payload_hash
from guiyi_quant.subing_original.holding import HoldingPeriod
from scripts.research import subing_original_verify89 as prior


ROOT, AT, TICK = prior.ROOT, prior.AT, prior.TICK
OUT = prior.OUT
S2 = prior.prior.s2
PLAN = 'e11145100aae62d7759d1f8835c2b15d853335e9f6cd022224e07c5035c70e02'
GAP = 'ACTION_UNRESOLVED'
PENDING = 'ORDER_EFFECT_UNRESOLVED'
CLEAR = 'EXISTING_CLEAR_EXECUTED'
ONE = 'MATCHING_A20_REDUCTION_EXECUTED'
KNOWN = 'CONDITION_NOT_MET_IN_RESEARCH'
LAST = 'CONTINUE_KNOWN_LAST_LOT_RULE'
TRANSFER = 'APPROVED_HANDOVER'
OTHER = 'KNOWN_ORDER_PRIORITY'
LOW = 'ACTIVE_BASIS_PREVIOUS_LOW_UNCONFIRMED'
MACD = 'P9_MACD_OVERRIDE_ALREADY_APPROVED'
P9_WAITS = frozenset(('P9_HANDOVER_NONPOSITIVE_FLOATING', 'P9_HANDOVER_UPPER_UNPROVEN',
                      'P9_HANDOVER_UPPER_UNSUPPORTIVE', 'P9_HANDOVER_UPPER_ENDPOINT_UNPROVEN'))


def require(ok, why):
    if not ok:
        raise ValueError('DUTIES90_' + why)


def order_witness(path, ledger, orders, at, known):
    """Retain an obligation only if it exists in the evaluated clock prefix."""
    result=[]
    for order in OUT.usable(orders,ledger.orders,at,known):
        same_clock = [e for e in ledger.orders[order['intent_id']] if AT(e['at'])==known]
        if any(e['status'] in OUT.replay.ORDER_TERMINAL for e in same_clock):
            continue
        already = sum(r['quantity'] for r in path.exits if r['decision_id']==order['intent_id'] and AT(r['fill_at'])<=at)
        remaining = order['quantity']-already
        require(remaining>0,'LIVE_ORDER_REMAINDER')
        result.append(OUT.settled_order(order,path,at=at,outstanding=remaining))
    return result


def receipted_short_last_lot(path, orders, at, period):
    """Only the documented S1 first one and second two may establish this last lot."""
    if path.side!='SHORT' or path.quantity(at)!=1 or path.opening['quantity']!=4 or not period.handover_evidence_id:
        return False
    by_id={r['intent_id']:r for r in orders}
    legs=[r for r in path.exits if AT(r['fill_at'])<=at]
    first=[r for r in legs if OUT.receipts.S1_FILL in by_id[r['decision_id']]['reasons']]
    second=[r for r in legs if OUT.receipts.KEEP_ONE in by_id[r['decision_id']]['reasons']]
    if len(first)!=1 or sum(r['quantity'] for r in second)!=2 or first[0]['quantity']!=1:
        return False
    require(len({r['decision_id'] for r in second})==1,'SECOND_RECEIPT_ID')
    one,two=by_id[first[0]['decision_id']],by_id[second[0]['decision_id']]
    return (one['quantity']==1 and two['quantity']==2 and one['intent_id'] in two['evidence_ids'] and
            AT(one['confirmed_at'])<AT(first[0]['fill_at'])<AT(two['confirmed_at']) and
            all(AT(two['confirmed_at'])<AT(r['fill_at'])<period.active_since for r in second))


def appropriate_hold(reason, path, at, period, orders, strict):
    passive={OUT.FAR,OUT.A20_WAIT,'CONTINUE_ACTIVE_BASIS','KEEP_HOLDING_BASIS'}
    protect=OUT.S1_CARRY | {OUT.S1_FIRST,'S1_SECOND_HIGH_REMAINING_SIZE_UNCONFIRMED'}
    if not strict and path.quantity(at)==1 and OUT.A20_WAIT in reason and reason<=passive:
        return 'A20_LAST_LOT_WAIT_STRICT_EMA'
    if not strict and reason.intersection(protect) and reason<=protect | passive and \
            receipted_short_last_lot(path,orders,at,period):
        return 'S1_EXACT_REDUCTION_CHAIN_KEEPS_ONE'
    return None


def next_upper(market, mark, frequency):
    if frequency is None:
        return None
    sessions=tuple(s for s in market.sessions[mark.contract] if s.known_at<=mark.known_at)
    return S2.t5.first_complete_upper(frequency,sixth_end=mark.end,confirmed_at=mark.known_at,sessions=sessions)


def first_long_clock(path, market, handover, at, stop):
    period=HoldingPeriod(**(handover | {'active_since':AT(handover['active_since'])}))
    tape=market.factors[path.contract]
    ends=tape.ends[period.active_frequency]
    for end in ends[bisect_right(ends,at):bisect_right(ends,stop)]:
        row=market.minutes.get((path.contract,end))
        if row is None:
            continue
        windows=market.days[path.contract,row.execution.bar.trading_day]
        if all(s.known_at<=end+TICK for s in windows) and OUT.replay.base.p9._eligible_endpoint(period,windows,end):
            return end
    return None


def handover_duty(ctx,row,at,market,approvals,live,physical):
    path, ledger, orders, marks=(ctx[k] for k in ('path','ledger','orders','marks'))
    _,mark,gross,_,upper,period=physical
    known = mark.known_at
    approval = approvals.get(known)
    require(bool(approval)==bool(row.get('handover')),'P9_APPROVAL_MARK')
    frequency=S2.t5.HIGHER.get(mark.frequency)
    clock=next_upper(market,mark,frequency) if path.side=='SHORT' else None
    witness=S2.upper_input(market.factors[path.contract],mark,upper) if path.side=='SHORT' else None
    facts=dict(gross=gross, upper=witness, next_bucket=asdict(clock) if clock else None)
    if S2.S2 in row['reasons']:
        require(path.side=='SHORT','S2_SIDE')
        recent=[r | {'quantity':path.quantity(t)} for t,r in sorted(marks.items()) if t<=at][-6:]
        safe,six=S2.eligible_six(recent,path,ledger,market,orders,period.active_since)
        facts.update(safe=safe,six=six)
    if approval:
        a,target=approval['approval'],approval['target']
        require((a['position_id'],a['contract'],a['from_frequency'],a['to_frequency'],AT(a['known_at']))==
                (path.position,path.contract,mark.frequency,frequency,known) and not live and gross>0
                and period.active_since<AT(target['bar_end'])<=AT(target['confirmed_at'])<at,
                'APPROVAL_CLOCK_AND_PRESTATE')
        require(upper is not None and target==_wire(asdict(replace(upper,supports_holding=True)))
                and AT(a['target_bar_end'])==upper.bar_end,'NATIVE_TARGET')
        why='P9_RECORDED_APPROVAL'
        if not upper.supports_holding:
            require(path.side=='SHORT' and facts.get('safe') and witness and witness['witness'] and
                    witness['witness']['tests']==dict(price_below_ema=True,ema_falling=True,macd_bearish=False)
                    and a['evidence_id'].startswith(prior.prior.CANDIDATE_POLICY+':'),'RESEARCH_OVERRIDE_ONLY_DIF')
            why=MACD
        if path.side=='SHORT':
            require(facts.get('safe') is True and clock is not None,'SHORT_S2_SIX_AND_CALENDAR')
        first=next((r for t,r in sorted(marks.items()) if t>at),None)
        if path.side=='LONG':
            stop=AT(path.closed['exit'])-TICK if path.closed else max(s.end for s in market.sessions[path.contract])
            next_end=first_long_clock(path,market,row['handover'],at,stop)
        else:
            next_end=clock.end if not path.closed or clock.end<AT(path.closed['exit']) else None
        require((AT(first['at']),first['frequency'])==(next_end,frequency) if first else next_end is None,
                'CURRENT_MANAGER_HANDOVER_CLOCK')
        return TRANSFER,why,dict(facts,approval=approval,first_upper=first)
    if any(x['action']=='CLEAR' and x['expected']==path.quantity(at) for x in live):
        protection=next(x for x in live if x['action']=='CLEAR' and x['expected']==path.quantity(at))
        return (CLEAR if protection['settled'] else PENDING),'FULL_PROTECTION_HAS_PRIORITY',dict(facts,order=protection)
    if live:
        # While a non-clear exit is outstanding, the existing P9 transition cannot act on this clock.
        return OTHER,'P9_EXISTING_EXIT_HAS_PRIORITY',dict(facts,orders=live)
    if 'P9_HANDOVER_NONPOSITIVE_FLOATING' in row['reasons']:
        require(gross<=0,'P9_NONPOSITIVE_SOURCE')
    if gross<=0:
        return KNOWN,'P9_NONPOSITIVE_FLOATING',facts
    if frequency is None:
        return GAP,'P9_NO_REGISTERED_NEXT_MANAGER',facts
    if upper is None:
        return GAP,'P9_UPPER_INPUT_UNPROVEN',facts
    if not period.active_since<upper.bar_end<=upper.confirmed_at<at:
        return GAP,'P9_UPPER_CLOCK_UNPROVEN',facts
    if not upper.supports_holding:
        if path.side=='LONG':
            require('P9_HANDOVER_UPPER_UNSUPPORTIVE' in row['reasons'],'LONG_UPPER_VETO')
            return KNOWN,'P9_UPPER_PRICE_OR_EMA_UNSUPPORTIVE',facts
        tests=witness['witness']['tests'] if witness and witness['witness'] else None
        if tests and (not tests['price_below_ema'] or not tests['ema_falling']):
            return KNOWN,'P9_UPPER_PRICE_OR_EMA_UNSUPPORTIVE',facts
        if not facts.get('safe'):
            return GAP,'P9_S2_SAFE_PREFIX_UNPROVEN',facts
    if clock is None:
        return GAP,'P9_FIRST_UPPER_BUCKET_UNPROVEN',facts
    if not facts.get('safe'):
        return GAP,'P9_S2_SAFE_PREFIX_UNPROVEN',facts
    return GAP,'P9_APPROVAL_UNPROVEN',facts


def classify(ctx,row,at,market,approvals,physical):
    path,ledger,orders=(ctx[k] for k in ('path','ledger','orders'))
    previous,mark,_,cross,_,period=physical
    owns=order_witness(path,ledger,orders,at,mark.known_at)
    reason=set(row['reasons'])
    quantity=path.quantity(at)
    adverse=cross==('DEATH' if path.side=='LONG' else 'GOLDEN')
    strict=mark.close<mark.ema if path.side=='LONG' else mark.close>mark.ema
    full=next((x for x in owns if x['action']=='CLEAR' and x['expected']==quantity),None)
    require(not strict or full is not None,'STRICT_EMA_PRIORITY')
    require(OUT.B19 not in reason or strict,'B19_STRICT_EMA_SOURCE')
    if OUT.FAR in reason or OUT.A20_WAIT in reason or OUT.KEEP_EXIT in reason:
        require(adverse,'ACTUAL_ADVERSE_CROSS')
    if row.get('handover') or S2.S2 in reason or reason.intersection(P9_WAITS):
        return handover_duty(ctx,row,at,market,approvals,owns,physical)
    if full:
        return (CLEAR if full['settled'] else PENDING),'FULL_PROTECTION_HAS_PRIORITY',dict(order=full)
    if hold:=appropriate_hold(reason,path,at,period,orders,strict):
        return LAST,hold,{}
    if OUT.FAR in reason and quantity>1:
        one=next((x for x in owns if x['action']=='REDUCE' and x['expected']==1),None)
        if (one and reason <= {OUT.FAR,OUT.KEEP_EXIT,*one['order_reasons']}
                and reason <= {OUT.FAR,OUT.KEEP_EXIT,OUT.receipts.S1_FILL,*OUT.A20_ORDERS}):
            return (ONE if one['settled'] else PENDING),'A20_EXISTING_ONE_LOT',dict(order=one)
    if row['status']!='WAIT_EVIDENCE' and OUT.KEEP_EXIT in reason and OUT.FAR not in reason:
        require(owns,'PRIOR_REVERSE_ORDER')
        return OTHER,'ORDER_PRIORITY_RECONCILED',dict(orders=owns)
    if LOW in reason:
        require(path.side=='LONG' and mark.frequency=='60m' and mark.close<previous.low and not strict,'LOW_60M_SOURCE')
    if OUT.B16 in reason:
        require(path.side=='LONG' and mark.close<previous.low and not strict,'B16_SOURCE')
    if OUT.S1_FIRST in reason or OUT.S1_SECOND in reason:
        require(path.side=='SHORT' and mark.close>previous.high and not strict,'SHORT_HIGH_SOURCE')
    residual=reason-{OUT.FAR,OUT.KEEP_EXIT,'CONTINUE_ACTIVE_BASIS','KEEP_HOLDING_BASIS'}
    first=next((r for r in row['reasons'] if r in residual),None)
    return GAP,first or 'A20_REVERSE_DISTANCE_UNPROVEN',dict(orders=owns)


def position(ctx, key, round_, market, report, minutes):
    path,ledger,orders,marks=(ctx[k] for k in ('path','ledger','orders','marks'))
    OUT.audit_receipts(path,{r['intent_id']:r for r in orders},ledger,minutes,report)
    approvals={AT(r['approval']['known_at']):r for r in ledger.approvals[path.position]}
    rows,first,episodes=[],None,set()
    for at,row in sorted(marks.items()):
        reason=set(row['reasons'])
        if not (row['status']=='WAIT_EVIDENCE' or reason.intersection({OUT.FAR,OUT.KEEP_EXIT}) or row.get('handover')):
            continue
        closed=ledger.closes[path.contract,at]
        require(closed['position_id']==path.position,'SAME_POSITION_CLOSE')
        physical=market.proof(dict(row,quantity=path.quantity(at)),closed,ledger,path)
        previous,mark,gross,cross,upper,period=physical
        classification,why,witness=classify(ctx,row,at,market,approvals,physical)
        identity=(period.active_since,why)
        repeat=identity in episodes
        if classification in (GAP,PENDING):
            episodes.add(identity)
        recorded=dict(at=at,known=mark.known_at,reason=why,freq=row['frequency'],side=path.side,
                      quantity=path.quantity(at),source=mark.source,previous=previous.source,basis=period.active_since,
                      row_status=row['status'],reasons=row['reasons'],class_=classification,repeat=repeat,
                      cross=cross,close=mark.close,ema=mark.ema,previous_high=previous.high,previous_low=previous.low,
                      gross=gross,witness=witness)
        if first is None and classification in (GAP,PENDING):
            first=recorded
        rows.append(recorded)
    cut=None
    if first:
        minute=market.minutes[path.contract,first['at']]
        cut=prior.stress.inventory(round_.legs,path.side,first['at'],first['close'],minute.execution.facts.multiplier)
    return dict(anchor=key, closed=bool(path.closed), realized=round_.realized, floating=round_.floating,
                settled=round_.settled, open_at=path.entered, first=first, cut=cut, records=rows,
                episodes=len(episodes), legs=len(round_.legs))


def summarize(paths, report):
    counts,waits,cause,frequency,split=(Counter() for _ in range(5))
    for p in paths:
        witnessed=p['records']
        first=p['first']
        terminal='closed' if p['closed'] else 'open'
        counts[terminal+('_open_question' if first else '_settled_priority' if witnessed else '_no_warning')] += 1
        for r in witnessed:
            if r['row_status']=='WAIT_EVIDENCE':
                waits[r['class_']] += 1
            if r['class_'] in (GAP,PENDING) and r['repeat']:
                split['repeated_gap_rows'] += 1
        if first:
            cause[first['reason']]+=1
            frequency[first['freq']]+=1
            split['at_first']+=p['cut']['marked']
            split['after_first']+=p['settled']-p['cut']['marked']
        else:
            split['no_unresolved']+=p['settled']
    require(sum(waits.values())==sum(r['status']=='WAIT_EVIDENCE' for r in report['management']), 'ALL_WAIT_ROWS')
    require(sum(p['settled'] for p in paths)==D(report['settled_net'])==
            split['at_first']+split['after_first']+split['no_unresolved'],'ACCOUNT_BRIDGE')
    return dict(rounds=counts,wait_rows=waits,manager_gap_episodes=sum(p['episodes'] for p in paths),
                first_by_reason=cause,first_by_frequency=frequency,
                first_by_frequency_reason=[dict(frequency=f,reason=r,n=n) for (f,r),n in sorted(Counter(
                    (p['first']['freq'],p['first']['reason']) for p in paths if p['first']).items())],
                first_by_side=Counter(p['first']['side'] for p in paths if p['first']),split=split,
                all_flags=Counter(r['class_'] for p in paths for r in p['records']),
                s2_and_p9=Counter(r['reason'] for p in paths for r in p['records'] if
                    set(r['reasons']).intersection(P9_WAITS | {S2.S2}) or r['class_']==TRANSFER))


def audit(report,prepared):
    execution,factors,_=prepared
    ticks=report['slippage_ticks']
    require(ticks in (1,2) and payload_hash(report)==prior.candidate.PINS[ticks] and
            report['terms']==execution.sources['snapshot'] and str(max(execution.rank1_by_day))=='2026-03-31',
            'FROZEN_PHYSICAL_SCOPE')
    market=OUT.replay.Market(execution,factors)
    quote=prior.candidate.chain.grid.retry.Market(execution)
    rounds=prior.candidate.chain.grid.audit_rounds(report,quote,D(1),ticks)
    refs,approvals=prior.prior.receipt_paths(report)
    require(refs.keys()==rounds.keys(),'ROUND_SCOPE')
    paths=[position(ctx,k,rounds[k],market,report,quote.rows) for k,ctx in refs.items()]
    require(sum(len(p['marks']) for p in refs.values())+sum(r['status']=='TIME_CLEAR' for r in report['management'])==
            len(report['management']) and sum(p['legs'] for p in paths)==len(report['fills']),'ALL_MARKS_AND_FILLS')
    require(sum(r['class_']==TRANSFER for p in paths for r in p['records'])==len(approvals),'ALL_APPROVALS')
    return dict(account=payload_hash(report),summary=summarize(paths,report),paths=paths)


def comparison(one,two):
    a,b=({tuple(r['anchor']):r for r in report['paths']} for report in (one,two))
    equal=Counter()
    for key in a.keys()&b.keys():
        x,y=a[key]['first'],b[key]['first']
        group='BOTH_NO_ACTION_GAP' if not x and not y else 'ONLY_ONE_ACTION_GAP' if not x or not y else (
            'SAME_FIRST_GAP' if all(x[k]==y[k] for k in ('at','reason','freq')) else 'DIFFERENT_FIRST_GAP')
        equal[group]+=1
    return dict(common=len(a.keys()&b.keys()),one_only=len(a.keys()-b.keys()),two_only=len(b.keys()-a.keys()),groups=equal)


def study():
    doc=(ROOT/'docs/research/subing-original-duties90.md').read_bytes()
    head,sep,_=doc.partition('\n## 结果\n'.encode())
    require(sep and sha256(head).hexdigest()==PLAN,'PROTOCOL')
    prepared=prior._prepared()
    a,b=(audit(prior.candidate.read(prior.candidate.OUTPUT/'accounts',prior.candidate.PINS[t]),prepared) for t in (1,2))
    return _wire(dict(protocol=PLAN,one=a,two=b,common=comparison(a,b)))


if __name__=='__main__':
    data=study()
    print(json.dumps(data if sys.argv[1:]==['--full'] else
                     {k:data[k]['summary'] for k in ('one','two')} | {'common':data['common']},sort_keys=True))
