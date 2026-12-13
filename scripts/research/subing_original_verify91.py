"""Independent qualification, order and money audit of 91 against the frozen 89 accounts."""
from bisect import bisect_right
from collections import Counter, defaultdict
from dataclasses import asdict
from decimal import Decimal as D
from hashlib import sha256
from itertools import zip_longest
import json

from app.market_data.research_inputs import _wire, payload_hash
from guiyi_quant.subing_original.account import OriginalAccount, _known_bounds, _quote
from scripts.research import subing_original_duties90 as duty
from scripts.research import subing_original_protection88 as by_minute
from scripts.research import subing_original_short90 as review90
from scripts.research import subing_original_verify89 as prev


ROOT, AT, TICK, OUT = prev.ROOT, prev.AT, prev.TICK, prev.OUT
CONTROL, STRESS = prev.candidate, prev.stress
PLAN = 'f91549c83cf600b7baa8177eee9d501bb09226a556a09642c54377ac266c1786'
REASONS = dict(zero='SHORT91_OLD_S1_FIRST_HIGH_ZERO_WHOLE_LOT', one='SHORT91_OLD_S1_FIRST_HIGH_REDUCE_ONE')
OLD_WAIT = OUT.S1_FIRST
S1 = OUT.receipts.S1_FILL
POLICY = 'subing_candidate91_jm_short_new_basis_first_high_v2'
REPLAY_MODE = 'subing_candidate91_jm_short_first_v2'
REPLAY_PLAN = '8a9ae7a12d3da853a39cc5e9b0629b046ebcae96559607156f1d6233928cf6ef'
MATCHED = ('terms','factors','costs','fee_factor','slippage_ticks','scale','proof','signals','signal_decisions',
           'arm','window','minute_count','discipline')


def require(ok, code):
    if not ok:
        raise ValueError('VERIFY91_'+code)


def permitted(*, opened, remainder, prior_is_s1, close, high, ema, first, cross, orders, stronger):
    return ((opened,remainder)==(4,3) and prior_is_s1 and high<close<=ema and first and
            cross!='GOLDEN' and not orders and not stronger)


def handover_prefix(ctx, market, since, first_mark):
    path,ledger,orders,marks=(ctx[k] for k in ('path','ledger','orders','marks'))
    signed,=[p for p in ledger.approvals[path.position] if AT(p['approval']['known_at'])==since]
    before=since-TICK
    physical=market.proof(marks[before] | {'quantity':path.quantity(before)},ledger.closes[path.contract,before],ledger,path)
    _,bar,_,_,_,_=physical
    live=duty.order_witness(path,ledger,orders,before,bar.known_at)
    status,_,witness=duty.handover_duty(ctx,marks[before],before,market,{since:signed},live,physical)
    require(status==duty.TRANSFER and witness['safe'] and AT(witness['first_upper']['at'])==first_mark,
            'SHORT_P9_AND_FIRST_NEW_BUCKET')
    return signed,witness


def scan(contexts, report, market):
    """Observe first strict breaks even when an antecedent protection prevents the candidate."""
    reviews={}
    timed={(r['contract'],AT(r['at'])) for r in report['management'] if r['status']=='TIME_CLEAR'}
    for anchor,ctx in contexts.items():
        path,ledger,orders,marks=(ctx[k] for k in ('path','ledger','orders','marks'))
        if path.side!='SHORT':
            continue
        ordered={o['intent_id']:o for o in orders}
        visited=set()
        first_bar,last_bar={},{}
        for at,row in sorted(marks.items()):
            if row['frequency'] not in ('30m','60m'):
                continue
            close=ledger.closes[path.contract,at]
            previous,current,_,cross,_,period=market.proof(row | {'quantity':path.quantity(at)},close,ledger,path)
            since=period.active_since
            if not period.handover_evidence_id:
                continue
            require(close['position_id']==path.position and row.get('quantity',path.quantity(at))==path.quantity(at)
                    and (since not in last_bar or last_bar[since]==previous.end),'CONTIGUOUS_MANAGER_PREFIX')
            last_bar[since]=at
            first_bar.setdefault(since,at)
            if current.close<=previous.high or since in visited:
                continue
            visited.add(since)
            reductions=review90.fill_prefix(path,ledger,ordered,at,since)
            prior_s1=None
            if len(reductions)==1:
                history,=reductions
                leg=history['leg']
                order=ordered[history['order']]
                basis=ledger.period(path,history['known']-TICK)
                if (history['older_basis'] and S1 in order['reasons'] and order['quantity']==leg['quantity']==1 and
                        basis.active_frequency in ('15m','30m') and basis.active_since<AT(order['confirmed_at'])<
                        AT(leg['fill_at'])<since and
                        any(e['status']=='FILLED' and AT(e['at'])==AT(leg['fill_at']) for e in ledger.orders[order['intent_id']])):
                    prior_s1=dict(basis=(path.position,path.contract,basis.active_frequency,basis.active_since),
                                  intent=order['intent_id'],confirmed_at=history['known'],
                                  receipts=[(leg['fill_id'],AT(leg['fill_at']),1)])
            live=[o for o in duty.order_witness(path,ledger,orders,at,current.known_at)
                  if not set(o['order_reasons']).intersection(REASONS.values())]
            reason_scope=len(row['reasons'])==1 and row['reasons'][0] in (OLD_WAIT,*REASONS.values())
            if not permitted(opened=path.opening['quantity'],remainder=path.quantity(at),prior_is_s1=bool(prior_s1),
                             close=current.close,high=previous.high,ema=current.ema,first=True,cross=cross,orders=live,
                             stronger=(path.contract,at) in timed or not reason_scope or bool(row.get('handover'))):
                continue
            signed,transfer=handover_prefix(ctx,market,since,first_bar[since])
            key=(*anchor,at)
            require(key not in reviews,'DUPLICATE_ROOT')
            reviews[key]=dict(anchor=anchor,position_id=path.position,contract=path.contract,frequency=current.frequency,
                              at=at,known_at=current.known_at,basis_since=since,quantity=path.quantity(at),cross=cross,
                              previous=asdict(previous),current=asdict(current),prior_s1=prior_s1,handover=signed,
                              transfer=transfer,minutes=[by_minute.raw_bucket(market,b) for b in (previous,current)])
    return dict(sorted(reviews.items(),key=lambda x:x[0][-1]))


def eligibility(q,book):
    execution,factors,_=q
    require(execution.sources['snapshot']==book['terms'] and len(execution.rank1_by_day)==783 and
            str(max(execution.rank1_by_day))=='2026-03-31','PHYSICAL_WINDOW')
    return scan(prev.prior.receipt_paths(book)[0],book,OUT.replay.Market(execution,factors))


def quote(order, path, ledger, market, clocks, ticks):
    ident,known=order['intent_id'],AT(order['confirmed_at'])
    times=clocks[path.contract]
    minute_iter=(market.rows[path.contract,t] for t in times[bisect_right(times,known):])
    usable=(m for m in minute_iter if OriginalAccount._eligible(m,known))
    events=ledger.orders[ident]
    require(events and events[0]['status']=='PENDING' and AT(events[0]['at'])==known,'SUBMIT_EVENT')
    received=[r for r in path.exits if r['decision_id']==ident]
    attempts=[]
    for event in events[1:]:
        when=AT(event['at'])
        if event['status'] in ('SUPERSEDED','CANCELLED','EXPIRED'):
            require(not received and when>known,'UNFILLED_TERMINAL')
            break
        minute=next(usable,None)
        require(minute is not None and minute.received_at==when>known,'NEXT_ELIGIBLE_MINUTE')
        mark,facts=minute.execution.bar,minute.execution.facts
        price,refusal=_quote(minute,'SHORT',False,ticks)
        refusal=refusal or _known_bounds(minute,1)
        require((event['status'],event['reason'])==(('UNFILLED',refusal) if refusal else ('FILLED','REDUCE')),
                'NATIVE_QUOTE_RESULT')
        attempts.append(dict(at=when,source=mark.source_identity,price=price,refusal=refusal))
        if not refusal:
            leg,=received
            kind='close_today' if leg['trading_day']==path.opening['trading_day'] else 'close'
            require(event==events[-1] and path.quantity(when)==2 and D(leg['price'])==price and
                    AT(leg['fill_at'])==when and leg['quantity']==1 and D(leg['fee'])==facts.fees.amount(kind,price,facts.multiplier),
                    'ACTUAL_ONE_LOT_AND_FEE')
            break
    require(bool(received)==any(r['refusal'] is None for r in attempts),'COMPLETE_ORDER_RECEIPTS')
    return dict(order=order,events=events,attempts=attempts,receipts=received)


def follow(ctx, from_known, market, *, enforce_native=False):
    path,ledger,orders,marks=(ctx[k] for k in ('path','ledger','orders','marks'))
    order_by_id={r['intent_id']:r for r in orders}
    timeline=[]
    for order in sorted(orders,key=lambda o:AT(o['confirmed_at'])):
        known=AT(order['confirmed_at'])
        if known<=from_known:
            continue
        at=known-TICK
        before=path.quantity(at)
        after=[leg for leg in path.exits if leg['decision_id']==order['intent_id']]
        require(0<order['quantity']<=before and all(AT(r['fill_at'])>known for r in after),'FOLLOWING_RECEIPTS')
        if order['action']=='CLEAR':
            require(order['quantity']==before,'CLEAR_ACTUAL_REMAINDER')
        marks_row=marks.get(at)
        reasons=set(order['reasons'])
        if marks_row and (reasons&OUT.A20_ORDERS or OUT.B19 in reasons):
            _,mark,_,cross,_,_=market.proof(marks_row | {'quantity':before},ledger.closes[path.contract,at],ledger,path)
            if OUT.B19 in reasons:
                require(order['action']=='CLEAR' and mark.close>mark.ema,'FOLLOWING_B19')
            else:
                require((order['action'],order['quantity'],cross)==('REDUCE',1,'GOLDEN') and before>1,'FOLLOWING_A20')
        if enforce_native and reasons.intersection((review90.s3.S3,review90.s5.S5_SECOND)):
            active=ledger.period(path,at).active_since
            native_first=[leg for leg in path.exits if active<AT(leg['fill_at'])<=at and
                          S1 in order_by_id[leg['decision_id']]['reasons'] and
                          active<AT(order_by_id[leg['decision_id']]['confirmed_at'])<AT(leg['fill_at'])]
            require(len(native_first)==1 and native_first[0]['quantity']==1 and
                    native_first[0]['decision_id'] in order['evidence_ids'],'S3_S5_REQUIRES_NATIVE_S1_RECEIPT')
        timeline.append(dict(at=at,known=known,before=before,order=order,receipts=after,
                             after=path.quantity(AT(after[-1]['fill_at'])) if after else None))
    ending=path.closed
    return dict(exits=timeline,closed=ending,net=D(ending['net']) if ending else None)


def first_following_change(prior, candidate):
    def economic(row):
        order=row['order']
        return dict(known=row['known'],action=order['action'],quantity=order['quantity'],reasons=order['reasons'],
                    fills=[review90.transfer.fill_facts(x) for x in row['receipts']])

    if prior is None:
        return {'kind':'NOT_OPENED_IN_89'}
    for old,new in zip_longest(map(economic,prior['exits']),map(economic,candidate['exits'])):
        if old!=new:
            return dict(kind='LATER_EXIT_CHANGED',old=old,new=new)
    return None


def prefix(old,new,found,arm):
    normalize=list(map(STRESS.normalizer,(old,new)))
    left,right=(r['ledger_commands'] for r in (old,new))
    roots={(facts['contract'],_wire(facts['at'])):facts for facts in found}
    known=found[0]['known_at'] if found else None
    normalized=[norm(items) for norm,items in zip(normalize,(left,right),strict=True)]
    divergent=next(((i,a,b) for i,(a,b) in enumerate(zip_longest(*normalized)) if a!=b),None)
    idx=len(right) if divergent is None else divergent[0]
    if arm=='one' and found:
        ident=found[0]['quote']['order']['intent_id']
        require(divergent is not None and idx<len(right) and right[idx]['command']['kind']=='SubmitExit' and
                right[idx]['command']['value']['obligation']['intent_id']==ident and
                idx>0 and AT(right[idx]['command']['value']['obligation']['confirmed_at'])==known and
                AT(right[idx-1]['command']['value']['confirmed_at'])==known and
                (idx==len(left) or left[idx]['after']>=right[idx]['after']),'FIRST_COMMAND_CLOCK')
    if arm=='zero' and divergent:
        require(known is not None and idx>0 and
                any(r['command']['kind']=='ManagementClose' and AT(r['command']['value']['confirmed_at'])==known
                    for r in right[:idx]),'ZERO_FIRST_LEDGER_CHANGE_MUST_FOLLOW_MARK')
    whole=divergent is None
    for field,clock in [('management','at'),('fills','fill_at'),('order_events','at'),('attempts','known_at'),('preflight','known_at')]:
        boundary=known-TICK if known is not None and field=='management' else known
        values=[[norm(row) for row in book[field] if whole or AT(row[clock])<boundary]
                for norm,book in zip(normalize,(old,new),strict=True)]
        if arm=='zero' and field=='management':
            values[1]=[r | {'status':'WAIT_EVIDENCE','reasons':[OLD_WAIT]} if (r['contract'],r['at']) in roots else r for r in values[1]]
        require(values[0]==values[1],'FIRST_PREFIX_'+field.upper())
    return dict(known_at=known,commands=idx,all_commands_equal=whole,
                next_commands=divergent[1:] if divergent else None)


def verify(q, prior, new, arm):
    """Check both already-decoded reports; prepare with market_only=True."""
    require(arm in REASONS and new['short_arm']==arm and new['mode']==REPLAY_MODE and
            new['management_policy']==POLICY and new['protocol']==REPLAY_PLAN and
            prior['run_id']!=new['run_id'] and not new['withheld'] and all(prior[k]==new[k] for k in MATCHED),
            'IDENTITY_AND_FIXED_INPUTS')
    ticks=prior['slippage_ticks']
    require(ticks in (1,2) and payload_hash(prior)==CONTROL.PINS[ticks],'FROZEN_CONTROL')
    execution,factors,_=q
    require(execution.sources['snapshot']==prior['terms'] and len(execution.rank1_by_day)==783 and
            str(max(execution.rank1_by_day))=='2026-03-31','PHYSICAL_WINDOW')
    market=OUT.replay.Market(execution,factors)
    exchange=CONTROL.chain.grid.retry.Market(execution)
    clocks=defaultdict(list)
    for contract,stamp in exchange.rows:
        clocks[contract].append(stamp)
    for times in clocks.values():
        times.sort()
    before,after=(prev.prior.receipt_paths(r)[0] for r in (prior,new))
    old_roots=scan(before,prior,market)
    expected=scan(after,new,market)
    reason=REASONS[arm]
    recorded={(r['position_id'],AT(r['at'])):r for r in new['short_reviews']}
    require(len(recorded)==len(new['short_reviews'])==len(expected),'ROOT_COVERAGE')
    found,ids=[],set()
    for key,facts in expected.items():
        anchor=key[:3]
        ctx=after[anchor]
        path,ledger,orders,marks=(ctx[k] for k in ('path','ledger','orders','marks'))
        at,known=facts['at'],facts['known_at']
        r=recorded[path.position,at]
        require(r['arm']==arm and r['policy']==new['management_policy'] and r['reason']==reason and
                r['original_reasons']==[OLD_WAIT] and marks[at]['reasons']==[reason] and
                all(r[k]==_wire(facts[k]) for k in ('position_id','contract','frequency','at','known_at','basis_since',
                    'quantity','previous','current','handover','prior_s1')),'DECLARED_EVIDENCE')
        live=[o for o in orders if reason in o['reasons'] and AT(o['confirmed_at'])==known]
        outcome=None
        if arm=='one':
            order,=live
            require((r['requested'],marks[at]['status'])==(1,'EXIT_INTENT') and order==r['order'] and
                    (order['position_id'],order['action'],order['quantity'],order['remaining'])==(path.position,'REDUCE',1,1) and
                    order['evidence_ids']==[POLICY,facts['handover']['approval']['evidence_id'],facts['prior_s1']['intent'],
                                           facts['prior_s1']['receipts'][0][0],facts['previous']['source'],facts['current']['source']],
                    'DECLARED_ONE_ORDER')
            ids.add(order['intent_id'])
            outcome=quote(order,path,ledger,exchange,clocks,ticks)
        else:
            require(r['requested']==0 and r['order'] is None and not live and marks[at]['status']=='HOLD','ZERO_HAS_NO_ORDER')
        old_exit=follow(before[anchor],known,market) if anchor in before else None
        new_exit=follow(ctx,known,market,enforce_native=True)
        found.append(facts | dict(quote=outcome,old_root=key in old_roots,prior=old_exit,candidate=new_exit,
                                  first_following_change=first_following_change(old_exit,new_exit)))
    require(ids=={o['intent_id'] for ctx in after.values() for o in ctx['orders']
                  if set(o['reasons']).intersection(REASONS.values())},'NATIVE_ORDER_COVERAGE')
    for book,contexts in ((prior,before),(new,after)):
        for ctx in contexts.values():
            OUT.audit_receipts(ctx['path'],{o['intent_id']:o for o in ctx['orders']},ctx['ledger'],exchange.rows,book)
    economy=[prev.terminal(r) | {'drawdown':D(r['minute_drawdown']),
                  'relative_drawdown':CONTROL.chain.h.c.equity_path(r,execution)} for r in (prior,new)]
    start=prefix(prior,new,found,arm)
    if arm=='zero' and start['all_commands_equal']:
        require(old_roots.keys()==expected.keys(),'ZERO_PRESERVES_ELIGIBILITY')
        require(economy[0]==economy[1] and all(prior[k]==new[k] for k in ('daily','fees','gross','settled_net')),
                'ZERO_PRESERVES_ECONOMICS')
    paths=CONTROL.chain.h.c.compare_paths([prior],new)
    recovery=[[r['evidence']['known_at'] for r in book['projections']['recoveries']] for book in (prior,new)]
    return _wire(dict(protocol=PLAN,accounts=[payload_hash(r) for r in (prior,new)],arm=arm,ticks=ticks,
                      baseline_roots=list(old_roots),roots=found,prefix=start,
                      frequency=Counter(r['frequency'] for r in found),economy=economy,
                      delta=economy[1]['equity']-economy[0]['equity'], changed_paths=paths,
                      recovery_clocks=recovery,entry_gate_changes=prev.affected_entries(prior,new)))


def protocol():
    path=ROOT/'docs/research/subing-original-verify91.md'
    b,sep,_=path.read_bytes().partition('\n## 结果\n'.encode())
    require(sep and sha256(b).hexdigest()==PLAN,'PROTOCOL')


def study():
    from scripts.research import subing_original_replay91 as replay
    protocol()
    q=prev._prepared()
    return {f'{arm}-{ticks}':verify(q,CONTROL.read(CONTROL.OUTPUT/'accounts',CONTROL.PINS[ticks]),
                                   replay.read(replay.OUTPUT/'accounts',replay.PINS[ticks,arm]),arm)
            for ticks in (1,2) for arm in REASONS}


if __name__=='__main__':
    print(json.dumps(study(),sort_keys=True))
