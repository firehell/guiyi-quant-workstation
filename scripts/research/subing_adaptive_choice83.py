"""Offline partial pooling over shrink thresholds. Never an order source."""
from dataclasses import dataclass
from fractions import Fraction as F
from hashlib import sha256
from math import comb

from scripts.research import subing_adaptive_cases81 as cases
from scripts.research import subing_adaptive_isotonic83 as iso

chain = cases.chain
PLAN = 'd5539edb5d79d33c8d8a4a670f9f6c3f40001eaf0887ce8ab6b863d587ab0a8a'
OUTPUT = chain.ROOT/'output/subing-adaptive-83/choice'
ISOTONIC = '4d864203dd4428d99d5f9414293ef761e169b8dad7fb0e5e6f64290058054285'
MODES = ('leave_chart','leave_month','earlier_day','received_prior')
POLICIES = ('a23','mixture','uniform')
GEOMETRIES = ('rank','isotonic','fallback')
GROUPS = ('actual','equal','legacy','union')
HALF = F(1,2)


def check(ok, why):
    if not ok:
        raise ValueError('CHOICE83_'+why)


def protocol():
    raw = (chain.ROOT/'docs/research/subing-adaptive-choice83.md').read_bytes()
    head, sep, _ = raw.partition('\n## 结果\n'.encode())
    check(sep and sha256(head).hexdigest()==PLAN,'PROTOCOL')
    cases.check_plan()


def likelihood(hits, misses):
    """Integral of 2 * (1-e)**hits * e**misses from 0 to 1/2."""
    check(hits>=0 and misses>=0,'COUNTS')
    return sum(F((-1)**k * comb(hits,k), (1 << (misses+k)) * (misses+k+1))
               for k in range(hits+1))


def posterior(training, ratio):
    """Exact latent-action probability. No learned action when donor evidence is absent."""
    observations = tuple(training)
    check(all(isinstance(x,F) and x>=0 and type(wait) is bool for x,wait in observations),'TRAIN')
    check(ratio is None or isinstance(ratio,F) and ratio>=0,'RATIO')
    if not observations or ratio is None:
        return dict(mixture=None,uniform=None)
    # A23 always opens. The alternate explanation integrates all shrink thresholds.
    n = len(observations)
    misses = sum(wait for _,wait in observations)
    always = likelihood(n-misses,misses)
    cuts = sorted({F(0),F(1)} | {x for x,_ in observations if x<1})
    marginal = observed = F(0)
    for lo,hi in zip(cuts,cuts[1:]):
        misses = sum((x<hi)!=wait for x,wait in observations)
        weight = likelihood(n-misses,misses)
        marginal += (hi-lo)*weight
        observed += max(F(0),hi-max(lo,ratio))*weight
    check(0<=observed<=marginal and always>0 and marginal>0,'INTEGRAL')
    return dict(mixture=observed/(marginal+always),uniform=observed/marginal)


def candidate(action, probability):
    if action in cases.OPEN and probability is not None and probability>HALF:
        return 'OBSERVE'
    return action


@dataclass(frozen=True)
class Example:
    key: tuple
    name: str
    known: str
    ratio: F
    observe: bool
    received: str | None = None


def donors(key, mode, examples):
    check(mode in MODES,'MODE')
    result = []
    physical = lambda k: (k[:3],cases.AT(k[4]))
    for item in examples:
        other = item.key
        if physical(other)==physical(key) or any(other[i]!=key[i] for i in (0,2,5)):
            continue
        if mode=='leave_month' and other[1]==key[1]:
            continue
        if mode in ('earlier_day','received_prior') and (
                other[3]>=key[3] or cases.AT(item.known)>=cases.AT(key[4])):
            continue
        if mode=='received_prior' and (not item.received or not
                cases.AT(item.known)<cases.AT(item.received)<cases.AT(key[4])):
            continue
        result.append(item)
    check(len({physical(x.key) for x in result})==len(result),'DUPLICATE')
    return result


def panels():
    reviewed = cases.answered(cases.market())
    source = chain.read(cases.old.OUTPUT,cases.CASES79)
    volumes = chain.read(cases.old.gate.rules.v.OUT,cases.old.gate.rules.SOURCE_61)
    raw = {tuple(x['key']):x for x in source['rows']}
    volume = {tuple(x['key']):x for x in volumes['rows']}
    clocks = iso.archive.anchor67
    labels = chain.read(clocks.bounds57.OUTPUT,clocks.ANSWER57)
    receipts = {tuple(r['key']):r for r in labels['cases']}
    check(len(raw)==len(volume)==len(reviewed)==35,'CHARTS')
    out = []
    for chart in reviewed:
        key = tuple(chart['key'])
        original, v = raw[key], volume[key]
        receipt = receipts[key]
        check(receipt['human']==chart['human_geometry'],'RECEIPT')
        # Both the near label and action must be known. Geometry alone is a necessary
        # lower bound. The archive has no admissible pre-signal pair of receipts.
        if receipt['answer_clock']==iso.RECEIVED:
            check(cases.AT(receipt['recorded_at'])>cases.AT('2026-04-01T00:00:00+08:00'),'CLOCK_REVIEW')
        times = v['duration']['minutes']
        check(len(times)==2 and min(times)>0 and v['duration']['source'] and
              chart['source']==v['market']['source']==original['source'] and
              original['known']==v['market']['known'] and key[3]<='2026-03-31','PROVENANCE')
        check(len(chart['names'])==1,'ALIAS')
        out.append(dict(chart,key=key,minutes=times,options=original['geometry_options'],received=None,
                        known=original['known'],name=chart['names'][0]))
    return out


def comparable(chart, lane):
    a,b = chart['minutes']
    if a!=b or lane['ratio'] is None:
        return None
    return F(lane['ratio'])


def examples(charts, era):
    result = []
    for chart in charts:
        actual, = [x for x in chart['lanes'] if x['group']=='actual']
        ratio = comparable(chart,actual)
        eligible = chart['options']['NEAR']
        if (chart['human_geometry']=='NEAR' and eligible in cases.OPEN and
                actual[era] in ('OBSERVE',eligible) and ratio is not None):
            result.append(Example(chart['key'],chart['name'],chart['known'],ratio,actual[era]=='OBSERVE',
                                  chart['received']))
    return result


def forecast(options, geometry, sample, ratio):
    p = posterior([(r.ratio,r.observe) for r in sample],ratio)
    decisions = {}
    for geo,label in geometry.items():
        base = options[label]
        decisions[geo] = dict(a23=base, **{k:candidate(base,v) for k,v in p.items()})
    return dict(predictions=decisions, probability={k:str(v) if v is not None else None for k,v in p.items()})


def chart_cases(chart, iso, sample, era):
    geometry = dict(rank=chart['geometry'],isotonic=iso,
                    fallback=chart['geometry'] if iso=='UNPROVEN' else iso)
    result = []
    for q,items in cases.old.merged(chart['lanes'],era).items():
        lanes = [x for x in chart['lanes'] if x['quantity']==q]
        ratio = comparable(chart,lanes[0])
        check(all(comparable(chart,x)==ratio for x in lanes),'QUANTITY')
        out = forecast(chart['options'],geometry,sample,ratio)
        check(all(x['actions']['rank59']==out['predictions']['rank']['a23'] for x in lanes),'RANK')
        result.append(dict(quantity=q,ratio=str(ratio) if ratio is not None else None,
                           answers=sorted(set(items['answers'])),groups=sorted({x['group'] for x in lanes}),**out))
    return result


def replay_chart(chart, geometry, sample, mode, era):
    target = chart['key']
    selected = geometry['modes'][mode]
    points = {tuple(d['key']):d for d in selected['donors']}
    eligible = donors(target,mode,sample)
    check(not any(key[:3]==target[:3] and cases.AT(key[4])==cases.AT(target[4])
                  for key in points.keys()|{e.key for e in eligible}),'SELF')

    def refit(without):
        training = [(d['ratio'],d['label']) for k,d in points.items()
                    if k!=without and d['ratio'] is not None]
        label = iso.predict(iso.fit(training),geometry['ratio'])['verdict']
        if without is None:
            check(label==selected['verdict'],'FIT')
        return chart_cases(chart,label,[x for x in eligible if x.key!=without],era)

    lanes = refit(None)
    removed = []
    for drop in sorted(points.keys()|{e.key for e in eligible}):
        changed = []
        for x,y in zip(lanes,refit(drop),strict=True):
            check(x['quantity']==y['quantity'],'REFIT')
            changes = {g+'_'+p:y['predictions'][g][p] for g in GEOMETRIES for p in POLICIES
                       if x['predictions'][g][p]!=y['predictions'][g][p]}
            if changes:
                changed.append(dict(quantity=x['quantity'],changes=changes))
        if changed:
            removed.append(dict(drop=drop,changed=changed))
    return dict(key=target,name=chart['name'],source=chart['source'],minutes=chart['minutes'],
                geometry=selected['verdict'],rank=chart['geometry'],training=[x.name for x in eligible],
                lanes=lanes,sensitivity=removed)


def summary(rows,group,geo,policy):
    tag = geo+'_'+policy
    n = charts = exact = whole = unstable = gains = losses = missing = 0
    for r in rows:
        unstable_qty = {x['quantity'] for removal in r['sensitivity']
                        for x in removal['changed'] if tag in x['changes']}
        units = [u for u in r['lanes'] if group=='union' or group in u['groups']]
        if not units:
            continue
        charts += 1
        numerator = 0
        for u in units:
            n += 1
            action = u['predictions'][geo][policy]
            base = u['predictions']['rank']['a23']
            ok = cases.old.explicitly_matches(action,u['answers'])
            old = cases.old.explicitly_matches(base,u['answers'])
            numerator += ok
            gains += ok and not old
            losses += old and not ok
            missing += action in ('WAIT_EVIDENCE','WAIT_OPENING_RANGE')
            unstable += u['quantity'] in unstable_qty
        exact += numerator
        whole += numerator==len(units)
    return dict(n=n,exact=exact,charts=charts,all_lanes_correct=whole,waiting=missing,
                gained=gains,lost=losses,unstable=unstable)


def study(output=OUTPUT):
    protocol()
    charts = panels()
    fixed = chain.read(iso.OUTPUT,ISOTONIC)
    geom = {tuple(row['key']):row for row in fixed['rows']}
    check(fixed['protocol']==iso.PLAN and fixed['action_source']==cases.CASES79 and len(geom)==54,
          'INPUT')
    for chart in charts:
        g = geom[chart['key']]
        check((g['known_at'],g['source'],g['human'])==
              (chart['known'],chart['source'],chart['human_geometry']),'KEY')
    scores, evidence = {}, {}
    for era in cases.old.ERAS:
        sample = examples(charts,era)
        scores[era],evidence[era] = {},{}
        for mode in MODES:
            rows = [replay_chart(c,geom[c['key']],sample,mode,era) for c in charts]
            evidence[era][mode] = rows
            scores[era][mode] = {scope:{group:{g+'_'+p:summary(subset,group,g,p)
                                      for g in GEOMETRIES for p in POLICIES} for group in GROUPS}
                        for scope,subset in [('all',rows),('jm15',[r for r in rows
                                   if r['key'][0]=='jm' and r['key'][2]=='15m'])]}
            check([scores[era][mode]['all'][g]['rank_a23']['n'] for g in GROUPS]==[35,32,23,80],'SCOPE')
            if mode=='received_prior':
                check(all(not r['training'] and r['geometry']=='UNPROVEN' for r in rows),'CLOCK')
    return chain.store(output,dict(protocol=PLAN,isotonic=ISOTONIC,cases=cases.CASES79,
                       scores=scores,evidence=evidence,independent_score=None,executable=False))


if __name__=='__main__':
    print(study())
