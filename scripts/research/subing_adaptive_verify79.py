"""Read back the two unmodified-signal 79 retry books against physical minutes."""
from collections import Counter, defaultdict
from decimal import Decimal as D
from hashlib import sha256

from app.market_data.research_inputs import _wire
from guiyi_quant.subing_one_lot.portfolio import required_margin
from guiyi_quant.subing_original.account import _direction, _known_bounds, _quote
from scripts.research import subing_adaptive_cohort74 as cohort
from scripts.research import subing_adaptive_grace54 as grace
from scripts.research import subing_adaptive_retry79 as replay
from scripts.research import subing_adaptive_second64 as second

chain, journal, AT = replay.chain, replay.chain.grid.retry, replay.AT
PLAN = 'd8efcc03759531b9ec6988dbf12cdb165fb0ebe1b2c459844f52af5cd50cf699'
OUTPUT = chain.ROOT/'output/subing-adaptive-79/verify'
TERMINAL = {'REJECTED','FILLED','EXPIRED','CANCELLED'}


def require(ok, why):
    if not ok:
        raise ValueError('VERIFY79_' + why)


def sessions_match(first, following):
    return (following.active_rank1 and first.active_rank1 and
            (following.execution.bar.physical_contract, following.execution.bar.trading_day,
             following.execution.bar.session_open_at, following.execution.bar.bar_end) ==
            (first.execution.bar.physical_contract,first.execution.bar.trading_day,
             first.execution.bar.session_open_at,first.execution.bar.bar_end+grace.MINUTE))


def clock_witness(market, request, at):
    contract, known = request['contract'], AT(request['confirmed_at'])
    first = market.candidate_after(contract,known)
    if first is None:
        return dict(first=None)
    row = market.rows[contract,first]
    signal, bar = market.rows[contract,at].execution.bar, row.execution.bar
    due = first+grace.MINUTE
    end = market.sessions[contract,bar.trading_day,bar.session_open_at]
    return dict(first=first,due=due,session_open=bar.session_open_at,session_end=end,
                crosses_session=(signal.trading_day,signal.session_open_at)!=(bar.trading_day,bar.session_open_at),
                same=due<=end and first!=bar.session_close_at)


def quote_blockers(row,request,plan,state,guarded,active_orders,ticks,within_session):
    """Recheck facts available at the first quote; successor price never enters this function."""
    bar, terms = row.execution.bar,row.execution.facts
    stop, q, side = D(request['risk_stop']),request['quantity'],request['side']
    quote, why = _quote(row,side,True,ticks)
    sign = _direction(side)
    gap = sign*(quote-stop)
    cost = (terms.fees.amount('open',quote,terms.multiplier)+terms.tick_size*ticks*terms.multiplier)*q
    exposure = gap*terms.multiplier*q+cost
    protection = terms.limit_down<=stop<=terms.limit_up and all(
        terms.limit_down<=D(plan[k])<=terms.limit_up and D(plan[k])%terms.tick_size==0
        for k in ('execution_protection','exit_with_slippage'))
    conditions = {
        'CROSSES_SESSION_END':not within_session,
        'NO_RANK1_CONTEXT':not row.active_rank1,
        'OCCUPIED_OR_PENDING_EXIT':bool(state['lots'] or active_orders),
        'P7':bool(state['guarded'] or guarded or state['day_start']<=0 or state['known_at']>bar.bar_end),
        'OTHER_QUOTE_REASON':why!=grace.QUOTE_REJECTED,
        'ORDER_SIZE_OR_VOLUME':bool(_known_bounds(row,q) or q!=4*row.minimum_order or bar.volume<q),
        'P6':(not request['protective_stop'] or not protection or min(gap,sign*(bar.close-stop))<=0
              or plan['status']!='P6_RISK_ESTIMATED' or D(plan['target_loss'])<=0
              or not exposure.is_finite() or exposure<=0),
        'MARGIN':q*required_margin(quote,terms,side)>(state['equity']-cost)*chain.base.ResearchPolicy(('jm',)).margin_fraction,
    }
    return [k for k,v in conditions.items() if v]


def event_states(book, stamps):
    events,_ = cohort.state_events(book)
    view = cohort.View()
    clocks = iter(sorted(events))
    current = next(clocks,None)
    result = {}
    for at in sorted(stamps):
        while current is not None and current<=at:
            view.apply(events[current])
            current = next(clocks,None)
        result[at] = view.snapshot()
    return result


def check_retry_funding(row, request, plan, fill, post, ticks):
    """Remove the just-executed leg from the projected equity to check its admission."""
    bar, terms = row.execution.bar,row.execution.facts
    side, q = request['side'],request['quantity']
    price, stop = D(fill['price']),D(request['risk_stop'])
    fee = D(fill['fee'])
    direction = _direction(side)
    before = post['equity']+fee-direction*(bar.close-price)*q*terms.multiplier
    opening_cost = fee+terms.tick_size*ticks*terms.multiplier*q
    exposure = direction*(price-stop)*q*terms.multiplier+opening_cost
    require(row.active_rank1 and q==4*row.minimum_order and post['lots']==q and not post['guarded'] and
            terms.limit_down<=stop<=terms.limit_up and all(
                terms.limit_down<=D(plan[k])<=terms.limit_up and D(plan[k])%terms.tick_size==0
                for k in ('execution_protection','exit_with_slippage')) and
            min(direction*(price-stop),direction*(bar.close-stop))>0 and exposure.is_finite() and exposure>0
            and q*required_margin(price,terms,side)<=(before-opening_cost)*
            chain.base.ResearchPolicy(('jm',)).margin_fraction,'RETRY_NATIVE_FINANCE')


def check_management(prepared, book, market):
    """Rebind actual P9 observations to the owning fill and the completed physical manager Bar."""
    chain.transfers(book['report'])
    owners = {r.path.position:r for r in book['rounds'].values()}
    for row in book['report']['projections']['management_closes']:
        cmd = row['command']
        contract, at = cmd['contract'], AT(cmd['bar_end'])
        owner = owners[cmd['position_id']]
        leg = owner.legs[0]
        basis = book['report']['projections']['opening_plans'][leg['decision_id']][0]
        periods = book['ledger'].approvals.get(owner.path.position,())
        manager = next((r['approval']['to_frequency'] for r in reversed(periods)
                        if AT(r['approval']['known_at'])<at),basis['frequency'])
        preceding, finished = prepared[1][contract].pair(manager,at)
        bar = market.rows[contract,at].execution.bar
        require(owner.path.contract==contract and AT(leg['fill_at'])<at and owner.path.quantity(at)>0 and
                preceding.known_at<at and (AT(cmd['confirmed_at']), cmd['frequency'],cmd['source_identity'],
                    D(cmd['close']),bar.close,bar.trading_day)==(finished.known_at,manager,finished.source,
                    finished.close,finished.close,finished.trading_day),'MANAGEMENT_SOURCE')
    return chain.coverage(book['report'],book['rounds'])


def receipt_proof(after, before, book, market, risk_market, ticks, *, omitted=()):
    attempts, events, requests = journal.attempts(after)
    old_attempts, old_events, old_requests = journal.attempts(before)
    require(len(attempts)==len(old_attempts)==253 and attempts.keys()==old_attempts.keys(),'ATTEMPTS')
    expected = {AT(at):clock_witness(market,requests[a['request_id']],AT(at))
                for (_,_,at),a in attempts.items() if a['status']=='QUEUED'}
    focus = {r['first'] for r in expected.values() if r['first'] is not None}
    focus.update(AT(g['due']) for g in after['grace'])
    state = event_states(book,focus)
    legs_by_time = defaultdict(list)
    for leg in after['fills']:
        legs_by_time[AT(leg['fill_at'])].append(leg)
    funding,_,_ = chain.pause.s57.funding(after,risk_market,legs_by_time,focus)
    grants = second.grant_proof(after,market,ticks,expected,funding,book['risk'])
    require(len(grants)==len(after['grace']),'GRANT_COVERAGE')
    output, applied = [], set()
    for key, attempt in attempts.items():
        contract, side, raw_at = key
        at = AT(raw_at)
        if attempt['status'] != 'QUEUED':
            require(key not in grants,'UNADMITTED_GRANT')
            output.append(dict(anchor=key,outcome=attempt['status']))
            continue
        ident = attempt['request_id']
        request = requests[ident]
        require((request['contract'], request['side'], request['confirmed_at'])==
                (contract,side,attempt['known_at']) and AT(request['confirmed_at'])>at,'REQUEST_ID')
        old = old_attempts[key]
        if old.get('request_id') is not None:
            old_request = old_requests[old['request_id']]
            require(all(old_request[k]==request[k] for k in (
                'contract','side','confirmed_at','quantity','risk_stop','evidence_id','protective_stop')),'ORIGINAL_REQUEST')
        first = expected[at]['first']
        clock = expected[at]
        order = [x for x in events[ident] if not (x['status']=='WAITING' and x['reason']=='ROLLOVER_OLD_PHYSICAL_POSITION')]
        wait = [x for x in order if x['status']=='WAITING']
        pending, = (x for x in order if x['status']=='PENDING')
        terminal, = (x for x in order if x['status'] in TERMINAL)
        require(order[0]==pending and order[-1]==terminal and pending['at']==request['confirmed_at']
                and len(order)==2+len(wait) and len(wait)==int(key in grants),'NATIVE_REQUEST_RECEIPTS')
        proof = grants.get(key)
        outcome = terminal['reason']
        excluded = (contract,side,request['confirmed_at']) in omitted
        blockers = []
        position = book['rounds'].get((contract,side,at))
        require((position is not None)==(terminal['status']=='FILLED'),'TERMINAL_FILL')
        if proof or outcome==grace.QUOTE_REJECTED:
            blocker_state = state[first]
            other_orders = [o for o in blocker_state['pending'] if not (
                isinstance(o[0],tuple) and o[0]==(contract,side,at) and o[1]=='OPEN')]
            plan = after['projections']['opening_plans'][ident][1]
            blockers = quote_blockers(market.rows[contract,first],request,plan,funding[first],
                                      blocker_state['risk'][1] is not None,other_orders,ticks,clock['same'])
        if excluded:
            require(not proof and outcome==grace.QUOTE_REJECTED and not blockers,'OMISSION_MUST_CHANGE_ONLY_GRACE')
            applied.add((contract,side,request['confirmed_at']))
        if proof:
            row = market.rows[contract,first]
            following = market.rows.get((contract,clock['due']))
            require(following is not None and sessions_match(row,following) and AT(wait[0]['at'])==first
                    and wait[0]['reason']==grace.WAIT and AT(terminal['at'])==clock['due']
                    and not blockers,'ONE_CONSECUTIVE_TRY')
            if position:
                require(AT(position.legs[0]['fill_at'])==clock['due'] and
                        position.legs[0]['decision_id']==ident,'RETRY_FILL_CLOCK')
                check_retry_funding(following,request,plan,position.legs[0],funding[clock['due']],ticks)
        else:
            if terminal['status']=='CANCELLED':
                require((first is None and terminal['reason']=='NO_LONGER_RANK1' and any(
                    switch['previous']==contract and switch['at']==terminal['at'] for switch in after['switches']))
                    or (first==AT(terminal['at']) and terminal['reason']==chain.pause.DAILY),'CANCELLED_CLOCK')
            else:
                require(first==AT(terminal['at']) and terminal['reason']!=chain.timing.OUTSIDE,'NATIVE_FIRST_CLOCK')
            if position:
                require(AT(position.legs[0]['fill_at'])==first and position.legs[0]['decision_id']==ident,'NATIVE_FIRST_FILL')
            if outcome==grace.QUOTE_REJECTED and not excluded:
                require('OTHER_QUOTE_REASON' not in blockers and blockers,'MISSED_VALID_RETRY')
        prior = journal.rejection_evidence(old,old_events)
        restored = bool(proof and position and prior and AT(prior['at'])==first)
        output.append(dict(anchor=key,outcome=outcome,terminal=terminal,clock=clock,grant=proof,
                           no_retry_blockers=blockers,restored_original=restored))
    require({r['decision_id'] for r in after['grace']}=={attempts[k]['request_id'] for k in grants},
            'ORPHAN_GRANT')
    require(applied==set(omitted),'OMISSION_COVERAGE')
    return output


def audit(prepared, before, after, ticks):
    return audit_variant(prepared,before,after,ticks,'one_more_minute',())


def audit_variant(prepared, before, after, ticks, variant, omissions):
    raw = (chain.ROOT/'docs/research/subing-adaptive-verify79.md').read_bytes()
    require(sha256(raw.split('\n## 结果\n'.encode(),1)[0]).hexdigest()==PLAN,'PLAN')
    original, pinned = replay.parent(ticks)
    require(before==pinned and (after['parent'],after['protocol'],after['source'],after['slippage_ticks'],
            D(after['fee_factor']))==(original,replay.PLAN,replay.SOURCE,ticks,1) and
            after['arm']=='long' and after['execution_variant']==variant and
            tuple(map(tuple,after['omitted']))==omissions and not after['withheld'] and all(after[k]==before[k] for k in (
                'proof','scale','signals','signal_decisions','minute_count','terms','factors','management_policy',
                'window','costs','mode','lane')),'FROZEN_SCOPE')
    ex = prepared[0]
    market = journal.Market(ex)
    risk_market = chain.pause.s57.Market(ex)
    book = cohort.exits.group_book(after,market,(D(1),ticks,ticks))
    book['requests'] = journal.attempts(after)[2]
    book['risk'] = second.fragility.recognize_risk(after,book['rounds'])
    chain.check_clocks(before,market,chain.grid.audit_rounds(before,market,D(1),ticks))
    p6 = chain.pause.legs.check_plans(after,market,(ticks,ticks))
    p7 = chain.pause.audit(after,risk_market,coords=(ticks,ticks))
    management = check_management(prepared,book,market)
    rows = receipt_proof(after,before,book,market,risk_market,ticks,omitted=omissions)
    metrics = [chain.timing.metrics(r,ex,market) for r in (before,after)]
    delta = metrics[1]['net']-metrics[0]['net']
    quarters = []
    for a,b in zip(metrics[0]['quarters'],metrics[1]['quarters'],strict=True):
        require(a['end']==b['end'],'QUARTER_END')
        quarters.append(dict(end=a['end'],net=b['net']-a['net']))
    require(sum(q['net'] for q in quarters)==delta and
            sum(r['grant'] is not None for r in rows if 'grant' in r)==len(after['grace']),'EDGE')
    return _wire(dict(protocol=PLAN,parent=original,run_id=after['run_id'],ticks=ticks,p6=p6,p7=p7,
                      management=management,metrics=metrics,quarters=quarters,delta=delta,rows=rows,
                      outcomes=Counter(r['outcome'] for r in rows)))


def audit_tail(prepared, before, full, tail):
    """Independently select the two most valuable directly recovered rounds before checking omissions."""
    market = journal.Market(prepared[0])
    rounds = chain.grid.audit_rounds(full,market,D(1),2)
    original, original_events, _ = journal.attempts(before)
    registry, _, _ = journal.attempts(full)
    anchors = {r['request_id']:k for k,r in registry.items() if r.get('request_id')}
    positives = []
    for grant in full['grace']:
        if grant['terminal'] != 'FILLED':
            continue
        contract,side,at = key = anchors[grant['decision_id']]
        old = journal.rejection_evidence(original[key],original_events)
        item = rounds[contract,side,AT(at)]
        if old and old['at']==grant['initial']['at'] and item.settled>0:
            positives.append((item.settled,(contract,side,grant['known_at'])))
    selected = sorted(positives,key=lambda v:(-v[0],v[1]))[:2]
    omissions = tuple(sorted(k for _,k in selected))
    require(len(omissions)==2,'TAIL_SELECTION')
    result = audit_variant(prepared,before,tail,2,'omitted_after_review',omissions)
    return dict(result,omitted=_wire(selected),
                relative_full=_wire(D(tail['settled_net'])-D(full['settled_net'])))


if __name__=='__main__':
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--tail',action='store_true',help='Audit the separate two-omission diagnostic')
    args = parser.parse_args()
    prepared = chain.h.prepare(market_only=True)
    if args.tail:
        full_pin, tail_pin = replay.ACCOUNTS[2],replay.TAIL
        full = replay.read(replay.OUTPUT/'accounts',full_pin)
        tail = replay.read(replay.OUTPUT/'accounts',tail_pin)
        result = audit_tail(prepared,replay.parent(2)[1],full,tail)
        print(chain.store(OUTPUT,dict(account=tail_pin,reference=full_pin,**result)),flush=True)
    else:
        for ticks, pin in replay.ACCOUNTS.items():
            before = replay.parent(ticks)[1]
            after = replay.read(replay.OUTPUT/'accounts',pin)
            print(chain.store(OUTPUT,dict(account=pin,**audit(prepared,before,after,ticks))),flush=True)
