"""Retrospective support bounds on the fixed 56 answered cohort."""
from collections import Counter
from dataclasses import asdict, dataclass
from datetime import date, datetime, time
from decimal import Decimal
from fractions import Fraction
from hashlib import sha256
from itertools import combinations
from zoneinfo import ZoneInfo

from app.market_data.catalog import CatalogError
from app.market_data.research_inputs import payload_hash
from guiyi_quant.subing_original_risk31 import RangeDecision, qualify_entry
from scripts.research import subing_adaptive_actions54 as actions
from scripts.research import subing_adaptive_quartile56 as q56
from scripts.research import subing_adaptive_transfer52 as transfer
from scripts.research import subing_adaptive_universe47 as universe
from scripts.research import subing_adaptive_view53 as view
from scripts.research import subing_original_owner30, subing_original_owner31

PLAN = 'be20e8263dccd24687100c40d088e735f3f305bb0908dc159de24b6b27b854c0'
POLICY = 'subing_adaptive57_answered_q75_monotone_bounds_v1'
SOURCE_56 = 'c98c6ac20936a828c772cc0c8e0e4b24f247e2513888af5206c2efb91727413c'
OUTPUT = actions.OUTPUT.parent.parent / 'subing-adaptive-57/bounds'
MODES = ('same_month_prior', 'retired_month_prior', 'same_month_leave_one', 'pooled_leave_one', 'received_prior')
LOCAL = ZoneInfo('Asia/Shanghai')


def _require(valid, reason):
    if not valid:
        raise ValueError('BOUNDS57_' + reason)


@dataclass(frozen=True)
class Anchor:
    key: tuple
    ids: tuple
    group: tuple
    at: datetime
    known_at: datetime
    ratio: Fraction
    label: str
    recorded_at: datetime | None
    answer_clock: str
    answer_source: str | None

    @property
    def contract(self):
        return self.key[1]


def bounds(ratio, anchors):
    """Only cast class votes actually supported by an observed labelled bound."""
    near = [p for p in anchors if p.label == 'NEAR']
    far = [p for p in anchors if p.label == 'FAR']
    high = max((p.ratio for p in near), default=None)
    low = min((p.ratio for p in far), default=None)
    near_voters = [p for p in near if ratio <= p.ratio]
    far_voters = [p for p in far if ratio >= p.ratio]
    if near_voters and far_voters:
        verdict, reason = 'UNPROVEN', 'CONFLICTING_VOTES'
    elif near_voters:
        verdict, reason = 'NEAR', 'NEAR_BOUND_SUPPORT'
    elif far_voters:
        verdict, reason = 'FAR', 'FAR_BOUND_SUPPORT'
    else:
        verdict, reason = 'UNPROVEN', 'NO_REACHING_BOUND' if anchors else 'NO_ELIGIBLE_ANCHOR'
    return dict(verdict=verdict, reason=reason, near_bound=str(high) if high is not None else None,
                far_bound=str(low) if low is not None else None, near_count=len(near), far_count=len(far),
                overlap=high is not None and low is not None and high >= low,
                near_voters=[p.ids for p in near_voters], far_voters=[p.ids for p in far_voters])


def _markets(keys):
    contracts = sorted({(key[0], key[1]) for key in keys})
    rows = {}
    with universe.local_market() as market:
        for product, contract in contracts:
            try:
                fact = market.catalog.contract_fact(product, contract)
            except CatalogError:
                rows[contract] = dict(symbol=product, contract=contract, status='EXPIRY_UNPROVEN')
                continue
            _require((fact.symbol, fact.contract, fact.provider) == (product, contract, 'rqdata'), 'CATALOG')
            rows[contract] = dict(asdict(fact), status='CATALOG_CONFIRMED')
    return rows


def _expiry(markets, row):
    item = markets[row.contract]
    if item['status'] != 'CATALOG_CONFIRMED':
        return None
    _require((item['symbol'], item['contract'], item['provider']) == (row.key[0], row.contract, 'rqdata'), 'LIFECYCLE_BINDING')
    listed, expired = (date.fromisoformat(str(item[k])) for k in ('listed_date', 'expired_date'))
    _require(listed <= date.fromisoformat(row.key[3]) < expired, 'TARGET_LIFECYCLE')
    return datetime.combine(expired, time.min, LOCAL)


def _clock_receipts():
    evidence = {}
    for cases, record in ((('A28', 'A29', 'A30', 'A31'), subing_original_owner30),
                          (('A33', 'A34'), subing_original_owner31)):
        for case in cases:
            evidence[case] = (record.RECORDED, 'CALIBRATION_RECEIPT_CLOCK', record.RULE_SHA)
    short = actions.archive._read(*actions.archive.SOURCES[39])
    for case, row in short['items'].items():
        _require(row['answers']['near']['status'] == 'SCORED', 'SHORT_RECEIPT')
        evidence[case] = (transfer._at(short['recorded_at']), short['receipt_clock'], short['source_sha256'])
    return evidence


def _anchors(frozen):
    recorded = _clock_receipts()
    points = []
    for row in frozen['cases']:
        key, ids, height = tuple(row['key']), tuple(row['case_ids']), Decimal(row['view']['height'])
        label = row['human']
        _require(row['view']['ratio'] is not None and height.is_finite() and label in ('NEAR', 'FAR'), 'ANSWERED_RATIO')
        clocks = {recorded[k] for k in ids if k in recorded}
        clock, status, source = next(iter(clocks)) if len(clocks) == 1 else (None, 'ANSWER_RECEIPT_UNPROVEN', None)
        at, known = transfer._at(key[-2]), transfer._at(row['view']['known_at'])
        _require(at <= known and (clock is None or at < clock), 'TARGET_CLOCK')
        group = key[0], key[2], key[-1], 'POS' if height > 0 else 'NEG' if height < 0 else 'ZERO'
        points.append(Anchor(key, ids, group, at, known, Fraction(row['view']['ratio']), label, clock, status, source))
    _require(len({r.key for r in points}) == len(points) == 54 and
             all(r.key[3] <= transfer.SCOPE_END for r in points), 'COHORT')
    return points


def _eligible(target, candidates, expiries):
    same, retired, same_leave, pooled_leave = [], [], [], []
    for point in candidates:
        if point.key == target.key or point.group != target.group:
            continue
        pooled_leave.append(point)
        if point.contract == target.contract:
            same_leave.append(point)
            if point.known_at < target.at:
                same.append(point)
        elif (point.known_at < target.at and expiries[point.key] is not None and expiries[point.key] < target.at):
            retired.append(point)
    received = [p for p in (*same, *retired) if p.recorded_at is not None and p.recorded_at < target.at]
    return dict(zip(MODES, (same, retired, same_leave, pooled_leave, received), strict=True))


def _diagnosis(target, anchors):
    result = bounds(target.ratio, anchors)
    result.update(anchors=[dict(ids=p.ids, key=p.key, label=p.label, ratio=str(p.ratio),
                                market_known_at=p.known_at, recorded_at=p.recorded_at, answer_clock=p.answer_clock,
                                answer_source=p.answer_source) for p in anchors],
                  answer_timing=dict(Counter('LATE' if p.recorded_at >= target.at else 'BEFORE_TARGET'
                                             for p in anchors if p.recorded_at is not None)),
                  unknown_answer_clock=sum(p.recorded_at is None for p in anchors),
                  future_market_anchors=sum(p.known_at >= target.at for p in anchors))
    return result


def _pairs(points):
    witnesses, count = [], Counter()
    for a, b in combinations(points, 2):
        if a.group != b.group or a.label == b.label:
            continue
        near, far = (a, b) if a.label == 'NEAR' else (b, a)
        scope = 'SAME_CONTRACT' if near.contract == far.contract else 'CROSS_CONTRACT'
        order = 'ORDERED' if near.ratio < far.ratio else 'REVERSED' if near.ratio > far.ratio else 'TIED'
        count[scope + '/' + order] += 1
        if order != 'ORDERED':
            witnesses.append(dict(scope=scope, order=order, near=near.ids, far=far.ids,
                                  near_ratio=str(near.ratio), far_ratio=str(far.ratio)))
    return dict(counts=count, witnesses=witnesses)


def _action(old, verdict, side):
    if old['reason'] != old['geometry_reason']:
        return dict(action=old['action'], first=old['first'], range_reason=old['range_reason'])
    before = {'NEAR': 'OPEN_' + side, 'FAR': 'DO_NOT_OPEN', 'UNPROVEN': 'WAIT_EVIDENCE'}[verdict]
    action = qualify_entry(before, RangeDecision(old['range_reason']))
    first = {'FAR': 'GEOMETRY_FAR', 'UNPROVEN': 'GEOMETRY_UNPROVEN'}.get(verdict)
    if first is None:
        first = 'OPENING_RANGE' if action == 'WAIT_OPENING_RANGE' else 'ALL_TECHNICAL_GATES_PASS'
    return dict(action=action, first=first, range_reason=old['range_reason'])


def _projections(frozen, by_key, modes):
    actions_by_case = []
    for item in frozen['cases']:
        if item['status'] != 'BOUND' or not actions.action_class(item['human']['original']):
            continue
        key = tuple(item['key'])
        current = by_key[key]
        human = item['human']
        decisions = {}
        for mode in modes:
            verdict = current['modes'][mode]['verdict']
            result = _action(item['technical']['half'], verdict, key[-1])
            predicted = actions.action_class(result['action'])
            decisions[mode] = dict(result, verdict=verdict, score={
                label: 'MATCH' if actions.action_class(human[label]) == predicted else 'DISAGREE'
                for label in ('original', 'revised')})
        actions_by_case.append(dict(key=key, ids=current['case_ids'], volume=item['volume'], human=human, modes=decisions))
    _require(len(actions_by_case) == 14, 'ACTUAL_ACTIONS')
    return actions_by_case


def report(markets=None):
    doc = (view.ROOT / 'docs/research/subing-adaptive-bounds57.md').read_bytes()
    _require(sha256(doc.split('\n## 结果\n'.encode(), 1)[0]).hexdigest() == PLAN, 'PROTOCOL')
    q = actions.archive._read(f'output/subing-adaptive-56/quartile/{SOURCE_56}.json', SOURCE_56)
    old = actions.archive._read(f'output/subing-adaptive-54/actions/{q56.SOURCE_54}.json', q56.SOURCE_54)
    points = _anchors(q)
    markets = markets if markets is not None else _markets([p.key for p in points])
    _require(set(markets) == {p.contract for p in points}, 'MARKET_SCOPE')
    expiries = {p.key: _expiry(markets, p) for p in points}
    pairs = _pairs(points)
    _require(dict(pairs['counts']) == q['opposites']['ratio_order'], '56_ORDER_PARITY')
    cases, scores = {}, {mode: Counter() for mode in MODES}
    for target in points:
        modes = {}
        for mode, eligible in _eligible(target, points, expiries).items():
            diagnostic = _diagnosis(target, eligible)
            scores[mode][actions.archive._grade(target.label, diagnostic['verdict'])] += 1
            modes[mode] = diagnostic
        cases[target.key] = dict(key=target.key, case_ids=target.ids, human=target.label, ratio=str(target.ratio),
                                 recorded_at=target.recorded_at, answer_clock=target.answer_clock, modes=modes)
    projections = _projections(old, cases, MODES)
    for mode in MODES:
        _require(not any(row['modes'][mode]['future_market_anchors'] for row in cases.values()) or
                 mode in ('same_month_leave_one', 'pooled_leave_one'), 'STRICT_PRIOR')
    volume = {mode: view._volume_lanes([dict(row, view=row['modes'][mode]) for row in cases.values()])
              for mode in MODES}
    technical_scores = {mode: {label: Counter(r['modes'][mode]['score'][label] for r in projections)
                               for label in ('original', 'revised')} for mode in MODES}
    return dict(protocol=PLAN, policy=POLICY, scope='RETROSPECTIVE_ANSWERED_DIAGNOSTIC', independent_score=None,
                source_56=SOURCE_56, source_54=q56.SOURCE_54, lifecycle=markets, lifecycle_sha256=payload_hash(markets),
                pairs=pairs, scores=scores, cases=list(cases.values()), real_volume=projections,
                real_volume_scores=technical_scores, historical_volume=volume)


def study(output=OUTPUT, *, markets=None):
    return actions.W.base.entry.store(output, report(markets))


if __name__ == '__main__':
    print(study())
