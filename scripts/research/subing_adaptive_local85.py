"""Compare a completed cross to the last two on the same physical quality segment."""
from collections import Counter
from decimal import Decimal as D
from hashlib import sha256

from app.market_data.research_inputs import _wire, payload_hash
from scripts.research import subing_adaptive_bracket74 as archive
from scripts.research import subing_adaptive_rank59 as rank59
from scripts.research import subing_original_ceiling79 as answered

ROOT = archive.visible.ROOT
PLAN = '20cb756e1b5ebec751565b775e0bbfbc0573632f0c8bdee352ce7a4f7632d673'
POLICY = 'subing_adaptive85_physical_prior_two_crosses_v1'
OUTPUT = ROOT/'output/subing-adaptive-85/local'
FEATURES74 = 'cb9b74d9961b8470ece8f6d272e24749092e1dc77e4f9ce5c02fbc24b32d7937'
CASES79 = '1a71942201500b83fe8ecca5d55fbcd4a6dc76ccb9ffd8a5dc419ba5af64ba5c'
AT = rank59.transfer._at


def require(ok, reason):
    if not ok:
        raise ValueError('LOCAL85_' + reason)


def check_plan():
    raw = (ROOT/'docs/research/subing-adaptive-local85.md').read_bytes()
    require(sha256(raw.split('\n## 结果\n'.encode(), 1)[0]).hexdigest() == PLAN, 'PLAN')


def classify(height, references):
    """Compare magnitudes in exact decimal order. Equal boundaries stay in the middle."""
    require(len(references) <= 2 and all(x.is_finite() for x in (height,*references)), 'HEIGHTS')
    if len(references) < 2:
        return 'UNPROVEN', 'FEWER_THAN_TWO_PRIOR_CROSSES', None
    lower, upper = sorted(map(abs, references))
    if abs(height) < lower:
        verdict, reason = 'NEAR', 'STRICTLY_BELOW_BOTH'
    elif abs(height) > upper:
        verdict, reason = 'FAR', 'STRICTLY_ABOVE_BOTH'
    else:
        verdict, reason = 'MIDDLE', 'BETWEEN_OR_EQUAL'
    return verdict, reason, dict(lower=lower, upper=upper)


class LocalTape(rank59.RankTape):
    """Reuse Rank59's target validation and directly neighboring physical-cross witnesses."""

    def evaluate(self, cross, *, as_of=None):
        ranked, indexed = super().compare(cross, as_of=as_of)
        refs = indexed['references'][-2:]
        at = ranked['bar_end']
        require(all(r['known_at'] < at for r in refs)
                and all(a['at'] < b['at'] for a,b in zip(refs, refs[1:])), 'STRICT_REFERENCE_CLOCK')
        if ranked['previous_source'] is None:
            verdict, reason, bounds = 'UNPROVEN', ranked['reason'].removeprefix('RANK59_'), None
        else:
            verdict, reason, bounds = classify(ranked['height'], [r['height'] for r in refs])
        keep = ('contract', 'frequency', 'bar_end', 'known_at', 'direction', 'target_source', 'previous_source', 'height')
        output = {k:ranked[k] for k in keep}
        output.update(policy=POLICY, count=len(refs), scale=None, ratio=None, bounds=bounds, references=refs,
                      first_reference_at=refs[0]['at'] if refs else None,
                      last_reference=refs[-1]['known_at'] if refs else None,
                      references_sha256=payload_hash((POLICY,refs)) if refs else None,
                      max_reference=max(refs,key=lambda ref:abs(ref['height'])).copy() if refs else None,
                      verdict=verdict, reason='LOCAL85_'+reason)
        output['source'] = payload_hash(output)
        return output


def market(output=OUTPUT):
    """Rebind the 54 fixed feature targets to completed raw prefixes before reading labels."""
    check_plan()
    features = archive.anchor67.read(archive.OUTPUT/'market', FEATURES74)
    keys = [tuple(r['key']) for r in features['rows']]
    require(features['protocol']==archive.PLAN and len(keys)==len(set(keys))==54
            and all(k[3]<='2026-03-31' for k in keys), 'FEATURE_SCOPE')
    catalog = rank59.transfer._features_catalog(keys)
    cache, rows = {}, []
    for feature, key in zip(features['rows'], keys, strict=True):
        _, contract, frequency, day, stamp, side = key
        digest = feature['market']
        model_key = (digest, contract, frequency)
        if model_key not in cache:
            bars, = (rows for pin,rows in catalog[key[:3]] if pin==digest)
            cache[model_key] = bars,LocalTape(bars,contract=contract,frequency=frequency)
        bars, tape = cache[model_key]
        cross = dict(physical_contract=contract,frequency=frequency,bar_end=stamp,confirmed_at=feature['known_at'],
                     direction=side,source=feature['source'],height=feature['height'])
        at = AT(stamp)
        decision = tape.evaluate(cross)
        cut = [r for r in bars if AT(r['bar_end'])<=at]
        clipped = LocalTape(cut,contract=contract,frequency=frequency).evaluate(cross)
        ranked,_ = tape.compare(cross)
        require(clipped==decision and ranked['ratio']==feature['rank59_ratio']
                and _wire(ranked['last_reference'])==feature['last_reference']
                and ranked['count']==feature['count'] and decision['previous_source'],
                'FROZEN_PREFIX')
        part,event = tape.targets[at]
        expected = [r for r in tape.crosses[part] if r['known_at']<at]
        require(event['source']==feature['source'] and decision['references']==expected[-2:]
                and str(cut[-1]['trading_day'])==day, 'TWO_PREDECESSORS')
        rows.append(dict(key=key,source=feature['source'],market=digest,decision=decision,
                         rank59=ranked['verdict'],rank59_source=ranked['source'],rank59_ratio=ranked['ratio']))
    return archive.anchor67.store(output/'market',dict(protocol=PLAN,policy=POLICY,features=FEATURES74,rows=rows))


def project_action(row, verdict):
    if verdict == 'MIDDLE':
        return 'OBSERVE' if row['first']==answered.gate.GEOMETRY else row['geometry_options']['UNPROVEN']
    return row['geometry_options'][verdict]


def comparisons(rows):
    result = {}
    for model in ('verdict','rank59'):
        counts = Counter((r['human'],r[model]) for r in rows)
        result[model] = dict(n=len(rows), correct=sum(n for (h,p),n in counts.items() if h==p),
                             errors=sum(n for (h,p),n in counts.items() if h!=p and p in ('NEAR','FAR')),
                             middle=sum(n for (_,p),n in counts.items() if p=='MIDDLE'),
                             unproven=sum(n for (_,p),n in counts.items() if p=='UNPROVEN'),
                             matrix=[(h,p,n) for (h,p),n in sorted(counts.items())])
    return result


def _actions(geom):
    read = archive.anchor67.read
    previous = read(answered.OUTPUT, CASES79)
    reference = read(answered.gate.OUTPUT, answered.REVIEW)
    require(previous['protocol']==answered.PLAN and previous['review']==answered.REVIEW
            and reference['protocol']==answered.gate.PLAN, 'ANSWERED_ORIGIN')
    parent = {tuple(r['key']):r for r in reference['cases']}
    members = {tuple(r['key']):r for r in geom}
    rows = []
    for case in previous['rows']:
        key = tuple(case['key'])
        row, prior = members[key], parent[key]
        verdict = row['verdict']
        candidate = project_action(case,verdict)
        control = project_action(case,row['rank59'])
        require(case['source']==row['source']==prior['source'] and case['human_geometry']==row['human']
                and prior['lanes']['actual']['median']['action']==control
                and (candidate not in ('OPEN_LONG','OPEN_SHORT') or
                     (verdict=='NEAR' and case['range_reason']=='P17_RANGE_EXIT_CONFIRMED')),
                'ACTION_BINDING')
        reason = (case['first'] if case['first']!=answered.gate.GEOMETRY else
                  case['range_reason'] if candidate=='WAIT_OPENING_RANGE' else row['decision']['reason'])
        lanes = [dict(l,quantity=D(l['quantity'])) for l in case['lanes']]
        rows.append(dict(key=key,case_ids=case['names'],source=row['source'],human_geometry=row['human'],
                         local=candidate,rank59=control,reason=reason,range_reason=case['range_reason'],lanes=lanes))
    require(len(rows)==len(parent)==35, 'ACTION_SCOPE')
    reports = {}
    for name, scope in [('all',rows),('jm15',[r for r in rows if (r['key'][0],r['key'][2])==('jm','15m')])]:
        reports[name] = {}
        for era in answered.ERAS:
            buckets = reports[name][era] = {}
            for group in ('actual','equal','legacy','union'):
                tally, changes = Counter(), []
                for row in scope:
                    lanes = [l for l in row['lanes'] if group=='union' or l['group']==group]
                    for quantity,item in answered.merged(lanes,era).items():
                        before = answered.explicitly_matches(row['rank59'],item['answers'])
                        after = answered.explicitly_matches(row['local'],item['answers'])
                        tally['n'] += 1
                        tally['rank59'] += before
                        tally['local'] += after
                        if before != after:
                            changes.append(dict(case_ids=row['case_ids'],key=row['key'],quantity=quantity,
                                                grade='GAIN' if after else 'LOSS',reason=row['reason']))
                buckets[group] = dict(counts=dict(tally), changes=changes)
    require(tuple(reports['all']['original'][g]['counts']['n'] for g in ('actual','equal','legacy','union')) ==
            (35,32,23,80), 'QUANTITY_SCOPE')
    return dict(rows=rows, reports=reports)


def review(path, output=OUTPUT):
    read = archive.anchor67.read
    source = read(path.parent,path.stem)
    bank = read(archive.anchor67.bounds57.OUTPUT,archive.anchor67.ANSWER57)
    require(source['protocol']==PLAN and source['features']==FEATURES74
            and bank['protocol']==archive.anchor67.bounds57.PLAN, 'ORIGIN')
    labels = {tuple(r['key']):r for r in bank['cases']}
    geometry = []
    for row in source['rows']:
        label = labels[tuple(row['key'])]
        geometry.append(dict(row,human=label['human'],case_ids=label['case_ids'],verdict=row['decision']['verdict']))
    jm = [r for r in geometry if (r['key'][0],r['key'][2])==('jm','15m')]
    require(len(geometry)==len(labels)==54 and len(jm)==27 and sum(r['human']=='FAR' for r in jm)==5, 'COHORT')
    cohorts = {'all':geometry, 'jm15':jm}
    stats = {key:{'all':comparisons(rows), **{side:comparisons([r for r in rows if r['key'][-1]==side])
                                             for side in ('LONG','SHORT')}} for key,rows in cohorts.items()}
    a33, = (r for r in geometry if 'A33' in r['case_ids'])
    return archive.anchor67.store(output,dict(protocol=PLAN, policy=POLICY,market=path.stem,
                         answers=archive.anchor67.ANSWER57, action_source=CASES79,rows=geometry,
                         cohorts=stats,a33=a33,actions=_actions(geometry),independent_score=None))


def study(output=OUTPUT):
    return review(market(output),output)


if __name__=='__main__':
    print(study())
