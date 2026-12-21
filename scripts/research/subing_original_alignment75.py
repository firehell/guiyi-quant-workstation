"""A24 coverage under archived answer clocks. No execution or account input."""
from collections import Counter
from hashlib import sha256

from scripts.research import subing_adaptive_path75 as experiment
from scripts.research import subing_original_owner30 as owner
from scripts.research import subing_original_support67 as old

PLAN = 'fefc081fd389b9b5c1dd2e01c9c5f473831008f82c627a319ebb5ec2c55adf8c'
OUTPUT = old.ROOT/'output/subing-original-75/alignment'
gate = experiment.wave.gate
e = gate.e
MARKET = experiment.wave.contrast.GATE_MARKET


def check(ok,why):
    if not ok:
        raise ValueError('ALIGNMENT75_'+why)


def anchors(events):
    doc = old.read(experiment.wave.OUTPUT,experiment.REVIEW)
    library = {x.anchor.identity:x for x in old.reviews()}
    answers = owner.report()['answers']
    for r in doc['geometry']['rows']:
        name = r['name']
        contract,freq,stamp = r['key']
        facts = events[e.AT(stamp)][0]
        m = facts.market
        check((contract,freq,r['side'],r['scale']['target_source'])==
              (m.contract,m.frequency,facts.side,m.source),'CHART')
        if facts.side=='SHORT':
            check(name in ('A30','A31') and answers[name]=='近零，开空' and r['human']=='NEAR','ANSWER')
            library[name] = old.ReviewedGeometry(old.GeometryAnchor(name,m,'SHORT','NEAR'),
                                                 owner.RECORDED,owner.RULE_SHA+':'+name)
        anchor = library[name].anchor
        check((anchor.geometry,anchor.market,anchor.side)==(r['human'],m,facts.side),'MARKET')
    check(len(library)==len(doc['geometry']['rows'])==27,'ANCHORS')
    return tuple(library.values())


def apply(event,reviews,*,historical=False):
    facts,adjacent,opening,_ = event
    m = facts.market
    options = {} if historical else dict(mode='CURRENT_RULE_EARLIER_MARKET_DAYS',calibration_as_of=old.owner.RECORDED)
    def decide(volume):
        x = e.entry.evaluate_entry(facts,reviews,as_of=m.confirmed_at,adjacent=adjacent,
                                    hypothetical_volume=volume,**options)
        check(x.intent is None and x.counterfactual==(volume is not None),'NO_INTENT')
        return dict(action=e.opening.qualify_entry(x.action,opening),before=x.action,reason=x.reason,
                    geometry=x.geometry,near=x.near_donors,far=x.far_donors)
    result = decide(None)
    check(result==decide(m.previous_volume),'VOLUME')
    return result


def analyze(event,library,baseline):
    m = event[0].market
    historical = apply(event,library,historical=True)
    check(all(historical[k]==v for k,v in baseline.items()) and not historical['near'] and
          not historical['far'] and not historical['action'].startswith('OPEN_'),'HISTORICAL')
    full = apply(event,library)
    other = apply(event,tuple(r for r in library if r.anchor.market.contract!=m.contract))
    witnesses = set(full['near']+full['far'])
    losses = []
    for r in library:
        name,d = r.anchor.identity,r.anchor.market
        if name in witnesses:
            check(d.trading_day<m.trading_day and d.confirmed_at<m.bar_end and d.source!=m.source,'CLOCK')
        if full['action'].startswith('OPEN_') and name in witnesses:
            reduced = apply(event,tuple(x for x in library if x!=r))
            if reduced['action']!=full['action']:
                losses.append(name)
    check(not (witnesses-{r.anchor.identity for r in library}),'WITNESS')
    return dict(review=full,other=other,fragile=losses)


def summary(rows):
    result = {}
    for side in ('LONG','SHORT'):
        eligible = [x for x in rows if x['side']==side]
        allowed = [x for x in eligible if x['clear']]
        supported = [x for x in allowed if x['review']['action']=='OPEN_'+side]
        def group(items):
            return dict(total=len(items),geometry=Counter(x['review']['geometry'] for x in items),
                        fragile=Counter(n for x in items for n in x['fragile']),
                        other_open=sum(x['other']['action']=='OPEN_'+side for x in items))
        result[side] = dict(all=group(eligible),clear=group(allowed),supported=group(supported),
                            candidates={a:group([x for x in allowed if a in x['admissions']])
                                        for a in experiment.ARMS})
    return result


def study():
    head,marker,_ = (old.ROOT/'docs/research/subing-original-alignment75.md').read_bytes().partition(
        '\n## 结果\n'.encode())
    check(marker and sha256(head).hexdigest()==PLAN,'PLAN')
    experiment.protocol()
    market = old.read(gate.OUTPUT/'market',MARKET)
    prepared = gate.h.prepare(market_only=True)
    check(market['protocol']==gate.PLAN and experiment.digest({k:v.identity for k,v in
          prepared[1].items()})==market['archives']==gate.separation.validation.PHYSICAL,'ARCHIVES')
    events = {}
    for part in prepared[1].values():
        tape = e.Tape(part.item)
        for cross in part.item['crossings']['15m']:
            t = e.AT(cross['bar_end'])
            check(t not in events,'UNIQUE')
            events[t] = gate.inputs(tape,cross)
    check(len(events)==len(market['rows'])==1379,'SCOPE')
    design = old.read(experiment.OUTPUT/'design',experiment.DESIGN)
    arms = {a:experiment.bundle(design,a)[0] for a in experiment.POLICIES}
    library = anchors(events)
    rows = []
    for r in market['rows']:
        t = e.AT(r['at'])
        event = events[t]
        facts,_,opening,_ = event
        check((facts.market.source,facts.side,facts.market.contract)==(r['source'],r['side'],r['contract'])
              and all(data[t]['source']==r['source'] for data in arms.values()),'CROSS')
        original = r['lanes']['actual']['original']
        clear = original['reason']==gate.GEOMETRY and e.opening.qualify_entry(
            'OPEN_'+facts.side,opening)=='OPEN_'+facts.side
        actions = dict(median=r['lanes']['actual']['median']['action'],**{a:v[t]['action'] for a,v in arms.items()})
        admitted = [a for a,v in actions.items() if v.startswith('OPEN_')]
        analyzed = analyze(event,library,original)
        check(clear or not (admitted or analyzed['review']['action'].startswith('OPEN_')),'SCOPE_GATE')
        rows.append(dict(at=t,contract=r['contract'],source=r['source'],side=facts.side,clear=clear,
                         admissions=admitted,**analyzed))
    return experiment.store(OUTPUT,dict(protocol=PLAN,market=MARKET,design=experiment.DESIGN,
               answers=experiment.REVIEW,available=old.owner.RECORDED,summary=summary(rows),rows=rows)).stem


if __name__=='__main__':
    print(study())
