"""Exact retrospective A24 coverage shapes on the frozen JM15 D3-only set."""

from collections import Counter
from dataclasses import dataclass
from fractions import Fraction
from itertools import pairwise
import json

from scripts.research import subing_original_distance86 as distance
from scripts.research import subing_original_transfer95 as transfer


TRANSFER = '84559ac276d59e26024077fa801f37615e8f835b77fa0fff17fa66f5399f80b5'
GROUPS = ('LONG_POS', 'LONG_NEG', 'SHORT_POS', 'SHORT_NEG')
LABELS = ('NEAR', 'FAR')


def check(condition, reason):
    if not condition:
        raise ValueError(f'COVERAGE96_{reason}')


def physical(contract):
    return contract.partition('.')[0]


@dataclass(frozen=True)
class Anchor:
    identity: str
    contract: str
    day: str
    source: str
    label: str
    height: Fraction
    close: Fraction

    @property
    def ratio(self):
        return self.height / self.close


def _split_group(side, height):
    check(side in ('LONG', 'SHORT') and height, 'GROUP')
    return side + ('_POS' if height > 0 else '_NEG')


def catalog(library):
    grouped = {name: [] for name in GROUPS}
    for review in library:
        a, m = review.anchor, review.anchor.market
        if (m.product, m.frequency) == ('jm', '15m'):
            group = _split_group(a.side, m.height)
            grouped[group].append(Anchor(a.identity, physical(m.contract), str(m.trading_day), m.source,
                                         a.geometry, abs(Fraction(m.height)), Fraction(m.close)))
    return grouped


def _winner(anchors, price, label):
    choose = min if label == 'NEAR' else max
    values = [(choose(a.height, price * a.ratio), a) for a in anchors if a.label == label]
    if not values:
        return None, ()
    value = (max if label == 'NEAR' else min)(v for v, _ in values)
    return value, tuple(a for v, a in values if v == value)


def envelope(anchors, label):
    """Intervals with fixed exact coefficients. Evaluate ties directly at a knot."""
    check(label in LABELS, 'LABEL')
    sources = [a for a in anchors if a.label == label]
    if not sources:
        return []
    cuts = [Fraction(0), *sorted({a.height/b.ratio for a in sources for b in sources}), None]
    intervals = []
    for low, high in pairwise(cuts):
        mid = (low+high)/2 if high is not None else low+1
        _, winners = _winner(sources, mid, label)
        formulas = set()
        for a in winners:
            ray = mid < a.close if label == 'NEAR' else mid > a.close
            formulas.add((Fraction(0), a.ratio) if ray else (a.height, Fraction(0)))
        check(len(formulas) == 1, 'ENVELOPE_FORMULA_TIE')
        intercept, slope = formulas.pop()
        proof = dict(intercept=str(intercept), slope=str(slope), examples=sorted(a.identity for a in winners))
        if intervals and all(intervals[-1][k] == value for k, value in proof.items()):
            intervals[-1]['until'] = str(high) if high is not None else None
        else:
            intervals.append(dict(start=str(low), until=str(high) if high is not None else None, **proof))
    return intervals


def _comparison(heights, ratios):
    dh = (heights[0] > heights[1]) - (heights[0] < heights[1])
    dr = (ratios[0] > ratios[1]) - (ratios[0] < ratios[1])
    if dh * dr < 0:
        return 'INCOMPARABLE'
    return 'EQUAL' if dh == dr == 0 else 'CLOSER' if dh + dr < 0 else 'FARTHER'


def diagnose(height, close, anchors):
    """Return evidence bounds only, for one target and its already selected anchors."""
    check(height >= 0 and close > 0, 'TARGET_COORDINATES')
    p = height / close
    offered, supports, limits, relations = {}, {}, {}, {}
    for label in LABELS:
        group = [a for a in anchors if a.label == label]
        offered[label] = len(group)
        value, names = _winner(group, close, label)
        limits[label] = dict(height=str(value) if value is not None else None, examples=[a.identity for a in names])
        relations[label] = {a.identity: _comparison((height, a.height), (p, a.ratio)) for a in group}
        permitted = {'CLOSER', 'EQUAL'} if label == 'NEAR' else {'FARTHER', 'EQUAL'}
        supports[label] = sorted(a.identity for a in group if relations[label][a.identity] in permitted)
    choices = [label for label in LABELS if supports[label]]
    verdict = choices[0] if len(choices) == 1 else 'CONFLICT' if choices else 'UNPROVEN'
    lower_seen = 'FARTHER' in relations['NEAR'].values()
    upper_seen = 'CLOSER' in relations['FAR'].values()
    crossed = any('INCOMPARABLE' in values.values() for values in relations.values())
    if choices:
        reason = verdict
    elif not any(offered.values()):
        reason = 'NO_GROUP_EXAMPLE'
    elif lower_seen and upper_seen:
        reason = 'BRACKETED_UNCLASSIFIED'
    elif crossed:
        reason = 'INCOMPARABLE_UNCLASSIFIED'
    else:
        reason = 'UNPROVEN_OUTSIDE_SINGLE_SIDED_EVIDENCE'
    available_labels = [label for label in LABELS if offered[label]]
    return dict(verdict=verdict, reason=reason, labels=available_labels, offered=offered, support=supports,
                boundary=limits, relative=str(p), incomparable=crossed, anchor_relations=relations)


def _record(row, group_anchors):
    contract, side, _ = row['key']
    h, price = abs(Fraction(row['height'])), Fraction(row['close'])
    eligible = [a for a in group_anchors if a.day != row['day'] and a.source != row['source']]
    other = [a for a in eligible if a.contract != physical(contract)]
    comparison = {}
    for name, donors in ((distance.DAY, eligible), (distance.OTHER, other)):
        result = diagnose(h, price, donors)
        frozen = row['decisions'][name]
        check(result['verdict'] == frozen['geometry'] and result['verdict'] != 'CONFLICT', 'VERDICT_PARITY')
        for label in LABELS:
            key = label.lower()
            bound = result['boundary'][label]
            check((bound['height'], sorted(bound['examples']), result['support'][label]) ==
                  (frozen[key+'_bound'], frozen[key+'_by'], frozen[key]), 'SCALE_OR_DONOR_PARITY')
        comparison[name] = result
    return comparison


def _closest_gap(anchors, pieces):
    """With both sides present, the minimum separation is at a finite knot."""
    if not all(pieces.values()):
        return None
    # Include the right limit at zero. Beyond the last knot the near envelope is
    # horizontal and the far envelope has positive slope.
    knots = {Fraction(piece['start']) for label in LABELS for piece in pieces[label]}
    width, close = min((_winner(anchors, p, 'FAR')[0] - _winner(anchors, p, 'NEAR')[0], p) for p in knots)
    return dict(close=str(close), height_gap=str(width))


def _summarize(anchors, rows):
    pieces = {label: envelope(anchors, label) for label in LABELS}
    return dict(n=len(rows), library={a.identity: dict(geometry=a.label, contract=a.contract, day=a.day,
                    points=str(a.height), close=str(a.close), ratio=str(a.ratio), source=a.source) for a in anchors},
                pieces=pieces, closest_two_sided_gap=_closest_gap(anchors, pieces),
                modes={mode: dict(geometry=Counter(r[mode]['verdict'] for r in rows),
                                  unresolved=Counter(r[mode]['reason'] for r in rows if r[mode]['verdict']=='UNPROVEN'),
                                  available_sides=Counter(
                                      '+'.join(r[mode]['labels']) or 'NONE' for r in rows),
                                  incomparable=sum(r[mode]['incomparable'] for r in rows if
                                                   r[mode]['verdict']=='UNPROVEN'))
                       for mode in (distance.DAY, distance.OTHER)},
                lost_with_own_month=Counter(r[distance.DAY]['verdict'] for r in rows if
                    r[distance.DAY]['verdict'] in LABELS and r[distance.OTHER]['verdict']=='UNPROVEN'),
                lost_requiring_earlier_other_month=Counter(r[distance.OTHER]['verdict'] for r in rows if
                    r[distance.OTHER]['verdict'] in LABELS and r['earlier_other_month']=='UNPROVEN'))


def study():
    receipt = distance.read(distance.OUTPUT, distance.RESULT)
    panel = distance.read(distance.OUTPUT/'diagnostic', receipt['diagnostic'])
    frozen = distance.read(transfer.OUTPUT, TRANSFER)
    check((receipt['protocol'], panel['protocol'], frozen['protocol'], frozen['archive'], panel['historical']) ==
          (distance.PLAN, distance.PLAN, transfer.PLAN, distance.RESULT, receipt['historical'])
          and receipt['library']==panel['library']==frozen['library']==distance.LIBRARY, 'INPUT_PIN')
    library = distance.load_library(distance.LIBRARY)
    groups = catalog(library)
    check(len(library)==30 and sum(len(x) for x in groups.values())==23, 'LIBRARY_COUNTS')
    targets = {tuple(row['anchor']):row for row in frozen['rows'] if row['stage']=='D3_ONLY'}
    check(len(targets)==518, 'D3_COHORT')
    kept = []
    for row in panel['rows']:
        peer = targets.pop(tuple(row['key']), None)
        if peer is None:
            continue
        group = _split_group(row['key'][1], Fraction(row['height']))
        live = row['decisions'][distance.LIVE]
        check((peer['group'], peer['source']) == (group, row['source']) and live['geometry']=='UNPROVEN'
              and live['action']=='WAIT_EVIDENCE' and live['intent'] is None and not live['donors']
              and live['range_reason']=='P17_RANGE_EXIT_CONFIRMED' and row['day']<='2026-03-31'
              and all(distance.AT(live['known_at'])<a.known_by for a in library), 'POINT_IN_TIME')
        measures = _record(row, groups[group])
        check(measures[distance.OTHER]['verdict']==peer['diagnosis'][distance.OTHER]['geometry'],
              'TRANSFER_PARITY')
        kept.append(dict(key=row['key'],group=group,day=row['day'],source=row['source'],known_at=live['known_at'],
                         height=row['height'],close=row['close'],
                         earlier_other_month=peer['diagnosis'][distance.BOTH]['geometry'],**measures))
    check(not targets and len(kept)==518, 'TARGET_PARITY')
    return dict(evidence=dict(market=receipt['historical'], diagnostic=receipt['diagnostic'], transfer=TRANSFER,
                              library=distance.LIBRARY),
                calibration_active_at=min(a.known_by for a in library).isoformat(),
                groups={g:_summarize(groups[g],[row for row in kept if row['group']==g]) for g in GROUPS},
                rows=kept)


if __name__=='__main__':
    print(json.dumps(distance.wire(study()), ensure_ascii=False, sort_keys=True, indent=2))
