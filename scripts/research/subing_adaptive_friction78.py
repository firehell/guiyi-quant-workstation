"""Attribute the four entry-only slippage edges on the frozen stress77 accounts."""
from collections import defaultdict
from decimal import Decimal as D
from hashlib import sha256

from app.market_data.research_inputs import _wire
from scripts.research import subing_adaptive_cohort74 as cohort
from scripts.research import subing_adaptive_stress77 as stress

chain, exits, frag, AT, ZERO = stress.chain, cohort.exits, stress.legs.frag, cohort.AT, D(0)
PLAN = 'fa50fceb7f6c977532609a349181cea33f19b4a302c6e845dcf662247e1d6051'
OUTPUT = chain.ROOT / 'output/subing-adaptive-78/friction'


def require(ok, why):
    if not ok:
        raise ValueError('FRICTION78_' + why)


def direct_open(before, after, market):
    """Measure the unchanged opening clock/size on the pressure book's quantity path."""
    missing = dict(price=ZERO, fee=ZERO, cash=ZERO, floating=ZERO, net=ZERO, observed=False)
    if before is None or after is None:
        return missing
    low, high = before.legs[0], after.legs[0]
    if exits.fill_key(low) != exits.fill_key(high):
        return missing
    terms = market.rows[low['contract'],AT(low['fill_at'])].execution.facts
    sign = 1 if low['side']=='LONG' else -1
    adverse = sign*(D(low['price'])-D(high['price']))*terms.multiplier
    q = low['quantity']
    closed = sum(x['quantity'] for x in after.legs[1:])
    fee = D(low['fee'])-D(high['fee'])
    price = adverse*q
    require(adverse == -terms.tick_size*terms.multiplier and 0<=closed<=q
            and (closed==q)==bool(after.path.closed), 'COMMON_OPEN_TICK')
    return dict(price=price, fee=fee, cash=adverse*closed+fee, floating=adverse*(q-closed),
                net=price+fee, observed=True)


def gate_evidence(book, key, reason, state):
    if reason == chain.base.p7.STREAK:
        witness = book['risk']['blocked'].get(key)
        require(witness is not None, 'P7_BLOCK')
        return 'P7', witness
    if reason == chain.pause.OCCUPIED:
        require(state['inventory'] or state['pending'] or state['fills'] or state['order_events'],
                'OCCUPANCY_BLOCK')
        return 'OCCUPANCY_OR_SAME_CLOCK', state
    if reason == cohort.OUTSIDE:
        return 'UNMATCHED_QUOTE_PATH', None
    if reason in (chain.pause.DAILY, chain.pause.UNPROVEN):
        return 'OTHER_P7_GATE', state
    return 'OTHER_RECORDED_GATE', dict(reason=reason, state=state)


def snapshots(book, keys):
    events, fills = cohort.state_events(book)
    view = cohort.View()
    by_clock = defaultdict(list)
    for row in book['report']['order_events']:
        by_clock[AT(row['at'])].append(dict(status=row['status'],reason=row['reason'],id=row['decision_id']))
    clocks = iter(sorted(events))
    current = next(clocks,None)
    for _,_,at in keys:
        while current is not None and current<=at:
            view.apply(events[current])
            current = next(clocks,None)
        yield dict(view.snapshot(), fills=fills.get(at,()), order_events=by_clock.get(at,()))


def first_quote(market, key, low, high):
    if cohort.comparable(low,high) != 'PAIRED_FIRST':
        return None
    quote = cohort.symmetric_quote(market.rows[key[0],low['first']],key[1],low['request']['quantity'])
    for info, probe in zip((low,high),quote['quotes'],strict=True):
        if info['terminal']['status']=='FILLED':
            require(probe['reason'] is None and quote['size_compatible'],'NATIVE_OPEN_FILLED')
        if info['terminal']['reason'] in (cohort.OUTSIDE,'EXCHANGE_LIMIT','LOCKED_LIMIT','ZERO_VOLUME'):
            require(info['terminal']['reason']==probe['reason'],'NATIVE_OPEN_REJECTED')
    return quote


def classify(high, a, b, quote, impacts):
    if a and b:
        return ('COMMON_UNCHANGED_PATH' if a.shape==b.shape and bool(a.path.closed)==bool(b.path.closed)
                else 'COMMON_CHANGED_PATH')
    if not a and not b:
        return 'NEITHER_FILLED'
    if a and cohort.actual_result(high)==cohort.OUTSIDE and quote is not None:
        require(quote['shape']=='ONE_ONLY' and quote['size_compatible'],'DIRECT_EXCLUSION')
        return ('QUOTE_EXCLUSION_LOST_WIN' if impacts['net']<0 else
                'QUOTE_EXCLUSION_AVOIDED_LOSS' if impacts['net']>0 else 'QUOTE_EXCLUSION_ZERO')
    return 'LOW_ONLY' if a else 'HIGH_ONLY'


def path_data(book, run):
    if run is None:
        return None
    return dict(legs=run.legs, terminal='CLOSED' if run.path.closed else 'OPEN',
                economics=frag.economics(run), management=list(exits.management(book,run).values()))


def rows_for(low, high, market):
    a,b = low['report'],high['report']
    keys = sorted(stress.eligible(a),key=lambda k:k[2])
    require(a['signal_decisions']==b['signal_decisions'] and stress.eligible(b)==set(keys)
            and low['snapshot'][0].keys()==high['snapshot'][0].keys()==set(keys),'IDENTICAL_ATTEMPTS')
    for key,state_low,state_high in zip(keys,snapshots(low,keys),snapshots(high,keys),strict=True):
        p,q = (cohort.request_at(book,key,market) for book in (low,high))
        old,new = (book['rounds'].get(key) for book in (low,high))
        change = frag.difference(frag.economics(old),frag.economics(new))
        paired = first_quote(market,key,p,q)
        group = classify(q,old,new,paired,change)
        direct = direct_open(old,new,market)
        residual = change['net']-direct['net']
        residual_cash = change['cash']-direct['cash']
        residual_mark = change['settlement_mark']-direct['floating']
        require(residual_cash+residual_mark==residual, 'DIRECT_CASH_MARK_BRIDGE')
        witness, unilateral = None,None
        if group in ('LOW_ONLY','HIGH_ONLY'):
            missing, info, state = (high,q,state_high) if old else (low,p,state_low)
            reason = cohort.actual_result(info)
            gate,witness = gate_evidence(missing,key,reason,state)
            group += ':'+gate
            leg = (old or new).legs[0]
            unilateral = cohort.symmetric_quote(market.rows[key[0],AT(leg['fill_at'])],key[1],leg['quantity'])
            require(unilateral['size_compatible'] and unilateral['quotes'][0]['reason'] is None
                    and (not new or unilateral['shape']=='BOTH'),'UNILATERAL_QUOTE')
        if group=='COMMON_UNCHANGED_PATH':
            require(direct['observed'] and residual==0 and direct['cash']==change['cash']
                    and direct['floating']==change['settlement_mark'] and all(
                        (x['price'],x['fee'],x['fee_kind'])==(y['price'],y['fee'],y['fee_kind'])
                        for x,y in zip(old.legs[1:],new.legs[1:],strict=True)),'COMMON_FIXED_PATH')
        yield dict(anchor=key, group=group, low=p, high=q, paired_quote=paired, unilateral_quote=unilateral,
                   states=dict(low=state_low,high=state_high), gate_witness=witness,
                   legs=dict(low=old.legs if old else (),high=new.legs if new else ()),
                   terminals=dict(low=frag.economics(old),high=frag.economics(new)),
                   direct_open=direct, residual_net=residual, residual_cash=residual_cash,
                   residual_settlement_mark=residual_mark, **change)


def aggregates(rows):
    by = defaultdict(list)
    for row in rows:
        by[row['group']].append(row)
    result = {}
    for key, items in sorted(by.items()):
        result[key] = dict(count=len(items), net=sum((r['net'] for r in items),ZERO),
                           direct_price=sum((r['direct_open']['price'] for r in items),ZERO),
                           direct_fee=sum((r['direct_open']['fee'] for r in items),ZERO),
                           residual=sum((r['residual_net'] for r in items),ZERO),
                           cash=sum((r['cash'] for r in items),ZERO),
                           floating=sum((r['settlement_mark'] for r in items),ZERO))
    return result


def concentration(rows, net):
    bad = sorted((r for r in rows if r['net']<0),key=lambda r:r['net'])
    good = sorted((r for r in rows if r['net']>0),key=lambda r:-r['net'])
    gross_loss = -sum((r['net'] for r in bad),ZERO)
    return dict(gross_loss=gross_loss, gains=sum((r['net'] for r in good),ZERO),
                exclusions=[dict(count=n, lost=sum((-r['net'] for r in bad[:n]),ZERO),
                                  net=net-sum((r['net'] for r in bad[:n]),ZERO)) for n in (1,3,5)],
                worst=bad[:5],best=good[:5])


def load_cases(prepared, summary):
    refs = stress.references()
    market = chain.grid.retry.Market(prepared[0])
    risk_market = chain.pause.s57.Market(prepared[0])
    books = {}
    for arm in stress.ARMS:
        for coords in stress.CORNERS:
            opened, closed = coords
            parent = refs[arm,opened]
            pin = parent[0] if opened==closed else stress.MIXED_PINS[arm,coords]
            r = parent[1] if opened==closed else stress.read(stress.OUTPUT/'accounts',pin)
            stats = summary['accounts'][arm][stress.legs.name(coords)]
            require(stats['account']==pin and D(stats['net'])==D(r['settled_net']),'ACCOUNTS')
            rounds, proof = stress.verify_book(r,parent,arm,coords,market,risk_market)
            require(proof=={k:stats[k] for k in proof}, 'ORIGINAL_VERIFICATION')
            book = exits.group_book(r,market,(D(1),*coords))
            require(book['rounds']==rounds,'AUDITED_ROUNDS')
            book['requests'] = chain.grid.retry.attempts(r)[2]
            book['risk'] = frag.recognize_risk(r,rounds)
            books[arm,coords] = dict(book,pin=pin,quarters=stats['quarters'])
    return market,books


def edge(low, high, market, reference):
    rows = list(rows_for(low,high,market))
    summ = aggregates(rows)
    net = sum((r['net'] for r in rows),ZERO)
    cash, floating = (sum((r[k] for r in rows),ZERO) for k in ('cash','settlement_mark'))
    require((net,cash,floating)==tuple(D(reference[k]) for k in ('net','cash','settlement_mark')) and
            cash+floating==net and net==sum((x['net'] for x in summ.values()),ZERO),'EDGE_TOTALS')
    quarters = []
    for a,b in zip(low['quarters'],high['quarters'],strict=True):
        require(a['end']==b['end'],'QUARTER_END')
        quarters.append(dict(end=a['end'],net=D(b['net'])-D(a['net'])))
    require(len(quarters)==13 and sum((q['net'] for q in quarters),ZERO)==net,'QUARTER_TOTAL')
    conc = concentration(rows,net)
    top = []
    for r in (*conc['worst'],*conc['best']):
        k = r['anchor']
        top.append(dict(r, paths=dict(low=path_data(low,low['rounds'].get(k)),high=path_data(high,high['rounds'].get(k)))))
    timing = []
    for r in rows:
        if r['group'] == 'COMMON_CHANGED_PATH':
            k = r['anchor']
            timing.append(dict(r, paths=dict(low=path_data(low,low['rounds'][k]),high=path_data(high,high['rounds'][k]))))
    remove = min(quarters,key=lambda q:q['net'])
    return dict(accounts=[low['pin'],high['pin']], net=net, cash=cash, floating=floating, groups=summ,
                rows=rows, quarters=quarters, exclude_worst_quarter=dict(quarter=remove,net=net-remove['net']),
                concentration={k:v for k,v in conc.items() if k not in ('worst','best')}, top=top, changed_exits=timing)


def study(prepared=None):
    raw = (chain.ROOT/'docs/research/subing-adaptive-friction78.md').read_bytes()
    require(sha256(raw.split('\n## 结果\n'.encode(),1)[0]).hexdigest()==PLAN,'PLAN')
    stress.protocol()
    summary = stress.read(stress.OUTPUT,stress.SUMMARY)
    require(summary['protocol']==stress.PLAN and summary['design']==stress.trend.DESIGN,'SUMMARY')
    market, books = load_cases(prepared or chain.h.prepare(market_only=True),summary)
    edges = {}
    for arm in stress.ARMS:
        edges[arm] = {}
        for closed in (1,2):
            ref = summary['edges'][arm][f'1/{closed}→2/{closed}']
            ends = books[arm,(1,closed)],books[arm,(2,closed)]
            edges[arm][str(closed)] = edge(*ends,market,ref)
    return _wire(dict(protocol=PLAN,source=stress.SUMMARY,edges=edges))


if __name__ == '__main__':
    print(stress.store(OUTPUT,study()),flush=True)
