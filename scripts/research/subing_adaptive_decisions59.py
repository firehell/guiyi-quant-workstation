"""Fixed 35-action diagnostic. No manual answer or hypothetical volume can emit an order."""
from collections import Counter, defaultdict
from decimal import Decimal as D
from fractions import Fraction
from hashlib import sha256

from scripts.research import subing_adaptive_entry47 as e
from scripts.research import subing_adaptive_rank59 as rank

a = rank.actions
q = rank.q75
PLAN = '6e0a5b212eaef3a3c9ca69feec013080f489ff5f48283b676f1e37c2f7bfac98'
SOURCE = '36091d65a88694004b486c23b800b93507c145e5d98f7f2b831ae719e4cd3233'
OUTPUT = rank.OUTPUT.parent/'decisions'
ADJACENT = {'15m':'30m','30m':'60m','60m':'1d'}
METHODS = ('q75','rank59','answered_only')
GEOMETRY = 'A24_SIGNED_GEOMETRY_UNPROVEN'


def check(ok,tag):
    if not ok:
        raise ValueError('DECISIONS59_'+tag)


def inputs():
    raw = (e.universe.ROOT/'docs/research/subing-adaptive-decisions59.md').read_bytes()
    check(sha256(raw.split('\n## 结果\n'.encode(),1)[0]).hexdigest()==PLAN,'PROTOCOL')
    r = a.archive._read(f'output/subing-adaptive-59/rank/{SOURCE}.json',SOURCE)
    old = a.archive._read(f'output/subing-adaptive-56/quartile/{rank.SOURCE_56}.json',rank.SOURCE_56)
    check(r['protocol']==rank.PLAN and old['protocol']==q.PLAN and r['source_56']==rank.SOURCE_56,'MODEL')
    known = a.original_answers({tuple(x['key']) for x in r['cases']})
    targets = [x for x in r['cases'] if tuple(x['key']) in known]
    check(len(targets)==len(known)==35 and len(r['cases'])==54,'SCOPE')
    available = [(p,k,period) for p,k,*_ in known for period in ADJACENT.keys()|{'1d'}]
    return targets,known,rank.transfer._features_catalog(available),old,r


def equal_answers(keys):
    prior,charts,independent = (a.archive._read(*a.archive.SOURCES[i]) for i in (27,37,39))
    equal = defaultdict(list)
    for name,x in prior['shorts']['charts'].items():
        if x['owner_equal']:
            equal[a._old_key(x['facts'],'SHORT')].append((name,x['owner_equal']))
    for name,x in charts['cases'].items():
        key = a._old_key(x['market'],x['group'].split(':')[-2])
        for lane,item in x['actions'].items():
            if lane!='actual' and item['volume']['raw_ratio']=='1' and item['original_action']:
                equal[key].append((name,item['original_action']))
    v = {}
    for name,x in independent['items'].items():
        key = a._old_key(x,'SHORT')
        equal[key].append((name,x['answers']['equal']['human']))
        v[key] = x
    check(len(v)==6 and set(v)<=keys,'V_SCOPE')
    return {k:items for k,items in equal.items() if k in keys},v


def market_inputs(target,catalog,cropped):
    p,k,f,day,stamp,side = target['key']
    at = e.AT(stamp)
    streams = {}
    required = {'15m',f,ADJACENT[f]}
    if f=='15m':
        required.add('60m')
    for freq in sorted(required):
        bars, = (xs for sha,xs in catalog[p,k,freq] if sha==target['market_sha256'])
        if cropped:
            bars = [x for x in bars if e.AT(x['bar_end'])<=at and (freq in (f,'15m') or e.AT(x['bar_end'])<at)]
        streams[freq] = dict(bars=bars)
    tape = e.Tape(dict(product=p,physical_contract=k,frequencies=streams))
    pair = tape.pair(f,at)
    check(pair is not None,'ENDPOINT')
    prev,bar = pair
    view = target['view']
    known = e.AT(bar['confirmed_at'])
    check(bar['phase']=='OWNED' and bar['trading_day']==day and
          (bar['source'],prev['source'],known,side)==(view['target_source'],view['previous_source'],
          e.AT(view['known_at']),view['direction']), 'IDENTITY')
    market = e.entry.ShortFacts(p,k,f,e.DAY(day),at,known,e.AT(prev['bar_end']),e.AT(prev['confirmed_at']),
             bar['source'],prev['source'],D(view['height']),D(bar['close']),D(bar['ema']),D(prev['ema']),
             'UNKNOWN',D(bar['volume']),D(prev['volume']))
    higher,adjacent,proof = [],None,{}
    for upper in sorted(required-{'15m',f}):
        earlier = tape.pair(upper,at,earlier=True)
        check(earlier is not None,'PRIOR')
        last,x = earlier
        fact = e.PeriodFact(p,k,upper,e.AT(x['bar_end']),e.AT(x['confirmed_at']),x['source'],None,'EMA_SIDE')
        prior = e.PriorAverage(fact,D(x['ema'])-D(last['ema']),D(x['close'])-D(x['ema']))
        higher.append(prior)
        if upper==ADJACENT[f]:
            adjacent = e.entry.AdjacentAverage(fact.bar_end,prior)
        proof[upper] = dict(bar_end=x['bar_end'],known=x['confirmed_at'],source=x['source'],previous=last['source'],
                            slope=prior.slope,close=D(x['close']),ema=D(x['ema']))
    facts = e.entry.EntryFacts(market,side,'EMA21',tuple(higher))
    actual,equal = (e.entry.evaluate_entry(facts,(),as_of=known,adjacent=adjacent,hypothetical_volume=quantity)
                    for quantity in (None,market.previous_volume))
    check((actual.action,actual.reason)==(equal.action,equal.reason) and equal.counterfactual
          and not actual.counterfactual,'VOLUME_DEPENDENCE')
    discipline = tape.opening(dict(trading_day=day,bar_end=stamp,confirmed_at=bar['confirmed_at'],
                                   frequency=f,direction=side))
    return dict(upper=proof,source=bar['source'],at=at,known=known,volume=market.volume,
                previous_volume=market.previous_volume,local_slope=market.slope,
                gate=actual.reason,base=actual.action,range_reason=discipline.reason,
                first_exit_at=discipline.first_exit_at)


def project(row,side,verdict):
    check(side in ('LONG','SHORT') and verdict in ('NEAR','FAR','UNPROVEN'),'CHOICE')
    before = row['base']
    if row['gate']==GEOMETRY:
        before = {'NEAR':'OPEN_'+side,'FAR':'DO_NOT_OPEN','UNPROVEN':'WAIT_EVIDENCE'}[verdict]
    after = e.opening.qualify_entry(before,e.opening.RangeDecision(row['range_reason']))
    check(a.action_class(after) and (not after.startswith('OPEN_') or after=='OPEN_'+side),'ACTION')
    return dict(geometry=verdict,before=before,action=after,category=a.action_class(after),
                first=(row['gate'] if row['gate']!=GEOMETRY else row['range_reason'] if after!=before else verdict))


def model(target,catalog):
    facts = market_inputs(target,catalog,False)
    check(facts==market_inputs(target,catalog,True),'PREFIX')
    q75 = target['baseline_verdicts']['q75']
    return dict(key=target['key'],cases=target['case_ids'],market=target['market_sha256'],facts=facts,
                q75=project(facts,target['key'][-1],q75),rank59=project(facts,target['key'][-1],target['view']['verdict']))


def verify_frozen(facts,v):
    top = v['upper']
    got = facts['upper'][top['frequency']]
    check(D(top['ema21'])==got['ema'] and D(top['close'])==got['close'] and
          e.AT(top['closed_at'])==e.AT(got['bar_end']) and D(v['local_ema_delta'])==facts['local_slope'] and
          Fraction(v['volume_ratio'])==Fraction(facts['volume'])/Fraction(facts['previous_volume']) and
          all(facts['gate']==v['answers'][lane]['reason'] and facts['base']==v['answers'][lane]['prediction']
              for lane in ('actual','equal')), 'V_FROZEN')


def score(rows,method,lane):
    compared = [x for x in rows if x[lane]]
    result = Counter()
    for x in compared:
        model = x[method]
        match = a.action_class(x[lane])==model['category']
        check(x[lane] in ('OPEN_'+x['key'][-1],'OBSERVE','DO_NOT_OPEN'),'REFERENCE_DIRECTION')
        result['exact'] += match
        result['binary'] += (model['category']=='OPEN')==x[lane].startswith('OPEN_')
        result['before_opening'] += a.action_class(model['before'])==a.action_class(x[lane])
        unresolved = model['action']=='WAIT_OPENING_RANGE' and (
            'UNPROVEN' in x['facts']['range_reason'] or x['facts']['range_reason']=='OPENING_RANGE_NOT_YET_KNOWN')
        result['evidence_wait'] += model['action']=='WAIT_EVIDENCE'
        result['range_unproven'] += unresolved
        result['explicit'] += match and model['action']!='WAIT_EVIDENCE' and not unresolved
        result['geometry_and_action'] += match and model['geometry']==x['human_geometry']
        result['opened'] += model['category']=='OPEN'
        result['correct_open'] += match and model['category']=='OPEN'
        result['human_open'] += x[lane].startswith('OPEN_')
    return dict(total=len(compared),**result)


def ceiling(rows):
    pairs = [x for x in rows if x['equal']]
    split = [x['cases'] for x in pairs if x['actual']!=x['equal']]
    return dict(pairs=len(pairs),different=split,constant_action_cap=2*len(pairs)-len(split))


def study():
    targets,known,catalog,old,r = inputs()
    projections = [model(x,catalog) for x in targets]
    seal = e.store(OUTPUT/'technical',dict(protocol=PLAN,model=rank.PLAN,rows=projections)).stem
    equal,independent = equal_answers(known.keys())
    baselines = {method:{tuple(x['key']):x['technical'] for x in archive['gated']['cases']}
                 for method,archive in [('rank59',r),('q75',old)]}
    rows = []
    for x,target in zip(projections,targets,strict=True):
        key,facts = tuple(x['key']),x['facts']
        if key in independent:
            verify_frozen(facts,independent[key])
        if key[2]=='15m':
            for method,items in baselines.items():
                check(items[key]['action']==x[method]['action'] and items[key]['range_reason']==facts['range_reason'],
                      'JM15_PARITY')
        human = a.make_human(known[key])
        check(human['status']=='AGREED' and all(
            t['volume'] is None or D(t['volume'])==facts['volume'] for t in known[key]), 'ACTUAL')
        same = {v for _,v in equal.get(key,[])}
        check(len(same)<=1 and all(n in x['cases'] for n,_ in equal.get(key,[])), 'EQUAL')
        rows.append(dict(x,human_geometry=target['human'],actual=human['original'],equal=next(iter(same),None),
                         answered_only=project(facts,key[-1],target['human'])))
    groups = {'all':rows,'jm15':[x for x in rows if x['key'][2]=='15m'],
              'other':[x for x in rows if x['key'][2]!='15m'],
              'v':[x for x in rows if tuple(x['key']) in independent]}
    for product,f in [('jm','30m'),('jm','60m'),('sa','30m')]:
        groups[product+f]=[x for x in rows if (x['key'][0],x['key'][2])==(product,f)]
    check(len(groups['jm15'])==14 and len(groups['other'])==21,'GROUPS')
    summary = {k:{lane:{method:score(group,method,lane) for method in METHODS}
                  for lane in ('actual','equal')} for k,group in groups.items()}
    return e.store(OUTPUT,dict(protocol=PLAN,source=SOURCE,technical=seal,summary=summary,
                               volume=ceiling(rows),rows=rows,independent_score=None))


if __name__=='__main__':
    print(study())
