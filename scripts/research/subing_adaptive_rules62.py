"""Audit the executable Original D3 clauses without answering the geometry by proxy."""
from bisect import bisect_left
from collections import Counter
from dataclasses import asdict
from decimal import Decimal as D
from hashlib import sha256

from guiyi_quant.indicators.subing_macd import cross_point
from scripts.research import subing_adaptive_volume61 as v

s = v.s
r = v.previous.rank
p = s.e
PLAN = '25687a6396c627ccd5c3e2dfb024be3a5fdba514076b10da89bc0d2e168e8627'
POLICY = 'subing_original62_d3_market_evidence_v1'
SOURCE_59 = '36091d65a88694004b486c23b800b93507c145e5d98f7f2b831ae719e4cd3233'
SOURCE_61 = 'aa87927137beee02e8dfacddbbf55965d51750d58a42288ef2dd2648e07a14ce'
OUTPUT = p.universe.OUTPUT.parent.parent/'subing-adaptive-62/rules'
RAW_A = 'f4bc24c2df950004dd9d2b33da0a5d0c25a4f9c5021b34578a8b7787d9a7d071'
RAW_19 = 'da92d8d9bfe9f83eff43b848cc4bd6c7e20349ead45ce0445b6a5343c23e57ba'
RAW_23 = '207f744004685dc796a3d63ef70d2bbe8395236c00b702e6a756abac198d8f40'
RAW_33 = '3afe89314cce84074018950d0404d2ae8da95a4d52a1e44bf8e93e4c31a27612'


def check(ok, key):
    if not ok:
        raise ValueError('RULES62_' + key)


def _line(digest, name):
    raw = (p.universe.ROOT/'output/subing-original-owner-review'/(digest+'.txt')).read_bytes()
    check(sha256(raw).hexdigest()==digest,'RULE_RECEIPT')
    line, = (line for line in raw.decode().splitlines() if line.startswith(f'[{name}] '))
    return line.split('] ',1)[1]


def evidence_rules():
    return {
        'A16': dict(source=RAW_A, text=_line(RAW_A,'A16'), role='CURRENT_JM15_LONG_DIRECTION_VETO'),
        'A18': dict(source=RAW_A, text=_line(RAW_A,'A18'), role='EARLIER_CONTEXT_NO_FIXED_CUTOFF'),
        'A19': dict(source=RAW_19, text=_line(RAW_19,'A19'), role='EARLIER_JOINT_CONTEXT'),
        'A23': dict(source=RAW_23, text=_line(RAW_23,'A23'), role='CURRENT_NO_VOLUME_VETO_AFTER_PROVEN_GEOMETRY_AND_DIRECTION'),
        'A24': dict(source=RAW_23, text=_line(RAW_23,'A24'), role='APPROVED_SCOPE_OF_MANUAL_COMPARISON_NOT_THRESHOLD'),
        'A33': dict(source=RAW_33, text=_line(RAW_33,'A33'), role='CASE_NEAR_AND_RELATIVE_EXAMPLE_NOT_WINDOW_OR_CUTOFF'),
        'A34': dict(source=RAW_33, text=_line(RAW_33,'A34'), role='CASE_NEAR_ONLY'),
    }


def _cohort(stored, older):
    marked = {tuple(row['key']): row for row in stored['cases'] if row['key'][0]=='jm' and
              row['key'][2]=='15m' and row['key'][-1]=='LONG' and row['human'] in ('NEAR','FAR')}
    more, ref = {},{}
    for name,c in older['cases'].items():
        source = c['market']
        key = s.a._old_key(source,c['group'].split(':')[-2])
        if (key[0],key[2],key[-1]) != ('jm','15m','LONG') or key[3]>v.previous.transfer.SCOPE_END:
            continue
        picked = {k: x['original_action'] for k,x in c['actions'].items() if x['original_action']}
        if key not in marked and (c['original_geometry'] in ('NEAR','FAR') or picked):
            more[key] = dict(key=key,case_ids=[name],human=c['original_geometry'],market_sha256=None)
        if key in marked or key in more:
            check(key not in ref and (key not in marked or name in marked[key]['case_ids']),'ORIGINAL_CASE_ID')
            ref[key] = dict(name=name,market=source,geometry=c['original_geometry'],actions=picked)
    check(len(marked)==25 and set([x['case_ids'][0] for x in more.values()])=={'A10a','A10b','A11'}, 'COHORT_SCOPE')
    return marked | more,ref


def _choose(key, row, original, catalog):
    product,contract,frequency,day,stamp,side = key
    at = v.previous.transfer._at(stamp)
    target_sha = row['market_sha256']
    possible = []
    for digest,bars in catalog[product,contract,frequency]:
        if target_sha and digest!=target_sha:
            continue
        endpoints = [p.AT(b['bar_end']) for b in bars]
        index = bisect_left(endpoints,at)
        if index<1 or index==len(bars) or endpoints[index]!=at:
            continue
        prev,bar = bars[index-1:index+1]
        if (bar['phase']!='OWNED' or bar['trading_day']!=day or prev['epoch']!=bar['epoch'] or
                not all(r.view._quality(b) and b['dif'] is not None and b['dea'] is not None
                        for b in (prev,bar)) or not p.AT(prev['confirmed_at']) < at <= p.AT(bar['confirmed_at'])):
            continue
        cross = cross_point(tuple(float(prev[k]) for k in ('dif','dea')),float(bar['dif']),float(bar['dea']))
        if cross.cross!='GOLDEN':
            continue
        if original is not None:
            orig = original['market']
            if (D(orig['height']).quantize(r.transfer.RESOLUTION)!=D(str(cross.height)).quantize(r.transfer.RESOLUTION) or
                    (D(orig['close']),D(orig['volume']),D(orig['previous_volume']),r.transfer._at(orig['previous_end']))!=
                    (D(bar['close']),D(bar['volume']),D(prev['volume']),r.transfer._at(prev['bar_end']))):
                continue
        possible.append((digest,D(str(cross.height))))
    check(len(possible)<=1,'PHYSICAL_SOURCE_AMBIGUOUS')
    return possible[0] if possible else (None,None)


def _inputs(key, digest, height, catalog, *, crop):
    product,contract,frequency,day,stamp,side = key
    at = p.AT(stamp)
    parts = {}
    for f in ('15m','30m','60m'):
        bars, = (bars for source,bars in catalog[product,contract,f] if source==digest)
        if crop:
            bars = [b for b in bars if p.AT(b['bar_end'])<at or (f==frequency and p.AT(b['bar_end'])==at)]
        parts[f] = dict(bars=bars)
    tape = p.Tape(dict(product=product,physical_contract=contract,frequencies=parts))
    prev,bar = tape.pair(frequency,at)
    known = p.AT(bar['confirmed_at'])
    market = p.entry.ShortFacts(product,contract,frequency,p.DAY(day),at,known,p.AT(prev['bar_end']),p.AT(prev['confirmed_at']),
                                bar['source'],prev['source'],height,D(bar['close']),D(bar['ema']),D(prev['ema']),
                                'UNKNOWN',D(bar['volume']),D(prev['volume']))
    upper, witnesses = [], {}
    for f in ('30m','60m'):
        pair = tape.pair(f,at,earlier=True)
        if not pair:
            continue
        a,b = pair
        value = p.PeriodFact(product,contract,f,p.AT(b['bar_end']),p.AT(b['confirmed_at']),b['source'],None,'EMA_SIDE')
        upper.append(p.PriorAverage(value,D(b['ema'])-D(a['ema']),D(b['close'])-D(b['ema'])))
        witnesses[f] = dict(at=value.bar_end,known=value.confirmed_at,source=b['source'],previous_source=a['source'],
                            slope=upper[-1].slope,close_minus_average=upper[-1].close_minus_average)
    opening = tape.opening(dict(trading_day=day,bar_end=stamp,confirmed_at=bar['confirmed_at'],frequency=frequency,direction=side))
    return p.entry.EntryFacts(market,side,'EMA21',tuple(upper)),opening,witnesses


def market_action(facts, range_finding, volume=None):
    """Evaluate executable Original evidence with no received geometry label as a feature."""
    entry = p.entry.evaluate_entry(facts, (), as_of=facts.market.confirmed_at, hypothetical_volume=volume)
    action = p.opening.qualify_entry(entry.action,range_finding)
    return dict(action=action,before_range=entry.action,reason=entry.reason,geometry=entry.geometry,
                opening_reason=range_finding.reason,volume_ratio=entry.volume_ratio,
                hypothetical=entry.counterfactual)


def _scenarios(orig, old_lanes, key):
    actions = orig['actions'] if orig else {}
    quantities = {lane:D(lane) for lane in actions if lane!='actual'}
    for lane in old_lanes.get(key,{}):
        if lane!='actual':
            quantities[lane] = D(lane)
    return quantities


def _payoff(technical, cohort, originals, old_lanes):
    labelled, scores = [], {mode:Counter() for mode in ('geometries','all_actual','old23','a23_fixed23')}
    for entry in technical:
        key = entry['key']
        item = cohort[key]
        origin = originals.get(key,{})
        raw_actions = origin.get('actions',{})
        lanes = old_lanes.get(key,{})
        revised = {k:v['original_revised'] for k,v in lanes.items() if v['original_revised']!=v['original_early']}
        check(not revised or item['case_ids']==['A4'] and revised=={'47713':'OPEN_LONG'},'REVISION_SCOPE')
        for lane, old in lanes.items():
            check(old['original_early']==raw_actions.get(lane) and lane in entry['lanes'],'OLD23_SCOPE')
            read = entry['lanes'][lane]['action']
            scores['old23'][s.a.archive._grade(old['original_early'],'UNPROVEN' if read=='WAIT_EVIDENCE' else read)] += 1
            scores['a23_fixed23'][s.a.archive._grade(old['original_revised'],'UNPROVEN' if read=='WAIT_EVIDENCE' else read)] += 1
        if raw_actions.get('actual'):
            projected = entry['lanes']['actual']['action']
            scores['all_actual'][s.a.archive._grade(raw_actions['actual'],'UNPROVEN' if projected=='WAIT_EVIDENCE' else projected)] += 1
        if item['human'] is not None:
            scores['geometries'][s.a.archive._grade(item['human'],entry['lanes']['actual']['geometry'])] += 1
        labelled.append(dict(key=key,ids=item['case_ids'],geometry_answer=item['human'],original_actions=raw_actions,
                             explicit_revisions=revised,research_baseline=item.get('view',{}).get('verdict'),
                             cohort_source=(s.a.archive.SOURCES[37][1] if origin else SOURCE_59)))
    check(sum(scores['old23'].values())==sum(scores['a23_fixed23'].values())==23,'LEGACY_COUNT')
    return labelled,scores


def report(output=OUTPUT):
    doc = (p.universe.ROOT/'docs/research/subing-adaptive-rules62.md').read_bytes()
    check(sha256(doc.split('\n## 结果\n'.encode(),1)[0]).hexdigest()==PLAN,'PROTOCOL')
    preserved = s.a.archive._read(f'output/subing-adaptive-59/rank/{SOURCE_59}.json',SOURCE_59)
    completed = s.a.archive._read(f'output/subing-adaptive-61/volume/{SOURCE_61}.json',SOURCE_61)
    older = s.a.archive._read(*s.a.archive.SOURCES[37])
    cohort, orig = _cohort(preserved,older)
    by_name = {n:key for key,row in cohort.items() for n in row['case_ids']}
    old_lanes = {}
    for lane in preserved['historical_volume']['lanes']:
        old_lanes.setdefault(by_name[lane['case']],{})[lane['lane']] = lane
    keys = [(k[0],k[1],f) for k in cohort for f in ('15m','30m','60m')]
    catalog = r.transfer._features_catalog(keys)
    technical = []
    for key,item in sorted(cohort.items()):
        source,distance = _choose(key,item,orig.get(key),catalog)
        quantities = _scenarios(orig.get(key),old_lanes,key)
        if source is None:
            placeholder = dict(action='WAIT_EVIDENCE',reason='TARGET_PHYSICAL_PREFIX_UNPROVEN',geometry='UNPROVEN')
            technical.append(dict(key=key,ids=item['case_ids'],market_sha256=None,lanes={lane:placeholder for lane in (
                'actual','equal_previous_market_only',*quantities)},prefix_verified=False))
            continue
        facts,opening,upper = _inputs(key,source,distance,catalog,crop=False)
        check((facts,opening,upper)==_inputs(key,source,distance,catalog,crop=True),'CROPPED_PREFIX')
        market = facts.market
        lanes = {name:market_action(facts,opening,volume) for name,volume in (
            ('actual',None),('equal_previous_market_only',market.previous_volume),*quantities.items())}
        check(len({(x['action'],x['reason'],x['geometry'],x['opening_reason']) for x in lanes.values()})==1,'A23_INVARIANT')
        technical.append(dict(key=key,ids=item['case_ids'],market_sha256=source,market=asdict(market),
                              axis='POS' if distance>0 else 'NEG' if distance<0 else 'ZERO',
                              slope=market.slope,upper=upper,opening=asdict(opening),lanes=lanes,prefix_verified=True))
    decision_digest = p.store(output/'technical',dict(protocol=PLAN,policy=POLICY,rows=technical)).stem
    labels,scores = _payoff(technical,cohort,orig,old_lanes)
    actions = Counter(row['lanes']['actual']['action'] for row in technical)
    learned = Counter((row['axis'],label['geometry_answer'] or 'UNLABELLED') for row,label in zip(technical,labels,strict=True)
                      if row['prefix_verified'])
    box = completed['box_a12b']
    a12 = next(row for row in technical if 'A12b' in row['ids'])
    check(box['case']==list(a12['key']) and D(box['volume'])==a12['market']['volume'] and
          D(box['previous_volume'])==a12['market']['previous_volume'],'A12B_BINDING')
    return dict(protocol=PLAN,policy=POLICY,independent_score=None,source_59=SOURCE_59,source_61=SOURCE_61,
                technical=decision_digest,rules=evidence_rules(),labels=labels,scores=scores,actions=actions,
                gates=Counter(row['lanes']['actual']['reason'] for row in technical),
                signed_geometry=dict(('/'.join(key),value) for key,value in sorted(learned.items())),
                prefixes_verified=sum(row['prefix_verified'] for row in technical),
                counterexample=dict(a12b=box, a33=preserved['a33'], a12b_market_only=a12['lanes']))


def study(output=OUTPUT):
    return p.store(output,report(output))


if __name__=='__main__':
    print(study())
