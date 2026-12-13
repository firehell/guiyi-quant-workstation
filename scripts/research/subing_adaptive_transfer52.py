"""Retrospective held-month check of a completed DIF-excursion geometry hypothesis."""
from collections import Counter, defaultdict
from datetime import datetime, timezone
from decimal import Decimal
from fractions import Fraction
from hashlib import sha256
from itertools import product
import json
from pathlib import Path
from statistics import median

from guiyi_quant.indicators.subing_macd import cross_point
from scripts.research import subing_adaptive_geometry48 as previous
from scripts.research import subing_adaptive_tapes50 as tapes
from scripts.research import subing_adaptive_universe47 as universe


ROOT = universe.ROOT
OUTPUT = ROOT / 'output/subing-adaptive-52/transfer'
PLAN = '884cc0ebd5bc051a43379fba02a63a823e5dc11a68bec67af3c5ffef5e404d89'
POLICY = 'subing_original52_previous_completed_dif_excursion_earlier_month_holdout_v1'
SHA48 = '46a5b1dee660adbd3d993ce8f9ba9d851977e772297ca266d86f8a4ec34d71e0'
SHA49 = 'a29f552b60ee1003e43bc753d9794724bd2d8c488b2501ff595049feb4bfc945'
SCOPE_END = '2026-03-31'
D = Decimal
RESOLUTION = D('0.000001')
LABELS = ('NEAR', 'FAR')


def _require(condition, key):
    if not condition:
        raise ValueError('TRANSFER52_' + key)


def _at(value):
    dt = value if isinstance(value, datetime) else datetime.fromisoformat(value)
    _require(dt.utcoffset() is not None, 'TIMEZONE')
    return dt.astimezone(timezone.utc)


def _key(product, contract, frequency, day, at, side):
    return product, contract.split('.')[0], frequency, day, _at(at).isoformat(), side


def check_plan():
    raw = (ROOT / 'docs/research/subing-adaptive-transfer52.md').read_bytes()
    protocol, marker, _ = raw.partition('\n## 结果\n'.encode())
    _require(marker and sha256(protocol).hexdigest() == PLAN, 'PROTOCOL')


def _case_rows():
    for batch in (36, 37):
        path, digest = previous.SOURCES[batch]
        archive = previous._read(path, digest)
        collections = [(archive['cases'], None)]
        if batch == 37:
            collections.append((archive['transfer']['cases'], 'SHORT'))
        for rows, force_side in collections:
            for name, row in rows.items():
                bar = row['market']
                label = row['human_geometry'] if batch == 36 else row['original_geometry']
                if label not in LABELS or bar['trading_day'] > SCOPE_END:
                    continue
                side = force_side or row['group'].split(':')[-2]
                key = _key(bar['product'], bar['contract'], bar['frequency'], bar['trading_day'], bar['bar_end'], side)
                method = 'multiscale36' if batch == 36 else 'stable37'
                verdict = row['geometry']['status'] if batch == 36 else row.get('geometry', row.get('evidence'))['geometry']
                yield key, dict(batch=batch, case=name, human=label, height=bar['height'],
                                close=bar['close'], baselines={method: verdict})
    cohort = previous._read(f'output/subing-adaptive-48/geometry/{SHA48}.json', SHA48)
    pooled = previous._read(f'output/subing-adaptive-49/scale/scored/{SHA49}.json', SHA49)
    prior_atr = {(case['target']['contract'], case['target']['frequency'], _at(case['target']['bar_end'])):
                  case['target']['verdict'] for case in pooled['cases']}
    for row in cohort['cases']:
        if row['status'] != 'SCORED' or row['trading_day'] > SCOPE_END:
            continue
        key = _key(row['product'], row['contract'], row['frequency'], row['trading_day'], row['at'], row['direction'])
        name = '/'.join(dict.fromkeys(source['case'] for source in row['sources']))
        yield key, dict(batch=48, case=name, human=row['human'], height=row['canonical_height'], close=None,
                        baselines=dict(half48=row['decisions']['half_median']['verdict'],
                                       relative04=row['decisions']['relative04']['verdict'],
                                       cross_atr49=prior_atr[row['contract'], row['frequency'], _at(row['at'])]))


def _fixed_50_paths(folds):
    """Resolve only the physical receipts named by the frozen walk51 folds."""
    receipts = {}
    for number, digest in sorted(folds.items()):
        _require(number in tapes.WINDOWS and len(digest) == 64 and set(digest) <= set('0123456789abcdef'),
                 'BOUND_FOLD_IDENTITY')
        manifest = tapes._read(tapes.OUTPUT / 'folds' / str(number) / f'{digest}.json', digest)
        _require(manifest['protocol'] == tapes.PLAN and manifest['fold'] == number and
                 manifest['source_walk46'] == tapes.walk.TAPE and manifest['test_through'] <= SCOPE_END,
                 'BOUND_FOLD_SCOPE')
        for member in manifest['members']:
            relative = Path(member['receipt'])
            _require(not relative.is_absolute() and len(relative.parts) == 3 and relative.parts[0] == 'segments'
                     and relative.parts[1] not in ('.', '..') and relative.name == 'receipt.json',
                     'BOUND_MEMBER_PATH')
            path = tapes.OUTPUT / relative
            pinned = member['sha256']
            _require(receipts.setdefault(path, pinned) == pinned, 'BOUND_MEMBER_CONFLICT')
    for path, digest in sorted(receipts.items()):
        _require(json.loads(path.read_bytes())['sha256'] == digest, 'BOUND_MEMBER_RECEIPT')
    return tuple(sorted(receipts.items()))


def _read_50_segment(path, digest):
    segment = tapes._read(path.parent / (digest + '.json'), digest)
    _require(segment['schema'] == tapes.SCHEMA and segment['protocol'] == tapes.PLAN and
             segment['source_walk46'] == tapes.walk.TAPE, 'BOUND_PHYSICAL_SEGMENT')
    return segment


def _features_catalog(case_keys):
    """Read only approved physical tapes for the specific already-answered contracts."""
    from scripts.research import subing_adaptive_walk51 as walk

    identities = {(key[0], key[1], key[2]) for key in case_keys}
    approved = previous._read('output/subing-adaptive-47/universe/index.json', previous.UNIVERSE)
    found = defaultdict(list)
    paths = []
    products = {product for product, _, _ in identities}
    contracts = {contract for _, contract, _ in identities}
    for window in approved['windows'].values():
        for link in window['receipts']:
            path = universe.OUTPUT / link['receipt']
            if path.parent.name.split('-')[0] not in contracts or path.parent.parent.name not in products:
                continue
            _require(json.loads(path.read_bytes())['sha256'] == link['sha256'], 'UNIVERSE_RECEIPT')
            paths.append((universe.load_segment(path), link['sha256']))
    for path, digest in _fixed_50_paths(walk.FOLDS):
        if path.parent.name.split('-')[0] in contracts:
            paths.append((_read_50_segment(path, digest), digest))
    for segment, digest in paths:
        _require(segment['owned_through'] <= SCOPE_END, 'MARKET_WINDOW')
        for f, item in segment['frequencies'].items():
            key = segment['product'], segment['physical_contract'], f
            if key in identities and item['bars']:
                found[key].append((digest, item['bars']))
    return found


def completed_excursion(rows, target_at, sign):
    """Find the latest fully observed prior DIF run on this zero-axis side."""
    _require(sign in (-1, 1), 'SIGNED_EXCURSION')
    started = peak = completed = previous = None
    seen_opposite = False
    for row in rows:
        end = _at(row['bar_end'])
        if end >= target_at:
            break
        known = _at(row['confirmed_at'])
        _require((previous is None or previous < end) and end <= known, 'EXCURSION_CLOCK')
        previous = end
        if known >= target_at:
            continue
        if row['quality'] != 'VERIFIED' or row['dif'] is None or not row['completed']:
            started = peak = completed = None
            seen_opposite = False
            continue
        value = D(str(row['dif']))*sign
        if value <= 0:
            if started is not None:
                completed = dict(start=started['bar_end'], start_source=started['source'], finish=row['bar_end'],
                                 finish_known_at=row['confirmed_at'], finish_source=row['source'],
                                 peak_at=peak[1]['bar_end'], peak_source=peak[1]['source'], peak=str(peak[0]))
            seen_opposite = True
            started = peak = None
            continue
        if started is None and seen_opposite:
            started, peak = row, (value, row)
        elif peak is not None and value > peak[0]:
            peak = value, row
    return completed


def _case_feature(key, source_records, candidates):
    _, _, _, day, at, side = key
    target_at = _at(at)
    features = []
    reasons = Counter()
    for digest, rows in candidates:
        index = next((i for i, row in enumerate(rows) if _at(row['bar_end']) == target_at), None)
        if index is None or index == 0:
            reasons['NO_TARGET_ENDPOINT'] += 1
            continue
        previous, current = rows[index-1:index+1]
        if (current['trading_day'] != day or current['epoch'] != previous['epoch'] or
                any(row['quality'] != 'VERIFIED' or not row['completed'] or None in (row['dif'], row['dea'])
                    for row in (previous, current)) or
                not (_at(previous['confirmed_at']) < target_at <= _at(current['confirmed_at']))):
            reasons['TARGET_PHYSICAL_PREFIX_UNPROVEN'] += 1
            continue
        cross = cross_point((previous['dif'], previous['dea']), current['dif'], current['dea'])
        if cross.cross != ('GOLDEN' if side == 'LONG' else 'DEATH'):
            reasons['NO_SAME_DIRECTION_CROSS'] += 1
            continue
        value = D(str(cross.height))
        heights = {D(row['height']).quantize(RESOLUTION) for row in source_records if row['height'] is not None}
        closes = {D(row['close']) for row in source_records if row['close'] is not None}
        if ((heights and heights != {value.quantize(RESOLUTION)}) or
                (closes and closes != {D(current['close'])})):
            reasons['ORIGINAL_TARGET_MISMATCH'] += 1
            continue
        sign = (value > 0) - (value < 0)
        part = completed_excursion(rows[:index], target_at, sign) if sign else None
        ratio = str(Fraction(abs(value)) / Fraction(part['peak'])) if part else None
        status = 'VERIFIED' if ratio else 'ZERO_TARGET' if not sign else 'NO_COMPLETE_PRIOR_EXCURSION'
        features.append(dict(status=status, height=str(value), zero_side=sign,
                             source=current['source'], market_sha256=digest,
                             confirmed_at=current['confirmed_at'], excursion=part, ratio=ratio))
    if not features:
        return dict(status='TARGET_EVIDENCE_UNPROVEN', attempts=dict(reasons))
    identity = ('status', 'height', 'zero_side', 'source', 'confirmed_at', 'excursion', 'ratio')
    primary = features[0]
    if any(tuple(row[k] for k in identity) != tuple(primary[k] for k in identity) for row in features[1:]):
        return dict(status='PHYSICAL_ARCHIVES_DISAGREE', witnesses=features)
    return dict(primary, verified_archive_count=len(features))


def _month(contract):
    # Canonical JM/SA products in these opened tapes use YYMM delivery months.
    value = contract[-4:]
    _require(value.isdigit() and 1 <= int(value[-2:]) <= 12, 'CONTRACT_MONTH')
    return value


def _group(item):
    key, feature = item['key'], item['feature']
    return key[0], key[2], key[-1], feature.get('zero_side')


def _prior(candidate, target):
    donor, case = candidate['key'], target['key']
    return (_group(candidate) == _group(target) and donor[1] != case[1] and
            _month(donor[1]) < _month(case[1]) and _at(donor[-2]) < _at(case[-2]))


def estimate(target, donors):
    """Apply the single frozen held-month classifier. The target label is deliberately absent."""
    usable = {x: [] for x in LABELS}
    available = {x: set() for x in LABELS}
    for item, truth in donors:
        if _prior(item, target) and truth in LABELS:
            available[truth].add(item['key'][1])
            feature = item['feature']
            if feature['status'] == 'VERIFIED':
                _require(_at(feature['confirmed_at']) < _at(target['key'][-2]), 'DONOR_CONFIRMATION')
                usable[truth].append(item)
    counts = {label: len(rows) for label, rows in usable.items()}
    contracts = {label: sorted({row['key'][1] for row in rows}) for label, rows in usable.items()}
    trace = {label: [dict(key=row['key'], ratio=row['feature']['ratio'], case=row['case_ids']) for row in rows]
             for label, rows in usable.items()}
    result = dict(verdict='UNPROVEN', counts=counts, contracts=contracts, references=trace,
                  prior_label_contracts={label: sorted(months) for label, months in available.items()})
    if target['feature']['status'] != 'VERIFIED':
        return dict(result, reason=target['feature']['status'])
    if any(len(months) < 2 for months in contracts.values()):
        return dict(result, reason='PRIOR_MONTH_CLASS_SUPPORT_INSUFFICIENT')
    near, far = ([Fraction(row['feature']['ratio']) for row in usable[label]] for label in LABELS)
    if max(near) >= min(far):
        return dict(result, reason='PRIOR_MONTH_CLASS_ORDER_OVERLAPS')
    lo, hi = median(near), median(far)
    value = Fraction(target['feature']['ratio'])
    verdict = 'NEAR' if value <= lo else 'FAR' if value >= hi else 'UNPROVEN'
    return dict(result, verdict=verdict, reason='FROZEN_PRIOR_MARGINS' if verdict != 'UNPROVEN' else
                'BETWEEN_FROZEN_PRIOR_MARGINS', near_limit=str(lo), far_limit=str(hi))


def _scores(rows):
    groups = defaultdict(list)
    for row in rows:
        groups[_group(row)].append(row)
    comparisons = {}
    for name in ('transfer52', 'multiscale36', 'stable37', 'half48', 'relative04', 'cross_atr49'):
        eligible = [row for row in rows if name in row['verdicts']]
        common = [row for row in eligible if row['feature']['status'] == 'VERIFIED']
        comparisons[name] = dict(on_same_answer_archives=dict(Counter(previous._grade(r['human'], r['verdicts'][name])
                                                                        for r in eligible)),
                                 on_physical_common_support=dict(Counter(previous._grade(r['human'], r['verdicts'][name])
                                                                        for r in common)))
    summary = []
    relations = Counter()
    exceptions = []
    for group, members in sorted(groups.items(), key=lambda item: str(item[0])):
        confirmed = [row for row in members if row['feature']['status'] == 'VERIFIED']
        near = [row for row in confirmed if row['human'] == 'NEAR']
        far = [row for row in confirmed if row['human'] == 'FAR']
        for a, b in product(near, far):
            lo, hi = Fraction(a['feature']['ratio']), Fraction(b['feature']['ratio'])
            scope = 'SAME_MONTH' if a['key'][1] == b['key'][1] else 'CROSS_MONTH'
            state = 'ORDERED' if lo < hi else 'REVERSED' if lo > hi else 'TIED'
            relations[scope, state] += 1
            if state != 'ORDERED':
                exceptions.append(dict(scope=scope, state=state, group=group, near=a['case_ids'], far=b['case_ids'],
                                       near_key=a['key'], far_key=b['key'], near_ratio=str(lo), far_ratio=str(hi)))
        summary.append(dict(group=group, cases=len(members), measured=len(confirmed), class_counts=Counter(
            row['human'] for row in confirmed), measurable_months={label: sorted({row['key'][1] for row in confirmed
                                                                                 if row['human'] == label})
                                                                 for label in LABELS}))
    return comparisons, summary, {'/'.join(key): count for key, count in sorted(relations.items())}, exceptions


def report():
    check_plan()
    cases = defaultdict(list)
    for key, row in _case_rows():
        if key[3] <= SCOPE_END:
            cases[key].append(row)
    catalog = _features_catalog(cases.keys())
    features = []
    for key, rows in sorted(cases.items()):
        sources = [{field: row[field] for field in ('height', 'close')} for row in rows]
        features.append(dict(key=key, feature=_case_feature(key, sources, catalog[key[:3]]),
                             case_ids=sorted({row['case'] for row in rows})))
    classified = []
    donor_labels = {}
    for key, rows in cases.items():
        truth = {row['human'] for row in rows}
        if len(truth) == 1:
            donor_labels[key] = next(iter(truth))
    for target in features:
        donors = [(row, donor_labels.get(row['key'])) for row in features if _prior(row, target)]
        decision = estimate(target, donors)
        classified.append(dict(target, estimate=decision))
    scored, conflicts = [], []
    for row in classified:
        key = row['key']
        backed = cases[key]
        if key not in donor_labels:
            conflicts.append(dict(row, originals=backed))
            continue
        methods = {}
        for item in backed:
            for method, verdict in item['baselines'].items():
                _require(method not in methods or methods[method] == verdict, 'BASELINE_CONFLICT')
                methods[method] = verdict
        scored.append(dict(row, originals=backed, human=donor_labels[key],
                           verdicts=dict(methods, transfer52=row['estimate']['verdict'])))
    baselines, groups, order, exceptions = _scores(scored)
    return dict(policy=POLICY, protocol=PLAN, axes='ALREADY_ANSWERED_HELD_MONTH', independent_score=None,
                cases=scored, answer_conflicts=conflicts, deduplicated_source_rows=sum(map(len, cases.values())),
                case_count=len(scored), market_features=Counter(r['feature']['status'] for r in scored),
                estimate_reasons=Counter(r['estimate']['reason'] for r in scored),
                comparisons=baselines, groups=groups, cross_class_order=order, order_exceptions=exceptions)


def store(result):
    raw = universe._bytes(result)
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
    print(result['case_count'], result['market_features'], result['estimate_reasons'], result['cross_class_order'])
