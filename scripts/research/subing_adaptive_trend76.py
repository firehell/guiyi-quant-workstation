"""Separate long and short higher-timeframe checks on one sealed Rank59 control."""
from collections import Counter
from decimal import Decimal as D
from hashlib import sha256

from scripts.research import subing_adaptive_alignment76 as model
from scripts.research import subing_adaptive_directions72 as pairs
from scripts.research import subing_adaptive_path75 as prior
from scripts.research import subing_original_alignment75 as support

chain = pairs.chain
read,store,wire,digest,AT = pairs.read,pairs.store,pairs.wire,pairs.digest,pairs.AT
PLAN = '2553fc356f122e29fac83ca912a01a0c050261d9265df50140fa36f6a6a2e110'
SUPPORT = 'eb82fd762ac541aff4a741488afcf75adc86894648841da7bca30fc482314ec0'
VERSION = 'subing_jm15_strict_higher_direction_v1'
OUTPUT = chain.ROOT/'output/subing-adaptive-76/trend'
POLICIES = {k:digest((VERSION,PLAN,chain.h.rank.POLICY,model.PLAN,model.POLICY,v))
            for k,v in pairs.SIDES.items() if v}


def check(condition,message):
    if not condition:
        raise ValueError('TREND76_'+message)


def protocol():
    raw = (chain.ROOT/'docs/research/subing-adaptive-trend76.md').read_bytes()
    head,mark,_ = raw.partition('\n## 结果\n'.encode())
    check(mark and sha256(head).hexdigest()==PLAN,'PLAN')
    chain.check_plan()
    model.check_plan()


def filtered(row,sides):
    if row['side'] not in sides or not row['action'].startswith('OPEN_'):
        return row
    slopes = {}
    for f,at,slope,_ in row['higher']:
        check(f not in slopes and AT(str(at))<AT(str(row['at'])),'CLOCK')
        slopes[f] = D(slope) if slope is not None else None
    sign = 1 if row['side']=='LONG' else -1
    if all(slopes.get(f) is not None and slopes[f]*sign>0 for f in ('30m','60m')):
        return row
    return dict(row,action='OBSERVE',before_range='OBSERVE',reason=model.REASON)


def freeze(prepared):
    protocol()
    (joint,measure,pin),market = model.scan(prepared)
    proof = prior.RANK
    baseline = read(chain.OUTPUT/'signals',proof)
    scale = baseline['scale']
    control = {AT(r['at']):r for r in baseline['rows']}
    check(scale==measure and len(control)==len(baseline['rows'])==1379 and
          list(control)==list(joint),'INPUTS')
    signals = {}
    for arm in POLICIES:
        sides = pairs.SIDES[arm]
        rows = [pairs.pick(r,wire(joint[t]),sides) for t,r in control.items()]
        check(rows==[filtered(r,sides) for r in control.values()],'RECONSTRUCTION')
        signals[arm] = store(OUTPUT/'signals',dict(protocol=PLAN,arm=arm,original=chain.original.SEALED,
                             geometry=POLICIES[arm],scale=scale,rows=rows)).stem
    return store(OUTPUT/'design',dict(protocol=PLAN,base=proof,scale=scale,source=pin,
                                      market=market,signals=signals)).stem


class Replay(chain.Chain):
    runs = tuple((k,t) for k in POLICIES for t in pairs.TICKS)
    probes = POLICIES
    directory = OUTPUT
    protocol = PLAN
    version = VERSION


def bundle(name):
    design = read(OUTPUT/'design',DESIGN)
    pin = design['signals'][name]
    body = read(OUTPUT/'signals',pin)
    check((design['base'],design['protocol'],body['arm'],body['protocol'],body['geometry'],body['scale'])==
          (prior.RANK,PLAN,name,PLAN,POLICIES[name],design['scale']),'SEAL')
    rows = {AT(r['at']):dict(r,at=AT(r['at']),confirmed_at=AT(r['confirmed_at'])) for r in body['rows']}
    check(len(rows)==len(body['rows'])==1379 and list(rows)==sorted(rows),'ORDER')
    return rows,body['scale'],pin


def build(prepared,name,ticks):
    protocol()
    run = Replay(prepared,name,ticks,bundle(name))
    book = chain.h.c.audited_report(run.drive())
    book.update(design=DESIGN,protocol=PLAN,proof=run.proof,management_policy=chain.management.POLICY,
                fee_factor=D(1),slippage_ticks=ticks)
    pin = store(OUTPUT/'accounts',book).stem
    print(name,ticks,pin,book['settled_net'],flush=True)
    return pin


def support_overlap():
    """Only use archived annotations after all admission records have been sealed."""
    evidence = read(support.OUTPUT,SUPPORT)
    check(evidence['protocol']==support.PLAN and evidence['design']==prior.DESIGN,'SUPPORT')
    baseline = read(chain.OUTPUT/'signals',prior.RANK)['rows']
    joint = list(bundle('both')[0].values())
    count = Counter()
    for source,old,new in zip(evidence['rows'],baseline,joint,strict=True):
        check((source['contract'],source['at'],source['side'],source['source'])==
              (old['contract'],old['at'],old['side'],old['source']) and
              ('median' in source['admissions'])==old['action'].startswith('OPEN_'),'ALIGN')
        if 'median' in source['admissions']:
            group = 'KEPT' if new['action'].startswith('OPEN_') else 'REMOVED'
            count[old['side'],group,source['review']['geometry'],bool(source['fragile'])] += 1
    check(sum(count.values())==341,'SUPPORT_COHORT')
    return [(*k,n) for k,n in sorted(count.items())]


def concentration(pair):
    """Leave a single positive booked effect out arithmetically, without reordering later trades."""
    def calculate(rows):
        net = sum((r['net'] for r in rows),D(0))
        best = max((r for r in rows if r['net']>0), key=lambda x:x['net'], default=None)
        return dict(net=net,best=best and best['key'],without_best=net-(best['net'] if best else D(0)))
    check(not any(r['kind']=='ADDED' for r in pair['rows']),'UNEXPECTED_ADMISSION')
    direct,other = [calculate([r for r in pair['rows'] if (r['kind']=='REMOVED')==flag]) for flag in (True,False)]
    check(direct['net']==pair['direct'] and other['net']==pair['other'],'TRANSITIONS')
    return dict(direct=direct,other=other,all=calculate(pair['rows']))


DESIGN = '355bdc5f20e11b6dcf0034e2b2d46f22ff38344dda7f8ba63c164095fb50d828'


def load(arm,ticks,base):
    pin = PINS[arm,ticks]
    book = read(OUTPUT/'accounts',pin)
    rows,scale,proof = bundle(arm)
    check(book['signal_decisions']==wire(list(rows.values()))==
          [filtered(r,pairs.SIDES[arm]) for r in base['signal_decisions']],'CONTROLS')
    check(book['signals']==digest(book['signal_decisions']) and scale==book['scale']==base['scale']
          and (book['protocol'],book['design'],book['arm'],book['proof'])==(PLAN,DESIGN,arm,proof)
          and book['version'].startswith(VERSION+':'+PLAN+':') and not book['withheld']
          and book['run_id']!=base['run_id'] and all(book[k]==base[k] for k in
          ('terms','factors','minute_count','switches','window','mode','management_policy',
           'fee_factor','costs','lane','slippage_ticks')),'IDENTITY')
    return pin,book


def replay_summary(prepared,t):
    protocol()
    check(t in pairs.TICKS and set(PINS)==set(Replay.runs) and len(set(PINS.values()))==6,'GROUPS')
    market = chain.grid.retry.Market(prepared[0])
    minutes = chain.pause.s57.Market(prepared[0])
    control = chain.PINS[chain.PROBE,t]
    base = read(chain.OUTPUT/'accounts',control)
    chain.verify(chain.PROBE,t,base)
    check(base['proof']==prior.RANK,'REFERENCE')
    stats,books,comparisons = {},{},{}
    for arm in pairs.SIDES:
        pin,book = (control,base) if arm=='base' else load(arm,t,base)
        result,paths = pairs.audit(book,t,market,minutes)
        stats[arm] = dict(result,account=pin)
        books[arm] = book,paths
    for a,b in (('base','long'),('base','short'),('long','both'),('short','both'),('base','both')):
        pair = pairs.compare(books[a],books[b],t,market,stats[a],stats[b])
        pair['concentration'] = concentration(pair)
        comparisons[a+'_'+b] = pair
    return store(OUTPUT/'paired',dict(protocol=PLAN,design=DESIGN,ticks=t,accounts=stats,
                effects=pairs.effects(stats),pairs=comparisons)).stem


def quarter_signs(low,high):
    controls = set()
    for a,b in zip(low['accounts']['base']['quarters'],high['accounts']['base']['quarters'],strict=True):
        check(a['end']==b['end'] and a['end'] not in controls,'QUARTER_ID')
        controls.add(a['end'])
    check(len(controls)==13,'PERIODS')
    for key in low['pairs']:
        counts = Counter()
        first,second = [d['pairs'][key]['quarters']['deltas'] for d in (low,high)]
        check(len(first)==len(second)==len(controls),'PERIOD_COUNT')
        for x,y in zip(first,second,strict=True):
            group = ('both_up' if min(D(x),D(y))>0 else 'both_down' if max(D(x),D(y))<0
                     else 'tie' if not D(x) or not D(y) else 'opposite')
            counts[group] += 1
        yield key,counts


def summarize(prepared):
    protocol()
    low,high = [read(OUTPUT/'paired',PAIRED[t]) for t in pairs.TICKS]
    market = chain.grid.retry.Market(prepared[0])
    results,bases = {},[]
    for t,report in enumerate((low,high),1):
        check((report['protocol'],report['design'],report['ticks'])==(PLAN,DESIGN,t),'PAIR')
        key = report['accounts']['base']['account']
        check(key==chain.PINS[chain.PROBE,t],'BASE')
        bases.append(read(chain.OUTPUT/'accounts',key))
    for arm in pairs.SIDES:
        books = []
        for t,(base,doc) in enumerate(zip(bases,(low,high),strict=True),1):
            if arm=='base':
                book = base
            else:
                key,book = load(arm,t,base)
                check(key==doc['accounts'][arm]['account'],'SCOPE')
            books.append(book)
        price = pairs.exits.attribute(*books,market)
        results[arm] = dict(bridge=prior.cost_bridge(price,low['accounts'][arm],high['accounts'][arm]),
                            details=price)
        if arm!='base':
            check(D(price['net'])-D(results['base']['details']['net'])==
                  D(high['pairs']['base_'+arm]['net'])-D(low['pairs']['base_'+arm]['net']),'SLIP')
    return store(OUTPUT,dict(protocol=PLAN,design=DESIGN,paired={str(t):v for t,v in PAIRED.items()},
                 pressure=results,quarters=dict(quarter_signs(low,high)),support=SUPPORT,
                 overlap=support_overlap())).stem


PINS = {
    ('long',1):'1b0125381c706070ad9bc2362ba1ba19183a7416fc2a3d47875042a8c718c75f',
    ('long',2):'fb67435a2e4b3710a51561b6d1f28be788710fba93883a28fa9973095cb3a3a8',
    ('short',1):'bc90a58af1e71e4a78fdee5a086fe1a2717d737006d07cc8c7130ec6a2852543',
    ('short',2):'2347d61e985f9823482f3d3eb946dd4fbe985dc5d29ac6f0544213d52af003a0',
    ('both',1):'856171f0ff53084dc9a5a643378d2ca22ed46cfa45a21442f2261422773be32d',
    ('both',2):'ef5ee589e5a27903a5ee4e0e1fff5c68f829b0052ca57002a7e6269d4427fd27',
}
PAIRED = {1:'052037132cd1308757910c62d0cbfebf7404618ea8b0ed562055afe440c340d1',
          2:'86a5425e691280ef70dcd224d40988f505e3f19b52ec5e4bbd83212e8e238fe5'}


def equal_count(prepared):
    """Post-hoc contrast of the two 253-request arms. No order or exposure substitution."""
    market = chain.grid.retry.Market(prepared[0])
    before = read(prior.OUTPUT/'design',prior.DESIGN)
    source = read(support.OUTPUT,SUPPORT)
    original = read(chain.OUTPUT/'signals',prior.RANK)
    long = bundle('long')[0]
    both = prior.bundle(before,'intersection')[0]
    overlap = Counter()
    for ref,r in zip(source['rows'],original['rows'],strict=True):
        at = AT(r['at'])
        x,y = both[at],long[at]
        check(r['source']==ref['source']==x['source']==y['source'],'EQUAL_TIME')
        if r['action'].startswith('OPEN_'):
            a,b = (row['action'].startswith('OPEN_') for row in (x,y))
            overlap[('KEPT' if a and b else 'REMOVED' if a else 'ADDED' if b else 'NEITHER'),
                    r['side'],ref['review']['geometry']] += 1
    counts = Counter()
    for (kind,_,_),n in overlap.items():
        counts[kind] += n
    check(counts['ADDED']==counts['REMOVED'] and counts['KEPT']+counts['ADDED']==253 and
          sum(counts.values())==341,'EQUAL_COUNT')
    reports = {}
    for t in pairs.TICKS:
        base = read(chain.OUTPUT/'accounts',chain.PINS[chain.PROBE,t])
        a = prior.load('intersection',t,before,base)
        b = load('long',t,base)
        evidence = [read(prior.OUTPUT/'paired',prior.PAIRED[t])['accounts']['intersection'],
                    read(OUTPUT/'paired',PAIRED[t])['accounts']['long']]
        audited = []
        for (pin,book),stats in zip((a,b),evidence,strict=True):
            paths = chain.grid.audit_rounds(book,market,D(1),t)
            check(pin==stats['account'] and len(book['attempts'])==253 and len(paths)==stats['filled'],'PAIR')
            audited.append((book,paths))
        delta = pairs.compare(*audited,t,market,*evidence)
        check(all(delta['groups'][k]['count']==counts[k] for k in ('ADDED','REMOVED')),'CHANGED')
        fees = D(evidence[1]['fees'])-D(evidence[0]['fees'])
        best = max(D(0),max(r['net'] for r in delta['rows']))
        reports[str(t)] = dict(old=a[0],new=b[0],fees=fees,gross=delta['net']+fees,
                               without_best=delta['net']-best,difference=delta)
    return store(OUTPUT/'equal_count',dict(protocol=PLAN,design=DESIGN,prior_design=prior.DESIGN,support=SUPPORT,
                 overlap=[(*k,n) for k,n in sorted(overlap.items())],reports=reports)).stem


SUMMARY = '5cebb39885eb51d9e0d9d59a69bf42ced79e57dc1cc44d31cbe941ace72963de'
EQUAL_COUNT = '4e8b042da9e9e5f2d25ffd5ff2f5bd9962bb5b14d70e36f625841854e16df049'


def study(*,rerun=False):
    prepared = chain.h.prepare(market_only=True)
    check(freeze(prepared)==DESIGN,'MARKET')
    if rerun:
        for name,ticks in Replay.runs:
            check(build(prepared,name,ticks)==PINS[name,ticks],'ACCOUNT')
    for ticks in pairs.TICKS:
        check(replay_summary(prepared,ticks)==PAIRED[ticks],'PAIR_REPLICATION')
    check(summarize(prepared)==SUMMARY,'COST_REPLICATION')
    check(equal_count(prepared)==EQUAL_COUNT,'EQUAL_REPLICATION')
    return SUMMARY,EQUAL_COUNT


if __name__=='__main__':
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--rerun',action='store_true')
    print(study(rerun=parser.parse_args().rerun))
