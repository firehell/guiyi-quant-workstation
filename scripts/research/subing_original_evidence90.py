"""Check already answered evidence for the JM15 negative-axis short geometry gap."""

from collections import Counter
from decimal import Decimal
from hashlib import sha256
import json
import re

from app.market_data.research_inputs import _wire, payload_hash
from scripts.research import subing_original_frontier89 as frontier


ROOT = frontier.anchors.ROOT
PLAN = 'ea7b541d1dff65cc90dd1809182998e37b880ba24f5af70029a9efa6bf554ce7'
POLICY = 'subing_original90_a24_held_answer_edge_audit_v1'
REVIEW87 = '9d43d365608b6940a733f3e5e3b409748bf827a26208f36c66b615a11d8f2ec4'
MARKET87 = '6e10c635faca0681a693dbaa7b2d9beb03c5746b0806e9ffc82ceb0c6d3344e3'
CERTIFIED27 = '651c3fd72fb1554ec5be48e7f186475dd77e8dd2454247ff31c1aa0b9c504d35'
CERTIFIED39 = 'fb1003d66a93fc197ef8905a2d34b154be30d9753e3bd78a90779c89e3a4b595'
PAGE08 = '606b85af35e93b253446cd7f01a0eb191c804f105419470dadb394d2cc740c19'
ANSWER08 = '1376ce9bd1c67a50f5baadb4f24b1cb15d1f3f744da9d4b2f7b802c58819aaf0'
SCOPE = ('jm', '15m', 'SHORT', -1)
MODES = ('OTHER_DAY','OTHER_MONTH','EARLIER_OTHER_MONTH')
EDGES = ('OUTSIDE_ALL_NEAR','INSIDE_ALL_FAR')


def require(condition, reason):
    if not condition:
        raise ValueError('EVIDENCE90_' + reason)


def check_plan():
    raw = (ROOT/'docs/research/subing-original-evidence90.md').read_bytes()
    text, marker, _ = raw.partition('\n## 结果\n'.encode())
    require(marker and sha256(text).hexdigest()==PLAN,'PLAN')


def checked(path, digest):
    return frontier.anchors.checked(ROOT/path,digest)


def _group(key, height):
    return key[0], key[2], key[-1], (height>0)-(height<0)


def _key(facts, side):
    stamp = frontier.anchors.at(facts.get('bar_end', facts.get('at')))
    return facts['product'],facts['contract'],facts['frequency'],facts['trading_day'],stamp.isoformat(),side


def inventory():
    """Read only the already answered aggregate receipts and the approved K1–K8 page."""
    archive = frontier.anchors
    original = archive.cohort.archive.anchor67.read(archive.cohort.OUTPUT, archive.COHORT)
    checked27 = json.loads(checked('output/subing-original-evidence-27/entry/report-v2.json', CERTIFIED27))
    charts27 = checked27['shorts']['charts']
    report39 = json.loads(checked('output/subing-original-evidence-39/short/report.json', CERTIFIED39))
    old = []
    for row in original['rows']:
        case, = row['case_ids']
        if case not in archive.EXCLUDED:
            continue
        key = tuple(row['key'])
        height = Decimal(row['decision']['height'])
        label = row['human']
        sources = [archive.COHORT]
        if case.startswith(('K','U')):
            witness = charts27[case]
            require(_key(witness['facts'],'SHORT')==key and witness['owner_geometry']==label
                    and Decimal(witness['facts']['height'])==height,case+'_ORIGINAL27')
            sources.append(CERTIFIED27)
        elif case.startswith('V'):
            witness = report39['items'][case]
            require(_key(witness,'SHORT')==key and witness['answers']['near']['human']==label
                    and witness['answers']['near']['status']=='SCORED',case+'_ORIGINAL39')
            sources.append(CERTIFIED39)
        require(key[3]<='2026-03-31' and label in ('NEAR','FAR'),case+'_ANSWERED_SCOPE')
        old.append(dict(case=case,key=key,group=_group(key,height),height=height,label=label,
                        source=sources,provenance=archive.EXCLUDED[case]))
    require(len(old)==len(archive.EXCLUDED)==24 and {r['case'] for r in old}==archive.EXCLUDED.keys(),
            'EXCLUDED_COHORT')

    # The one-digit K set is a distinct, signed-off historical calibration.
    page = checked('output/subing-original-evidence-21/protection/public/review-08.html',PAGE08).decode()
    answers = checked('output/subing-original-owner-review/'+ANSWER08+'.txt',ANSWER08).decode()
    header, *lines = answers.splitlines()
    require(header=='苏冰 Original · 批注 08 · 历史校准 · 0b8a85e317a2','K08_APPROVAL')
    cards = re.findall(r'<article data-id="(K[1-8])  (JM\d{4})  (5m|30m)  ([^"]+)">',page)
    require(tuple(c[0] for c in cards)==tuple('K'+str(n) for n in range(1,9)) and
            all(f'[{case}  {contract}  {freq}  {stamp}] 近零｜开空｜' in lines
                and stamp[:10]<='2026-03-31' for case,contract,freq,stamp in cards),'K08_IDENTITY')
    for case,contract,freq,stamp in cards:
        old.append(dict(case=case,contract=contract,completed_local_time=stamp,group=('jm',freq,'SHORT',None),
                        label='NEAR',source=[PAGE08,ANSWER08],provenance='ANSWERED_HISTORICAL_REVIEW_08'))
    for case in ('L2','L3'):
        row = charts27[case]
        key = _key(row['facts'],'SHORT')
        height = Decimal(row['facts']['height'])
        require(key[3]<='2026-03-31' and row['owner_geometry']=='NEAR',case+'_HISTORY')
        old.append(dict(case=case,key=key,group=_group(key,height),height=height,label='NEAR',
                        source=[CERTIFIED27,checked27['answer_sources']['09']],
                        provenance='ANSWERED_HISTORICAL_REVIEW_09'))
    require(len({r['case'] for r in old})==len(old)==34,'EVIDENCE_IDENTITIES')
    exact = [r for r in old if r['group']==SCOPE]
    return dict(rows=old, exact=exact,
                counts=Counter(f'{r["group"][0]}:{r["group"][1]}:{r["group"][2]}' for r in old))


def _donors(target, labels, mode):
    require(mode in MODES,'HOLDOUT_MODE')
    basis = frontier.distance.EARLY if mode=='EARLIER_OTHER_MONTH' else frontier.distance.DAY
    return tuple(label for label in labels if frontier.eligible(target,label.point,basis)
                 and (mode=='OTHER_DAY' or target.month!=label.point.month))


def dual_relation(point, reference):
    """Separate simultaneous ordering, equality and crossed distances."""
    x, y = point.coordinates
    a, b = reference.coordinates
    if x==a and y==b:
        return 'EQUAL'
    if x>=a and y>=b:
        return 'OUTSIDE'
    if x<=a and y<=b:
        return 'INSIDE'
    return 'POINTS_OUTSIDE_RELATIVE_INSIDE' if x>a else 'POINTS_INSIDE_RELATIVE_OUTSIDE'


def holdout(target, labels, mode):
    donors = _donors(target, labels, mode)
    near = [a for a in donors if a.geometry=='NEAR']
    far = [a for a in donors if a.geometry=='FAR']
    supports_near = [a.identity for a in near if frontier.supports(target,a.point,'NEAR')]
    supports_far = [a.identity for a in far if frontier.supports(target,a.point,'FAR')]
    verdict = frontier.verdict(supports_near,supports_far)
    near_rel = {a.identity:dual_relation(target,a.point) for a in near}
    far_rel = {a.identity:dual_relation(target,a.point) for a in far}
    probes = dict.fromkeys(EDGES)
    if verdict=='UNPROVEN':
        if near_rel and set(near_rel.values())=={'OUTSIDE'}:
            probes['OUTSIDE_ALL_NEAR'] = 'FAR'
        if far_rel and set(far_rel.values())=={'INSIDE'}:
            probes['INSIDE_ALL_FAR'] = 'NEAR'
    return dict(geometry=verdict,supports_near=supports_near,supports_far=supports_far,
                near=near_rel,far=far_rel,probes=probes)


def challenge(labels):
    records = []
    for anchor in labels:
        results = {mode:holdout(anchor.point,labels,mode) for mode in MODES}
        records.append(dict(anchor=anchor.identity, answer=anchor.geometry, point=frontier.point_view(anchor.point),
                            group=anchor.point.group, results=results))
    scores = {}
    for mode in MODES:
        samples = [(r['anchor'],r['answer'],r['results'][mode]) for r in records]
        scores[mode] = dict(baseline=Counter('UNPROVEN' if lane['geometry'] in ('UNPROVEN','CONFLICT')
                                            else 'AGREE' if lane['geometry']==answer else 'ERROR'
                                            for _,answer,lane in samples))
        for probe in EDGES:
            actual = [(case, answer, lane['probes'][probe]) for case,answer,lane in samples]
            scores[mode][probe] = dict(correct=[case for case,answer,v in actual if v==answer],
                errors=[case for case,answer,v in actual if v is not None and v!=answer],
                abstain=sum(v is None for _,_,v in actual))
    return dict(scores=scores,rows=records)


def market_boundary(library):
    path = 'output/subing-original-87/integrated/signals/'+REVIEW87+'.json'
    payload = json.loads(checked(path,REVIEW87))
    rows = payload['rows']
    require(payload['scale']==frontier.admission.LIBRARY and payload['arm']=='original_clocked86'
            and len(rows)==1379 and payload_hash(rows)==MARKET87,'MARKET87')
    target = [frontier.point_from_row(row) for row in rows if row['gap']=='D3']
    require(len(target)==518,'D3_SCOPE')
    points = [point for point in target if point.group==SCOPE]
    donors = tuple(label for label in library if label.point.group==SCOPE)
    require(len(donors)==1 and donors[0].identity=='A30' and donors[0].geometry=='NEAR','NEGATIVE_SHORT_SUPPORT')
    limit = donors[0]
    classifications = Counter()
    cases = []
    for point in points:
        if point.key==limit.point.key:
            classification = 'DIRECT_A30'
        else:
            proof = frontier.classify(point,donors,as_of=limit.received)
            if proof['geometry']=='NEAR':
                classification = 'SUPPORTED_NEAR'
            elif not proof['eligible']:
                classification = 'SAME_DAY_OR_PHYSICAL_EXCLUSION'
            else:
                classification = dual_relation(point,limit.point)
        classifications[classification] += 1
        cases.append(dict(point=frontier.point_view(point),classification=classification))
    require(len(points)==198 and classifications['SUPPORTED_NEAR']==65 and classifications['DIRECT_A30']==1
            and sum(v for k,v in classifications.items() if k not in ('SUPPORTED_NEAR','DIRECT_A30'))==132,
            'FRONTIER89_PARITY')
    return dict(anchor=frontier.point_view(limit.point),counts=classifications,rows=cases)


def study():
    check_plan()
    evidence = inventory()
    reviews = frontier.distance.load_library(frontier.admission.LIBRARY)
    require(len(reviews)==30,'LIBRARY_SCOPE')
    library = frontier.labelled(reviews)
    return dict(protocol=PLAN,policy=POLICY,library=frontier.admission.LIBRARY,
                inventory=evidence,challenge=challenge(library),
                negative_short=market_boundary(library))


if __name__=='__main__':
    print(json.dumps(_wire(study()),ensure_ascii=False,sort_keys=True))
