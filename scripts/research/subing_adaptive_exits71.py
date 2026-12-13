"""Reconcile management choices, physical execution and later opening gates."""
from collections import defaultdict
from decimal import Decimal as D
from hashlib import sha256

from app.market_data.research_inputs import _wire, payload_hash
from guiyi_quant import subing_original_risk28 as duration
from guiyi_quant import subing_original_risk29 as timing
from guiyi_quant.subing_original.account import _quote
from scripts.research import subing_adaptive_continuous56 as continuous
from scripts.research import subing_adaptive_cost52 as costs
from scripts.research import subing_adaptive_drag57 as drag
from scripts.research import subing_adaptive_legs66 as legs

f,t,AT = legs.f,legs.t,legs.AT
ROOT,ZERO = f.ROOT,D(0)
PLAN = '84a5d86541ed99146ff377b7592b326cda07cadacc7ba712cfbd017ef904a61f'
CONTINUOUS = '212cd7ca537afd5a74a10f9118878b61334d280c8b5c68b20270438988d44fb4'
OUTPUT = ROOT/'output/subing-adaptive-71/exits'


def check(ok, detail):
    if not ok:
        raise ValueError('EXITS71_'+detail)


def profile(report, supplied):
    factor_ticks = costs.PROFILES.get(report['costs'])
    fee = report.get('fee_factor',factor_ticks[0] if factor_ticks else None)
    entry = report.get('entry_ticks',report.get('slippage_ticks',factor_ticks[1] if factor_ticks else None))
    exit_ = report.get('exit_ticks',entry)
    known = None if fee is None or entry is None else (D(fee),entry,exit_)
    if supplied is not None:
        supplied = D(supplied[0]),supplied[1],supplied[2]
        check(known is None or known==supplied,'COST_IDENTITY')
    result = supplied if supplied is not None else known
    check(result is not None and result[0]>0 and all(type(x) is int and x>0 for x in result[1:]),'COST_PROFILE')
    return result


def fill_key(leg):
    return tuple(leg[k] for k in ('contract','side','fill_at','action','quantity'))


def matching_value(before,after,market):
    a,b = ({fill_key(x):x for x in path.legs} for path in (before,after))
    check(len(a)==len(before.legs) and len(b)==len(after.legs),'FILL_KEY')
    result = []
    for k in sorted(a.keys()&b.keys(),key=lambda x:x[2]):
        x,y = a[k],b[k]
        row = market.rows[k[0],AT(k[2])].execution
        move = drag.price_cash_effect(k[1],k[3]=='OPEN',k[4],row.facts.multiplier,D(y['price']),D(x['price']))
        fee = D(x['fee'])-D(y['fee'])
        result.append(dict(key=k,price_effect=move,fee_effect=fee,net=move+fee,source=row.bar.source_identity,
                           before_fee_kind=x['fee_kind'],after_fee_kind=y['fee_kind']))
    return result,len(a)==len(b)==len(result)


def manager_stamps(rows,ledger):
    """A completed technical decision can be followed by a duration clear on the same close."""
    stamped = {}
    for row in rows:
        key = row['contract'],AT(row['at'])
        timed = row['status']=='TIME_CLEAR'
        if (*key,False) in stamped or (*key,True) in stamped:
            technical = stamped.get((*key,False))
            allowed = {'60m':(duration.SIXTY_REASON,timing.HANDOVER_REASON),'1d':(duration.DAILY_REASON,)}
            check(timed and (*key,True) not in stamped and technical is not None
                  and technical['frequency']==row['frequency'] and len(row['reasons'])==1
                  and row['reasons'][0] in allowed.get(row['frequency'],()),'MANAGER_STAMP')
            close = ledger.closes.get(key)
            check(close is not None and close['frequency']==row['frequency']
                  and AT(close['confirmed_at'])==key[1]+t.base.p9.TICK,'DURATION_CLOSE')
            orders = [o for o in ledger.exits.values() if o['position_id']==close['position_id']
                      and o['contract']==key[0] and o['confirmed_at']==close['confirmed_at'] and o['action']=='CLEAR']
            check(len(orders)==1 and orders[0]['reasons']==row['reasons']
                  and orders[0]['quantity']==technical['quantity'],'DURATION_ORDER')
        stamped[(*key,timed)] = row
    return stamped


def group_book(report, market, cfg):
    factor,entry,exit_ = cfg
    if entry==exit_:
        rounds = f.audit_rounds(report,market,factor,entry)
    else:
        check(factor==1,'MIXED_FEE_PROFILE')
        rounds = legs.audit_rounds(report,market,(entry,exit_))
    ledger = f.holding.Ledger(report)
    stamped = manager_stamps(report['management'],ledger)
    auto = {x['obligation']['intent_id']:x['command'] for x in report['projections']['management_closes']
            if x['obligation'] is not None}
    return dict(report=report,rounds=rounds,ledger=ledger,snapshot=f.snapshot(report),
                orders=legs.obligation(ledger,report),manager=stamped,auto_orders=auto,cost=cfg)


def obligation_key(order):
    return order['confirmed_at'],order['action'],order['quantity'],tuple(order['reasons'])


def order_receipts(book,path,market):
    ledger,orders = book['ledger'],book['orders']
    owned = {ident for ident,order in orders.items() if order['position_id']==path.path.position}
    before,after = path.legs[0]['fill_at'],path.legs[-1]['fill_at'] if path.path.closed else None
    known_fills = defaultdict(list)
    for leg in path.legs[1:]:
        known_fills[leg['decision_id']].append(leg)
    owned.update(known_fills)
    # Native protection can emit an order without an explicit SubmitExit command.
    owned.update(k for k,events in ledger.orders.items() if k.startswith(path.path.position+':') and
                 events and events[0]['status']=='PENDING' and before<events[0]['at'] and
                 (after is None or events[0]['at']<after))
    result = defaultdict(list)
    for k in sorted(owned):
        order = orders.get(k)
        events = ledger.orders.get(k,[])
        pendings = [e for e in events if e['status']=='PENDING']
        check(len(pendings)<=1 and (order is not None or len(pendings)==1),'ORDER_SOURCE')
        origin = 'SUBMIT_EXIT' if k in ledger.exits else 'MANAGEMENT_CLOSE' if order is not None else 'NATIVE_EVENT_ONLY'
        at = order['confirmed_at'] if order is not None else pendings[0]['at']
        facts = []
        for ev in events:
            if (ev['status'],ev['reason'])!=('UNFILLED','SLIPPAGE_OUTSIDE_BAR'):
                continue
            mark = market.rows[path.path.contract,AT(ev['at'])]
            price,reason = _quote(mark,path.path.side,False,book['cost'][2])
            check(reason==ev['reason'],'UNFILLED_QUOTE')
            bar = mark.execution.bar
            facts.append(dict(at=AT(ev['at']),quote=price,low=bar.low,high=bar.high,source=bar.source_identity))
        strikes = known_fills.get(k,[])
        if pendings and not strikes:
            outcome = events[-1]['status']
        else:
            outcome = 'FILLED' if strikes else 'NO_PENDING_EVENT'
        semantic = obligation_key(order) if order is not None else (at,None,None,tuple(e['reason'] for e in pendings))
        result[at].append(dict(key=semantic,origin=origin,order=order,events=events,fills=strikes,outcome=outcome,
                               unfilled_quote=facts,protection_source=book['auto_orders'].get(k)))
    return result


def first_map_change(before, after, signature):
    for at in sorted(before.keys()|after.keys(),key=AT):
        a,b = before.get(at,()),after.get(at,())
        if sorted((signature(x) for x in a),key=repr)!=sorted((signature(x) for x in b),key=repr):
            return dict(at=at,before=a,after=b)
    return None


def management(book,path):
    contract, ledger = path.path.contract,book['ledger']
    result = defaultdict(list)
    end = AT(path.legs[-1]['fill_at']) if path.path.closed else None
    for (physical,at,_),r in book['manager'].items():
        if physical!=contract or at<path.path.entered or (end is not None and at>=end):
            continue
        mark = ledger.closes.get((contract,at))
        check(mark is None or mark['position_id']==path.path.position,'MANAGER_OWNER')
        known = mark['confirmed_at'] if mark else (at+t.base.p9.TICK).isoformat()
        sign = tuple(r[k] for k in ('status','frequency'))+tuple(r['reasons'])
        h = r.get('handover')
        if h:
            sign += (h['active_frequency'],h['active_since'])
        result[known].append(dict(key=sign,state=r,mark=mark))
    return result


def quote_shift(before,after):
    """Find a same obligation and same physical clock with a fill on one side and a native rejection on the other."""
    rows = []
    for x,y in ((before,after),(after,before)):
        reference = {item['key']:item for orders in x.values() for item in orders if item['order'] is not None}
        for orders in y.values():
            for target in orders:
                match = reference.get(target['key'])
                if match is None:
                    continue
                for witness in target['unfilled_quote']:
                    if any(AT(leg['fill_at'])==witness['at'] for leg in match['fills']):
                        rows.append(dict(at=witness['at'],filled=match,blocked=target,replayed_rejection=y is after))
    return sorted(rows,key=lambda x:x['at'])


def entry_state(book, anchor, market):
    snap = book['snapshot']
    attempt = snap[0][anchor]
    order = snap[1].get(attempt.get('request_id'),[])
    path = book['rounds'].get(anchor)
    if path:
        action,witness = 'FILLED',None
    else:
        ticks = book['cost'][1]
        action,witness = f.no_attempt_reason(anchor,snap,market,ticks,ticks)
    return dict(status=action,record=attempt,events=order,quote=witness,
                leg=path.legs[0] if path else None)


def first_entry_change(before,after):
    known = before['record']['known_at']
    check(known==after['record']['known_at'],'OPENING_CLOCK')
    if before['record']['status']!=after['record']['status']:
        return known
    def events(record):
        timeline = defaultdict(list)
        for row in record['events']:
            timeline[row['at']].append(row)
        return timeline
    delta = first_map_change(events(before),events(after),lambda row:(row['status'],row['reason']))
    if delta is not None:
        return delta['at']
    return min(x['leg']['fill_at'] for x in (before,after) if x['leg'] is not None)


def gate_trace(book,anchor,status):
    if status.startswith('P7') or ':P7' in status:
        return 'P7',book['risk']['blocked'].get(anchor)
    if 'OCCUPIED' in status or 'SAME_CLOCK' in status:
        at = anchor[2]
        held = [dict(anchor=k,lots=p.path.quantity(at)) for k,p in book['rounds'].items()
                if p.path.entered<=at and p.path.quantity(at)>0]
        clock = [x for x in book['report']['order_events'] if AT(x['at'])==at]
        return 'OCCUPIED_OR_SAME_CLOCK',dict(held=held,events=clock)
    if 'SLIPPAGE_OUTSIDE_BAR' in status:
        return 'OPEN_QUOTE',None
    return status,None


def fill_stream(path):
    out = defaultdict(list)
    for leg in path.legs:
        out[leg['fill_at']].append(leg)
    return out


def common_trace(left,right,a,b,market):
    matching, same = matching_value(a,b,market)
    price = sum((x['price_effect'] for x in matching),ZERO)
    fee = sum((x['fee_effect'] for x in matching),ZERO)
    x,y = order_receipts(left,a,market),order_receipts(right,b,market)
    order = first_map_change(x,y,lambda row:row['key'])
    operative = first_map_change(x,y,lambda row:row['key'][:3])
    manager = first_map_change(management(left,a),management(right,b),lambda row:row['key'])
    fills = fill_stream(a),fill_stream(b)
    schedule = first_map_change(*fills,fill_key)
    money = first_map_change(*fills,lambda leg:(fill_key(leg),leg['price'],leg['fee'],leg['gross']))
    quote = quote_shift(x,y)
    group = 'SAME_LEG_SCHEDULE'
    if same:
        check(schedule is None,'SCHEDULE_PARITY')
        if order or manager:
            group = 'SAME_SCHEDULE_DIFFERENT_DECISION'
    elif fill_key(a.legs[0])!=fill_key(b.legs[0]):
        group = 'COMMON_OPENING_TIME_OR_SIZE_CHANGED'
    elif quote and (not operative or quote[0]['at']<AT(operative['at'])) and quote[0]['at']<=AT(schedule['at']):
        group = 'SAME_OBLIGATION_QUOTE_DELAY'
    elif operative and AT(operative['at'])<AT(schedule['at']):
        group = 'MANAGEMENT_OBLIGATION_CHANGED'
    else:
        group = 'EXECUTION_PATH_OTHER_OR_UNPROVEN'
    return dict(group=group,matched_price=price,matched_fee=fee,matched_legs=matching,
                first_manager=manager,first_obligation=order,first_operative_obligation=operative,
                first_fill=money,first_schedule=schedule,quote_delays=quote)


def attribute(reference_report, replay_report, market, *, before_cost=None, after_cost=None):
    """Compare audited wire reports on the same ranked physical JM execution input."""
    a,b = reference_report,replay_report
    check(a['run_id']!=b['run_id'] and a['signal_decisions']==b['signal_decisions'] and
          a['signals']==b['signals']==payload_hash(a['signal_decisions']) and
          all(a[k]==b[k] for k in ('scale','terms','factors','minute_count','window')) and
          a['terms']==market.execution.sources['snapshot'] and
          a['minute_count']==len(market.rows) and max(market.execution.rank1_by_day).isoformat()<='2026-03-31',
          'PAIRED_INPUTS')
    left,right = (group_book(r,market,profile(r,k)) for r,k in ((a,before_cost),(b,after_cost)))
    for obj in (left,right):
        obj['risk'] = legs.frag.recognize_risk(obj['report'],obj['rounds'])
    signals = {(x['contract'],x['side'],AT(x['at'])) for x in a['signal_decisions'] if x['action'].startswith('OPEN_')}
    check(left['snapshot'][0].keys()==right['snapshot'][0].keys()==signals,'ATTEMPTS')
    def totals():
        return dict(count=0,net=ZERO,cash=ZERO,settlement_mark=ZERO,matched_price=ZERO,matched_fee=ZERO,residual=ZERO)
    groups,rows,opening = defaultdict(totals),[],[]
    first = dict(manager=None,obligation=None,operative_obligation=None,fill=None,opening=None)

    def remember(which, value, anchor):
        old = first[which]
        if value is not None and (old is None or AT(value['at'])<AT(old['at'])):
            first[which] = dict(value,anchor=anchor)

    for key in sorted(signals,key=lambda k:k[2]):
        old,new = left['rounds'].get(key),right['rounds'].get(key)
        p,q = entry_state(left,key,market),entry_state(right,key,market)
        metrics = legs.frag.difference(legs.frag.economics(old),legs.frag.economics(new))
        row = dict(anchor=key,**metrics)
        x,y = (tuple(fill_key(r['leg'])) if r['leg'] else None for r in (p,q))
        if x!=y or p['status']!=q['status']:
            changed = dict(anchor=key,at=first_entry_change(p,q),before=p,after=q)
            opening.append(changed)
            remember('opening',changed,key)
        if old and new:
            row.update(common_trace(left,right,old,new,market))
            for which in ('manager','obligation','operative_obligation','fill'):
                remember(which,row['first_'+which],key)
        elif old or new:
            gate,known = gate_trace(right if old else left,key,q['status'] if old else p['status'])
            row.update(group=('BASE_ONLY:' if old else 'REPLAY_ONLY:')+gate,gate_witness=known,
                       before_open=p,after_open=q,matched_price=ZERO,matched_fee=ZERO)
            leg = (old or new).legs[0]
            remember('fill',dict(at=leg['fill_at'],before=[leg] if old else [],after=[leg] if new else []),key)
        else:
            row.update(group='NO_OPEN_IN_EITHER',matched_price=ZERO,matched_fee=ZERO)
        row['residual'] = row['net']-row['matched_price']-row['matched_fee']
        if row['group'].startswith('SAME_') and row['group']!='SAME_OBLIGATION_QUOTE_DELAY':
            check(row['residual']==0,'EXACT_SCHEDULE_PRICE')
        total = groups[row['group']]
        total['count'] += 1
        for k in ('net','cash','settlement_mark','matched_price','matched_fee','residual'):
            total[k] += row[k]
        rows.append(row)
    net,cash = D(b['settled_net'])-D(a['settled_net']),D(b['daily'][-1]['cash'])-D(a['daily'][-1]['cash'])
    floating = net-cash
    check(tuple(sum(g[field] for g in groups.values()) for field in ('net','cash','settlement_mark'))==
          (net,cash,floating),'ACCOUNT_BRIDGE')
    return _wire(dict(net=net,cash=cash,settlement_mark=floating,groups=groups,rows=rows,opening_changes=opening,
                      first_difference=first,before_cost=left['cost'],after_cost=right['cost']))


def study():
    raw = (ROOT/'docs/research/subing-adaptive-exits71.md').read_bytes()
    head,marker,_ = raw.partition('\n## 结果\n'.encode())
    check(marker and sha256(head).hexdigest()==PLAN,'PROTOCOL')
    cases = {}
    old = f.holding.read(continuous.OUTPUT,CONTINUOUS)
    check(old['protocol']==continuous.PLAN,'CONTINUOUS_SOURCE')
    accounts = {(r['arm'],r['mode']):r['account'] for r in old['groups'] if r['cost']=='base'}
    # Source windows and fee tables already come from the fixed historical fold archives.
    market56 = f.retry.Market(continuous.merge_execution([continuous.w.prepare(n)[0] for n in continuous.FOLDS]))
    for arm,candidate in (('ref','short'),('A','short'),('ref','long')):
        ids = accounts[arm,'control'],accounts[arm,candidate]
        a,b = [f.holding.read(continuous.OUTPUT/'accounts',r) for r in ids]
        tag = arm+'_'+candidate
        cases[tag] = dict(accounts=ids,**attribute(a,b,market56))
        print(tag,cases[tag]['net'],flush=True)
    refs,_ = t.protocol()
    market60 = f.retry.Market(legs.h.prepare(market_only=True)[0])
    ids = tuple(refs[ticks][0] for ticks in (1,2))
    cases['rank59_cost'] = dict(accounts=ids,**attribute(refs[1][1],refs[2][1],market60))
    return legs.base.entry.store(OUTPUT,dict(protocol=PLAN,continuous=CONTINUOUS,history=(t.MAIN,t.STRESS),cases=cases))


if __name__=='__main__':
    print(study())
