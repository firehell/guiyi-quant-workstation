"""Separate an A27 price exception from volume confirmation on those new shorts only."""
from collections import Counter
from decimal import Decimal as D
from fractions import Fraction
from hashlib import sha256

from scripts.research import subing_adaptive_directions72 as pairs
from scripts.research import subing_adaptive_reclaim66 as old
from scripts.research import subing_original_ceiling79 as labels
from scripts.research import subing_original_discipline80 as discipline

chain, AT = pairs.chain, pairs.AT
read, store, wire, digest = chain.read,chain.store,chain.wire,chain.digest
PLAN = '73a2e6e6d0e43c1e2575f8c9339bcfa5f90320e35251099676fd8aab023d345d'
VERSION = 'subing_jm15_local_price_short_exception_confirmation_v1'
OUTPUT = chain.ROOT/'output/subing-adaptive-80/reclaim'
PRICE, CONFIRM = 'candidate_adjacent80','candidate_adjacent_volume80'
POLICIES = {PRICE:old.quote.POLICY, CONFIRM:VERSION}
REVIEW = '1a71942201500b83fe8ecca5d55fbcd4a6dc76ccb9ffd8a5dc419ba5af64ba5c'
ANSWERS = 'f890a5b06b1e3a3739a6907349e1222b8ac9ae6b8bf0940de4fcbe020a8da673'


def require(ok,reason):
    if not ok:
        raise ValueError('RECLAIM80_'+reason)


def protocol():
    head,marker,_ = (chain.ROOT/'docs/research/subing-adaptive-reclaim80.md').read_bytes().partition(
        '\n## 结果\n'.encode())
    require(marker and sha256(head).hexdigest()==PLAN,'PLAN')
    chain.check_plan()
    old.quote._check_plan()


def parent(ticks):
    book = read(chain.OUTPUT/'accounts',chain.PINS[chain.PROBE,ticks])
    chain.verify(chain.PROBE,ticks,book)
    return book


def response(prior,proposed,current,previous):
    if proposed!='OPEN_SHORT' or prior==proposed:
        return proposed
    require(prior=='DO_NOT_OPEN','NOT_EXCEPTION')
    if any(v is None or not v.is_finite() or v<0 for v in (current,previous)) or previous==0:
        return 'WAIT_EVIDENCE'
    return 'OBSERVE' if current<previous else proposed


def confirmation(base,new,tape):
    pairs.pick(base,new,())
    if base['action']==new['action'] or new['action']!='OPEN_SHORT':
        return new
    prev,bar = tape.pair('15m',AT(new['at']))
    require(bar['source']==new['source'] and AT(prev['confirmed_at'])<AT(new['at']) and
            new['range_reason']==old.quote.upper.P17 and base['reason']==old.quote.VETO and
            new['geometry']=='NEAR' and new['side']=='SHORT','EXCEPTION')
    q,p = [D(v['volume']) if v['volume'] is not None else None for v in (bar,prev)]
    action = response(base['action'],new['action'],q,p)
    if action!='WAIT_EVIDENCE':
        require(Fraction(new['volume_ratio'])==Fraction(q)/Fraction(p),'VOLUME')
    if action==new['action']:
        return new
    return dict(new,action=action,before_range=action,reason='RECLAIM80_VOLUME_'+action,
                evidence=digest((VERSION,new['evidence'],prev['source'],q,p)))


def freeze(prepared):
    protocol()
    original = read(old.quote.OUTPUT,old.MARKET)
    require(original['protocol']==old.quote.PLAN and original['policy']==old.quote.POLICY and
            original['snapshot']==wire(prepared[0].sources),'ARCHIVE')
    prices = [r['technical'] for r in original['rows']]
    base = [r['baseline'] for r in original['rows']]
    require(len(prices)==1379 and digest(prices)==original['signal_hash'] and
            all(parent(t)['signal_decisions']==base for t in pairs.TICKS),'SOURCE')
    tapes = {k:chain.base.entry.Tape(part.item) for k,part in prepared[1].items()}
    sessions = {(i.contract,i.sessions[0].trading_day):i.sessions for i in prepared[0].calendar}
    availability = {x['source']:x for x in prices}
    for contract,part in prepared[1].items():
        for event in part.item['crossings']['15m']:
            ref = availability.pop(event['source'])
            day = discipline.DAY(event['trading_day'])
            opening = discipline.strict_opening(tapes[contract],event,sessions[contract,day])
            require(opening!=discipline.UNPROVEN and opening.reason==ref['range_reason'] and
                    wire(opening.first_exit_at)==ref['range_exit'],'P17_PREFIX')
    require(not availability,'P17_SCOPE')
    volume = [confirmation(b,n,tapes[n['contract']]) for b,n in zip(base,prices,strict=True)]
    require(sum(b['action'].startswith('OPEN_') for b in base)==341 and
            sum(x['action'].startswith('OPEN_') for x in prices)==421 and
            all(not b['action'].startswith('OPEN_') or b==n==v for b,n,v in zip(base,prices,volume,strict=True)),
            'BASE_SCOPE')
    pins = {arm:store(OUTPUT/'signals',dict(protocol=PLAN,arm=arm,original=chain.original.SEALED,
            geometry=POLICIES[arm],scale=original['scale_hash'],rows=rows)).stem
            for arm,rows in ((PRICE,prices),(CONFIRM,volume))}
    return store(OUTPUT/'design',dict(protocol=PLAN,source=old.MARKET,signals=pins)).stem


class Replay(chain.Chain):
    runs = tuple((k,t) for k in POLICIES for t in pairs.TICKS)
    probes = POLICIES
    directory = OUTPUT
    protocol = PLAN
    version = VERSION


def bundle(arm):
    design = read(OUTPUT/'design',DESIGN)
    pin = design['signals'][arm]
    body = read(OUTPUT/'signals',pin)
    require(design['protocol']==body['protocol']==PLAN and design['source']==old.MARKET and
            body['arm']==arm and body['geometry']==POLICIES[arm],'DESIGN')
    rows = {AT(r['at']):dict(r,at=AT(r['at']),confirmed_at=AT(r['confirmed_at'])) for r in body['rows']}
    require(len(rows)==len(body['rows'])==1379 and list(rows)==sorted(rows),'ORDER')
    return rows,body['scale'],pin


def build(prepared,arm,ticks):
    protocol()
    run = Replay(prepared,arm,ticks,bundle(arm))
    report = chain.h.c.audited_report(run.drive())
    report.update(protocol=PLAN,design=DESIGN,proof=run.proof,management_policy=chain.management.POLICY,
                  fee_factor=D(1),slippage_ticks=ticks)
    pin = store(OUTPUT/'accounts',report).stem
    print(arm,ticks,pin,report['settled_net'],flush=True)
    return pin


DESIGN = 'ba80b0893ba48e653bc2ddad78996707e99a8545f6f76fbb43344a9e24437754'
LEGACY = 'a0ccffcc0ec0a269ba686399558ecee87a06c8982df189675dd18213927fc938'
MARKET = '750cfce0ffb635dcc8d62cd84abdbc50a330e33d8ec3694ba5f55b579a271766'


def crosscheck(prepared):
    from scripts.research import subing_adaptive_adjacent80 as audit
    (rows,scale,_),market = audit.scan(prepared)
    require(market==MARKET and freeze(prepared)==DESIGN,'REBUILT')
    price,target,_ = bundle(PRICE)
    require(target==scale and list(price)==list(rows),'SCALE')
    for t,x in price.items():
        y = rows[t]
        require(wire(x)==wire(dict(y,reason=x['reason'],evidence=x['evidence'])),'PARITY')


def reviewed():
    # Human responses and counterfactual volumes are confined to this read-only diagnostic.
    protocol()
    src = read(labels.OUTPUT,REVIEW)
    previous = read(old.quote.OUTPUT,ANSWERS)
    archive = {tuple(c['key']):c for c in previous['rows']}
    require(previous['market']==old.MARKET and previous['protocol']==old.quote.PLAN and
            src['protocol']==labels.PLAN and len(archive)==len(src['rows'])==35,'REVIEW')
    quote = old.quote
    available = {(product,contract,f) for product,contract,freq,*_ in archive
                 for f in {'15m',freq,quote.adjacent.PERIOD[freq]}}
    catalog = quote.rank.transfer._features_catalog(sorted(available))
    cases = []
    for row in src['rows']:
        key = tuple(row['key'])
        ref = archive.pop(key)
        fact = quote.adjacent._target(ref,catalog,crop=True)
        require(quote._same_prices(fact,ref['proof']) and row['source']==ref['facts']['source']==fact['source']
                and row['market']==ref['market'] and row['human_geometry']==ref['human_geometry']
                and row['range_reason']==ref['facts']['range_reason'],'CASE')
        actions = {}
        for name,g in [('market',ref['rank59']['geometry']),('given',row['human_geometry'])]:
            base = row['geometry_options'][g]
            proposal,_ = quote.decide(base,row['first'],g,row['range_reason'],fact)
            price = proposal[1] if proposal else base
            if name=='market':
                require((base,price)==(ref['rank59']['action'],ref['quote66']['action']),'CASE_PARITY')
            actions[name] = (base,price)
        previous_volume = D(ref['facts']['previous_volume'])
        for era in labels.ERAS:
            groups = {'union':row['lanes']}
            for item in row['lanes']:
                groups.setdefault(item['group'],[]).append(item)
            for group,items in groups.items():
                for q,info in labels.merged([dict(x,quantity=D(x['quantity'])) for x in items],era).items():
                    for name,(base,price) in actions.items():
                        values = dict(base=base,price=price,volume=response(base,price,q,previous_volume))
                        cases.append(dict(key=key,names=row['names'],era=era,group=group,scale=name,volume=q,
                            previous=previous_volume,answers=info['answers'],actions=values,
                            matches={k:labels.explicitly_matches(v,info['answers']) for k,v in values.items()}))
    require(not archive,'COVERAGE')
    tally = {}
    for era in labels.ERAS:
        for scale in ('market','given'):
            for group,size in [('actual',35),('equal',32),('legacy',23),('union',80)]:
                subset = [c for c in cases if (c['era'],c['scale'],c['group'])==(era,scale,group)]
                require(len(subset)==size,'DENOMINATOR')
                tally['_'.join((era,scale,group))] = {k:sum(x['matches'][k] for x in subset)
                                                      for k in ('base','price','volume')}
    require(tally['revised_given_union']['base']==51 and tally['original_given_union']['base']==49,'LABELS')
    return store(OUTPUT,dict(protocol=PLAN,review=REVIEW,source=ANSWERS,tally=tally,cases=cases)).stem


REVIEWED = '51939c6b2373bb8a2dfa7427d4979e07fcbbac96a08f67bf2b878d062b8c553c'
PINS = {1:'7b5b5b1ba20a1a1a015db14f069182b50829bc2807770ebd9aab424df8b16feb',
        2:'02ec174bd106141439101e6a9f4c51719753992d3a221e5bdaac6acc30f0bc1d'}
VOLUME = {1:'d5ee8247984d6533b0d781df86b2cf904110b97d27ce2ea1f0021ff9451e0dea',
          2:'4a50065a504df51a811bc169f9cc5da7944da9db9a2592b5324444d65c75f4ae'}


def load(arm,ticks):
    control = parent(ticks)
    pin = {PRICE:PINS,CONFIRM:VOLUME}[arm][ticks]
    report = read(OUTPUT/'accounts',pin)
    rows,scale,key = bundle(arm)
    require((report['proof'],report['scale'],report['arm'],report['protocol'],report['design'])==
            (key,scale,arm,PLAN,DESIGN) and report['signal_decisions']==wire(list(rows.values()))
            and report['signals']==digest(report['signal_decisions']) and not report['withheld'] and
            report['version'].startswith(VERSION+':'+PLAN+':') and report['run_id']!=control['run_id'] and
            all(report[k]==control[k] for k in ('terms','factors','window','minute_count','switches','mode',
                'management_policy','lane','costs','fee_factor','slippage_ticks','scale')),'IDENTITY')
    return report


def aggregate(rows):
    return dict(count=len(rows),before=Counter(x['before'] for x in rows),
                after=Counter(x['after'] for x in rows),net=sum((r['net'] for r in rows),D(0)),
                positive=sum(r['net']>0 for r in rows),negative=sum(r['net']<0 for r in rows))


def attribution(changes,legacy):
    """Partition the full account delta by original eligibility, even after positions diverge."""
    price,volume,switch = (changes[k] for k in ('price','volume','switch'))
    selected = {r['key'] for r in volume['rows'] if r['kind']=='ADDED'}
    all_new = {r['key'] for r in price['rows'] if r['kind']=='ADDED'}
    removed = {r['key'] for r in switch['rows'] if r['kind']=='REMOVED'}
    require(len(selected)==55 and len(removed)==25 and selected.isdisjoint(removed)
            and selected|removed==all_new,'PARTITION')
    results = {}
    for name,change in changes.items():
        groups = {k:[] for k in ('below','at_least_equal','original')}
        for r in change['rows']:
            tag = 'below' if r['key'] in removed else 'at_least_equal' if r['key'] in selected else 'original'
            groups[tag].append(r)
        result = {k:aggregate(v) for k,v in groups.items()}
        require(result['original']['count']==341 and sum(x['net'] for x in result.values())==change['net'],
                'GROUP_CASH')
        results[name] = result
    require(all(results['price'][k]['net']+results['switch'][k]['net']==results['volume'][k]['net']
                for k in results['price']),'PATH_CASH')
    earlier = legacy['changes']
    previous = {tuple(r['key']):D(r['delta']) for r in earlier['paths']}
    require(len(previous)==421 and previous.keys()=={tuple(wire(r['key'])) for r in price['rows']}
            and D(earlier['delta'])==sum(previous.values())==D(legacy['local']['net'])-D(legacy['median']['net']),
            'OLD_SCOPE')
    diff = [{'key':r['key'],'interaction':r['net']-previous[tuple(wire(r['key']))]} for r in price['rows']]
    require(sum(r['interaction'] for r in diff)==price['net']-D(earlier['delta']),'INTERACTION')
    return dict(groups=results,old_price_effect=D(earlier['delta']),
                management_interaction=price['net']-D(earlier['delta']),interaction_rows=diff)


def analysis(q):
    legacy = read(old.OUTPUT,LEGACY)
    require(legacy['market']==old.MARKET and legacy['protocol']==old.PLAN,'LEGACY')
    market,minutes = chain.grid.retry.Market(q[0]),chain.pause.s57.Market(q[0])
    result = {}
    for t in pairs.TICKS:
        reports = dict(base=parent(t),price=load(PRICE,t),volume=load(CONFIRM,t))
        stats,books,changes = {},{},{}
        for name,r in reports.items():
            stats[name],paths = pairs.audit(r,t,market,minutes)
            books[name] = r,paths
        for name,x,y in [('price','base','price'),('volume','base','volume'),('switch','price','volume')]:
            changes[name] = pairs.compare(books[x],books[y],t,market,stats[x],stats[y])
        result[str(t)] = dict(stats=stats,changes=changes,
                              decomposition=attribution(changes,legacy['results']['plain_'+str(t)]))
    return store(OUTPUT,dict(protocol=PLAN,design=DESIGN,market=MARKET,legacy=LEGACY,
                 price=PINS,volume=VOLUME,review=REVIEWED,results=result)).stem


SUMMARY = '4b9472475568d605a4ff038cfd03e90df36a29a3eb9844dc5805f0fcc14fe4be'


def study(*,rerun=False):
    q = chain.h.prepare(market_only=True)
    crosscheck(q)
    if rerun:
        for arm,pins in [(PRICE,PINS),(CONFIRM,VOLUME)]:
            for ticks in pairs.TICKS:
                require(build(q,arm,ticks)==pins[ticks],'ACCOUNT')
    require(reviewed()==REVIEWED and analysis(q)==SUMMARY,'REPRODUCTION')
    return SUMMARY


if __name__=='__main__':
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--rerun',action='store_true')
    print(study(**vars(parser.parse_args())))
