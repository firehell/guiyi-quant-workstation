"""Partial identification of the intraday JM long exception. No authority to place orders."""
from collections import Counter, defaultdict
from dataclasses import replace
from decimal import Decimal as D
from functools import lru_cache
from hashlib import sha256

from scripts.research import subing_adaptive_opening53 as prior
from scripts.research import subing_adaptive_width63 as pair
from scripts.research import subing_original_risk30 as clocks

opening, h, grid = prior.opening, pair.h, pair.grid
AT, DAY = opening.entry.AT, opening.entry.DAY
PLAN = '32f47f59e3d2eae9716967a2b773cd05e6ff54335587d66037d544377d47250f'
OUTPUT = grid.ROOT/'output/subing-adaptive-65/inside'
TRIAL = pair.Trial(OUTPUT,PLAN,'inside65','jm15_vwap_monotone_v1',opening.PLAN,'inside')
READ, STORE = pair.read, pair.store


def require(ok, why):
    if not ok:
        raise ValueError('INSIDE65_'+why)


def allows(mask, state):
    return state is not None and bool(mask & (1 << state))


def rules():
    # Each rule is an upper set in the three-bit Boolean lattice, including its top.
    return tuple(m for m in range(128,256)
                 if all(not allows(m,i) or allows(m,i|bit) for i in range(8) for bit in (1,2,4)))


@lru_cache(None)
def questions(projections):
    if len(projections)==1:
        return 0,None
    options = []
    for state in range(8):
        a,b = (tuple(m for m in projections if allows(m,state)==value) for value in (False,True))
        if a and b:
            options.append((1+max(questions(a)[0],questions(b)[0]),state))
    require(options,'INDISTINGUISHABLE')
    return min(options)


def observations(prepared,run):
    ex = prepared[0]
    pair.original.validation._coverage(prepared)
    require(h.w.payload_hash({k:v.identity for k,v in prepared[1].items()})==
            pair.original.validation.PHYSICAL,'MARKET')
    by_day = defaultdict(list)
    for minute in ex.minutes:
        if minute.active_rank1:
            bar = minute.execution.bar
            require(bar.physical_contract==ex.rank1_by_day[bar.trading_day],'RANK')
            by_day[bar.trading_day].append(minute)
    packets = {DAY(x['day']):x for x in ex.turnover_packets}
    sessions = {(x.contract,x.sessions[0].trading_day):x.sessions for x in ex.calendar}
    require(packets.keys()==by_day.keys()==ex.rank1_by_day.keys() and
            len(packets)==len(ex.turnover_packets),'DAYS')
    days = {}
    for day,k in ex.rank1_by_day.items():
        days[day] = opening._day(k,day,sessions[k,day],by_day[day],run.segments[k][0].days[str(day)],packets[day])
    require([(ex.rank1_by_day[d],d,t) for d,p in sorted(days.items()) for t in p.gaps]==
            [(k,d,t) for k,d,t in ex.turnover_gaps if ex.rank1_by_day.get(d)==k],'GAPS')
    for at,row in run.rows.items():
        cross = run.crosses[at]
        day = days[DAY(cross['trading_day'])]
        op = opening._decision(day,cross,row)
        prefix = replace(day,closes=tuple(x for x in day.closes if x.ended_at<=at),
                         vwap=tuple(v for v in day.vwap if v.ended_at<=at),gaps=tuple(t for t in day.gaps if t<=at))
        require(op==opening._decision(prefix,cross,row) and row['confirmed_at']==op['known_at'] and
                row['side']==op['side'],'PREFIX')
        yield dict(**op,**classify(prefix,op))


def classify(day,op):
    flags = prior.interpretations(op)
    state,pair_rows = None,[]
    if flags[prior.RISE] and not flags['p17_only']:
        require(op['checked'][-1]==op['at'] and not day.gaps and op['side']=='LONG','CLOCK')
        for p,v,at in zip(day.closes[-2:],day.vwap[-2:],op['checked'],strict=True):
            require(p.ended_at==v.ended_at==at and max(p.known_at,v.known_at)<=op['known_at'] and
                    p.contract==v.contract==op['contract'] and v.width==opening.p18.MINUTES_15,'SOURCE')
            pair_rows.append(dict(at=at,price=p.close,vwap=v.value,price_source=p.source,vwap_source=v.source))
        a,b = pair_rows
        require(b['price']>a['price'] and b['vwap']-a['vwap']==op['vwap_delta'],'VALUES')
        state = 4*(a['price']>a['vwap']) + 2*(b['price']>b['vwap']) + (b['vwap']>a['vwap'])
        require(flags[prior.BOTH]==(state==7),'EXTREME')
    return dict(state=state,points=pair_rows,eligible=op['p17_action']=='WAIT_OPENING_RANGE' and
                op['before_range']=='OPEN_LONG' and state is not None)


def groups(rows):
    table = defaultdict(list)
    for m in rules():
        table[tuple(x['at'] for x in rows if x['eligible'] and allows(m,x['state']))].append(m)
    return [dict(id=str(min(masks)),masks=masks,added=list(clocks)) for clocks,masks in table.items()]


def setup():
    raw = (grid.ROOT/'docs/research/subing-adaptive-inside65.md').read_bytes()
    require(sha256(raw.split('\n## 结果\n'.encode(),1)[0]).hexdigest()==PLAN,'PLAN')
    pair.protocol()
    opening.check_plan()
    prepared = h.prepare(market_only=True)
    controls,late,_,_ = pair.joint.protocol()
    run = h.Replay(prepared,'rank59','base',late)
    require(not run.book.tape and len(run.rows)==1379 and all(
        pair.wire(list(run.rows.values()))==account['signal_decisions'] and run.scale_hash==account['scale']
        for _,account in controls.values()),'BASE')
    rows = list(observations(prepared,run))
    by_time = {x['at']:x for x in rows}
    sets = groups(rows)
    decisions = {}
    for group in sets:
        result = dict(run.rows)
        for at in group['added']:
            op = by_time[at]
            prior_row = run.rows[at]
            result[at] = dict(prior_row,action='OPEN_LONG',range_reason='P18_MONOTONE_RESEARCH',
                              opening_source=op['source'],strength_state=op['state'],
                              evidence=h.w.payload_hash((PLAN,prior_row['evidence'],op['source'],op['state'])))
        decisions[group['id']] = result
        group['signals'] = h.w.payload_hash(list(result.values()))
    seal = STORE(OUTPUT,dict(protocol=PLAN,scale=run.scale_hash,observations=rows,groups=sets,
                             snapshot=prepared[0].sources,controls={str(t):p for t,(p,_) in controls.items()})).stem
    print('seal',seal,[(g['id'],len(g['masks']),len(g['added'])) for g in sets],flush=True)
    return prepared,late,controls,run.scale_hash,decisions,seal


def run_accounts(context):
    prepared,late,controls,scale,decisions,seal = context
    ids = {}
    for g in READ(OUTPUT,seal)['groups']:
        name = g['id']
        for ticks,(parent,_) in controls.items():
            digest = pair.replay(prepared,late,'plain',ticks,parent,decisions[name],scale,seal,
                                 trial=replace(TRIAL,label='inside65_'+name)) if g['added'] else parent
            ids[name,ticks] = digest
            print(name,ticks,digest,flush=True)
    return ids


def identify(sealed):
    from scripts.research import subing_original_owner31 as owner

    raw = owner.report()
    require(''.join(raw['answers']['P18'].split())=='图一开多，图二等','P18')
    lookup = {AT(x['at']):x for x in sealed['observations']}
    figures = []
    for at,expected,count in zip(clocks.P18_CLOCKS,(True,False),(11,16),strict=True):
        row = lookup[at]
        require(row['side']=='LONG' and row['contract']=='JM2605' and row['completed_inside']==count
                and row['p17_reason']=='P18_UNPROVEN' and row['price_delta'] is not None,'FIGURE')
        figures.append(dict(at=at,expected=expected,state=row['state'],price_delta=row['price_delta'],
                            vwap_delta=row['vwap_delta'],before_range=row['before_range']))
    compatible = [m for m in rules() if all(allows(m,f['state'])==f['expected'] for f in figures)]
    require(compatible,'CONTRADICTION')
    candidates = [x for x in lookup.values() if x['eligible']]
    bits = {x['state'] for x in candidates}
    observed = sum(1<<i for i in bits)
    projections = tuple(sorted({m & observed for m in compatible}))
    depth,first = questions(projections)
    options = {}
    for x in candidates:
        options[x['at']] = sorted({allows(m,x['state']) for m in compatible})
    return dict(answer_sha=raw['sources']['15'],figures=figures,compatible=compatible,projections=projections,
                worst_case_questions=depth,first_state=first,options=options,
                counts=Counter(x['state'] for x in candidates))


def audit(context,ids):
    prepared,_,controls,scale,decisions,seal = context
    sealed = READ(OUTPUT,seal)
    require((sealed['protocol'],sealed['scale'],sealed['snapshot'])==(PLAN,scale,prepared[0].sources) and
            sealed['controls']=={str(t):p for t,(p,_) in controls.items()} and
            groups(sealed['observations'])==[{k:v for k,v in g.items() if k!='signals'} for g in sealed['groups']],
            'SEAL')
    require(set(ids)=={(name,t) for name in decisions for t in pair.COSTS} and
            len(set(ids.values()))==len(ids),'MATRIX')
    evidence = identify(sealed)
    source = pair.protocol()
    market = grid.retry.Market(prepared[0])
    results = {}
    for ticks,(parent,old) in controls.items():
        pair.joint.verify_report(old,old,old['signal_decisions'],market)
        first = grid.audit_rounds(old,market,D(1),ticks)
        baseline = pair.joint.timing.metrics(old,prepared[0],market)
        require(dict(account=parent,**pair.wire(baseline))==
                source['results'][str(ticks)]['accounts']['original'],'BASELINE')
        changes = {}
        for g in sealed['groups']:
            name = g['id']
            digest = ids[name,ticks]
            if g['added']:
                report = READ(OUTPUT/'accounts',digest)
                require((report['protocol'],report['parent'],report['arm'],report['proof'],report['scale'],
                         report['slippage_ticks'],D(report['fee_factor']))==
                        (PLAN,parent,'inside65_'+name+'_plain',seal,scale,ticks,1),'IDENTITY')
            else:
                require(digest==parent,'REUSE')
                report = old
            pair.joint.verify_report(report,old,pair.wire(list(decisions[name].values())),market)
            require(report['signals']==g['signals'],'SIGNALS')
            paths = grid.audit_rounds(report,market,D(1),ticks)
            stats = pair.joint.timing.metrics(report,prepared[0],market)
            delta = pair.paired((old,report),(first,paths),market,ticks)
            quarters = pair.quarter_deltas(baseline['quarters'],stats['quarters'])
            added = [x['key'] for x in delta['paths'] if x['before']=='NO_SIGNAL']
            require(all(x[1]=='LONG' for x in added) and [x[2].isoformat() for x in added]==g['added']
                    and sum(quarters['deltas'])==delta['delta'],'ADDED')
            changes[name] = dict(account=digest,metrics=stats,changes=delta,quarters=quarters)
        results[str(ticks)] = dict(parent=parent,baseline=baseline,cases=changes)
    return STORE(OUTPUT,dict(protocol=PLAN,seal=seal,source=pair.PARENT,evidence=evidence,
                             results=results,original_score=None))


def study(ids=None):
    context = setup()
    return audit(context,run_accounts(context) if ids is None else ids)


if __name__=='__main__':
    print(study())
