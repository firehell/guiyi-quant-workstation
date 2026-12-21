"""Audit the first proposed minute and the information available before it."""
from bisect import bisect_right
from collections import Counter, defaultdict
from decimal import Decimal as D
from hashlib import sha256
import json
from statistics import median
import sys

from app.market_data.research_inputs import _wire, payload_hash
from guiyi_quant.subing_original.account import _known_bounds
from scripts.research import subing_adaptive_cohort74 as cohort
from scripts.research import subing_adaptive_exits71 as fills
from scripts.research import subing_adaptive_slippage75 as geometry
from scripts.research import subing_original_integrated87 as candidate


AT, ROOT, MINUTE = geometry.AT, geometry.ROOT, geometry.MINUTE
PLAN = '0124cb0814b0162637e935a8b96c146c70c95c68da22dec450e7007d45677a8e'
LAST = '2026-03-31'
OUTSIDE = cohort.OUTSIDE
DIRECT = 'ONE_FILLED_TWO_OUTSIDE'


def require(ok, why):
    if not ok:
        raise ValueError('QUOTES88_' + why)


def clock_index(market):
    active = sorted((at,contract) for contract, values in market.active.items() for at in values)
    require(all(a[0]<b[0] for a,b in zip(active,active[1:])), 'UNIQUE_RANK1_MINUTE')
    return dict(active=active, times=[x[0] for x in active])


def first_active(index, market, contract, known):
    """The next rank1 clock can terminate the old-leg request before it has a quote."""
    i = bisect_right(index['times'],known)
    for j in range(i,len(index['active'])):
        stamp,rank1 = index['active'][j]
        if rank1!=contract:
            return dict(at=stamp,other_contract=rank1,reason='RANK1_SWITCH_BEFORE_OPEN_QUOTE')
        row = market.rows[contract,stamp]
        if row.facts_known_at<stamp:
            return dict(at=stamp,other_contract=None,reason='FIRST_NATIVE_MINUTE')
    return dict(at=None,other_contract=None,reason='NO_ACTIVE_PHYSICAL_MINUTE')


def session_path(market, source, target):
    a,b = (r.execution.bar for r in (source,target))
    contract = a.physical_contract
    require(contract==b.physical_contract and source.active_rank1 and target.active_rank1 and
            market.execution.rank1_by_day[a.trading_day]==market.execution.rank1_by_day[b.trading_day]==contract,
            'NO_SYNTHETIC_OR_OUTGOING_OPEN')
    a_end = market.sessions[contract,a.trading_day,a.session_open_at]
    b_end = market.sessions[contract,b.trading_day,b.session_open_at]
    require(a.session_open_at<a.bar_end<=a_end and b.session_open_at<b.bar_end<=b_end,'SESSION_CLOCK')
    if a.trading_day==b.trading_day and a.session_open_at==b.session_open_at:
        reason='SAME_SESSION'
    elif a.trading_day==b.trading_day:
        require(a_end<=b.session_open_at,'SESSION_ORDER')
        reason='SESSION_BREAK_SAME_TRADING_DAY'
    else:
        require(a.trading_day<b.trading_day and a_end<=b.session_open_at,'TRADING_DAY_ORDER')
        reason='NEW_TRADING_DAY_SAME_CONTRACT'
    return dict(reason=reason,signal_day=a.trading_day,first_day=b.trading_day,
                signal_session_end=a_end,first_session_start=b.session_open_at,
                minutes=(b.bar_end-a.bar_end)//MINUTE, same_contract=True)


def visible_room(row, side, known):
    """Score the signal minute, never the subsequent execution minute."""
    bar,terms = row.execution.bar,row.execution.facts
    require(side in ('LONG','SHORT') and row.active_rank1 and
            max(row.received_at,bar.confirmed_at,row.facts_known_at)<=known and bar.bar_end<known,
            'SIGNAL_PREFIX')
    room = ((bar.high-bar.close) if side=='LONG' else (bar.close-bar.low))/terms.tick_size
    require(room>=0 and room==room.to_integral_value(),'SIGNAL_TICK_GRID')
    return dict(room=room,bin='0' if room==0 else '1' if room==1 else '2_OR_MORE',
                bar_source=bar.source_identity, at=bar.bar_end, available=max(bar.confirmed_at,row.received_at))


def p6_evidence(book, request, target, signal):
    basis,plan = book['report']['projections']['opening_plans'][request['decision_id']]
    prior,bar = target.pair(signal['frequency'],AT(signal['at']))
    require(prior.known_at<bar.end<bar.known_at==AT(signal['confirmed_at'])==AT(request['confirmed_at']) and
            (basis['contract'],basis['side'],basis['frequency'],AT(basis['bar_end']),D(basis['ema']))==
            (bar.contract,signal['side'],bar.frequency,bar.end,bar.ema) and bar.source==signal['source']
            and request['evidence_id']==basis['source_identity'] and request['protective_stop'], 'P6_PHYSICAL_EMA')
    return dict(basis=basis, plan=plan, mark_source=bar.source)


def terminal_order(info, venue):
    if not info['issued']:
        return
    receipt = info['terminal']
    if venue['reason']=='RANK1_SWITCH_BEFORE_OPEN_QUOTE':
        require(receipt['status']=='CANCELLED' and receipt['reason']=='NO_LONGER_RANK1' and
                AT(receipt['at'])==venue['at'],'OLD_LEG_CANCELLED')
    else:
        require(venue['reason']=='FIRST_NATIVE_MINUTE' and venue['at']==info['first']==AT(receipt['at']),
                'FIRST_RECEIPT_FROM_GLOBAL_CLOCK')


def classify(p,q,physical):
    actual = tuple(cohort.actual_result(r) for r in (p,q))
    native = tuple(x['reason'] or 'OPEN' for x in physical['quotes'])
    quote_statuses = {'OPEN',OUTSIDE,'ZERO_VOLUME','LOCKED_LIMIT','EXCHANGE_LIMIT'}
    require(all(a not in quote_statuses or a==n for a,n in zip(actual,native,strict=True)) and
            ('OPEN' not in actual or physical['size_compatible']), 'PRICE_QTY_OR_ACTUAL_RECEIPT')
    if actual==('OPEN',OUTSIDE):
        return DIRECT
    if actual==('OPEN','OPEN'):
        return 'BOTH_OPEN'
    if actual==(OUTSIDE,OUTSIDE):
        return 'BOTH_OUTSIDE'
    return 'OTHER_PAIRED_TERMINAL'


def record(key, signal, books, factors, market, index):
    contract,side,at = key
    known = AT(signal['confirmed_at'])
    order = [cohort.request_at(b,key,market) for b in books]
    venue = first_active(index,market,contract,known)
    for info in order:
        terminal_order(info,venue)
    match = cohort.comparable(*order)
    base = dict(anchor=key,confirmed_at=known,matched=match,first_rank1_clock=venue, orders=order,
                outcomes=[cohort.actual_result(r) for r in order],p6=[
                    p6_evidence(b,p['request'],factors[contract],signal) if p['request'] else None
                    for b,p in zip(books,order,strict=True)])
    if match!='PAIRED_FIRST':
        return dict(base,group='UNPAIRED_OR_NOT_SUBMITTED')
    first = venue['at']
    origin,minute = (market.rows[contract,x] for x in (at,first))
    bar,terms = minute.execution.bar,minute.execution.facts
    p,q = order
    quantity = p['request']['quantity']
    signs = 1 if side=='LONG' else -1
    native = cohort.symmetric_quote(minute,side,quantity)
    group = classify(p,q,native)
    chart = geometry.close_geometry(minute,side,quantity) if native['size_compatible'] else None
    require((chart is None or tuple(x['price'] for x in native['quotes'])==tuple(x['quote'] for x in chart['price_quotes']))
            and known<bar.confirmed_at<=minute.received_at==first and terms.physical_contract==contract and
            terms.trading_day==bar.trading_day and bar.observation_eligible,
            'COMPLETE_PHYSICAL_QUOTE')
    if group==DIRECT:
        require(chart['closing_room_ticks']==1 and _known_bounds(minute,quantity) is None and
                signs*(native['quotes'][1]['price']-D(p['request']['risk_stop']))>0,
                'ONE_TICK_HEADROOM_AND_PROTECTION')
    for b,info,quote in zip(books,order,native['quotes'],strict=True):
        path = b['rounds'].get(key)
        if path:
            leg = path.legs[0]
            require((AT(leg['fill_at']),D(leg['price']),leg['quantity'],leg['bar_source'],leg['execution_source'])==
                    (first,quote['price'],quantity,bar.source_identity,terms.source_id) and quote['reason'] is None,
                    'ACTUAL_FILL_IDENTITY')
        elif cohort.actual_result(info)==OUTSIDE:
            require(info['terminal']['status']=='REJECTED' and info['terminal']['reason']==OUTSIDE,
                    'ACTUAL_REJECTION')
    return dict(base,group=group,path=session_path(market,origin,minute),native=native,geometry=chart,
                prior=visible_room(origin,side,known),
                prior_five=geometry.drift(market,contract,side,at-5*MINUTE,at,cutoff=known),
                facts_known_at=minute.facts_known_at, facts_visible_at_submit=minute.facts_known_at<=known,
                price_and_volume_visible_at_submit=False,
                actual_capacity='UNKNOWN_NO_BOOK_OR_TICK_TRADES')


def summarize(rows):
    paired = [r for r in rows if r['matched']=='PAIRED_FIRST']
    stats,bins,phases,unpaired = (defaultdict(Counter) for _ in range(4))
    for r in paired:
        k = r['group']
        stats[k].update(['count',r['anchor'][1],r['geometry']['directional_body'] if r['geometry'] else 'SIZE_UNPROVEN',r['path']['reason'],
                         'TERMS_VISIBLE' if r['facts_visible_at_submit'] else 'TERMS_LATER'])
        bins[r['prior']['bin']][k] += 1
        phases[r['prior_five'].get('direction','EVIDENCE_REQUIRED')][k] += 1
    for r in rows:
        if r['matched']!='PAIRED_FIRST':
            unpaired[r['matched']][tuple(r['outcomes'])] += 1
    headroom = {}
    for group in stats:
        charts = [r['geometry'] for r in paired if r['group']==group and r['geometry'] is not None]
        headroom[group] = {k:dict(min=min(x[k] for x in charts),median=median(x[k] for x in charts),
                                  max=max(x[k] for x in charts)) for k in
                            ('volume_multiple','width_ticks','closing_room_ticks') if charts}
    return dict(groups=stats, signal_room=bins, prior_five=phases,
                unpaired={k:[dict(one=a,two=b,count=n) for (a,b),n in sorted(v.items())] for k,v in unpaired.items()},
                n=len(rows), paired=len(paired), headroom=headroom)


def analyze(one,two,prepared):
    require([payload_hash(r) for r in (one,two)]==[candidate.PINS[t] for t in (1,2)],'FROZEN_ACCOUNTS')
    ex,factors,_ = prepared
    require(len(ex.rank1_by_day)==783 and str(max(ex.rank1_by_day))==LAST and
            one['terms']==two['terms']==ex.sources['snapshot'] and one['signal_decisions']==two['signal_decisions'],
            'AUTHORISED_WINDOW_AND_SIGNAL')
    market = fills.f.retry.Market(ex)
    index = clock_index(market)
    books=[]
    p6=[]
    for t,r in enumerate((one,two),1):
        proof=fills.group_book(r,market,(D(1),t,t))
        proof['requests']=fills.f.retry.attempts(r)[2]
        books.append(proof)
        p6.append(fills.legs.check_plans(r,market,(t,t)))
    signals = {(r['contract'],r['side'],AT(r['at'])):r for r in one['signal_decisions'] if r['action'].startswith('OPEN_')}
    require(len(signals)==341 and all(b['snapshot'][0].keys()==signals.keys() for b in books),'FULL_ATTEMPT_COHORT')
    rows = [record(key,signal,books,factors,market,index) for key,signal in sorted(signals.items(),key=lambda x:x[0][2])]
    direct = {r['anchor'] for r in rows if r['group']==DIRECT}
    source = candidate.read(candidate.OUTPUT/'costs',candidate.COST)
    expected = {cohort.pressure.anchor(r['anchor']) for r in source['rows'] if r['group']=='BASE_ONLY:OPEN_QUOTE'}
    require(direct==expected and len(direct)==59,'FOCUS_59_BINDING')
    return _wire(dict(protocol=PLAN, accounts=[candidate.PINS[t] for t in (1,2)],
                      observed_p6_plans=p6,summary=summarize(rows),rows=rows))


def study():
    head, marker, _ = (ROOT/'docs/research/subing-original-quotes88.md').read_bytes().partition('\n## 结果\n'.encode())
    require(marker and sha256(head).hexdigest()==PLAN,'PROTOCOL')
    prepared = candidate.chain.h.prepare(market_only=True)
    one,two = (candidate.read(candidate.OUTPUT/'accounts',candidate.PINS[t]) for t in (1,2))
    return analyze(one,two,prepared)


if __name__=='__main__':
    data=study()
    print(json.dumps(data if sys.argv[1:] == ['--full'] else data['summary'],ensure_ascii=False,sort_keys=True))
