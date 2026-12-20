"""Symmetric quote cohorts and visible account-state reconciliation for the frozen JM books."""
from collections import Counter, defaultdict
from decimal import Decimal as D
from hashlib import sha256

from app.market_data.research_inputs import _wire, payload_hash
from guiyi_quant.subing_original.account import _known_bounds, _quote
from scripts.research import subing_adaptive_pressure72 as pressure
from scripts.research import subing_original_chain71 as chain
from scripts.research import subing_original_streak73 as streak

exits, AT, ZERO = pressure.exits,pressure.AT,D(0)
ROOT = exits.ROOT
PLAN = 'b23c97bc2f1a511e629833e83a9c69387df787d2942650373ec881126a4be923'
OUTPUT = ROOT/'output/subing-adaptive-74/cohort'
SOURCE = pressure.PARENT
TERMINAL = streak.pause.s57.holding.ORDER_TERMINAL | {'SUPERSEDED'}
OUTSIDE = 'SLIPPAGE_OUTSIDE_BAR'


def check(ok,detail):
    if not ok:
        raise ValueError('COHORT74_'+detail)


def symmetric_quote(row,side,quantity):
    bar,facts = row.execution.bar,row.execution.facts
    check(side in ('LONG','SHORT') and facts.tick_size>0 and
          facts.limit_down<=bar.low<=bar.close<=bar.high<=facts.limit_up and
          all(x%facts.tick_size==0 for x in (bar.low,bar.close,bar.high,facts.limit_down,facts.limit_up)),'QUOTE_INTERVAL')
    pair = [dict(zip(('price','reason'),_quote(row,side,True,ticks),strict=True)) for ticks in (1,2)]
    one,two = pair
    point = (bar.close+two['price'])/2
    check(one['price']==point and not (one['reason'] is not None and two['reason'] is None),'ADVERSE_NESTING')
    bounds = _known_bounds(row,quantity)
    size = bar.volume>=quantity and bounds is None
    quote_shape = 'BOTH' if two['reason'] is None else 'ONE_ONLY' if one['reason'] is None else 'NEITHER'
    return dict(at=bar.bar_end,day=bar.trading_day,bar_source=bar.source_identity,terms=facts.source_id,
                tick_size=facts.tick_size,close=bar.close,low=bar.low,high=bar.high,volume=bar.volume,
                min_order=row.minimum_order,max_order=row.maximum_order,quantity=quantity,order_bound_issue=bounds,
                low_limit=facts.limit_down,high_limit=facts.limit_up,quotes=pair,shape=quote_shape,size_compatible=size)


def request_at(book,key,market):
    snapshot = book['snapshot']
    attempt = snapshot[0][key]
    request_id = attempt.get('request_id')
    out = dict(attempt=attempt,request=None,issued=False,terminal=None,first=None)
    if request_id is None:
        check(attempt['status']!='QUEUED','QUEUE_NO_REQUEST')
        return out
    req = book['requests'][request_id]
    receipts = snapshot[1][request_id]
    known = AT(req['confirmed_at'])
    check((req['contract'],req['side'],known)==(key[0],key[1],AT(attempt['known_at'])) and known>key[2] and
          req['quantity']==attempt['planned'] and D(req['risk_stop'])==D(attempt['stop']),'REQUEST_ID')
    submitted = [e for e in receipts if e['status']=='PENDING']
    check(len(submitted)<=1 and (not submitted or AT(submitted[0]['at'])==known),'PENDING_CLOCK')
    terminal = streak.opening_terminal(receipts)
    first = market.candidate_after(key[0],known)
    if submitted:
        check(terminal is not None,'TERMINAL_MISSING')
        if terminal['status']=='CANCELLED':
            check(first is None and terminal['reason']=='NO_LONGER_RANK1','CANCELLED_FIRST')
        else:
            check(first is not None and AT(terminal['at'])==first,'NOT_NATIVE_FIRST')
        path = book['rounds'].get(key)
        check((path is not None)==(terminal['status']=='FILLED') and
              (path is None or AT(path.legs[0]['fill_at'])==first),'FILL_FIRST')
    return dict(attempt=attempt,request=req,issued=bool(submitted),terminal=terminal,first=first)


def comparable(p,q):
    if not p['issued'] or not q['issued']:
        return 'ONLY_LOW_ISSUED' if p['issued'] else 'ONLY_HIGH_ISSUED' if q['issued'] else 'NEITHER_ISSUED'
    keys = ('contract','side','confirmed_at','quantity','evidence_id','protective_stop')
    if any(p['request'][k]!=q['request'][k] for k in keys) or D(p['request']['risk_stop'])!=D(q['request']['risk_stop']):
        return 'REQUEST_MISMATCH'
    if p['first'] is None and q['first'] is None:
        return 'NO_ACTIVE_PHYSICAL_MINUTE'
    if p['first']!=q['first']:
        return 'CLOCK_MISMATCH'
    return 'PAIRED_FIRST'


def actual_result(info):
    return info['terminal']['reason'] if info['terminal'] else info['attempt']['status']


def direct_group(bridge,same,p,q,quote,old,new):
    if old and new:
        return 'COMMON_'+bridge['group']
    if not old and not new:
        return 'NEITHER_FILLED'
    if old and same=='PAIRED_FIRST' and actual_result(q)==OUTSIDE:
        check(quote['shape']=='ONE_ONLY' and quote['size_compatible'],'LITERAL_QUOTE_EXCLUSION')
        return 'DIRECT_SAME_MINUTE_QUOTE'
    other = q if old else p
    return ('LOW_ONLY:' if old else 'HIGH_ONLY:')+actual_result(other)


def cohorts(attribution, low, high, market):
    A,B = low['report'],high['report']
    decisions = {(x['contract'],x['side'],AT(x['at'])) for x in A['signal_decisions'] if x['action'].startswith('OPEN_')}
    check(A['signal_decisions']==B['signal_decisions'] and A['signals']==B['signals']==payload_hash(A['signal_decisions']) and
          decisions==low['snapshot'][0].keys()==high['snapshot'][0].keys(),'COHORT_SIGNALS')
    bridge = {pressure.anchor(r['anchor']):r for r in attribution['rows']}
    check(bridge.keys()==decisions and len(bridge)==len(attribution['rows']),'BRIDGE_COVERAGE')
    rows, eligibility, observed = [],Counter(),Counter()
    for key in sorted(decisions,key=lambda k:k[2]):
        p,q = (request_at(b,key,market) for b in (low,high))
        old,new = (b['rounds'].get(key) for b in (low,high))
        if old and new:
            check(p['first']==q['first'],'COMMON_FILL_CLOCK')
        matched = comparable(p,q)
        quote = None
        if matched=='PAIRED_FIRST':
            quote = symmetric_quote(market.rows[key[0],p['first']],key[1],p['request']['quantity'])
            for label,info,eye in zip(('low','high'),(p,q),quote['quotes'],strict=True):
                terminal = info['terminal']
                if terminal['status']=='FILLED':
                    check(eye['reason'] is None and quote['size_compatible'],'NATIVE_FILL_'+label)
                if terminal['reason'] in (OUTSIDE,'EXCHANGE_LIMIT','LOCKED_LIMIT','ZERO_VOLUME'):
                    check(eye['reason']==terminal['reason'],'NATIVE_REJECTION_'+label)
            eligibility[quote['shape']]+=1
            observed[(quote['shape'],actual_result(p),actual_result(q))]+=1
        group = direct_group(bridge[key],matched,p,q,quote,old,new)
        cash = exits.legs.frag.difference(exits.legs.frag.economics(old),exits.legs.frag.economics(new))
        check(all(D(bridge[key][k])==cash[k] for k in ('net','cash','settlement_mark')),'ROUND_DELTA')
        unilateral = None
        if bool(old)!=bool(new):
            leg = (old or new).legs[0]
            unilateral = symmetric_quote(market.rows[key[0],AT(leg['fill_at'])],key[1],leg['quantity'])
            absent = high if old else low
            receipt = q if old else p
            if actual_result(receipt)==exits.t.base.p7.STREAK:
                check(key in absent['risk']['blocked'] and not receipt['issued'],'P7_PATH_EVIDENCE')
            if new:
                check(unilateral['shape']=='BOTH' and unilateral['size_compatible'],'HIGH_ONLY_MARKET_IS_NESTED')
            else:
                check(unilateral['shape'] in ('BOTH','ONE_ONLY') and unilateral['size_compatible'],'LOW_ONLY_MARKET')
        rows.append(dict(anchor=key,group=group,matched=matched,quote=quote,low=p,high=q,
                         unilateral_quote_only=unilateral,gate_witness=bridge[key].get('gate_witness'),
                         low_fill=old.legs[0] if old else None,high_fill=new.legs[0] if new else None,
                         matched_price=D(bridge[key]['matched_price']),matched_fee=D(bridge[key]['matched_fee']),**cash))
    return rows,dict(eligibility),[dict(quote=a,low=b,high=c,count=n) for (a,b,c),n in sorted(observed.items())]


def partition(rows,old,new):
    groups = defaultdict(list)
    for r in rows:
        groups[r['group']].append(r)

    def aggregate(items):
        def added(k):
            return sum((r[k] for r in items),ZERO)
        low = sorted((r for r in items if r['net']<0),key=lambda r:(r['net'],r['anchor'][2]))
        high = sorted((r for r in items if r['net']>0),key=lambda r:(-r['net'],r['anchor'][2]))
        net = added('net')
        return dict(count=len(items),net=net,cash=added('cash'),settlement_mark=added('settlement_mark'),
                    matched_price=added('matched_price'),matched_fee=added('matched_fee'),
                    gains=sum((r['net'] for r in high),ZERO),losses=sum((r['net'] for r in low),ZERO),
                    exclude_worst={n:net-sum((r['net'] for r in low[:n]),ZERO) for n in (1,3,5)},
                    exclude_best={n:net-sum((r['net'] for r in high[:n]),ZERO) for n in (1,3,5)},
                    worst=[r['anchor'] for r in low[:5]],best=[r['anchor'] for r in high[:5]])

    strata = {k:aggregate(v) for k,v in sorted(groups.items())}
    total = aggregate(rows)
    check((total['cash'],total['net'])==(D(new['daily'][-1]['cash'])-D(old['daily'][-1]['cash']),
                                       D(new['settled_net'])-D(old['settled_net'])),'ACCOUNT_BRIDGE')
    return dict(total=total,strata=strata)


def state_events(book):
    report = book['report']
    events,legs_at = defaultdict(list),defaultdict(list)
    owners,by_fill = {},{}
    for key,path in book['rounds'].items():
        owners[path.path.position] = key
        for leg in path.legs:
            check(leg['fill_id'] not in by_fill,'FILL_OWNER')
            by_fill[leg['fill_id']] = key
    for leg in report['fills']:
        key = by_fill[leg['fill_id']]
        at = AT(leg['fill_at'])
        events[at].append(('FILL',(key,leg)))
        legs_at[at].append(dict(anchor=key,leg=leg))
    for key,item in book['snapshot'][0].items():
        if item.get('request_id'):
            owners[item['request_id']] = key
    obligations = book['orders']
    for row in report['order_events']:
        identity = row['decision_id']
        if row['status']=='PENDING':
            if identity in obligations:
                o = obligations[identity]
                signature = (owners[o['position_id']],o['action'],o['quantity'],o['confirmed_at'],tuple(o['reasons']))
            elif identity in book['requests']:
                o = book['requests'][identity]
                signature = (owners[identity],'OPEN',o['quantity'],o['confirmed_at'],D(o['risk_stop']))
            else:
                # A native protective obligation may only have an event identity in the archive.
                reduced = identity.removeprefix(report['run_id']+':')
                signature = ('NATIVE_UNLINKED',reduced,row['contract'],row['at'],row['reason'])
            events[AT(row['at'])].append(('ORDER',(identity,signature)))
        elif row['status'] in TERMINAL:
            events[AT(row['at'])].append(('STATUS',identity))
    for identity, approvals in book['ledger'].approvals.items():
        for item in approvals:
            ap = item['approval']
            events[AT(ap['known_at'])].append(('HANDOVER',(owners[identity],ap['to_frequency'])))
    known,_,_ = streak.inventory(report)
    state = streak.timeline(known,report['projections']['recoveries'])
    stops = {v['at']:v['day'] for v in state['halts']}
    paused = None
    for r in state['transitions']:
        if r['at'] in stops:
            paused = stops[r['at']]
        elif r['kind']=='REVIEW' and r['allowed']:
            paused = None
        events[r['at']].append(('RISK',(r['count'],paused)))
    return events,legs_at


class View:
    def __init__(self):
        self.cash = D(1_000_000)
        self.lots = {}
        self.cost = {}
        self.frequency = {}
        self.orders = {}
        self.risk = 0,None

    def apply(self, events):
        for kind,value in events:
            if kind=='FILL':
                key,leg = value
                self.cash += D(leg['gross'])-D(leg['fee'])
                q = leg['quantity']
                if leg['action']=='OPEN':
                    check(not self.lots,'DOUBLE_OPEN')
                    self.lots[key] = q
                    self.cost[key] = D(leg['price']),leg['trading_day']
                    self.frequency[key] = '15m'
                else:
                    check(0<q<=self.lots.get(key,0),'EXIT_OWNER')
                    self.lots[key] -= q
                    if not self.lots[key]:
                        del self.lots[key],self.cost[key],self.frequency[key]
            elif kind=='ORDER':
                key,signature = value
                check(key not in self.orders,'WORKING_DUPLICATE')
                self.orders[key] = signature
            elif kind=='STATUS':
                self.orders.pop(value,None)
            elif kind=='HANDOVER':
                key,fre = value
                check(key in self.lots,'HANDOVER_OWNER')
                self.frequency[key] = fre
            elif kind=='RISK':
                self.risk = value
            else:
                raise ValueError('COHORT74_UNKNOWN_EVENT')

    def snapshot(self):
        return dict(inventory=tuple(sorted(self.lots.items())),managers=tuple(sorted(self.frequency.items())),
                    pending=tuple(sorted(self.orders.values(),key=repr)),risk=self.risk,cash=self.cash,
                    basis=tuple(sorted(self.cost.items())))


def reconciliation(low, high):
    low_clocks,low_fills = state_events(low)
    high_clocks,high_fills = state_events(high)
    a,b = View(),View()
    layers = {'inventory':('inventory',),'risk':('risk',),'book_and_risk':('inventory','managers','pending','risk'),
              'priced_state':('inventory','managers','pending','risk','cash','basis')}
    summary = {k:dict(first=None,first_merge=None,last=None,last_merge=None,divergences=0,merges=0) for k in layers}
    differing_legs = []
    same = dict.fromkeys(layers,True)
    for at in sorted(low_clocks.keys()|high_clocks.keys()):
        a.apply(low_clocks.get(at,()))
        b.apply(high_clocks.get(at,()))
        left,right = a.snapshot(),b.snapshot()
        for layer,parts in layers.items():
            parity = all(left[k]==right[k] for k in parts)
            if parity==same[layer]:
                continue
            row = summary[layer]
            snapshot = dict(at=at,before=left,after=right)
            if parity:
                row['merges']+=1
                if row['first_merge'] is None:
                    row['first_merge'] = snapshot
                row['last_merge'] = snapshot
            else:
                row['divergences']+=1
                row['last'] = snapshot
                if row['first'] is None:
                    row['first'] = snapshot
            same[layer] = parity
        if at in low_fills and at in high_fills:
            def leg_identity(items):
                return {(x['anchor'],x['leg']['contract'],x['leg']['action'],x['leg']['quantity']) for x in items}
            if leg_identity(low_fills[at])!=leg_identity(high_fills[at]):
                different_owner = {p['anchor'] for p in low_fills[at]}!={p['anchor'] for p in high_fills[at]}
                differing_legs.append(dict(at=at,owner_differs=different_owner,low=low_fills[at],high=high_fills[at]))
    for view,book in ((a,low),(b,high)):
        report = book['report']
        check(view.cash==D(report['daily'][-1]['cash']) and sum(view.lots.values())==report['ending_lots'] and
              len(view.orders)==report['pending_orders'] and view.risk==(dict(report['projections']['counters']).get('jm',0),
              dict(report['projections']['halted_products']).get('jm')),'TERMINAL_VIEW')
    return dict(layers=summary,terminal_equal=same,ending=dict(low=a.snapshot(),high=b.snapshot()),
                different_owner_or_action_at_shared_fill_clock=differing_legs)


def study():
    raw = (ROOT/'docs/research/subing-adaptive-cohort74.md').read_bytes()
    head,mark,_ = raw.partition('\n## 结果\n'.encode())
    check(mark and sha256(head).hexdigest()==PLAN,'PLAN')
    attr = exits.f.holding.read(exits.OUTPUT/'review',SOURCE)
    pins = [chain.PINS[chain.PROBE,t] for t in (1,2)]
    check((attr['parent'],attr['new'])==tuple(pins) and attr['protocol']==exits.PLAN,'SOURCE')
    reports = [chain.read(chain.OUTPUT/'accounts',k) for k in pins]
    prepared = chain.h.prepare(market_only=True)
    market = exits.f.retry.Market(prepared[0])
    check(len(market.execution.rank1_by_day)==783 and max(market.execution.rank1_by_day)==pressure.LAST and
          all(r['terms']==prepared[0].sources['snapshot'] for r in reports),'WINDOW')
    books = [exits.group_book(r,market,exits.profile(r,None)) for r in reports]
    for i,book in enumerate(books,1):
        chain.check_clocks(book['report'],market,book['rounds'])
        check(book['cost']==(D(1),i,i),'COSTS')
        book['requests'] = exits.f.retry.attempts(book['report'])[2]
        book['risk'] = exits.legs.frag.recognize_risk(book['report'],book['rounds'])
    rows,quotes,matrix = cohorts(attr,*books,market)
    group = partition(rows,*reports)
    check(len(rows)==341 and group['strata']['DIRECT_SAME_MINUTE_QUOTE']['count']==59,'FROZEN_SCOPE')
    return chain.store(OUTPUT,dict(protocol=PLAN,source=SOURCE,accounts=pins,rows=rows,
                                   comparable=Counter(r['matched'] for r in rows),quote_matrix=matrix,quotes=quotes,
                                   economics=group,reconciliation=reconciliation(*books)))


if __name__=='__main__':
    print(study())
