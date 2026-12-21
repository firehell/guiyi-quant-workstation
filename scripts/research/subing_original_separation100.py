"""Monotone separation and physical-contract holdout of the fixed geometry charts."""

from collections import Counter, defaultdict
from dataclasses import dataclass
from fractions import Fraction
from hashlib import sha256
from itertools import product

from app.market_data.research_inputs import _wire
from scripts.research import subing_adaptive_bracket74 as bracket
from scripts.research import subing_original_anchors86 as approved
from scripts.research import subing_original_misses99 as misses


vote, io, ROOT = misses.vote, misses.io, misses.ROOT
OUTPUT = ROOT/'output/subing-original-100/separation'
PLAN = '756d509ab5a994b5b327ec8edf6858757495c17cbd3e0f4620a45c2b06132bd2'
CALIBRATION = '5b568d1e66b7e9bcd9017014515aacc3784095de530b0012b6a098aa1d340096'
MARKET74 = 'cb9b74d9961b8470ece8f6d272e24749092e1dc77e4f9ce5c02fbc24b32d7937'
REGRESSION74 = '7355c2b00abbf225af3356d96ce6a32d91ae112918cb5cc7b31f545e04c1c6f0'
MODEL = {'rank59': (0,), 'rank59_common': (0,), 'joint': (0, 1, 2)}
CLASSES = ('NEAR', 'FAR')


def check(ok, reason):
    if not ok:
        raise ValueError('SEPARATION100_' + reason)


def protocol():
    raw = (ROOT/'docs/research/subing-original-separation100.md').read_bytes()
    check(sha256(raw.partition('\n## 结果\n'.encode())[0]).hexdigest() == PLAN, 'PLAN')


def _far_rank(row):
    n, k = row['count'], row['smaller']
    check(0 <= k <= n, 'SIGNED_COUNT')
    return 1-misses._tail(n,k) if n >= 20 and Fraction(row['height']) else None


def market():
    old = io.read(vote.OUTPUT/'cases', misses.CASES98)
    ref = io.read(bracket.OUTPUT/'market', MARKET74)
    audit = _wire(vote.cases())
    check(old['rows'] == audit and old['protocol'] == vote.PLAN and ref['protocol'] == bracket.PLAN,
          'MARKET_PREFIX_PARITY')
    rms, signed = vote._input_pair()
    projections = [{tuple(r['key']):r for r in p} for p in (ref['rows'], rms['cases'], signed['cases'])]
    keys = {tuple(r['key']) for r in audit}
    check(len(keys) == len(audit) == 54 and all(set(p) == keys for p in projections), 'FULL_SCOPE')
    check(len({(r['key'][0], r['key'][2], r['source']) for r in audit}) == 54, 'SOURCE_DUPLICATE')
    result = []
    for row in audit:
        key = tuple(row['key'])
        ref59, ref92, ref96 = (p[key] for p in projections)
        a, b, c = ref59, ref92['decision'], ref96['decision']
        h = Fraction(row['height'])
        check(a['market'] == ref92['market'] == ref96['market'] == row['market']
              and a['source'] == ref92['source'] == ref96['source'] == row['source']
              and Fraction(a['height']) == Fraction(b['height']) == Fraction(c['height']) == h
              and vote.at(a['known_at']) == vote.at(c['known_at']) == vote.at(row['confirmed_at'])
              and row['day'] <= '2026-03-31' and a['sign'] == (h>0)-(h<0), 'PHYSICAL_IDENTITY')
        scale = Fraction(a['scale']) if a['scale'] else None
        ratio = abs(h)/scale if scale else None
        check(ratio == (Fraction(a['rank59_ratio']) if a['rank59_ratio'] is not None else None)
              and (a['last_reference'] is None or vote.at(a['last_reference']) < vote.at(row['at'])),
              'MEDIAN_SCALE')
        metrics = (ratio, h*h/Fraction(b['variance']) if 'variance' in b else None, _far_rank(c))
        result.append(dict(key=key, source=row['source'], market=row['market'], confirmed_at=row['confirmed_at'],
                           axis=a['sign'], height=row['height'], coordinates=[str(x) if x is not None else None
                                                                           for x in metrics],
                           evidence=dict(rank59=a, rms92=b, rank96=c)))
    return result


@dataclass(frozen=True, slots=True)
class Point:
    key: tuple
    ids: tuple
    axis: int
    source: str
    coordinates: tuple
    human: str
    approved: bool

    @property
    def group(self):
        return self.key[0], self.key[2], self.key[-1], self.axis

    @property
    def contract(self):
        return self.key[1]


def coord(p, model):
    if model == 'rank59_common' and None in p.coordinates:
        return None
    values = tuple(p.coordinates[i] for i in MODEL[model])
    return None if None in values else values


def le(left, right):
    return all(x <= y for x, y in zip(left, right, strict=True))


def conflicts(classes):
    return [(near, far) for (near, x), (far, y) in product(classes['NEAR'], classes['FAR']) if le(y, x)]


def split(points, model):
    classes = {label:[] for label in CLASSES}
    for p in points:
        if (value := coord(p,model)) is not None:
            classes[p.human].append((p,value))
    return classes


def _witness(p, value):
    return dict(case_ids=p.ids, contract=p.contract, source=p.source, coordinates=list(map(str,value)))


def _pairs(pairs):
    return [dict(near=n.ids, far=f.ids, near_contract=n.contract, far_contract=f.contract)
            for n,f in pairs]


def holdout(target, candidates, model):
    donors = [p for p in candidates if p.approved and p.group == target.group and p.contract != target.contract]
    check(all(p.key != target.key and p.source != target.source for p in donors), 'HOLDOUT_LEAK')
    classes = split(donors, model)
    available = Counter(p.human for p in donors)
    support = tuple(label for label in CLASSES if classes[label])
    x = coord(target, model)
    pairs = conflicts(classes)
    bounds = {label:[] for label in CLASSES}
    comparable = {label:[] for label in CLASSES}
    for label, options in classes.items():
        for point, value in options:
            if x is not None and (le(x,value) or le(value,x)):
                witness = _witness(point,value)
                comparable[label].append(witness)
                same_side = le(x,value) if label == 'NEAR' else le(value,x)
                if same_side:
                    bounds[label].append(witness)
    forced = tuple(label for label in CLASSES if bounds[label])
    verdict = 'UNPROVEN'
    if x is None:
        reason = 'TARGET_SCALE_MISSING'
    elif pairs:
        reason = 'DONOR_CONFLICT'
    elif not support:
        reason = 'NO_SCALED_DONORS'
    elif len(support) == 1:
        reason = 'MISSING_' + next(label for label in CLASSES if label not in support)
    elif not forced:
        reason = 'BETWEEN_OR_INCOMPARABLE'
    else:
        verdict, = forced
        reason = 'ALL_MONOTONE_LABELINGS_AGREE'
    if model != 'joint':
        result = bracket.bracket(x[0] if x is not None else None,
                                 [(v[0], p.ids) for p,v in classes['NEAR']],
                                 [(v[0], p.ids) for p,v in classes['FAR']])
        check(verdict == result['verdict'], 'BRACKET74_PARITY')
    return dict(verdict=verdict, reason=reason, label_support=support, label_totals=available,
                comparable=comparable, forcing=bounds, conflicts=_pairs(pairs),
                donors={label:[_witness(p,v) for p,v in options] for label, options in classes.items()},
                missing_scale=[p.ids for p in donors if coord(p,model) is None])


def constraints(points, model):
    classes = split(points, model)
    pairs = conflicts(classes)
    both = [(n,f) for (n,_), (f,_) in product(classes['NEAR'], classes['FAR'])]
    return dict(total=len(points), scaled={label:len(x) for label,x in classes.items()},
                compared=len(both), compared_cross_month=sum(a.contract != b.contract for a,b in both),
                conflicts=_pairs(pairs), conflicts_cross_month=sum(a.contract != b.contract for a,b in pairs))


def summarize(rows, model):
    outcomes = Counter((r['human'],r['models'][model]['verdict']) for r in rows)
    support = Counter('/'.join(r['models'][model]['label_support']) or 'NONE' for r in rows)
    statuses = Counter(r['models'][model]['reason'] for r in rows)
    return dict(total=len(rows), paired=[(*k,n) for k,n in sorted(outcomes.items())],
                correct=sum(n for (h,v),n in outcomes.items() if h == v),
                wrong=sum(n for (h,v),n in outcomes.items() if v in CLASSES and h != v),
                unproven=sum(n for (_,v),n in outcomes.items() if v == 'UNPROVEN'),
                support=support, reason=statuses)


def review(seal):
    bank = io.read(io.bounds57.OUTPUT, io.ANSWER57)
    labels = {tuple(r['key']):r for r in bank['cases']}
    keys = {tuple(r['key']) for r in seal['rows']}
    check((seal['protocol'],seal['source']) == (PLAN,misses.CASES98)
          and len(keys) == len(seal['rows']) == 54 and keys == labels.keys(), 'SEALED_CASES')
    anchors = io.read(approved.OUTPUT, CALIBRATION)
    choices = {a['case']:a for a in anchors['rows']}
    check(anchors['policy'] == approved.POLICY and set(choices) == approved.APPROVED
          and bank['protocol'] == io.bounds57.PLAN and len(labels) == 54, 'ANSWER_ROLES')
    points = []
    for r in seal['rows']:
        key = tuple(r['key'])
        answer = labels[key]
        ids = tuple(answer['case_ids'])
        supported = [choices[i] for i in ids if i in choices]
        for item in supported:
            b = item['market']
            check((b['product'], b['contract'], b['frequency'], b['trading_day'], item['side']) == key[:4]+(key[-1],)
                  and vote.at(b['bar_end']) == vote.at(key[4]) and b['source'] == r['source']
                  and item['geometry'] == answer['human'], 'APPROVED_SOURCE')
        check(answer['human'] in CLASSES and len(supported) <= 1, 'LABEL')
        points.append(Point(key,ids,r['axis'],r['source'],tuple(Fraction(v) if v is not None else None
                                                              for v in r['coordinates']),answer['human'], bool(supported)))
    check(len(points) == 54 and sum(p.approved for p in points) == 30, 'PANEL_SIZE')
    groups = defaultdict(list)
    rows = []
    for target in points:
        groups[target.group].append(target)
        rows.append(dict(key=target.key, case_ids=target.ids, group=target.group, human=target.human,
                         approved=target.approved, source=target.source,
                         models={m:holdout(target,points,m) for m in MODEL}))
    group_reports = [dict(group=group, models={m:{'all':constraints(p,m),
                                                 'approved':constraints([x for x in p if x.approved],m)}
                                              for m in MODEL}) for group,p in sorted(groups.items())]
    partitions = dict(all=rows, approved=[r for r in rows if r['approved']],
                      external=[r for r in rows if not r['approved']],
                      jm15=[r for r in rows if (r['key'][0],r['key'][2]) == ('jm','15m')])
    check(len(partitions['jm15']) == 27, 'JM15_SIZE')
    earlier = io.read(bracket.OUTPUT, REGRESSION74)
    check(earlier['protocol'] == bracket.PLAN and earlier['market'] == MARKET74, 'PRIOR_PROTOCOL')
    return dict(rows=rows, constraints=group_reports, approved_library=CALIBRATION,
                earlier_all_label_diagnostic=earlier['cohorts']['all']['leave_month']['rank59_ratio'],
                cohorts={key:{m:summarize(r,m) for m in MODEL} for key,r in partitions.items()})


def study(output=OUTPUT):
    protocol()
    pin = io.store(output/'market',dict(protocol=PLAN,source=misses.CASES98, rows=market())).stem
    result = review(io.read(output/'market',pin))
    return io.store(output,dict(protocol=PLAN,market=pin,**result)).stem


if __name__ == '__main__':
    print(study())
