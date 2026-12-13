"""Answer-aware mathematical bounds only. No trading signal or chosen parameter."""
from collections import Counter, defaultdict
from decimal import Decimal
from fractions import Fraction
from hashlib import sha256

from scripts.research import subing_adaptive_percentile63 as p
from scripts.research import subing_adaptive_width63 as w

PLAN = '12065c2bdf654602bc83d802a09898760567857277f29e7c8b5f96db29323190'
ANSWERS = 'b217c6ab65530ec7aeccc2eedc47b0e0cc46f93310c141da36abeb52cf17e485'
OUTPUT = p.OUTPUT.parent/'ceiling'
NAMES = ('geometry','actual','equal','both_lanes','explicit_lanes','whole_chart')


def check(ok, reason):
    if not ok:
        raise ValueError('CEILING63_'+reason)


def projection(rank, q):
    check(0<q<=1 and 0<=rank<=1,'DOMAIN')
    return 'NEAR' if q>rank else 'FAR'


def ranks(cases):
    catalog = p.rank.transfer._features_catalog([x['key'] for x in cases])
    tapes, result = {}, {}
    for case in cases:
        product,contract,f,_,stamp,side = key = tuple(case['key'])
        check(key not in result and key[3]<=p.rank.transfer.SCOPE_END,'KEY')
        view = case['view']
        identity = product,contract,f,case['market']
        if identity not in tapes:
            bars, = (rows for digest,rows in catalog[key[:3]] if digest==case['market'])
            tapes[identity] = p.PercentileTape(bars,contract=contract,frequency=f)
        tape = tapes[identity]
        at = p.rank.transfer._at(stamp)
        part,event = tape.targets[at]
        prior = [x for x in tape.crosses[part] if x['at']<at]
        x = abs(event['height'])
        count = sum(abs(a['height'])<x for a in prior)
        check(len(prior)==view['count']>=20 and all(a['known_at']<at for a in prior)
              and event['source']==view['target_source'] and event['direction']==side
              and event['height']==Decimal(view['height']),'PREFIX')
        ratio = Fraction(count,len(prior))
        check(projection(ratio,Fraction(3,4))==view['verdict'],'RECONSTRUCTION')
        result[key] = dict(rank=str(ratio),below=count,count=len(prior),sign=int(event['height'].compare(0)))
    return result


def actions(row, verdict, era):
    model = p.decisions.project(row['facts'],row['key'][-1],verdict)
    answers = row['answers'][era]
    check(answers['actual'] and all(x in (None,'DO_NOT_OPEN','OBSERVE','OPEN_'+row['key'][-1])
                                    for x in answers.values()),'DIRECTION')
    lanes = [k for k in ('actual','equal') if answers[k]]
    hits = {k:int(model['category']==p.decisions.a.action_class(answers[k])) for k in lanes}
    unresolved = model['action']=='WAIT_EVIDENCE' or (model['action']=='WAIT_OPENING_RANGE' and
        row['facts']['range_reason'] in ('P18_UNPROVEN','OPENING_RANGE_NOT_YET_KNOWN'))
    check(not (model['action']=='WAIT_OPENING_RANGE' and 'UNPROVEN' in row['facts']['range_reason']
               and not unresolved),'WAIT')
    return dict(action=model['action'],hits=hits,explicit=0 if unresolved else sum(hits.values()))


def chart(case, evidence, row, era):
    options = {}
    for verdict in ('FAR','NEAR'):
        model = actions(row,verdict,era) if row else dict(action=None,hits={},explicit=0)
        hits = model['hits']
        geom = int(case['human']==verdict)
        scores = (geom,hits.get('actual',0),hits.get('equal',0),sum(hits.values()),model['explicit'],
                  int(geom and all(hits.values())))
        options[verdict] = dict(action=model['action'],scores=dict(zip(NAMES,scores,strict=True)))
    return dict(key=case['key'],names=case['case_ids'],human=case['human'],options=options,
                answers=row and row['answers'][era],gate=row and row['facts']['gate'],
                opening=row and row['facts']['range_reason'],**evidence)


def maximum(group):
    # At a tie all such charts change together just above the breakpoint.
    # q=1 includes all attainable transitions, but rank 1 never becomes NEAR.
    cuts = {Fraction(x['rank']) for x in group} | {Fraction(1)}
    peaks = dict.fromkeys(NAMES,0)
    for cut in sorted(cuts-{Fraction(0)}):
        orders = [x['options'][projection(Fraction(x['rank']),cut)]['scores'] for x in group]
        for name in NAMES:
            peaks[name] = max(peaks[name],sum(r[name] for r in orders))
    return peaks


def bounds(charts):
    groups = defaultdict(list)
    for x in charts:
        key = x['key']
        groups[key[0],key[2],key[-1],x['sign']].append(x)
    absolute = {name:sum(max(y['scores'][name] for y in x['options'].values()) for x in charts) for name in NAMES}
    shared = maximum(charts)
    grouped = sum((Counter(maximum(g)) for g in groups.values()),Counter())
    actual = [x for x in charts if x['answers']]
    equal = [x for x in actual if x['answers']['equal']]
    total = len(actual)+len(equal)
    denom = dict(zip(NAMES,(len(charts),len(actual),len(equal),total,total,len(charts)),strict=True))
    check(all(shared[k]<=grouped[k]<=absolute[k]<=denom[k] for k in NAMES),'ORDER')
    blocked = {}
    for chart in actual:
        opts = chart['options']
        lost = sum(bool(x) for x in chart['answers'].values())-max(x['scores']['both_lanes'] for x in opts.values())
        if not lost:
            continue
        # Keep the full alternative actions alongside this non-overlapping classification.
        if chart['gate']!=p.decisions.GEOMETRY:
            why = chart['gate']
        elif opts['NEAR']['action']=='WAIT_OPENING_RANGE':
            why = chart['opening']
        elif chart['answers']['equal'] and chart['answers']['actual']!=chart['answers']['equal']:
            why = 'DIFFERENT_ACTIONS_AT_SAME_POINT'
        else:
            why = 'OBSERVE_UNAVAILABLE'
        blocked.setdefault(why,[]).append(dict(names=chart['names'],misses=lost))
    check(sum(x['misses'] for group in blocked.values() for x in group)==total-absolute['both_lanes'],'MISSES')
    return dict(denominators=denom,shared=shared,grouped={k:grouped[k] for k in NAMES},free=absolute,
                minimum_misses=blocked)


def study():
    raw = (w.grid.ROOT/'docs/research/subing-adaptive-ceiling63.md').read_bytes()
    check(sha256(raw.split('\n## 结果\n'.encode(),1)[0]).hexdigest()==PLAN,'PROTOCOL')
    previous = w.read(p.OUTPUT,ANSWERS)
    check(previous['protocol']==p.PLAN and previous['market']==w.MARKET,'SOURCE')
    cases = previous['cases']
    annotated = {tuple(r['key']):r for r in previous['actions']['rows']}
    features = ranks(cases)
    check(len(features)==54 and len(annotated)==35 and annotated.keys()<=features.keys(),'COVERAGE')
    result = {}
    for era in ('original','revised'):
        rows = [chart(x,features[tuple(x['key'])],annotated.get(tuple(x['key'])),era) for x in cases]
        jm = [x for x in rows if x['key'][0]=='jm' and x['key'][2]=='15m']
        check(len(jm)==27,'JM_SCOPE')
        result[era] = dict(rows=rows,all=bounds(rows),jm15=bounds(jm))
    return w.store(OUTPUT,dict(protocol=PLAN,answers=ANSWERS,diagnostic_only=True,results=result))


if __name__=='__main__':
    print(study())
