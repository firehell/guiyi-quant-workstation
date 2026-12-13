"""Three clocks for the calibrated choice study. No account or order interface."""
from collections import Counter
from datetime import timedelta
from fractions import Fraction as F
from hashlib import sha256

from scripts.research import subing_adaptive_choice83 as choice

iso, cases, chain = choice.iso, choice.cases, choice.chain
gate, check = cases.old.gate, choice.check
PLAN = 'af41b926f02643339d5e0f7900a630cd12b46b8810cbb6ded816e480ef67e391'
SCORES = 'c79a10cfd145c9d6ba527eb1d9cb58d09bd4791c96a1462d00ba470ec3d61d6d'
MODES = ('received_prior','earlier_day','other_month_prior')
OUTPUT = choice.OUTPUT/'projection'


def point(key, known, height, ratio):
    return iso.archive.Point(tuple(key),iso.AT(known),int(height>0)-int(height<0),abs(height),
                             None if ratio is None else F(ratio))


def geometry_examples():
    old = iso.archive.anchor67
    clocks = chain.read(old.bounds57.OUTPUT,old.ANSWER57)
    labels = {tuple(x['key']):x for x in clocks['cases']}
    features = chain.read(iso.OUTPUT/'features'/'market',iso.FEATURES74)
    result = []
    for r in features['rows']:
        p = point(r['key'],r['known_at'],F(r['height']),r['rank59_ratio'])
        answer = labels[p.key]
        at = iso.AT(answer['recorded_at']) if answer['recorded_at'] else None
        result.append(old.Anchor(p,tuple(answer['case_ids']),answer['human'],None,at,answer['answer_clock']))
    check(len(result)==54,'GEOMETRY')
    return result


def assess(target, options, baseline, ratio, anchors, volume, mode='received_prior'):
    check(mode in MODES,'SPLIT')
    fold = 'earlier_day' if mode=='other_month_prior' else mode
    if mode=='other_month_prior':
        anchors = [a for a in anchors if a.point.contract!=target.contract]
        volume = [v for v in volume if v.key[1]!=target.contract]
    fitted = iso.predict_for(target,anchors,fold)
    examples = choice.donors(target.key,fold,volume)
    learned = fitted['verdict']
    verdict = baseline if learned=='UNPROVEN' else learned
    p = choice.posterior([(v.ratio,v.observe) for v in examples],ratio)['mixture']
    a23 = options[verdict]
    candidate = choice.candidate(a23,p)
    return dict(learned=learned,geometry=verdict,geometry_support=[a.ids for a in fitted['donors']
                if a.point.rank59_ratio is not None],volume_support=[v.name for v in examples],
                p=str(p) if p is not None else None, a23=a23,choice=candidate)


def full_buckets(calendar):
    result = set()
    step = timedelta(minutes=15)
    for item in calendar:
        for session in item.sessions:
            at = session.start+step
            while at<=session.end:
                result.add((item.contract,at))
                at += step
    return result


def fragile_additions(target, options, baseline, ratio, anchors, volume, mode, output):
    """Additional check only for new technical opens. Drop all labels for one donor at a time."""
    if options[baseline] in cases.OPEN or output['choice'] not in cases.OPEN:
        return None
    contributors = {tuple(ids) for ids in output['geometry_support']}
    selected = {x.point.key for x in anchors if tuple(x.ids) in contributors}
    selected.update(x.key for x in volume if x.name in output['volume_support'])
    check(selected and target.key not in selected,'EVIDENCE')
    reversals = []
    for key in sorted(selected):
        result = assess(target,options,baseline,ratio,[x for x in anchors if x.point.key!=key],
                        [v for v in volume if v.key!=key],mode)
        if result['choice']!=output['choice']:
            reversals.append(dict(key=key,choice=result['choice']))
    return dict(checked=len(selected),reversals=reversals)


def study(output=OUTPUT):
    choice.protocol()
    doc = (chain.ROOT/'docs/research/subing-adaptive-choice83.md').read_bytes()
    check(sha256(doc.split('\n### 追加结果\n'.encode(),1)[0]).hexdigest()==PLAN,'PLAN')
    q = chain.h.prepare(market_only=True)
    market = gate.scan(q)
    check(chain.digest(market)==cases.old.MARKET,'MARKET_SEAL')
    full = full_buckets(q[0].calendar)
    labels = geometry_examples()
    sample = choice.examples(choice.panels(),'revised')
    answers = chain.read(choice.OUTPUT,SCORES)
    check(answers['protocol']==choice.PLAN and answers['isotonic']==choice.ISOTONIC,'SCORES')
    checks = {r['source']:r for r in answers['evidence']['revised']['earlier_day']
              if r['key'][0]=='jm' and r['key'][2]=='15m'}
    by_source = {r['source']:r for r in market['rows']}
    results = []
    for contract,physical in q[1].items():
        tape = gate.e.Tape(physical.item)
        for cross in physical.item['crossings']['15m']:
            facts, adjacent, opening, _ = gate.inputs(tape,cross)
            m = facts.market
            src = by_source[cross['source']]
            k = ('jm',contract,'15m',src['day'],cross['bar_end'],src['side'])
            target = point(k,cross['confirmed_at'],F(src['height']),src['scale']['ratio'])
            actual = src['lanes']['actual']
            options = {g:v['actual']['median']['action'] for g,v in
                       cases.old.forced(facts,adjacent,opening,()).items()}
            base = actual['median']
            check(options[base['geometry']]==base['action'] and opening.reason==src['range_reason']
                  and target.at==src['at'] and target.known_at==src['known'],'ADMISSION')
            prior,current = tape.pair('15m',target.at)
            pair = all((contract,iso.AT(row['bar_end'])) in full for row in (prior,current))
            ratio = F(m.volume)/F(m.previous_volume) if pair and m.previous_volume>0 else None
            outputs = {mode:assess(target,options,base['geometry'],ratio,labels,sample,mode) for mode in MODES}
            for mode,out in outputs.items():
                out['additional_check'] = fragile_additions(
                    target,options,base['geometry'],ratio,labels,sample,mode,out)
            strict = outputs['received_prior']
            check(strict['learned']=='UNPROVEN' and not strict['volume_support']
                  and strict['choice']==base['action'],'RETROACTIVE')
            if src['source'] in checks:
                reviewed = checks[src['source']]
                action, = [x for x in reviewed['lanes'] if 'actual' in x['groups']]
                v = outputs['earlier_day']
                check(tuple(reviewed['key'])==k and action['quantity']==str(m.volume)
                      and v['choice']==action['predictions']['fallback']['mixture']
                      and v['p']==action['probability']['mixture'] and v['learned']==reviewed['geometry'],
                      'PANEL')
            results.append(dict(key=k,source=src['source'],known=target.known_at,comparable=pair,
                               rank=base['action'],original=actual['original']['action'],modes=outputs))
    results.sort(key=lambda r:r['key'][4])
    check(len(checks)==14 and len(results)==len(by_source)==1379 and
          set(checks)<={r['source'] for r in results}==by_source.keys(),'COMPLETE')
    counts = {mode:Counter(r['rank']+' / '+r['modes'][mode]['a23']+' / '+r['modes'][mode]['choice']
                           for r in results) for mode in MODES}
    return chain.store(output,dict(protocol=PLAN,scores=SCORES,market=cases.old.MARKET,rows=results,
                       changes=counts,executable=False,independent_score=None))


if __name__=='__main__':
    print(study())
