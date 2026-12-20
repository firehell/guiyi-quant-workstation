"""Reconstruct evidence dependence, never convert a calibrated answer to a historical fill."""
from collections import Counter
from dataclasses import asdict
from decimal import Decimal as D
from hashlib import sha256

from guiyi_quant.subing_original_entry28 import GeometryAnchor
from guiyi_quant.subing_original_entry30 import ReviewedGeometry
from scripts.research import subing_original_continuity66 as old
from scripts.research import subing_original_entry_study as fit
from scripts.research import subing_original_entry29 as restore
from scripts.research import subing_original_owner31 as owner
from scripts.research import subing_adaptive_rules62 as rules

PLAN = '456825e0482ad1053abcd043e8f51a52f0c899b5c196b35a15bb6ccfb49ebd80'
BRIDGE = '20c0a3638f8055c4e1e8e7e7d25e73009a81708ad4fc61fb4e01aee93d320e27'
LABELS = '5fdccd922250c0cf7e25fad5279ae8bf148e91e5100381d639c9c197ca9e3f85'
base = old.original
read = base.h.d.read
c = old.clock.c
e = base.e
ROOT = old.ROOT
OUTPUT = ROOT/'output/subing-original-67/support'
FIRST = '6bdc69518a068fdfd3dd45b76fbdaadba8b7bd60fbcfe37ef5a79ccfa3694578'
EXTRA = 'b47e77226c6b0b33fc7dada7c634dbde7396672325e2e99467b258d25dbea824'
LANES = ('full','no_self','no_day','earlier')
MODES = ('historical','review','same_contract')


def check(ok,reason):
    if not ok:
        raise ValueError('SUPPORT67_'+reason)


def retain(target, donor, mode):
    f,g = target.cross, donor.cross
    if mode=='full':
        return True
    if mode=='no_self':
        return (f.contract,f.scope,f.bar_end)!=(g.contract,g.scope,g.bar_end)
    if mode=='no_day':
        return target.trading_day!=donor.trading_day
    check(mode=='earlier','LANE')
    return donor.trading_day<target.trading_day and g.confirmed_at<f.bar_end


def refit():
    cases = fit.training_cases()
    model,rows,since,source = c.load_inputs()
    check(c.entry.fit_entry_model(tuple(cases.values()))==model,'ORIGINAL_FIT')
    _,signals,_ = c._decision_rows(rows,since,source)
    _,archive = old.clock.training_report()
    check(len(signals)==len(archive['candidates'])==35,'OLD_COUNT')
    results = {}
    for item in archive['candidates']:
        at = old.AT(item['bar_end'])
        facts = signals[at]
        check(at not in results and facts.trading_day==item['day'],'BINDING')
        lanes = {}
        for mode in LANES:
            use = {k:v for k,v in cases.items() if retain(facts,v.factors,mode)}
            fitted = c.entry.fit_entry_model(tuple(use.values()))
            finding = c.entry.evaluate_learned_entry(fitted,facts,as_of=at)
            row = c._wire(asdict(finding))
            if mode=='full':
                check(row==item['signal'],'LEGACY_CLASSIFICATION')
            check(not finding.counterfactual and finding.intent is None,'LEGACY_INTENT')
            lanes[mode] = dict(excluded=sorted(cases.keys()-use.keys()),result=row)
        results[at.isoformat()] = dict(lanes=lanes,height=facts.cross.height_points)
    return results


def reviews():
    doc = read(rules.OUTPUT,LABELS)
    charts = read(rules.OUTPUT/'technical',doc['technical'])
    check(doc['rules']==rules.evidence_rules() and doc['protocol']==charts['protocol']==rules.PLAN and
          doc['rules']['A33']['source']==owner.RULE_SHA,'RULES')
    result = []
    for chart,label in zip(charts['rows'],doc['labels'],strict=True):
        check(chart['key']==label['key'] and chart['ids']==label['ids'] and chart['prefix_verified'],'LABEL')
        if label['geometry_answer'] is None:
            continue
        identity, = chart['ids']
        facts = restore._restore(dict(facts=dict(market=chart['market'],basis='EMA21',side='LONG',prior=[])))
        x = facts.market
        check([x.product,x.contract,x.frequency,str(x.trading_day),x.bar_end.isoformat(),facts.side]==chart['key']
              and (x.product,x.frequency)==('jm','15m') and label['geometry_answer'] in ('NEAR','FAR'),
              'ANCHOR_SCOPE')
        result.append(ReviewedGeometry(GeometryAnchor(identity,x,facts.side,label['geometry_answer']),
                                       owner.RECORDED,LABELS+':'+identity))
    check(len(result)==len({r.anchor.identity for r in result})==
          len({(r.anchor.market.contract,r.anchor.market.bar_end) for r in result})==25,'ANCHORS')
    return tuple(result)


def classify(facts, opening, anchors, lane):
    m = facts.market
    check(lane in MODES,'MODE')
    if lane=='same_contract':
        anchors = tuple(x for x in anchors if x.anchor.market.contract==m.contract)
    args = {} if lane=='historical' else dict(mode='CURRENT_RULE_EARLIER_MARKET_DAYS',
                                              calibration_as_of=owner.RECORDED)
    outcomes = []
    for q in (None,m.previous_volume):
        result = e.entry.evaluate_entry(facts,anchors,as_of=m.confirmed_at,hypothetical_volume=q,**args)
        check(result.intent is None and result.counterfactual==(q is not None),'INTENT')
        outcomes.append(dict(action=e.opening.qualify_entry(result.action,opening),reason=result.reason,
                             geometry=result.geometry,near=result.near_donors,far=result.far_donors))
    check(outcomes[0]==outcomes[1],'VOLUME')
    return outcomes[0]


def coverage(groups):
    """Minimum transversal on the supported targets. Empty sets stay visible."""
    choices = {0:()}
    for name in sorted(set().union(*groups)):
        mask = sum(1<<i for i,g in enumerate(groups) if name in g)
        for seen,selected in tuple(choices.items()):
            candidate = selected+(name,)
            found = choices.get(seen|mask)
            if found is None or (len(candidate),candidate)<(len(found),found):
                choices[seen|mask] = candidate
    covered = sum(1<<i for i,g in enumerate(groups) if g)
    return dict(total=len(groups),supported=covered.bit_count(),minimum_cover=choices[covered],
                survives_any_single_removal=sum(len(set(g))>1 for g in groups),
                supported_after_removal={k:sum(bool(set(g)-{k}) for g in groups)
                                         for k in sorted(set().union(*groups))})


def evaluate(*,capture=None):
    prepared = base.h.prepare(market_only=True)
    check(base.seal(prepared)==base.SEALED,'ORIGINAL')
    raw = read(base.OUTPUT,base.SEALED)
    anchors = reviews()
    catalog = {('jm',k,f):[(t.identity,t.item['frequencies'][f]['bars'])]
               for k,t in prepared[1].items() for f in base.PERIODS}
    results = {}
    for r in raw['rows']:
        if r['side']!='LONG':
            continue
        at,k = r['at'],r['contract']
        key = ('jm',k,'15m',r['day'],at,r['side'])
        facts,opening,_ = rules._inputs(key,prepared[1][k].identity,D(r['height']),catalog,crop=False)
        m = facts.market
        check(at not in results and m.source==r['source'] and m.confirmed_at==old.AT(r['confirmed_at'])
              and opening.reason==r['range_reason'] and r['day']<=old.END,'PHYSICAL')
        lanes = {lane:classify(facts,opening,anchors,lane) for lane in MODES}
        actual = lanes['historical']
        check((actual['action'],actual['reason'],actual['geometry'])==(r['action'],r['reason'],'UNPROVEN')
              and not actual['near'] and not actual['far'],'HISTORY')
        eligible = tuple(x for x in anchors if x.anchor.market.trading_day<m.trading_day
                         and x.anchor.market.confirmed_at<m.bar_end)
        check(lanes['review']==classify(facts,opening,eligible,'review'),'CALIBRATION_PREFIX')
        results[at] = dict(original=r,lanes=lanes)
        if capture is not None:
            capture[at] = facts,opening
    return results,anchors


def study():
    doc = (ROOT/'docs/research/subing-original-support67.md').read_bytes()
    check(sha256(doc.split('\n## 结果\n'.encode(),1)[0]).hexdigest()==PLAN,'PLAN')
    all_rows,anchors = evaluate()
    legacy = refit()
    previous = read(old.OUTPUT,BRIDGE)
    check(previous['original']==base.SEALED and previous['frozen_model']==c.MODEL_SHA,'SOURCE')
    checks,focus = [],[]
    for sample,dataset in previous['results'].items():
        for record in dataset['rows']:
            at = record['at']
            paired = all_rows[at]
            check(record['current']==paired['original'],'CLOCK')
            row = dict(at=at,old=record['old'],sample=sample,legs=len(record['legs']),
                       restriction=record['restriction'],lanes=paired['lanes'])
            if sample=='training':
                chart = legacy[at]
                check(chart['lanes']['full']['result']['status']==record['old'] and
                      abs(chart['height']-D(record['current']['height']))<=D('0.000001'),'HEIGHT')
                row['refit'] = {k:(v['result']['near_zero'],v['result']['status']) for k,v in chart['lanes'].items()}
            checks.append(row)
            if record['legs'] and record['restriction']=='GEOMETRY_ONLY':
                focus.append(row)
    check(len(checks)==len({x['at'] for x in checks})==48 and len(focus)==7,'BRIDGE')
    contracts = {a.anchor.identity:a.anchor.market.contract for a in anchors}
    covers = {}
    for lane in MODES:
        used = [r['lanes'][lane] for r in focus]
        sets = [set(d['near']) if d['action']=='OPEN_LONG' else set() for d in used]
        check(all(bool(g)==(x['action']=='OPEN_LONG') for g,x in zip(sets,used,strict=True)),'ZERO')
        covers[lane] = dict(charts=coverage(sets),contracts=coverage([{contracts[k] for k in g} for g in sets]))
    totals = {lane:dict(geometry=Counter(x['lanes'][lane]['geometry'] for x in all_rows.values()),
                        actions=Counter(x['lanes'][lane]['action'] for x in all_rows.values())) for lane in MODES}
    return e.store(OUTPUT,dict(protocol=PLAN,original=base.SEALED,bridge=BRIDGE,labels=LABELS,
                   calibration_available=owner.RECORDED,contracts=contracts,totals=totals,
                   legacy=legacy,paired=checks,coverage=covers,rows=all_rows,independent_score=None,
                   profit=None))


def exclusions(items, target):
    for x in items:
        yield 'chart/'+x.anchor.identity,tuple(y for y in items if y!=x)
    for k in sorted({x.anchor.market.contract for x in items}):
        yield 'contract/'+k,tuple(y for y in items if y.anchor.market.contract!=k)
    yield 'other_contracts',tuple(y for y in items if y.anchor.market.contract!=target)


def score(observed, reference):
    if not reference:
        return None
    if observed in ('WAIT_EVIDENCE','WAIT_OPENING_RANGE','UNPROVEN','CONFLICT'):
        return 'ABSTAIN'
    return 'MATCH' if observed==reference else 'DIFFERENCE'


def sensitivity():
    raw = (ROOT/'docs/research/subing-original-support67.md').read_bytes()
    check(sha256(raw.split('\\n## 追加结果\\n'.encode(),1)[0]).hexdigest()==EXTRA,'SUPPLEMENT')
    first = read(OUTPUT,FIRST)
    events = {}
    rows,anchors = evaluate(capture=events)
    check(base.h.c.short._wire(rows)==first['rows'] and first['labels']==LABELS,'FIRST')
    labels = read(rules.OUTPUT,LABELS)['labels']
    charts = {x['key'][4]:x for x in labels}
    check(len(charts)==len(labels)==28 and charts.keys()<=rows.keys(),'LABEL_SET')
    outcome = {}
    for at,(facts,opening) in events.items():
        chart = charts.get(at)
        m = facts.market
        if chart:
            check([m.product,m.contract,m.frequency,str(m.trading_day),m.bar_end.isoformat(),facts.side]
                  ==chart['key'],'CASE')
        reference = rows[at]['lanes']['review']
        def variants():
            yield 'review',reference
            yield 'same_contract',rows[at]['lanes']['same_contract']
            for name,items in exclusions(anchors,m.contract):
                yield name,classify(facts,opening,items,'review')
        for name,new in variants():
            record = outcome.setdefault(name,dict(actions=Counter(),geometry=Counter(),changes=[],cases=[]))
            record['actions'][new['action']]+=1
            record['geometry'][new['geometry']]+=1
            if (reference['action'],reference['geometry'])!=(new['action'],new['geometry']):
                record['changes'].append(dict(at=at,contract=m.contract,before=reference,after=new))
            if chart:
                expected = chart['original_actions'].get('actual')
                record['cases'].append(dict(ids=chart['ids'],at=at,decision=new,
                      geometry=score(new['geometry'],chart['geometry_answer']),
                      actual=score(new['action'],expected),original_action=expected))
    for v in outcome.values():
        for key in ('geometry','actual'):
            v[key+'_score'] = Counter(x[key] for x in v['cases'] if x[key])
        check(sum(v['geometry_score'].values())==25 and len(v['cases'])==28,'SCORE')
    return e.store(OUTPUT,dict(protocol=EXTRA,source=FIRST,results=outcome,profit=None,independent_score=None))


if __name__=='__main__':
    print(study())
    print(sensitivity())
