"""Independently rebuild the JM15 A27 candidate and reconcile each resulting account."""
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from decimal import Decimal as D
from hashlib import sha256

from app.market_data.research_inputs import _wire, payload_hash
from scripts.research import subing_adaptive_clock77 as clock
from scripts.research import subing_adaptive_cohort74 as cohort
from scripts.research import subing_adaptive_reclaim66 as prior
from scripts.research import subing_adaptive_overlap76 as overlap
from scripts.research import subing_adaptive_verify79 as verify79
from scripts.research import subing_original_chain71 as chain

ROOT, AT, scope, ENTRY = chain.ROOT, overlap.AT, overlap.scope, overlap.ENTRY
PLAN = 'bb45340cb14ebe2e6fdd914316196b21e55674fa0eadc8565b72ede3492c2510'
OUTPUT = ROOT/'output/subing-adaptive-80/verify'
PREVIOUS = 'a0ccffcc0ec0a269ba686399558ecee87a06c8982df189675dd18213927fc938'
VETO = 'A27_ADJACENT_UPPER_CLOSE_ABOVE_AVERAGE'
P17 = overlap.short30.P17


def require(ok, reason):
    if not ok:
        raise ValueError('VERIFY80_'+reason)


def above_to_below(local_close, local_ema, previous_ema, upper_ema, upper_close, upper_known, at):
    return (upper_known < at and local_ema < previous_ema and local_close < upper_ema < upper_close)


def admission(row, market, *, volume_filter=False):
    if not market['strict_reclaim']:
        return row['action']
    if row['range_reason'] != P17:
        return 'WAIT_OPENING_RANGE'
    if volume_filter and market['previous_volume']<=0:
        return 'WAIT_EVIDENCE'
    if volume_filter and market['volume'] < market['previous_volume']:
        return 'OBSERVE'
    return 'OPEN_SHORT'


def source_check():
    raw = (ROOT/'docs/research/subing-adaptive-verify80.md').read_bytes()
    require(sha256(raw.split('\n## 结果\n'.encode(),1)[0]).hexdigest()==PLAN,'PLAN')


def market_audit(prepared, frozen):
    """Rebuild Rank59, the native baseline, and strictly earlier prices without reading author labels."""
    execution, physical, _ = prepared
    expected = scope._coverage(prepared)
    require(payload_hash({k:t.identity for k,t in physical.items()})==scope.PHYSICAL,'MARKET')
    control = {AT(r['at']):r for r in frozen}
    known66 = chain.read(prior.quote.OUTPUT,prior.MARKET)
    require(known66['archives']==scope.PHYSICAL and known66['snapshot']==execution.sources,'MARKET66')
    price66 = {AT(r['baseline']['at']):r for r in known66['rows']}
    days = defaultdict(list)
    for (contract,frequency), rows in expected.items():
        if frequency=='15m':
            for endpoint,day in rows:
                days[contract,day].append(endpoint)
    seen, targets = set(),{}
    for contract,archive in sorted(physical.items()):
        scope._rows(archive,contract,expected)
        tape = ENTRY.Tape(archive.item)
        index = overlap.short30.rank.RankTape(tape.rows['15m'],contract=contract,frequency='15m')
        for at,_,_ in scope._targets(archive):
            require(at not in seen,'DUPLICATE_CLOCK')
            seen.add(at)
        for cross in archive.item['crossings']['15m']:
            at = AT(cross['bar_end'])
            original = control[at]
            scale = index.evaluate(cross)
            technical = chain.h.w.f.apply_rules(tape.judge(cross),cross,scale=scale)
            require(_wire(technical)==original==price66[at]['baseline'] and
                    execution.rank1_by_day[ENTRY.DAY(cross['trading_day'])]==contract,'BASELINE_ROW')
            previous,new = tape.pair('15m',at)
            possible = originally_vetoed(original,contract)
            if not possible:
                require(price66[at]['technical']==original,'SCOPE66')
                continue
            upper = tape.pair('30m',at,earlier=True)
            require(upper is not None,'VETO_UPPER_PROOF')
            early,last = upper
            latest = bisect_left(tape.ends['30m'],at)-1
            last_end,last_known = AT(last['bar_end']),AT(last['confirmed_at'])
            require(last_end==tape.ends['30m'][latest]<=last_known<at and
                    AT(early['confirmed_at'])<last_end and AT(previous['confirmed_at'])<at and
                    AT(new['confirmed_at'])==AT(original['confirmed_at'])==at+clock.TICK and
                    original['higher'][0][0]=='30m' and original['higher'][0][1]==last['bar_end'] and
                    D(original['higher'][0][3])==D(last['close'])-D(last['ema'])>0,'STRICT_30M')
            shape = above_to_below(D(new['close']),D(new['ema']),D(previous['ema']),
                                   D(last['ema']),D(last['close']),last_known,at)
            if shape and scale['verdict']=='NEAR':
                market = dict(strict_reclaim=True,at=at,known=AT(cross['confirmed_at']),contract=contract,
                              side='SHORT',day=new['trading_day'],source=new['source'],local_close=D(new['close']),
                              local_ema=D(new['ema']),previous_ema=D(previous['ema']),upper_end=last_end,
                              upper_known=last_known,upper_source=last['source'],upper_close=D(last['close']),
                              upper_ema=D(last['ema']),volume=D(new['volume']),previous_volume=D(previous['volume']),
                              rank=scale)
                require(scale['last_reference']<at and scale['count']>=overlap.short30.rank.MINIMUM,'RANK_CLOCK')
                prefix = tape.rows['15m'][:bisect_right(tape.ends['15m'],at)]
                require(overlap.short30.rank.RankTape(prefix,contract=contract,frequency='15m').evaluate(cross)==scale,
                        'RANK_PREFIX')
                market['p17'] = overlap.short30.opening(tape,cross,days[contract,new['trading_day']])
                require(_wire(market['p17']['first_exit_at'])==original['range_exit'] and
                        market['p17']['reason']==original['range_reason'],'P17')
                targets[at] = market
            require(price66[at]['technical']['action']==admission(original,{'strict_reclaim':False}
                    if at not in targets else targets[at]),'PRICE_RULE66')
    require(seen==control.keys()==price66.keys() and len(seen)==1379 and len(targets)==106 and
            sum(control[at]['range_reason']==P17 for at in targets)==80,'FULL_UNIVERSE')
    return control,targets


def originally_vetoed(row,contract):
    return ((row['product'],row['contract'],row['frequency'],row['side'])==('jm',contract,'15m','SHORT')
            and row['action']=='DO_NOT_OPEN' and row['reason']==VETO)


def stream_audit(control, targets, signals, *, volume_filter):
    candidate = {AT(r['at']):r for r in signals}
    require(list(candidate)==sorted(control) and len(candidate)==len(signals)==len(control),'STREAM')
    added, waited, observed = set(),set(),set()
    for at,row in candidate.items():
        original = control[at]
        action = admission(original,targets.get(at,{'strict_reclaim':False}),volume_filter=volume_filter)
        require(row['action']==action,'ACTION_DIFFERS_'+at.isoformat())
        if at not in targets:
            require(row==original,'UNRELATED_CHANGE')
            continue
        allowed = {'action','before_range','reason','evidence'}
        require({k:v for k,v in row.items() if k not in allowed}==
                {k:v for k,v in original.items() if k not in allowed},'SIGNAL_SOURCE')
        require(row['evidence']!=original['evidence'] and row['reason']!=original['reason'],'EVIDENCE_ID')
        key = original['contract'],'SHORT',at
        if action=='OPEN_SHORT':
            require(row['before_range']=='OPEN_SHORT','OPEN_BEFORE_RANGE')
            added.add(key)
        elif action=='OBSERVE':
            observed.add(key)
        else:
            waited.add(key)
    require(len(waited)==26 and len(added)+len(observed)==80 and (volume_filter or not observed),'BRANCH_COUNTS')
    return added,waited,observed


def make_book(report, ticks, market):
    book = cohort.exits.group_book(report,market,(D(1),ticks,ticks))
    chain.check_clocks(report,market,book['rounds'])
    book['requests'] = chain.grid.retry.attempts(report)[2]
    book['risk'] = cohort.exits.legs.frag.recognize_risk(report,book['rounds'])
    return book


def same_clock(book, keys):
    ledger, fills = cohort.state_events(book)
    ordered = iter(sorted(ledger))
    view, cursor = cohort.View(), next(ordered,None)
    events = defaultdict(list)
    for row in book['report']['order_events']:
        events[AT(row['at'])].append(row)
    result = {}
    for _,_,at in sorted(keys,key=lambda x:x[2]):
        while cursor is not None and cursor<=at:
            view.apply(ledger[cursor])
            cursor = next(ordered,None)
        result[at] = dict(view.snapshot(),events=events[at],fills=fills.get(at,()))
    return result


def clock_gate(attempt, state):
    if attempt=='QUEUED':
        return 'NATIVE_ORDER'
    if attempt==chain.pause.STREAK:
        return 'P7_STREAK'
    if attempt==chain.pause.OCCUPIED:
        require(state['events'] or state['fills'] or state['inventory'] or state['pending'],'OCCUPANCY_WITNESS')
        if any(x['leg']['side']=='LONG' and x['leg']['action']=='CLEAR' for x in state['fills']):
            return 'LONG_CLEAR_ON_SIGNAL_MINUTE'
        if state['fills'] or state['events']:
            return 'OTHER_SAME_CLOCK_CHANGE'
        if any(key[1]=='LONG' for key,_ in state['inventory']):
            return 'ALREADY_LONG'
        return 'OTHER_OCCUPIED'
    return attempt


def cash_comparison(before, after, *, focus):
    """The account-to-account delta is attributed to observed anchors, not to a single manager switch."""
    keys = before['rounds'].keys()|after['rounds'].keys()
    sums = defaultdict(lambda:D(0))
    counts = Counter()
    first_changed = None
    for k in sorted(keys,key=lambda x:x[2]):
        a,b = before['rounds'].get(k),after['rounds'].get(k)
        q = 'ADDED_SCOPE' if k in focus else 'LEGACY_SCOPE'
        state = ('OLD_ONLY' if b is None else 'NEW_ONLY' if a is None else
                 'DIFFERENT_PATH' if a.shape!=b.shape else 'SAME_PATH')
        counts[q,state]+=1
        delta = (b.settled if b else D(0))-(a.settled if a else D(0))
        sums[q]+=delta
        if first_changed is None and (state!='SAME_PATH' or delta):
            first_changed = dict(anchor=k,status=state,net=delta,
                                 before=a.legs if a else (),after=b.legs if b else ())
            if a and b:
                old,new = cohort.exits.management(before,a),cohort.exits.management(after,b)
                first_changed['management'] = cohort.exits.first_map_change(old,new,lambda e:e['key'])
    net = D(after['report']['settled_net'])-D(before['report']['settled_net'])
    require(sum(sums.values())==net,'CROSS_ENGINE_NET')
    return dict(rows=[dict(scope=a,status=b,count=n) for (a,b),n in sorted(counts.items())],
                scope=dict(sums),net=net,first_changed=first_changed)


def audit(prepared, baseline, report, ticks, control, targets, *, volume_filter=False):
    require(report['terms']==prepared[0].sources['snapshot'] and
            ticks==report['slippage_ticks'] and D(report['fee_factor'])==1 and
            all(report[k]==baseline[k] for k in ('terms','minute_count','switches','management_policy',
                    'window','costs','factors','scale','mode','lane')) and not report['withheld'],'BOOK_SCOPE')
    require(payload_hash(report['signal_decisions'])==report['signals'],'ACCOUNT_STREAM')
    added,waited,observed = stream_audit(control,targets,report['signal_decisions'],volume_filter=volume_filter)
    market = chain.grid.retry.Market(prepared[0])
    risk_market = chain.pause.s57.Market(prepared[0])
    before,new = (make_book(r,ticks,market) for r in (baseline,report))
    attempts = new['snapshot'][0]
    require(attempts.keys()==before['snapshot'][0].keys()|added and
            not ((waited|observed)&attempts.keys()),'NATIVE_ATTEMPT_SET')
    signal_map = {AT(r['at']):r for r in report['signal_decisions']}
    clock.check_basis(report,prepared[1],market,signal_map,{},ticks)
    p7 = chain.pause.audit(report,risk_market,coords=(ticks,ticks))
    management = verify79.check_management(prepared,new,market)
    earlier_state,later_state = (same_clock(b,added|waited|observed) for b in (before,new))
    dispositions = []
    for key in sorted(added,key=lambda k:k[2]):
        contract,side,at = key
        attempt = attempts[key]
        native = cohort.request_at(new,key,market)
        old,new_state = earlier_state[at],later_state[at]
        code = clock_gate(attempt['status'],new_state)
        if code=='P7_STREAK':
            require(key in new['risk']['blocked'] and not native['issued'],'P7_WITNESS')
        if code=='LONG_CLEAR_ON_SIGNAL_MINUTE':
            require(not native['issued'],'EXIT_PRIORITY')
        verified = new['rounds'].get(key)
        next_month = [s for s in report['switches'] if AT(s['at'])==at or
                      (s['previous']==contract and native['terminal'] and s['at']==native['terminal']['at'])]
        dispositions.append(dict(anchor=key,market=targets[at],native=native,gate=code,prior=old,state=new_state,
                                 roll=next_month,opening=verified.legs[0] if verified else None,
                                 realised=verified.settled if verified else D(0)))
    contents = dict(ticks=ticks, volume_filter=volume_filter, changes=dispositions, accounts=
                    dict(attempts=len(attempts),waited=len(waited),observed=len(observed),
                         gate=Counter(d['gate'] for d in dispositions),
                         terminal=Counter(cohort.actual_result(d['native']) for d in dispositions),
                         p7_reviews=len(p7['reviews']),management=management,net=report['settled_net']),
                    bridge71=cash_comparison(before,new,focus=added))
    if not volume_filter:
        rec = chain.read(prior.OUTPUT,PREVIOUS)['results'][f'plain_{ticks}']
        pin66 = rec['local']['account']
        old_book = chain.read(prior.OUTPUT/'accounts',pin66)
        require(old_book['terms']==report['terms'] and old_book['fee_factor']==report['fee_factor'] and
                old_book['scale']==report['scale'] and old_book['signal_decisions']==report['signal_decisions'] and
                {AT(r['at']) for r in old_book['signal_decisions'] if r['action'].startswith('OPEN_')}==
                {at for at,s in signal_map.items() if s['action'].startswith('OPEN_')},'66_COMMON_ADMISSIONS')
        past = make_book(old_book,ticks,market)
        contents.update(prior66=pin66,prior66_delta=rec['changes']['delta'],
                        bridge66=cash_comparison(past,new,focus=added))
    return _wire(contents)


def study(prepared=None):
    from scripts.research import subing_adaptive_reclaim80 as main

    source_check()
    prepared = prepared or chain.h.prepare(market_only=True)
    baseline = {t:chain.read(chain.OUTPUT/'accounts',chain.PINS[chain.PROBE,t]) for t in (1,2)}
    require(baseline[1]['signal_decisions']==baseline[2]['signal_decisions'],'71_PRE_TRADE')
    for t,report in baseline.items():
        chain.verify(chain.PROBE,t,report)
    control,targets = market_audit(prepared,baseline[1]['signal_decisions'])
    result = {}
    for group,pins in (('price',main.PINS),('volume',getattr(main,'VOLUME',{}))):
        arm = main.PRICE if group=='price' else main.CONFIRM
        declared,scale,proof = main.bundle(arm)
        for t,pin in pins.items():
            report = chain.read(main.OUTPUT/'accounts',pin)
            require((report['protocol'],report['arm'],report['design'],report['scale'],report['proof'])==
                    (main.PLAN,arm,main.DESIGN,scale,proof) and
                    report['signal_decisions']==_wire(list(declared.values())),'FROZEN_PROOF')
            result[f'{group}{t}'] = dict(account=pin,**audit(prepared,baseline[t],report,t,control,targets,
                                                           volume_filter=group=='volume'))
    require(set(result)=={'price1','price2','volume1','volume2'},'MATRIX')
    proof = [dict(row,price=admission(control[at],row),volume_gate=admission(control[at],row,volume_filter=True))
             for at,row in sorted(targets.items())]
    return chain.store(OUTPUT,dict(protocol=PLAN,previous=PREVIOUS,cases=result,market=proof))


if __name__=='__main__':
    print(study(),flush=True)
