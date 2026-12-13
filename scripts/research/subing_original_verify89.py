"""Independent position, clock and receipt audit of the 89 long 60m quarter trial."""
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from dataclasses import asdict
from datetime import timedelta
from decimal import Decimal as D
from functools import lru_cache
from hashlib import sha256

from app.market_data.research_inputs import _wire, payload_hash
from app.market_data.aggregation import bucket_window_for_bar
from guiyi_quant.subing_original.account import OriginalAccount, _known_bounds, _quote
from scripts.research import subing_original_integrated87 as old_version
from scripts.research import subing_original_replay89 as candidate
from scripts.research import subing_original_stress88 as stress
from scripts.research import subing_original_verify87 as prior


ROOT, AT, TICK = prior.ROOT, prior.AT, prior.TICK
PLAN = '8ae8ee358f265fa5be8830c51300705d7b9ec3a816bcc3c59992fdae7434dd84'
REDUCE = 'QUARTER89_60M_FIRST_PREVIOUS_LOW_REDUCE'
ZERO = 'QUARTER89_60M_FIRST_PREVIOUS_LOW_ZERO_WHOLE_LOT'
B19 = 'B19_STRICT_MANAGING_CLOSE_THROUGH_EMA21'
A20 = frozenset(('A20_ACTIVE_MACD_REVERSE_REDUCE_ONE','A20_MANAGING_REVERSE_CROSS_REDUCE_ONE',
                 'B17_MANAGING_DEATH_CROSS_REDUCE_ONE'))
OUT = prior.s2.ob
MINUTE = timedelta(minutes=1)


def require(ok, why):
    if not ok:
        raise ValueError('VERIFY89_' + why)


@lru_cache(maxsize=1)
def _prepared():
    return candidate.chain.h.prepare(market_only=True)


def minute_bucket(market, mark):
    day=mark.trading_day
    windows=market.days[mark.contract,day]
    session,=[s for s in windows if s.start<mark.end<=s.end]
    bucket=bucket_window_for_bar(session,mark.frequency,mark.end)
    width=(bucket.end-bucket.start)//MINUTE
    require(bucket.end==mark.end and width>0,'COMPLETE_BUCKET')
    minutes=[market.minutes[mark.contract,bucket.start+i*MINUTE] for i in range(1,width+1)]
    candles=[m.execution.bar for m in minutes]
    require(all((b.physical_contract,b.trading_day,b.session_open_at)==(mark.contract,day,session.start) and
                b.confirmed_at<=m.received_at==b.bar_end<=mark.end and m.active_rank1 and b.observation_eligible
                for m,b in zip(minutes,candles,strict=True)),'PHYSICAL_BUCKET_PREFIX')
    actual=(candles[0].open,max(b.high for b in candles),min(b.low for b in candles),candles[-1].close,
            sum(b.volume for b in candles))
    market_tape=market.factors[mark.contract]
    i=bisect_left(market_tape.ends[mark.frequency],mark.end)
    frame=market_tape.data[mark.frequency][i]
    require(actual==tuple(D(frame[k]) for k in ('open','high','low','close','volume')) and
            frame['source']==mark.source and (mark.high,mark.low,mark.close)==actual[1:4], 'MINUTE_TO_60M_OHLCV')
    return dict(start=bucket.start,end=mark.end,width=width,source=mark.source,first=candles[0].source_identity,
                last=candles[-1].source_identity,ohlcv=actual,session=session.source_identity)


def first_previous_low(paths, market, report):
    """Consume the first actual 60m low break even when a stronger same-close action owns it."""
    timed = {(r['contract'],AT(r['at'])) for r in report['management'] if r['status']=='TIME_CLEAR'}
    result = {}
    for anchor,ctx in paths.items():
        path,ledger,marks,orders = (ctx[k] for k in ('path','ledger','marks','orders'))
        if path.side!='LONG':
            continue
        for at,row in sorted(marks.items()):
            if row['frequency']!='60m':
                continue
            close = ledger.closes[path.contract,at]
            require(close['position_id']==path.position,'PHYSICAL_MANAGER_OWNER')
            quantity = path.quantity(at)
            previous,current,_,cross,_,active = market.proof(dict(row,quantity=quantity),close,ledger,path)
            require(row.get('quantity',quantity)==quantity,'RECORDED_REMAINDER')
            if current.close>=previous.low:
                continue
            before = [r for r in orders if REDUCE not in r['reasons']]
            other = OUT.usable(before,ledger.orders,at,current.known_at)
            status = disposition(current.close,current.ema,quantity,cross,other,(path.contract,at) in timed)
            handover, = [value for value in ledger.approvals[path.position] if
                         AT(value['approval']['known_at'])==active.active_since and
                         value['approval']['to_frequency']=='60m']
            result[anchor] = dict(anchor=anchor, position_id=path.position, at=at, known_at=current.known_at,
                                  quantity=quantity, requested=quantity//4, reason=status, cross=cross,
                                  previous=asdict(previous),current=asdict(current),basis_since=active.active_since,
                                  previous_minutes=minute_bucket(market,previous),current_minutes=minute_bucket(market,current),
                                  handover=handover, blocked_by=other, timed=(path.contract,at) in timed)
            break
    return result


def disposition(close,ema,quantity,cross,other,timed):
    require(quantity>0,'POSITION_SIZE')
    if close<=ema:
        return 'NO_STRICT_ABOVE_EMA'
    if other or timed or cross=='DEATH':
        return 'PRESERVE_STRONGER_ACTION'
    return REDUCE if quantity//4 else ZERO


def quote_receipts(order, path, ledger, market, clocks, ticks):
    contract,known = order['contract'],AT(order['confirmed_at'])
    order_id = order['intent_id']
    events = ledger.orders[order_id]
    require(events and events[0]['status']=='PENDING' and AT(events[0]['at'])==known,'SUBMIT_CLOCK')
    stamps = clocks[contract]
    offset=bisect_right(stamps,known)
    legs=[l for l in path.exits if l['decision_id']==order_id]
    fills=defaultdict(list)
    for fill in legs:
        fills[AT(fill['fill_at'])].append(fill)
    remaining,working_day = order['quantity'],None
    checked=[]
    for event in events[1:]:
        stamp=AT(event['at'])
        if event['status'] in ('SUPERSEDED','CANCELLED','EXPIRED'):
            require(stamp>=known and all(t<stamp for t in fills),'ORDER_TERMINATED')
            break
        while offset<len(stamps) and not OriginalAccount._eligible(market.rows[contract,stamps[offset]],known):
            offset+=1
        require(offset<len(stamps) and stamp==stamps[offset] and remaining>0,'FIRST_OR_NEXT_ELIGIBLE_MINUTE')
        offset+=1
        minute=market.rows[contract,stamp]
        bar,facts=minute.execution.bar,minute.execution.facts
        price,reason=_quote(minute,'LONG',False,ticks)
        if working_day!=bar.trading_day:
            reason=reason or _known_bounds(minute,remaining)
        if reason:
            require((event['status'],event['reason'])==('UNFILLED',reason) and stamp not in fills,'REJECTION')
        else:
            quantity=min(remaining,int(bar.volume))
            observed=fills.pop(stamp,[])
            require(quantity>0 and sum(x['quantity'] for x in observed)==quantity and
                    all(D(x['price'])==price and x['fee_source']==facts.fees.source_id for x in observed),
                    'ACTUAL_REDUCTION_QUANTITY_OR_FEE_SOURCE')
            remaining-=quantity
            require((event['status'],event['reason'])==(('PARTIAL','EXIT_OBLIGATION_RETAINED') if remaining else
                                                        ('FILLED','REDUCE')), 'TERMINAL_REDUCTION')
            working_day=bar.trading_day
        checked.append(dict(at=stamp,source=bar.source_identity,quote=price,status=event['status'],reason=event['reason'],
                            order_remaining=remaining,held_quantity=path.quantity(stamp)))
    require(not fills,'UNMAPPED_REDUCTION_FILL')
    return dict(order=order, events=events,steps=checked,fills=legs,unfilled=remaining)


def follow(ctx, at, market):
    path,ledger,marks,orders=(ctx[k] for k in ('path','ledger','marks','orders'))
    checked=[]
    for order in sorted(orders,key=lambda r:AT(r['confirmed_at'])):
        reasons=set(order['reasons'])
        known=AT(order['confirmed_at'])
        if known<=at or not (B19 in reasons or reasons&A20):
            continue
        stamp=known-TICK
        row=marks[stamp]
        before=path.quantity(stamp)
        _,mark,_,direction,_,_=market.proof(dict(row,quantity=before),ledger.closes[path.contract,stamp],ledger,path)
        if B19 in reasons:
            require(order['action']=='CLEAR' and order['quantity']==before and mark.close<mark.ema,'B19_RECEIPTED_REMAINDER')
        else:
            require(order['action']=='REDUCE' and order['quantity']==1 and before>1 and direction=='DEATH',
                    'A20_ONE_FROM_ACTUAL_REMAINDER')
        fills=[f for f in path.exits if f['decision_id']==order['intent_id']]
        require(all(AT(f['fill_at'])>known for f in fills),'LATER_FOLLOW_ON_RECEIPT')
        checked.append(dict(at=stamp,known=known,before=before,action=order['action'],quantity=order['quantity'],
                            reasons=order['reasons'],receipts=fills,
                            after=path.quantity(AT(fills[-1]['fill_at'])) if fills else None))
    return checked


def prefix(old,new,checked):
    positive=[r for r in checked if r['reason']==REDUCE]
    if not positive:
        return None
    clock=positive[0]['known_at']
    id_=positive[0]['receipt']['order']['intent_id']
    known=(stress.normalizer(old),stress.normalizer(new))
    commands=(old['ledger_commands'],new['ledger_commands'])
    i=next(i for i,c in enumerate(commands[1]) if c['command']['kind']=='SubmitExit' and
           c['command']['value']['obligation']['intent_id']==id_)
    require(commands[0][i]['after']>=commands[1][i]['after'] and
            known[0](commands[0][:i])==known[1](commands[1][:i]),'FIRST_COMMAND_PREFIX')
    for field,stamp,cut in (('attempts','known_at',clock),('preflight','known_at',clock),('fills','fill_at',clock),
                            ('order_events','at',clock),('management','at',clock-TICK)):
        a,b=([normalize(r) for r in report[field] if AT(r[stamp])<cut]
             for normalize,report in zip(known,(old,new),strict=True))
        # The candidate records zero-hand information at a previously waiting clock.
        if field=='management':
            zeros={(q['contract'],q['at']):q for q in new['quarter_reviews'] if q['reason']==ZERO}
            b=[row | {'reasons':zeros[row['contract'],row['at']]['original_reasons'],'status':'WAIT_EVIDENCE'}
               if (row['contract'],row['at']) in zeros else row for row in b]
        require(a==b,'PREFIX_'+field.upper())
    return dict(known=clock, anchor=positive[0]['anchor'], previous_commands=i, offset=commands[1][i]['after'])


def terminal(report):
    fee=sum((D(r['fee']) for r in report['fills']),D(0))
    gross=sum((D(r['gross']) for r in report['fills']),D(0))
    final=report['daily'][-1]
    require((fee,gross,gross-fee)==(D(report['fees']),D(report['gross']),D(final['cash'])-1_000_000),
            'CASH_AND_FEE')
    qty=sum(lot['quantity'] for p in report['positions'] for lot in p['lots'])
    equity=D(final['equity'])-1_000_000
    require(qty==report['ending_lots']==final['open_quantity'] and equity==D(report['settled_net']),'ENDING_LOTS')
    return dict(fees=fee, cash=D(final['cash']), equity=equity, lots=qty,
                marks=D(final['equity'])-D(final['cash']), pending=report['pending_orders'])


def affected_entries(old,new):
    key=lambda r:(r['contract'],r['side'],r['at'])
    a,b=({key(r):r for r in report['attempts']} for report in (old,new))
    require(len(a)==len(b)==341 and a.keys()==b.keys(),'SAME_TECHNICAL_OPPORTUNITIES')
    rows=[]
    for anchor in sorted(a,key=lambda k:k[2]):
        x,y=a[anchor],b[anchor]
        if x['status']!=y['status']:
            result='P7' if any(r['status'].startswith('P7_') for r in (x,y)) else 'OCCUPANCY_OR_OTHER'
            rows.append(dict(anchor=anchor,cause=result,old=x['status'],new=y['status'],known=x['known_at']))
    return rows


def verify(old,new,*,prepared=None):
    """Verify same-cost reports without repeating the owning team's full native restore."""
    ticks=old['slippage_ticks']
    protocol()
    require(ticks in (1,2) and payload_hash(old)==old_version.PINS[ticks] and
            new['mode']==candidate.VERSION and new['protocol']==candidate.PLAN and old['run_id']!=new['run_id'] and
            all(old[k]==new[k] for k in ('slippage_ticks','arm','terms','factors','fee_factor','window','minute_count',
                'signals','signal_decisions','scale','proof','discipline')) and not new['withheld'],'PAIRED_IDENTITY')
    execution,factors,_=prepared if prepared is not None else _prepared()
    require(len(execution.rank1_by_day)==783 and str(max(execution.rank1_by_day))=='2026-03-31' and
            execution.sources['snapshot']==old['terms'],'AUTHORISED_INPUT')
    market=OUT.replay.Market(execution,factors)
    quote_market=candidate.chain.grid.retry.Market(execution)
    clocks=defaultdict(list)
    for c,t in quote_market.rows:
        clocks[c].append(t)
    paths=[prior.receipt_paths(r)[0] for r in (old,new)]
    selection=[first_previous_low(p,market,r) for p,r in zip(paths,(old,new),strict=True)]
    target=sorted((v for v in selection[1].values() if v['reason'] in (REDUCE,ZERO)), key=lambda r:r['at'])
    require(len(target)==len(new['quarter_reviews']),'UNDOCUMENTED_OR_EXTRA_QUARTER_ROOT')
    quarter_ids=set()
    result=[]
    for facts,declared in zip(target,new['quarter_reviews'],strict=True):
        anchor=facts['anchor']
        ctx=paths[1][anchor]
        path,ledger,orders,marks=(ctx[k] for k in ('path','ledger','orders','marks'))
        at,known=facts['at'],facts['known_at']
        own=[o for o in orders if REDUCE in o['reasons']]
        require(declared['policy']==new['management_policy'] and declared['contract']==anchor[0] and
                all(declared[k]==_wire(facts[k]) for k in ('position_id','at','known_at','basis_since','quantity',
                    'requested','reason','previous','current','handover')) and
                declared['original_reasons']==['ACTIVE_BASIS_PREVIOUS_LOW_UNCONFIRMED'] and
                marks[at]['reasons']==[facts['reason']] and
                marks[at]['status']==('EXIT_INTENT' if facts['requested'] else 'HOLD'),'CLAIMED_QUARTER_EVIDENCE')
        receipt=None
        if facts['reason']==REDUCE:
            order,=own
            quarter_ids.add(order['intent_id'])
            require(order==declared['order'] and order['action']=='REDUCE' and order['position_id']==path.position and
                    AT(order['confirmed_at'])==known and order['quantity']==order['remaining']==facts['requested'],
                    'POSITIVE_WHOLE_LOT_ORDER')
            receipt=quote_receipts(order,path,ledger,quote_market,clocks,ticks)
        else:
            require(not own and declared['order'] is None and facts['requested']==0,'ZERO_MUST_STAY_FLAT_ACTION')
        OUT.audit_receipts(path,{o['intent_id']:o for o in orders},ledger,quote_market.rows,new)
        left=paths[0].get(anchor)
        if left:
            OUT.audit_receipts(left['path'],{o['intent_id']:o for o in left['orders']},left['ledger'],quote_market.rows,old)
        end=path.closed
        old_end=left['path'].closed if left else None
        result.append(dict(facts,receipt=receipt,old_first=selection[0].get(anchor),later=follow(ctx,known,market),
                           old_later=follow(left,known,market) if left else [],
                           closed_net=D(end['net']) if end else None,old_closed_net=D(old_end['net']) if old_end else None))
    actual_ids={r['command']['value']['obligation']['intent_id'] for r in new['ledger_commands']
                if r['command']['kind']=='SubmitExit' and REDUCE in r['command']['value']['obligation']['reasons']}
    require(actual_ids==quarter_ids,'NO_UNEXPLAINED_QUARTER_COMMAND')
    shifted=affected_entries(old,new)
    return _wire(dict(protocol=PLAN,accounts=[payload_hash(old),payload_hash(new)],first=prefix(old,new,result),
                      quarter_reviews=result, first_breaks=[Counter(v['reason'] for v in rows.values()) for rows in selection],
                      selections=Counter(r['reason'] for r in result), entry_gate_changes=shifted,
                      entry_gate_counts=Counter(r['cause'] for r in shifted), terminal=[terminal(r) for r in (old,new)]))


def protocol():
    doc=(ROOT/'docs/research/subing-original-verify89.md').read_bytes()
    head,sep,_=doc.partition('\n## 结果\n'.encode())
    require(sep and sha256(head).hexdigest()==PLAN,'PROTOCOL')


def study():
    prepared=_prepared()
    return {t:verify(old_version.read(old_version.OUTPUT/'accounts',old_version.PINS[t]),
                     candidate.read(candidate.OUTPUT/'accounts',candidate.PINS[t]),prepared=prepared) for t in (1,2)}
