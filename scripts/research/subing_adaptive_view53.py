"""Fixed causal screen-scale proxy for the original D3 geometry question."""
from collections import Counter, defaultdict, deque
from datetime import datetime, timezone
from decimal import Decimal
from fractions import Fraction
from hashlib import sha256
from itertools import product

from app.market_data.research_inputs import _wire, payload_hash
from guiyi_quant.indicators.subing_macd import cross_point
from scripts.research import subing_adaptive_geometry48 as prior
from scripts.research import subing_adaptive_transfer52 as transfer
from scripts.research import subing_adaptive_universe47 as universe


ROOT = universe.ROOT
OUTPUT = universe.OUTPUT.parent.parent / 'subing-adaptive-53/view'
PLAN = '8aca1e724046d522e3ca0ebcb52b600f03852c0fad24ae66d534a849b318a1b2'
BASE = '5bcf110b5d487d8538160929d87ca99d2ff3acfc0ddeec8d600c632aab337550'
POLICY = 'subing_original53_fixed28_macd_screen_extent_v1'
VOLUME_SOURCE = ('output/subing-original-evidence-34/entry/report.json',
                 'd465810fc0b1c3cb6f23874faf4ba8db0d8d9ffbe2e7b150cc01b621fa7e83ae')
PRIMARY, WIDTHS = 28, (14, 28, 56)
D = Decimal
RESOLUTION = D('0.000001')


def _require(condition, key):
    if not condition:
        raise ValueError('VIEW53_' + key)


def _at(value):
    at = datetime.fromisoformat(value) if isinstance(value, str) else value
    _require(isinstance(at, datetime) and at.utcoffset() is not None, 'CLOCK')
    return at.astimezone(timezone.utc)


def check_plan():
    doc = (ROOT / 'docs/research/subing-adaptive-view53.md').read_bytes()
    protocol, marker, _ = doc.partition('\n## 结果\n'.encode())
    _require(marker and sha256(protocol).hexdigest() == PLAN, 'PROTOCOL')


def _unknown(width, reason, count=0):
    return dict(width=width, count=count, verdict='UNPROVEN', reason=reason, ratio=None, scale=None)


def _quality(row):
    return row.get('quality') == 'VERIFIED' and row.get('completed') is True and bool(row.get('source'))


def _lines(row):
    result = tuple(D(str(row[key])) if row.get(key) is not None else None for key in ('dif', 'dea'))
    return result if all(value is not None and value.is_finite() for value in result) else None


def _score(window, width, height, target):
    if len(window) != width:
        return _unknown(width, 'INSUFFICIENT_VIEW_BARS', len(window))
    if not all(_quality(row) and row.get('epoch') == target.get('epoch') and _lines(row) is not None for row in window):
        return _unknown(width, 'VIEW_GAP_OR_MACD_NOT_READY', len(window))
    points = [(value, row, line) for row in window for line, value in zip(('DIF', 'DEA'), _lines(row), strict=True)]
    extreme, location, line = max(points, key=lambda item: abs(item[0]))
    scale = abs(extreme)
    if not height:
        return _unknown(width, 'ZERO_TARGET_HEIGHT', width)
    if scale <= 0:
        return _unknown(width, 'ZERO_VIEW_EXTENT', width)
    ratio = Fraction(abs(height))/Fraction(scale)
    if ratio <= Fraction(1, 4):
        verdict, reason = 'NEAR', 'INNER_QUARTER_OF_SCREEN'
    elif ratio >= Fraction(1, 2):
        verdict, reason = 'FAR', 'AT_LEAST_HALF_OF_SCREEN'
    else:
        verdict, reason = 'UNPROVEN', 'BETWEEN_QUARTER_AND_HALF_OF_SCREEN'
    return dict(width=width, count=width, verdict=verdict, reason=reason, ratio=str(ratio), scale=str(scale),
                extreme=str(extreme), extreme_line=line, extreme_at=location['bar_end'], extreme_source=location['source'],
                window_first=window[0]['bar_end'], window_last=window[-1]['bar_end'],
                view_sha256=payload_hash([(row['bar_end'], row['confirmed_at'], row['source'], *_lines(row))
                                          for row in window]))


def evaluate_view(rows, *, target_at, as_of, expected_height=None, direction=None):
    """Classify one completed crossing from already available 47A-shaped physical bars."""
    at, now = _at(target_at), _at(as_of)
    prefix = deque(maxlen=max(WIDTHS))
    last = None
    for row in rows:
        end = _at(row['bar_end'])
        if end > at:
            break
        _require(last is None or last < end, 'ROW_ORDER')
        last = end
        prefix.append(row)
    target = prefix[-1] if last == at else None
    result = dict(policy=POLICY, at=at, known_at=_at(target['confirmed_at']) if target else None,
                  target_source=target.get('source') if target else None, height=None, direction=direction)
    reason = None
    if target is None or not _quality(target) or len(prefix) < 2:
        reason = 'TARGET_OR_PREVIOUS_BAR_UNPROVEN'
    elif not at <= result['known_at'] <= now:
        reason = 'TARGET_NOT_CONFIRMED'
    else:
        previous = prefix[-2]
        if (not _quality(previous) or previous.get('epoch') != target.get('epoch')
                or not _at(previous['bar_end']) <= _at(previous['confirmed_at']) < at
                or _lines(previous) is None or _lines(target) is None):
            reason = 'TARGET_OR_PREVIOUS_BAR_UNPROVEN'
        else:
            point = cross_point(tuple(map(float, _lines(previous))), *map(float, _lines(target)))
            actual = {'GOLDEN': 'LONG', 'DEATH': 'SHORT'}.get(point.cross)
            if actual is None or direction is not None and direction != actual:
                reason = 'TARGET_DIRECTION_MISMATCH'
            else:
                height = D(str(point.height))
                result.update(height=str(height), direction=actual)
                if expected_height is not None and height.quantize(RESOLUTION) != D(str(expected_height)).quantize(RESOLUTION):
                    reason = 'TARGET_HEIGHT_MISMATCH'
    if reason:
        family = {str(width): _unknown(width, reason) for width in WIDTHS}
    else:
        rows = list(prefix)
        family = {}
        for width in WIDTHS:
            view = rows[-width:]
            if any(not _at(row['bar_end']) <= _at(row['confirmed_at']) < at for row in view[:-1]):
                family[str(width)] = _unknown(width, 'VIEW_REFERENCE_NOT_STRICTLY_PRIOR', len(view))
            else:
                family[str(width)] = _score(view, width, D(result['height']), target)
    return dict(result, **family[str(PRIMARY)], sensitivity=family)


def _verified_case_views(archive):
    targets = [tuple(row['key']) for row in archive['cases']]
    physical = transfer._features_catalog(targets)
    results = []
    for row in archive['cases']:
        key = tuple(row['key'])
        target = row['feature']
        sources = [(sha, bars) for sha, bars in physical[key[:3]] if sha == target.get('market_sha256')]
        _require(len(sources) == 1, 'FROZEN_CASE_SOURCE')
        _, bars = sources[0]
        result = evaluate_view(bars, target_at=key[-2], as_of=target['confirmed_at'],
                               expected_height=target['height'], direction=key[-1])
        _require(result['target_source'] == target['source'] and result['height'] == target['height'],
                 'FROZEN_CASE_IDENTITY')
        clipped = [row for row in bars if _at(row['bar_end']) <= _at(key[-2])]
        _require(result == evaluate_view(clipped, target_at=key[-2], as_of=target['confirmed_at'],
                                         expected_height=target['height'], direction=key[-1]),
                 'FROZEN_CASE_PREFIX')
        results.append(result)
    return results


def _grades(rows):
    results = {}
    for width in WIDTHS:
        values = [prior._grade(row['human'], row['view']['sensitivity'][str(width)]['verdict']) for row in rows]
        statuses = dict(Counter(values))
        n = statuses.get('MATCH', 0) + statuses.get('DISAGREE', 0)
        results[str(width)] = dict(count=len(rows), determined=n, scores=statuses)
    return results


def _baseline_pairs(rows):
    methods = sorted({method for row in rows for method in row['baseline_verdicts']})
    out = {}
    for method in methods:
        selected = [row for row in rows if method in row['baseline_verdicts']]
        out[method] = dict(n=len(selected),
                           screen=dict(Counter(prior._grade(r['human'], r['view']['verdict']) for r in selected)),
                           old=dict(Counter(prior._grade(r['human'], r['baseline_verdicts'][method]) for r in selected)),
                           verdict_pairs=dict(Counter(r['baseline_verdicts'][method] + '→' + r['view']['verdict']
                                                      for r in selected)))
    return out


def _opposites(rows):
    lost, exact = [], []
    witnesses = Counter()
    by_group = defaultdict(list)
    for row in rows:
        key = row['key']
        result = row['view']
        if result['ratio'] is not None:
            zero_side = 'POS' if D(result['height']) > 0 else 'NEG'
            by_group[key[0], key[2], key[-1], zero_side].append(row)
    for group, items in by_group.items():
        for near, far in product((row for row in items if row['human'] == 'NEAR'),
                                 (row for row in items if row['human'] == 'FAR')):
            left, right = near['view'], far['view']
            scope = 'SAME_CONTRACT' if near['key'][1] == far['key'][1] else 'CROSS_CONTRACT'
            delta = Fraction(left['ratio'])-Fraction(right['ratio'])
            direction = 'ORDERED' if delta < 0 else 'EXACT_RATIO_COLLISION' if delta == 0 else 'REVERSED'
            witnesses[scope + '/' + direction] += 1
            witness = dict(group=group, scope=scope, near=near['case_ids'], far=far['case_ids'],
                           near_ratio=left['ratio'], far_ratio=right['ratio'],
                           near_view=left['verdict'], far_view=right['verdict'])
            if delta == 0:
                exact.append(witness)
            if left['verdict'] == right['verdict']:
                lost.append(witness)
    return dict(ratio_order=witnesses, exact_scalar_collisions=exact, same_zone_opposite_human=lost)


def _volume_lanes(rows):
    oldest = prior._read(*VOLUME_SOURCE)
    sealed = prior._read(*prior.SOURCES[36])
    target = {name: item for item in rows for name in item['case_ids']}
    details, historical, revised = [], Counter(), Counter()
    for name, record in oldest['cases'].items():
        case = target.get(name)
        for lane, volume in record['evaluations'].items():
            human_early = volume['original_action']
            if human_early is None:
                continue
            _require(case is not None and case['key'][-1] == 'LONG', 'VOLUME_CASE_IDENTITY')
            old = sealed['cases'][name]
            checked = old['volume'][lane]['finding']
            depends = checked['reason'] == old['geometry']['reason']
            prediction = checked['action']
            if depends:
                prediction = {'NEAR': 'OPEN_LONG', 'FAR': 'DO_NOT_OPEN',
                              'UNPROVEN': 'WAIT_EVIDENCE'}[case['view']['verdict']]
            human_latest = 'OPEN_LONG' if (name, lane) == ('A4', '47713') else human_early
            observed = 'UNPROVEN' if prediction == 'WAIT_EVIDENCE' else prediction
            early = prior._grade(human_early, observed)
            latest = prior._grade(human_latest, observed)
            historical[early] += 1
            revised[latest] += 1
            details.append(dict(case=name, lane=lane, volume=volume['volume'], geometry=case['view']['verdict'],
                                geometric_route=depends, previous_action=checked['action'],
                                previous_reason=checked['reason'], projected_action=prediction,
                                original_early=human_early, original_revised=human_latest,
                                early_grade=early, revised_grade=latest))
    _require(len(details) == 23 and len({row['case'] for row in details}) == 5, 'VOLUME_SCOPE')
    return dict(lanes=details, historical=historical, revised=revised, a23_source=oldest['a23_source_sha256'])


def report():
    check_plan()
    archive = prior._read(f'output/subing-adaptive-52/transfer/{BASE}.json', BASE)
    _require(archive['protocol'] == transfer.PLAN and len(archive['cases']) == 54 and
             all(row['key'][3] <= transfer.SCOPE_END for row in archive['cases']), 'BASE_SCOPE')
    views = _verified_case_views(archive)
    cases = [dict(key=row['key'], case_ids=row['case_ids'], human=row['human'],
                  baseline_verdicts=row['verdicts'], market_sha256=row['feature']['market_sha256'], view=_wire(view))
             for row, view in zip(archive['cases'], views, strict=True)]
    changed = [row for row in cases if len({value['verdict'] for value in row['view']['sensitivity'].values()}) > 1]
    return dict(policy=POLICY, protocol=PLAN, source_52=BASE, independent_score=None, observations=len(cases),
                verified_prefixes=len(cases), scores_by_width=_grades(cases), comparisons=_baseline_pairs(cases),
                opposite_answers=_opposites(cases), width_sensitive=[row['case_ids'] for row in changed],
                historical_volume=_volume_lanes(cases), cases=cases)


def store(value):
    raw = universe._bytes(value)
    digest = sha256(raw).hexdigest()
    path = OUTPUT / (digest + '.json')
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        universe._atomic(path, raw)
    _require(path.read_bytes() == raw, 'OUTPUT_DIGEST')
    return path


if __name__ == '__main__':
    result = report()
    print(store(result))
    print(result['observations'], result['scores_by_width'], len(result['width_sensitive']))
    print(result['historical_volume']['historical'], result['historical_volume']['revised'])
