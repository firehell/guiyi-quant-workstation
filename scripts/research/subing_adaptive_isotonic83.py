"""Exact decreasing isotonic fit with conservative prediction intervals for answered geometry."""
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass
from decimal import Decimal
from fractions import Fraction
from hashlib import sha256

from app.market_data.research_inputs import payload_hash
from scripts.research import subing_adaptive_bracket74 as archive
from scripts.research import subing_original_ceiling79 as acted

PLAN = 'bc799f68ab8a0fa9c0c02a780c16de8d355c0c8a27bad020e95c610be7b1b5fb'
POLICY = 'subing_adaptive83_rank59_ratio_isotonic_v1'
ROOT = archive.visible.ROOT
OUTPUT = ROOT/'output/subing-adaptive-83/isotonic'
FEATURES74 = 'cb9b74d9961b8470ece8f6d272e24749092e1dc77e4f9ce5c02fbc24b32d7937'
CASES79 = '1a71942201500b83fe8ecca5d55fbcd4a6dc76ccb9ffd8a5dc419ba5af64ba5c'
MODES = ('leave_chart', 'leave_month', 'earlier_day', 'received_prior')
LABELS = ('NEAR', 'FAR')
RECEIVED = 'CALIBRATION_RECEIPT_CLOCK'
HALF = Fraction(1, 2)
ZERO, ONE = Fraction(0), Fraction(1)
AT = archive.AT


@dataclass(frozen=True, slots=True)
class Block:
    first: Fraction
    last: Fraction
    near: int
    count: int

    @property
    def value(self):
        return Fraction(self.near, self.count)


def require(ok, reason):
    if not ok:
        raise ValueError('ISOTONIC83_' + reason)


def _ratio(value):
    require(isinstance(value, (int, str, Decimal, Fraction)) and not isinstance(value, bool), 'EXACT_RATIO')
    ratio = Fraction(value)
    require(ratio >= 0, 'NEGATIVE_RATIO')
    return ratio


def fit(samples):
    """Fit decreasing Bernoulli means. Each incoming answer has one unit of weight."""
    counts = defaultdict(Counter)
    for ratio, label in samples:
        require(label in LABELS, 'UNKNOWN_LABEL')
        counts[_ratio(ratio)][label] += 1
    blocks = []
    for ratio, votes in sorted(counts.items()):
        right = Block(ratio, ratio, votes['NEAR'], votes['NEAR']+votes['FAR'])
        while blocks and blocks[-1].value <= right.value:
            left = blocks.pop()
            right = Block(left.first, right.last, left.near+right.near, left.count+right.count)
        blocks.append(right)
    return tuple(blocks)


def predict(blocks, ratio):
    """Return a conservative [lower, upper] bound without interpolate-or-extrapolate assumptions."""
    if ratio is None or not blocks:
        return dict(verdict='UNPROVEN', lower=None, upper=None,
                    reason='TARGET_SCALE_MISSING' if ratio is None else 'NO_SCALED_DONORS', location=None)
    target = _ratio(ratio)
    upper, lower = ONE, ZERO
    location = 'AFTER_LAST_BLOCK'
    for index, block in enumerate(blocks):
        if target < block.first:
            lower = block.value
            location = 'BEFORE_FIRST_BLOCK' if index == 0 else 'BETWEEN_BLOCKS'
            break
        if target <= block.last:
            lower = upper = block.value
            location = 'WITHIN_BLOCK'
            break
        upper = block.value
    if lower > HALF:
        verdict = 'NEAR'
    elif upper < HALF:
        verdict = 'FAR'
    else:
        verdict = 'UNPROVEN'
    return dict(verdict=verdict, lower=lower, upper=upper, location=location,
                reason='HALF_IN_INTERVAL' if verdict=='UNPROVEN' else 'INTERVAL_ONE_SIDE_OF_HALF')


def _physical(point):
    return point.key[:3], point.at


def _eligible(target, anchor, mode):
    donor = anchor.point
    if _physical(donor) == _physical(target) or donor.group != target.group or target.sign not in (-1, 1):
        return False
    if mode == 'leave_month':
        return donor.contract != target.contract
    if mode in ('earlier_day', 'received_prior'):
        if not (donor.key[3] < target.key[3] and donor.known_at < target.at):
            return False
    if mode == 'received_prior':
        return (anchor.receipt == RECEIVED and anchor.recorded is not None
                and donor.known_at < anchor.recorded < target.known_at)
    return True


def predict_for(point, anchors, mode='received_prior'):
    """Filter physical and clock identities, then return the fit and witnesses in a pure result."""
    require(mode in MODES, 'MODE')
    candidates = tuple(anchors)
    require(len({_physical(x.point) for x in candidates}) == len(candidates), 'DUPLICATE_PHYSICAL_CHART')
    donors = [a for a in candidates if _eligible(point, a, mode)]
    scaled = [a for a in donors if a.point.rank59_ratio is not None]
    blocks = fit((a.point.rank59_ratio, a.label) for a in scaled)
    result = predict(blocks, point.rank59_ratio)
    if point.sign not in (-1, 1):
        result['reason'] = 'AXIS_SIDE_UNPROVEN'
    return dict(result, blocks=blocks, donors=tuple(donors), counts=dict(
        NEAR=sum(a.label=='NEAR' for a in scaled), FAR=sum(a.label=='FAR' for a in scaled),
        missing_ratio=len(donors)-len(scaled)))


def _wire_fraction(value):
    return str(value) if value is not None else None


def _receipt(finding):
    return dict(finding, lower=_wire_fraction(finding['lower']), upper=_wire_fraction(finding['upper']),
                blocks=[dict(asdict(b), first=str(b.first), last=str(b.last), value=str(b.value))
                        for b in finding['blocks']],
                donors=[dict(key=a.point.key, case_ids=a.ids, label=a.label, known_at=a.point.known_at,
                             recorded_at=a.recorded, answer_clock=a.receipt,
                             ratio=_wire_fraction(a.point.rank59_ratio)) for a in finding['donors']])


def geometry_score(rows):
    output = {}
    for mode in MODES:
        counts = Counter((r['human'],r['modes'][mode]['verdict']) for r in rows)
        correct = sum(n for (human, predicted),n in counts.items() if human==predicted)
        errors = sum(n for (human, predicted),n in counts.items() if human!=predicted and predicted!='UNPROVEN')
        output[mode] = dict(n=len(rows), correct=correct, errors=errors, unproven=len(rows)-correct-errors,
                            matrix=[(h,p,n) for (h,p),n in sorted(counts.items())],
                            reasons=Counter(r['modes'][mode]['reason'] for r in rows))
    return output


def action_review(geometry):
    source = acted.gate.h.d.read(acted.OUTPUT, CASES79)
    previous = acted.gate.h.d.read(acted.gate.OUTPUT, acted.REVIEW)
    require(source['protocol']==acted.PLAN and source['review']==acted.REVIEW
            and previous['protocol']==acted.gate.PLAN, 'ACTION_SOURCE')
    points = {tuple(r['key']):r for r in geometry}
    fixed = {tuple(r['key']):r for r in previous['cases']}
    rows = []
    for row in source['rows']:
        key = tuple(row['key'])
        result = points[key]
        prior = fixed[key]
        require(row['source']==result['source']==prior['source'] and row['human_geometry']==result['human']
                and row['known']==result['known_at'].isoformat(), 'ACTION_BINDING')
        options = row['geometry_options']
        actual = {mode:options[result['modes'][mode]['verdict']] for mode in MODES}
        actual.update(rank59=prior['lanes']['actual']['median']['action'])
        rows.append(dict(key=key, source=row['source'], case_ids=row['names'], human=result['human'],
                         geometry_options=options, actions=actual, lanes=row['lanes']))
    require(len(rows)==len(fixed)==35, 'ACTION_SCOPE')
    results = {}
    for name, subset in [('all', rows), ('jm15', [r for r in rows if r['key'][0]=='jm' and r['key'][2]=='15m'])]:
        results[name] = {}
        for era in acted.ERAS:
            groups = {}
            for group in ('actual', 'equal', 'legacy', 'union'):
                n, matches, unproven = 0, Counter(), Counter()
                for row in subset:
                    lanes = [dict(x, quantity=Decimal(x['quantity'])) for x in row['lanes']
                             if group=='union' or x['group']==group]
                    items = acted.merged(lanes, era)
                    n += len(items)
                    for arm, action in row['actions'].items():
                        matches[arm] += sum(acted.explicitly_matches(action,item['answers']) for item in items.values())
                        unproven[arm] += len(items)*(action=='WAIT_EVIDENCE')
                groups[group] = dict(n=n, exact=dict(matches), unproven=dict(unproven))
            results[name][era] = groups
    require(tuple(results['all']['original'][g]['n'] for g in ('actual','equal','legacy','union')) == (35,32,23,80),
            'QUANTITY_SCOPE')
    return dict(rows=rows, summary=results)


def study(output=OUTPUT):
    raw = (ROOT/'docs/research/subing-adaptive-isotonic83.md').read_bytes()
    require(sha256(raw.split('\n## 结果\n'.encode(), 1)[0]).hexdigest() == PLAN, 'PLAN')
    read = archive.anchor67.read
    features_pin = archive.market(output/'features')
    require(features_pin==FEATURES74, 'UNCHANGED_RATIOS')
    features = read(output/'features'/'market', features_pin)
    calibration = read(archive.anchor67.bounds57.OUTPUT, archive.anchor67.ANSWER57)
    require(features['protocol']==archive.PLAN and calibration['protocol']==archive.anchor67.bounds57.PLAN
            and calibration['lifecycle_sha256']==payload_hash(calibration['lifecycle']), 'FEATURE_ANSWER_IDENTITY')
    answers = {tuple(a['key']):a for a in calibration['cases']}
    by_key, anchors = {}, []
    for row in features['rows']:
        key = tuple(row['key'])
        label = answers[key]
        point = archive.Point(key, AT(row['known_at']), row['sign'], Fraction(row['absolute']),
                              Fraction(row['rank59_ratio']) if row['rank59_ratio'] is not None else None)
        recorded = AT(label['recorded_at']) if label['recorded_at'] is not None else None
        clock = AT(row['last_reference']) if row['last_reference'] is not None else None
        require(key not in by_key and row['sign']==int(Decimal(row['height']).compare(Decimal(0)))
                and label['human'] in LABELS and point.at<=point.known_at and (clock is None or clock<point.at)
                and (recorded is None or point.known_at<recorded) and key[3]<='2026-03-31', 'ANCHOR_CAUSALITY')
        anchors.append(archive.anchor67.Anchor(point, tuple(label['case_ids']), label['human'],
                                                None, recorded, label['answer_clock']))
        by_key[key] = row
    require(by_key.keys()==answers.keys() and len(anchors)==54, 'COHORT')
    rows = []
    for target in anchors:
        p = target.point
        row = by_key[p.key]
        rows.append(dict(key=p.key, source=row['source'], known_at=p.known_at, axis=p.sign,
                         ratio=row['rank59_ratio'], market=row['market'], last_reference=row['last_reference'],
                         human=target.label, case_ids=target.ids, modes={
                             m:_receipt(predict_for(p, anchors, m)) for m in MODES}))
    jm15 = [r for r in rows if r['key'][0]=='jm' and r['key'][2]=='15m']
    require(len(jm15)==27 and sum(r['human']=='FAR' for r in jm15)==5, 'JM15_SCOPE')
    return archive.anchor67.store(output, dict(protocol=PLAN, policy=POLICY, market=features_pin,
                         archive_answers=archive.anchor67.ANSWER57, action_source=CASES79, rows=rows,
                         cohorts=dict(all=geometry_score(rows), jm15=geometry_score(jm15)), actions=action_review(rows),
                         independent_score=None))


if __name__=='__main__':
    print(study())
