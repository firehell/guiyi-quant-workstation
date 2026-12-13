"""Pair a market-only two-cluster scale with the original 71 management study, by direction."""
from collections import Counter
from decimal import Decimal as D
from hashlib import sha256

from scripts.research import subing_original_chain71 as chain
from scripts.research import subing_adaptive_contrast72 as model
from scripts.research import subing_adaptive_combined68 as paired
from scripts.research import subing_adaptive_exits71 as exits

h, AT = chain.h, chain.timing.AT
read, store, digest, wire = chain.read, chain.store, chain.digest, chain.wire
PLAN = '28924823a1fec4023a86c0309d513843460e532191d5924e5adbccab11cac980'
OUTPUT = chain.ROOT/'output/subing-adaptive-72/directions'
VERSION = 'subing_jm15_cross_l1_directional_replay_v1'
SIDES = {'base':(), 'long':('LONG',), 'short':('SHORT',), 'both':('LONG','SHORT')}
TICKS = (1,2)
ARM_POLICY = {name:digest((VERSION,PLAN,h.rank.POLICY,model.POLICY,model.PLAN,sides))
              for name,sides in SIDES.items() if sides}


def check(ok,reason):
    if not ok:
        raise ValueError('DIRECTIONS72_'+reason)


def protocol():
    raw = (chain.ROOT/'docs/research/subing-adaptive-directions72.md').read_bytes()
    body, marker, _ = raw.partition('\n## 结果\n'.encode())
    check(marker and sha256(body).hexdigest()==PLAN,'PLAN')
    chain.check_plan()
    model.check_plan()


def pick(a,b,sides):
    variable = {'geometry','scale_source','reason','evidence','before_range','action'}
    check({k:v for k,v in a.items() if k not in variable}==
          {k:v for k,v in b.items() if k not in variable} and a['side'] in SIDES['both'],'SOURCE')
    return b if a['side'] in sides else a


def freeze(prepared):
    protocol()
    # Rebuild both market streams before reading any old P&L or creating an account.
    rank, median, base_id = chain.signals(prepared,chain.PROBE)
    (l1,scale,signal_id), market_id = model.scan(prepared)
    check(list(rank)==list(l1) and len(l1)==1379,'COUNT')
    inputs = dict(base=base_id,contrast=signal_id,market=market_id)
    indexed = {}
    for name,sides in SIDES.items():
        if not sides:
            continue
        rows = [pick(rank[t],l1[t],sides) for t in rank]
        identity = (scale if name=='both' else
                    digest((median,scale,sides,[r['scale_source'] for r in rows])))
        indexed[name] = store(OUTPUT/'signals',dict(protocol=PLAN,arm=name,original=chain.original.SEALED,
                                 geometry=ARM_POLICY[name],scale=identity,rows=rows)).stem
    return store(OUTPUT/'design',dict(protocol=PLAN,inputs=inputs,signals=indexed)).stem


class Replay(chain.Chain):
    runs = tuple((k,t) for k in ARM_POLICY for t in TICKS)
    probes = ARM_POLICY
    directory = OUTPUT
    protocol = PLAN
    version = VERSION


def bundle(design,name):
    check(name in ARM_POLICY,'GROUP')
    proof = design['signals'][name]
    data = read(OUTPUT/'signals',proof)
    rows = {AT(x['at']):dict(x,at=AT(x['at']),confirmed_at=AT(x['confirmed_at'])) for x in data['rows']}
    check(len(rows)==len(data['rows'])==1379 and list(rows)==sorted(rows),'CLOCK')
    return rows,data['scale'],proof


def build(prepared,design_id,name,ticks):
    protocol()
    design = read(OUTPUT/'design',design_id)
    check(design_id==DESIGN and design['protocol']==PLAN,'DESIGN')
    run = Replay(prepared,name,ticks,bundle(design,name))
    body = h.c.audited_report(run.drive())
    body.update(protocol=PLAN,design=design_id,proof=run.proof,management_policy=chain.management.POLICY,
                fee_factor=D(1),slippage_ticks=ticks)
    key = store(OUTPUT/'accounts',body).stem
    print(name,ticks,key,body['settled_net'],flush=True)
    return key


DESIGN = 'c59cf52aa8625e5dbc07e2e986b4870110264887b10342908b6db0482ef3781b'


def split(base,long,short,both):
    """Average both swap orders. Interaction is separately reported, not added again."""
    delta = both-base
    interaction = both-long-short+base
    a = ((long-base)+(both-short))/D(2)
    b = ((short-base)+(both-long))/D(2)
    check(a+b==delta,'SPLIT')
    return dict(change=delta,interaction=interaction,long=a,short=b)


def effects(stats):
    ordered = [stats[key] for key in SIDES]
    result = {key:split(*(s[key] for s in ordered)) for key in ('net','realized','floating','fees')}
    quarters = []
    for group in zip(*(s['quarters'] for s in ordered),strict=True):
        check(len({q['end'] for q in group})==1,'END')
        quarters.append(dict(end=group[0]['end'],**split(*(q['net'] for q in group))))
    for key,amount in result['net'].items():
        check(amount==result['realized'][key]+result['floating'][key]==
              sum(q[key] for q in quarters),'COMPONENT')
    return dict(result,quarters=quarters)


def qualification(data):
    return Counter(r['action'] for r in data['signal_decisions'])


def verify(name,ticks,design,book,control):
    if name=='base':
        chain.verify(chain.PROBE,ticks,control)
        check(control['proof']==design['inputs']['base'],'BASE')
        return
    rows,scale,proof = bundle(design,name)
    check(book['signals']==digest(book['signal_decisions']) and
          book['signal_decisions']==wire(list(rows.values())) and
          (book['proof'],book['scale'],book['arm'],book['protocol'],book['design'])==
          (proof,scale,name,PLAN,DESIGN),'BIND')
    check(book['mode']=='confirmed71' and not book['withheld'] and
          all(book[k]==control[k] for k in ('window','terms','factors','management_policy','mode','lane',
              'costs','fee_factor','slippage_ticks','minute_count','switches')) and
          book['run_id']!=control['run_id'],'PARITY')


def audit(book,ticks,market,minutes):
    paths = chain.grid.audit_rounds(book,market,D(1),ticks)
    clocks = chain.check_clocks(book,market,paths)
    plans = chain.pause.legs.check_plans(book,market,(ticks,ticks))
    risk = chain.pause.legs.frag.recognize_risk(book,paths)
    proof = chain.pause.audit(book,minutes)
    check(len(risk['halts'])==len(proof['halts']) and
          len(risk['recoveries'])==len(proof['reviews']),'REVIEWS')
    stats = dict(clocks=clocks,p6=plans,pauses=len(proof['halts']),reviews=len(proof['reviews']),
                 pause_proof=digest(proof),actions=qualification(book),filled=len(paths),
                 **chain.coverage(book,paths),**chain.timing.metrics(book,market.execution,market))
    return stats,paths


def compare(a,b,ticks,market,before,after):
    old,new = a[0],b[0]
    signals = {}
    for x,y in zip(old['signal_decisions'],new['signal_decisions'],strict=True):
        pick(x,y,())
        if x['action'].startswith('OPEN_')!=y['action'].startswith('OPEN_'):
            key = x['contract'],x['side'],AT(x['at'])
            signals[key] = 'ADDED' if y['action'].startswith('OPEN_') else 'REMOVED'
    changes = paired.attribute(a,b,market,ticks)
    check({r['key']:r['kind'] for r in changes['rows'] if r['kind'] in ('ADDED','REMOVED')}==signals,
          'OPPORTUNITY_SET')
    quarters = paired.pair.quarter_deltas(before['quarters'],after['quarters'])
    check(sum(quarters['deltas'])==changes['net'],'PAIR_QUARTERS')
    filled = Counter()
    sides = Counter()
    for r in changes['rows']:
        if r['kind']=='ADDED' and r['after']=='FILLED' or r['kind']=='REMOVED' and r['before']=='FILLED':
            filled[r['kind']] += 1
        sides[r['key'][1]] += r['net']
    check(sum(sides.values())==changes['net'],'SIDE')
    return dict(changes,filled_changes=filled,by_trade_side=sides,quarters=quarters)


def analysis(prepared,ids):
    protocol()
    check(set(ids)==set(Replay.runs) and len(set(ids.values()))==len(Replay.runs),'SCOPE')
    design = read(OUTPUT/'design',DESIGN)
    market,minutes = chain.grid.retry.Market(prepared[0]),chain.pause.s57.Market(prepared[0])
    reports,by_cost = {},{}
    for t in TICKS:
        accounts,stats,pairs = {},{},{}
        for name in SIDES:
            if name=='base':
                pin = chain.PINS[chain.PROBE,t]
                control = book = read(chain.OUTPUT/'accounts',pin)
            else:
                pin = ids[name,t]
                book = read(OUTPUT/'accounts',pin)
            verify(name,t,design,book,control)
            stats[name],paths = audit(book,t,market,minutes)
            stats[name]['account'] = pin
            accounts[name] = book,paths
            reports[name,t] = book
        for a,b in (('base','long'),('base','short'),('long','both'),('short','both'),('base','both')):
            pairs[a+'_'+b] = compare(accounts[a],accounts[b],t,market,stats[a],stats[b])
        by_cost[str(t)] = dict(accounts=stats,effects=effects(stats),pairs=pairs)
    pressure = {k:exits.attribute(reports[k,1],reports[k,2],market) for k in SIDES}
    check(D(pressure['both']['net'])-D(pressure['base']['net'])==
          by_cost['2']['effects']['net']['change']-by_cost['1']['effects']['net']['change'],'COST_PAIR')
    return store(OUTPUT,dict(protocol=PLAN,design=DESIGN,by_cost=by_cost,pressure=pressure)).stem


PINS = {
    ('long',1):'bee63343590e020fe71002346c1033243230854b835784c035940a87cf0d0bbf',
    ('long',2):'2e1dde23aa6f4bba6ad7af70645e924c7bf2d7f86e52e37cdec19469c35b1eb0',
    ('short',1):'e65eb8376b9ffbf9979e4f028f88612a02aeb1f6b273948518bb511f12969702',
    ('short',2):'b66f34af145abc9f7bcb08ccc15cb515b1fddb3bea2d74ffc8e920419d259fb3',
    ('both',1):'2e7fb27b87b8db997a1b2d54a58519c784a1086d7032164f07503fd51a321835',
    ('both',2):'31972a7a9c33c0d73cab3c6fbef8bf85f8236696c3591adc9d898d4c8effbad3',
}


def pressure_proof(prepared,key):
    from scripts.research import subing_adaptive_pressure72 as pressure
    data = read(OUTPUT,key)
    market = chain.grid.retry.Market(prepared[0])
    results = {}
    for name in ('base','both'):
        folder = chain.OUTPUT if name=='base' else OUTPUT
        books = [read(folder/'accounts',data['by_cost'][str(t)]['accounts'][name]['account']) for t in TICKS]
        results[name] = pressure.analyze(data['pressure'][name],*books,market)
    return store(OUTPUT/'pressure',dict(protocol=pressure.PLAN,source=key,results=results)).stem


def study(*,rerun=False):
    context = h.prepare(market_only=True)
    check(freeze(context)==DESIGN,'SIGNALS')
    if rerun:
        for name,t in Replay.runs:
            check(build(context,DESIGN,name,t)==PINS[name,t],'ACCOUNT')
    key = analysis(context,PINS)
    print('paired',key,flush=True)
    check(key==PRIMARY,'REPLICATION')
    pressure = pressure_proof(context,key)
    if rerun:
        for t in TICKS:
            check(diagnose(context,t)==DIAGNOSTICS[t],'DIAGNOSTIC')
    return pressure,trace(context,DIAGNOSTICS)


PRIMARY = 'a8a9e105d6fa23651829ed05ea56a1ff6ef0fd90da8192ce411de96c3e164984'
RESTORE = 'restore_one_added_long'
TRACE = digest((PLAN,PRIMARY,RESTORE,'max_p7_unlocked_winner_previous_added_fill'))


def select(rows):
    released = [r for r in rows if r['kind']=='UNLOCKED' and
                r['before']=='P7_PRODUCT_NET_LOSS_STREAK' and D(r['net'])>0]
    focus = min(released,key=lambda r:(-D(r['net']),AT(r['key'][2])))
    earlier = [r for r in rows if r['kind']=='ADDED' and r['after']=='FILLED' and
               r['key'][1]=='LONG' and AT(r['key'][2])<AT(focus['key'][2])]
    return max(earlier,key=lambda r:AT(r['key'][2]))['key'],focus['key']


class Diagnostic(chain.Chain):
    runs = tuple((RESTORE,t) for t in TICKS)
    probes = {RESTORE:TRACE}
    protocol = TRACE
    directory = OUTPUT
    version = VERSION+'_posthoc'


def diagnose(prepared,ticks):
    protocol()
    primary = read(OUTPUT,PRIMARY)
    check(primary['design']==DESIGN and ticks in TICKS,'SOURCE')
    key,focus = select(primary['by_cost']['1']['pairs']['base_long']['rows'])
    baseline = read(chain.OUTPUT/'accounts',chain.PINS[chain.PROBE,ticks])
    previous = read(OUTPUT/'accounts',PINS['long',ticks])
    before = previous['signal_decisions']
    at = AT(key[2])
    base, = (r for r in baseline['signal_decisions'] if AT(r['at'])==at)
    rows,old_scale,_ = bundle(read(OUTPUT/'design',DESIGN),'long')
    check(before==wire(list(rows.values())) and [base['contract'],base['side'],base['at']]==key and
          base['action']=='DO_NOT_OPEN' and base['geometry']=='FAR' and
          rows[at]['action']=='OPEN_LONG' and base['source']==rows[at]['source'],'FOCUS')
    rows[at] = dict(base,at=at,confirmed_at=AT(base['confirmed_at']))
    scale = digest((TRACE,old_scale,at,base['scale_source']))
    proof = store(OUTPUT/'signals',dict(protocol=TRACE,arm=RESTORE,original=chain.original.SEALED,
                                     geometry=TRACE,scale=scale,rows=list(rows.values()))).stem
    run = Diagnostic(prepared,RESTORE,ticks,(rows,scale,proof))
    body = h.c.audited_report(run.drive())
    body.update(protocol=TRACE,proof=proof,management_policy=chain.management.POLICY,fee_factor=D(1),
                slippage_ticks=ticks,primary=PRIMARY,removed=key,focus=focus)
    return store(OUTPUT/'accounts',body).stem


def trace(prepared,ids):
    from scripts.research import subing_adaptive_concentration59 as concentration

    market,minutes = chain.grid.retry.Market(prepared[0]),chain.pause.s57.Market(prepared[0])
    primary = read(OUTPUT,PRIMARY)
    target,focus = select(primary['by_cost']['1']['pairs']['base_long']['rows'])
    begin,end = AT(target[2]),AT(focus[2])
    evidence = {}
    for t in TICKS:
        old = read(OUTPUT/'accounts',PINS['long',t])
        new = read(OUTPUT/'accounts',ids[t])
        base = read(chain.OUTPUT/'accounts',chain.PINS[chain.PROBE,t])
        check((new['focus'],new['removed'],new['protocol'],new['primary'],new['slippage_ticks'])==
              (focus,target,TRACE,PRIMARY,t),'TRACE_SOURCE')
        check(all(new[k]==old[k] for k in ('terms','factors','management_policy','costs','fee_factor',
                                         'window','minute_count','switches')),'TRACE_CONTROL')
        desired = [b if AT(p['at'])==begin else p for p,b in
                   zip(old['signal_decisions'],base['signal_decisions'],strict=True)]
        check(new['signal_decisions']==desired,'SINGLE_REVERSION')
        cutoff = begin+chain.base.p9.TICK
        for label in ('fills','order_events','attempts','daily','management','switches','recoveries','day_loss_triggers'):
            def prefix(report):
                return h.c.short.neutral(concentration.prior(report,label,cutoff),report['run_id'])
            check(prefix(old)==prefix(new),'PREFIX_'+label)
        stats,paths = audit(new,t,market,minutes)
        prior = chain.grid.audit_rounds(old,market,D(1),t)
        diff = compare((old,prior),(new,paths),t,market,primary['by_cost'][str(t)]['accounts']['long'],stats)
        def affected(report):
            return dict(attempts=[r for r in report['attempts'] if begin<=AT(r['at'])<=end],
                        closes=[r for r in report['closed'] if begin<=AT(r['exit'])<=end],
                        recoveries=[r for r in report['projections']['recoveries']
                                    if begin<=AT(r['evidence']['bar_end'])<=end])
        check(diff['groups']['REMOVED']['count']==1 and 'ADDED' not in diff['groups'],'SINGLE_CHANGE')
        evidence[str(t)] = dict(account=ids[t],stats=stats,changes=diff,before=affected(old),after=affected(new))
    return store(OUTPUT/'trace',dict(protocol=TRACE,primary=PRIMARY,target=target,focus=focus,costs=evidence)).stem


DIAGNOSTICS = {1:'ff10f3a996492c18b266faab484bb55aa8cfae7e6c800bcda58b5f10eee7455b',
               2:'f523c79e06bc2fc78345b8bc2a7111c4e9d4224c42d7d1115101a807845704b6'}


if __name__=='__main__':
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--rerun',action='store_true')
    print(study(rerun=parser.parse_args().rerun))
