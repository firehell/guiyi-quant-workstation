"""Only gate otherwise eligible JM15 entries after returning to the opening range."""
from collections import Counter, defaultdict
from decimal import Decimal as D
from fractions import Fraction
from hashlib import sha256

from scripts.research import subing_adaptive_directions72 as pairs
from scripts.research import subing_original_discipline80 as opening

chain,AT = pairs.chain,pairs.AT
read,store,wire,digest = chain.read,chain.store,chain.wire,chain.digest
OUTPUT = chain.ROOT/'output/subing-adaptive-81/reentry'
PLAN = '30b3712c62bf6cad63466293936574de7fb1509b62a999467031789f175e8d59'
VERSION = 'subing_jm15_completed_opening_range_return_v1'
BASE = '65f3d1b0018b6bb4cd1d9ff0bdc3d63f15f9f9024370ef28977658802bbf51cc'
MARKET = '0759e986a72fe16150acba2701259896670abd9bd007642ac5c5b493d37600dd'
POLICIES = {name:digest((VERSION,PLAN,name,MARKET,BASE)) for name in ('all','shrink')}


def require(ok,reason):
    if not ok:
        raise ValueError('REENTRY81_'+reason)


def protocol():
    head,mark,_ = (chain.ROOT/'docs/research/subing-adaptive-reentry81.md').read_bytes().partition(
        '\n## 结果\n'.encode())
    require(mark and sha256(head).hexdigest()==PLAN,'PLAN')
    chain.check_plan()


def volume_group(q,p):
    if any(v is None or not v.is_finite() or v<0 for v in (q,p)) or not p:
        return 'unproven'
    return 'shrink' if q<p else 'retained'


def classify(row,fact,tape):
    require([fact['at'],fact['clock'],fact['contract'],fact['side'],fact['source'],fact['p17'],
             fact['rank59']['action']]==wire([row['at'],row['confirmed_at'],row['contract'],row['side'],
             row['source'],row['range_reason'],row['action']]),'BIND')
    state = fact['state']
    if state['phase']!='INSIDE_AFTER_RETURN' or not row['action'].startswith('OPEN_'):
        return None
    prev,now = tape.pair('15m',row['at'])
    start,back = state['first_exit'],state['last_return']
    require(AT(start['known'])<AT(back['at'])<=AT(back['known'])<=row['confirmed_at'] and
            row['range_reason']=='P17_RANGE_EXIT_CONFIRMED' and start['at']==wire(row['range_exit'])
            and state['area'] not in opening.OUTSIDE and now['source']==row['source']
            and prev['source'] and AT(prev['confirmed_at'])<row['at'] and
            (not state['last_reexit'] or AT(state['last_reexit']['known'])<AT(back['at'])),'STATE')
    q,p = (D(r['volume']) if r['volume'] is not None else None for r in (now,prev))
    group = volume_group(q,p)
    if group!='unproven':
        require(Fraction(row['volume_ratio'])==Fraction(q)/Fraction(p),'RATIO')
    return dict(contract=row['contract'],side=row['side'],at=row['at'],source=row['source'],prior=prev['source'],
                first=start['known'],last_return=back['known'],area=state['area'],exit_side=start['area'],
                quantity=q,previous=p,group=group)


def project(row,info,arm):
    require(arm in POLICIES,'ARM')
    if info is None or arm=='shrink' and info['group']=='retained':
        return row
    require(row['action']=='OPEN_'+row['side'] and info['group'] in ('shrink','retained','unproven')
            and info['source']==row['source'],'GATE')
    missing = arm=='shrink' and info['group']=='unproven'
    reason = 'VOLUME_UNPROVEN' if missing else arm.upper()
    return dict(row,action='WAIT_EVIDENCE' if missing else 'OBSERVE',reason='REENTRY81_'+reason,
                evidence=digest((row['evidence'],POLICIES[arm],info)))


def freeze(q):
    protocol()
    market = read(opening.OUTPUT,MARKET)
    base,scale,pin = chain.signals(q,chain.PROBE)
    require(market['protocol']==opening.PLAN and pin==BASE and market['snapshot']==wire(q[0].sources)
            and len(base)==len(market['rows'])==1379,'SOURCE')
    tapes = {c:chain.base.entry.Tape(x.item) for c,x in q[1].items()}
    signals = {k:[] for k in POLICIES}
    events = []
    for row,fact in zip(base.values(),market['rows'],strict=True):
        info = classify(row,fact,tapes[row['contract']])
        if info:
            events.append(info)
        for arm in POLICIES:
            signals[arm].append(project(row,info,arm))
    require(len(events)==132 and sum(r['action'].startswith('OPEN_') for r in base.values())==341,'SCOPE')
    ids = {arm:store(OUTPUT/'signals',dict(protocol=PLAN,arm=arm,original=chain.original.SEALED,
            geometry=POLICIES[arm],scale=scale,rows=rows)).stem for arm,rows in signals.items()}
    return store(OUTPUT/'design',dict(protocol=PLAN,base=BASE,market=MARKET,scale=scale,signals=ids,
                 events=events,counts=Counter(r['group'] for r in events))).stem


class Replay(chain.Chain):
    runs = tuple((name,t) for name in POLICIES for t in pairs.TICKS)
    probes = POLICIES
    directory = OUTPUT
    protocol = PLAN
    version = VERSION


def bundle(arm):
    design = read(OUTPUT/'design',DESIGN)
    key = design['signals'][arm]
    doc = read(OUTPUT/'signals',key)
    require(design['protocol']==doc['protocol']==PLAN and doc['arm']==arm and doc['scale']==design['scale']
            and design['market']==MARKET and doc['geometry']==POLICIES[arm],'SEAL')
    rows = {AT(r['at']):dict(r,at=AT(r['at']),confirmed_at=AT(r['confirmed_at'])) for r in doc['rows']}
    require(len(rows)==len(doc['rows'])==1379 and list(rows)==sorted(rows),'ORDER')
    return rows,doc['scale'],key


def build(q,arm,ticks):
    protocol()
    run = Replay(q,arm,ticks,bundle(arm))
    doc = chain.h.c.audited_report(run.drive())
    doc.update(protocol=PLAN,design=DESIGN,proof=run.proof,management_policy=chain.management.POLICY,
               fee_factor=D(1),slippage_ticks=ticks)
    pin = store(OUTPUT/'accounts',doc).stem
    print(arm,ticks,pin,doc['settled_net'],flush=True)
    return pin


DESIGN = '1e948f533590bccdfb7363defdc094b26b82218ad7ae7e11fad2c96fa52b435c'


def parent(ticks):
    report = read(chain.OUTPUT/'accounts',chain.PINS[chain.PROBE,ticks])
    chain.verify(chain.PROBE,ticks,report)
    require(report['proof']==BASE,'PARENT')
    return report


PINS = {
    ('all',1):'d6d30107249f8a364e624d507296148bf267f489150ae8996a0bc26d27088ceb',
    ('all',2):'febe29298b315704642de8049a0e0fd2062521d30d90c2a6413b2c7db96316e0',
    ('shrink',1):'37edc04fea10538df52ad0386eac04797903da36a3b97b0e523f8a5bc80bb1fa',
    ('shrink',2):'15f26a9d436a63db2b87d74fb4b2c44c7612831e639a88ee7fc3d3e9e9b09d1e',
}


def load(arm,ticks):
    ref = parent(ticks)
    if arm=='base':
        return ref
    r = read(OUTPUT/'accounts',PINS[arm,ticks])
    rows,scale,pin = bundle(arm)
    require((r['arm'],r['protocol'],r['design'],r['proof'],r['scale'])==(arm,PLAN,DESIGN,pin,scale)
            and r['signal_decisions']==wire(list(rows.values())) and r['signals']==digest(r['signal_decisions'])
            and r['run_id']!=ref['run_id'] and r['version'].startswith(VERSION+':'+PLAN+':') and not r['withheld']
            and all(r[k]==ref[k] for k in ('window','terms','factors','management_policy','mode','lane',
              'costs','fee_factor','slippage_ticks','minute_count','switches','scale')),'IDENTITY')
    return r


def witnesses(q):
    from scripts.research import subing_original_reentry81 as stream
    records = stream.signals(q)
    events = read(OUTPUT/'design',DESIGN)['events']
    result = {}
    for e in events:
        k = e['contract'],e['side'],AT(e['at'])
        f = records[k[2]]
        require(f['reentered'] and f['inside_run']>=1 and
                (f['contract'],f['side'],f['source'],f['area'],f['previous_source'])==
                (k[0],k[1],e['source'],e['area'],e['prior']) and
                (f['volume'],f['previous_volume'])==(D(e['quantity']),D(e['previous'])) and
                {'LESS':'shrink','EQUAL':'retained','MORE':'retained'}[f['volume_relation']]==e['group'],'STREAM')
        result[k] = dict(e,inside_run=f['inside_run'])
    require(len(result)==132 and set(result)=={(x['contract'],x['side'],at) for at,x in records.items()
                    if x['reentered'] and x['rank59']['action'].startswith('OPEN_')},'REENTRY_SET')
    return result


def stratified(events,rounds):
    """Conditional expectation given fixed counts per contract/side; no independence assumption for P&L."""
    buckets = defaultdict(Counter)
    excluded = Counter()
    for k,e in events.items():
        item = rounds.get(k)
        if not item or not item.path.closed:
            excluded['open' if item else 'not_filled']+=1
            continue
        shrink = e['group']=='shrink'
        won = item.realized>0
        buckets[k[:2]].update(count=1,shrink=int(shrink),positive=int(won),both=int(shrink and won))
    groups,expected,observed,compared = [],Fraction(0),0,0
    for (contract,side),b in sorted(buckets.items()):
        overlap = 0<b['shrink']<b['count']
        mean = Fraction(b['shrink']*b['positive'],b['count'])
        if overlap:
            compared += b['count']
            observed += b['both']
            expected += mean
        else:
            excluded['no_overlap']+=b['count']
        groups.append(dict(contract=contract,side=side,overlap=overlap,expected=str(mean),**b))
    require(sum(excluded.values())+compared==len(events),'STRATA')
    return dict(groups=groups,compared=compared,observed=observed,expected=str(expected),
                gap=str(observed-expected),excluded=excluded)


def totals(rows):
    return dict(count=len(rows),before=Counter(x['before'] for x in rows),after=Counter(x['after'] for x in rows),
                changes=Counter(r['kind'] for r in rows),net=sum((x['net'] for x in rows),D(0)),
                positive=sum(x['net']>0 for x in rows),negative=sum(x['net']<0 for x in rows))


def partition(change,events):
    grouped = defaultdict(list)
    for r in change['rows']:
        event = events.get(r['key'])
        grouped[event['group'] if event else 'unchanged_eligibility'].append(r)
    result = {k:totals(grouped[k]) for k in ('shrink','retained','unchanged_eligibility')}
    require(result['unchanged_eligibility']['count']==209 and sum(g['net'] for g in result.values())==change['net'],
            'PARTITION')
    return result


def analyze(q):
    events = witnesses(q)
    market,minutes = chain.grid.retry.Market(q[0]),chain.pause.s57.Market(q[0])
    result = {}
    for ticks in pairs.TICKS:
        books,stats,changes = {},{},{}
        for arm in ('base','shrink','all'):
            report = load(arm,ticks)
            stats[arm],paths = pairs.audit(report,ticks,market,minutes)
            books[arm] = report,paths
        for key,a,b in (('shrink','base','shrink'),('all','base','all'),('extra','shrink','all')):
            change = pairs.compare(books[a],books[b],ticks,market,stats[a],stats[b])
            wanted = {'shrink':{'shrink'},'all':{'retained','shrink'},'extra':{'retained'}}[key]
            require({r['key'] for r in change['rows'] if r['kind']=='REMOVED'}==
                    {k for k,v in events.items() if v['group'] in wanted}
                    and not any(r['kind']=='ADDED' for r in change['rows']),'INTERVENTION')
            change['impact'] = partition(change,events)
            changes[key] = change
        for group in changes['all']['impact']:
            require(changes['all']['impact'][group]['net']==changes['shrink']['impact'][group]['net']+
                    changes['extra']['impact'][group]['net'],'BRIDGE')
        result[str(ticks)] = dict(stats=stats,changes=changes,closed= stratified(events,books['base'][1]))
    return store(OUTPUT,dict(protocol=PLAN,design=DESIGN,
        accounts={str(t):dict(base=chain.PINS[chain.PROBE,t],**{a:PINS[a,t] for a in POLICIES}) for t in pairs.TICKS},
        results=result)).stem


SUMMARY = 'c2765c92b102de5815fbe069772f48c8897ce399a4341bdcf39c09be07781924'


def study(*,rerun=False):
    q = chain.h.prepare(market_only=True)
    require(digest(opening.report(q))==MARKET and freeze(q)==DESIGN,'REBUILD')
    if rerun:
        for arm,ticks in Replay.runs:
            require(build(q,arm,ticks)==PINS[arm,ticks],'REPLAY')
    require(analyze(q)==SUMMARY,'ANALYSIS')
    return SUMMARY


if __name__=='__main__':
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--rerun',action='store_true')
    print(study(**vars(parser.parse_args())))
