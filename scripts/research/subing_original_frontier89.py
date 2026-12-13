"""Measure exact A24 coverage and one-label information gain on opened historical input."""

from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from fractions import Fraction
from hashlib import sha256
import json

from app.market_data.research_inputs import _wire, payload_hash
from scripts.research import subing_original_admission87 as admission
from scripts.research import subing_original_anchors86 as anchors
from scripts.research import subing_original_distance86 as distance


PLAN = '23b8cb98963085c6416653498acfdfc0e527b8d54b663c8e490e11950da14f38'
POLICY = 'subing_original89_a24_one_label_information_v1'
MODES = (distance.DAY, distance.EARLY, distance.BOTH, distance.LIVE)
GEOMETRIES = ('NEAR', 'FAR')


def require(condition, reason):
    if not condition:
        raise ValueError('FRONTIER89_' + reason)


def check_plan():
    raw = (anchors.ROOT / 'docs/research/subing-original-frontier89.md').read_bytes()
    head, marker, _ = raw.partition('\n## 结果\n'.encode())
    require(marker and sha256(head).hexdigest() == PLAN, 'PLAN')


@dataclass(frozen=True, slots=True)
class Point:
    product: str
    contract: str
    frequency: str
    side: str
    day: date
    at: datetime
    known: datetime
    source: str
    height: Decimal
    close: Decimal

    def __post_init__(self):
        require(self.at.utcoffset() is not None and self.known.utcoffset() is not None
                and self.at < self.known and self.height.is_finite() and self.close.is_finite()
                and self.close > 0 and self.side in ('LONG', 'SHORT') and self.source, 'POINT')

    @property
    def month(self):
        return self.contract.split('.')[0]

    @property
    def key(self):
        return self.product, self.month, self.frequency, self.at

    @property
    def group(self):
        return self.product, self.frequency, self.side, (self.height>0)-(self.height<0)

    @property
    def coordinates(self):
        points = abs(Fraction(self.height))
        return points, points/Fraction(self.close)


@dataclass(frozen=True, slots=True)
class Label:
    identity: str
    point: Point
    geometry: str
    received: datetime


def point_from_row(row):
    return Point(row['product'], row['contract'], row['frequency'], row['side'], date.fromisoformat(row['day']),
                 anchors.at(row['at']), anchors.at(row['confirmed_at']), row['source'],
                 Decimal(row['height']), Decimal(row['close']))


def labelled(reviews):
    result = []
    for review in reviews:
        chart = review.anchor
        m = chart.market
        point = Point(m.product, m.contract, m.frequency, chart.side, m.trading_day, m.bar_end, m.confirmed_at,
                      m.source, m.height, m.close)
        require(chart.geometry in GEOMETRIES and review.known_by.utcoffset() is not None
                and point.known <= review.known_by, 'LABEL')
        result.append(Label(chart.identity, point, chart.geometry, review.known_by))
    require(len({a.identity for a in result}) == len({a.point.key for a in result}) == len(result), 'LABEL_IDENTITY')
    return tuple(result)


def eligible(target, donor, mode):
    if (target.group!=donor.group or target.group[-1]==0 or target.day==donor.day
            or target.source==donor.source or target.key==donor.key):
        return False
    if mode == distance.BOTH and target.month==donor.month:
        return False
    if mode in (distance.EARLY, distance.BOTH, distance.LIVE):
        return donor.day < target.day and donor.known < target.at
    return True


def supports(target, donor, geometry):
    lower = target.coordinates if geometry=='NEAR' else donor.coordinates
    upper = donor.coordinates if geometry=='NEAR' else target.coordinates
    return lower[0]<=upper[0] and lower[1]<=upper[1]


def verdict(near, far):
    if near and far:
        return 'CONFLICT'
    return 'NEAR' if near else 'FAR' if far else 'UNPROVEN'


def classify(target, library, *, mode=distance.DAY, as_of):
    require(mode in MODES and as_of.utcoffset() is not None, 'AVAILABILITY_MODE')
    cutoff = min(as_of, target.known) if mode == distance.LIVE else as_of
    evidence = defaultdict(list)
    available = 0
    for label in library:
        visible = label.received < cutoff if mode == distance.LIVE else label.received <= cutoff
        if not visible:
            continue
        if eligible(target, label.point, mode):
            available += 1
            if supports(target, label.point, label.geometry):
                evidence[label.geometry].append(label.identity)
    near, far = (tuple(sorted(evidence[name])) for name in GEOMETRIES)
    return dict(geometry=verdict(near,far), near=near, far=far, eligible=available)


def point_view(point):
    h, relative = point.coordinates
    return dict(contract=point.contract,frequency=point.frequency,day=point.day,at=point.at,known=point.known,
                source=point.source,side=point.side,height=point.height,close=point.close,points=str(h),
                relative=str(relative))


def implications(candidate, assessments, already_answered):
    """Count direct A24 proofs under either possible label without creating one."""
    rows = {name: dict(new=[], conflicts=[], known_answer_checks=[]) for name in GEOMETRIES}
    for target, finding in assessments:
        if not eligible(target, candidate, distance.DAY):
            continue
        existing = finding['geometry']
        for name, row in rows.items():
            if not supports(target, candidate, name):
                continue
            if existing in GEOMETRIES and existing != name:
                row['conflicts'].append(target.source)
            elif existing == 'UNPROVEN':
                key = 'known_answer_checks' if target.key in already_answered else 'new'
                row[key].append(target.source)
    branches = {name: dict({key:tuple(sorted(items)) for key,items in value.items()},
                            gained=len(value['new']), induced_conflicts=len(value['conflicts']))
                for name,value in rows.items()}
    sizes = sorted(x['gained'] for x in branches.values())
    return dict(branches=branches, worst=sizes[0], best=sizes[1], worst_including_answer=1+sizes[0])


def choose(group, library_keys):
    unresolved = [target for target,finding in group
                  if finding['geometry']=='UNPROVEN' and target.key not in library_keys and target.group[-1]]
    effects = [(candidate, implications(candidate, group, library_keys)) for candidate in unresolved]
    if not effects:
        return dict(n=0, maximin=None, nearest=None)
    optimal = min(effects, key=lambda c:(-c[1]['worst'], -c[1]['best'], c[0].known, c[0].source))
    closest = min(effects, key=lambda c:(*c[0].coordinates,c[0].known,c[0].source))
    return dict(n=len(effects), maximin=dict(point=point_view(optimal[0]), **optimal[1]),
                nearest=dict(point=point_view(closest[0]), **closest[1]))


def incomparable_witness(points):
    """Find a largest pairwise incomparable set in a single two-coordinate group."""
    ordered = sorted(((p.coordinates,p.source) for p in points), key=lambda item: item)
    chains = []
    for i, ((_,relative), source) in enumerate(ordered):
        previous = (chains[j] for j in range(i) if ordered[j][0][1] > relative)
        chains.append((*max(previous,key=len,default=()),source))
    return max(chains,key=len,default=())


def identifiability(records, labels, known_keys):
    """Separate strict A24 exclusions from ambiguity under any monotone extension."""
    require(not any(supports(n.point,f.point,'FAR') for n in labels for f in labels
                    if n.geometry=='NEAR' and f.geometry=='FAR'), 'INCONSISTENT_ANCHORS')
    both, reasons = [], Counter()
    for point, finding in records:
        if point.key in known_keys or finding['geometry'] != 'UNPROVEN':
            continue
        support = {label.geometry for label in labels if supports(point,label.point,label.geometry)}
        if support:
            reasons[verdict('NEAR' in support,'FAR' in support)] += 1
        else:
            both.append(point)
    witness = incomparable_witness(both)
    return dict(both_labels_consistent=len(both), excluded_known_support=reasons,
                independent_answer_lower_bound=len(witness), incomparable_witness=witness)


def summarize(points, library, as_of):
    times = {m:[(p,classify(p,library,mode=m,as_of=as_of)) for p in points] for m in MODES}
    today = times[distance.DAY]
    require(all(f['eligible']==0 and f['geometry']=='UNPROVEN' for _,f in times[distance.LIVE]), 'ACTIVATION')
    groups = defaultdict(list)
    for point, finding in today:
        groups[point.group].append((point, finding))
    keys = {label.point.key for label in library}
    detail = {}
    for group, records in sorted(groups.items()):
        stats = Counter(f['geometry'] for _,f in records)
        single = Counter()
        for _, finding in records:
            evidence = (*finding['near'], *finding['far'])
            if finding['geometry'] in GEOMETRIES and len(evidence) == 1:
                single[evidence[0]] += 1
        known = [point for point,f in records if point.key in keys and f['geometry']=='UNPROVEN']
        detail[(group[2],group[3])] = dict(total=len(records), geometry=stats, sole_anchor=single,
                known_answer_but_indirect_unproven=len(known),
                possible_queries=choose(records,keys),
                identifiability=identifiability(records,[label for label in library if label.point.group==group],keys),
                supported_by_no_eligible_anchors=sum(f['eligible']==0 for _,f in records))
    return dict(
        clock=as_of, outcomes={mode:Counter(x['geometry'] for _,x in values) for mode,values in times.items()},
        groups=[dict(side=key[0], axis=key[1], **value) for key,value in detail.items()],
        points=[dict(point=point_view(p), known_direct=p.key in keys,
                     verdicts={mode:vals[i][1] for mode,vals in times.items()}) for i,p in enumerate(points)],
    )


def study(prepared=None):
    check_plan()
    parent = prepared if prepared is not None else admission.chain.h.prepare(market_only=True)
    rows = admission.build(parent)
    evidence = admission.summary(rows)
    points = [point_from_row(row) for row in rows.values() if row['gap']=='D3']
    require(len(rows)==1379 and len(points)==len({p.key for p in points})==518 and
            len(points)==len({p.source for p in points}), 'MARKET_SCOPE')
    reviews = distance.load_library(admission.LIBRARY)
    require(len(reviews)==30, 'REVIEW_SCOPE')
    library = labelled(reviews)
    as_of = max(label.received for label in library)
    result = summarize(points,library,as_of)
    return dict(protocol=PLAN, policy=POLICY, library=admission.LIBRARY, market=evidence['evidence'],
                points_sha256=payload_hash(result['points']), **result)


if __name__ == '__main__':
    print(json.dumps(_wire(study()),ensure_ascii=False,sort_keys=True))
