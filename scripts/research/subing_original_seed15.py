"""Compare three MACD initialization/arithmetic probes over the opened 2023 first fold."""
from __future__ import annotations

from collections import Counter
from datetime import datetime
from decimal import Decimal as D
from hashlib import sha256
import json
from pathlib import Path
import sys

from app.market_data.research_inputs import payload_hash
from guiyi_quant.subing_original_feature_review_v2 import CrossChartReview
from guiyi_quant.subing_original_feature_review_v3 import ReviewedChartCase, case_label
from guiyi_quant.trading_universe import TRADING_PRODUCTS
from scripts.research import subing_original_review03_profiles as review03, subing_original_seed14 as seed14
from scripts.research.subing_original_feature_profiles import read_events, read_training
from scripts.research.subing_original_review03_answers import ANSWERS_SHA256
from scripts.research.subing_original_seed15_inputs import FIELDS, OUTPUT, ROOT, TRAINING, TRAINING_SHA256, _publish, read_product
from scripts.research.subing_phase2_signals import FREQUENCIES


POLICY = 'subing_original_macd_seed15_first_fold_review03_bound_v2'
REPORT = OUTPUT / 'report-v2.json'
MODES = ('sma_window', 'first_value', 'screen_probe')
CROSSES = ('GOLDEN', 'DEATH')
CHARTS = ROOT / 'output/subing-original-owner-review/02/c-final/evidence.json'
INPUTS_SHA256 = '95f91e0475fb2dababaa39a1872ec7464323f568e4c129a75b2f248250081934'


def _height(point):
    return format(D(str(point.height)), 'f') if point is not None and point.height is not None else None


def _side(point):
    return point.cross if point is not None else 'UNKNOWN'


def _rows(block):
    evidence = block['source']
    rows = [dict(zip(FIELDS, values, strict=True)) for values in block['rows']]
    since, through = evidence['since'], evidence['through']
    warm, owned = [], []
    for index, row in enumerate(rows):
        clock = datetime.fromisoformat(row['bar_end'])
        if (clock.utcoffset() is None or row['trading_day'] > through
                or index and (clock <= datetime.fromisoformat(rows[index-1]['bar_end'])
                              or row['trading_day'] < rows[index-1]['trading_day'])
                or row['owned'] is not (row['trading_day'] >= since)
                or row['bar_index'] != (len(owned) if row['owned'] else None)
                or any(not D(row[field]).is_finite() or D(row[field]) <= 0 for field in ('open', 'high', 'low', 'close'))
                or not D(row['volume']).is_finite() or D(row['volume']) < 0):
            raise ValueError('SEED15_PRESERVED_PREFIX_ORDER_OR_PRICE')
        (owned if row['owned'] else warm).append(row['bar_end'])
    for group, sequence in (('warmup', warm), ('owned', owned)):
        if (evidence[f'{group}_bars'], evidence[f'{group}_first'], evidence[f'{group}_last']) != (
                len(sequence), sequence[0] if sequence else None, sequence[-1] if sequence else None):
            raise ValueError('SEED15_PRESERVED_BOUNDARY')
    if evidence['breaks'] and (not rows or rows[0]['bar_end'] <= max(t for t, _ in evidence['breaks'])):
        raise ValueError('SEED15_PREFIX_CROSSES_QUALITY_RESET')
    return rows


def _event_change(base, other):
    if base == other:
        return None
    if base in CROSSES:
        return 'DIRECTION_CHANGED' if other in CROSSES else 'REMOVED_BASELINE_ANCHOR'
    return 'ADDED_VARIANT_ANCHOR' if other in CROSSES else None


def compare_block(block, old_events, panels):
    """Start each mode independently at the verified first bar of this one contract/frequency."""
    evidence = block['source']
    rows = _rows(block)
    counts = Counter()
    frequencies = {mode: Counter() for mode in MODES}
    outcomes = {mode: Counter() for mode in MODES[1:]}
    height_max = dict.fromkeys(MODES[1:], D(0))
    changed, charts = [], {}
    visited = set()
    series = (seed14.events(rows, mode) for mode in MODES)
    for i, frame in enumerate(zip(*series, strict=True)):
        row, expected = frame[0][:2]
        base = frame[0][2]
        if (expected != (row['dif'], row['dea'], row['histogram']) or _side(base) != row['cross']
                or _height(base) != row['crossing_height']):
            raise ValueError(f'SEED15_COMPLETE_LEGACY_RECONSTRUCTION {evidence["segment_id"]} {row["bar_end"]}')
        if not row['owned']:
            counts['warmup_rows'] += 1
            continue
        counts['owned_rows'] += 1
        endpoint = row['bar_end']
        baseline = _side(base)
        if baseline in CROSSES:
            old_event = old_events.get(endpoint)
            if old_event is None or any(old_event['factor_frame'][field] != row[field] for field in FIELDS):
                raise ValueError('SEED15_FROZEN_BASELINE_EVENT_CHANGED')
            visited.add(endpoint)
        if base is None:
            counts['owned_rows_sma_not_ready'] += 1
            for mode, (_, _, point) in zip(MODES[1:], frame[1:], strict=True):
                if _side(point) in CROSSES:
                    outcomes[mode]['CROSS_BEFORE_COMMON_MASK'] += 1
                    changed.append(dict(endpoint=endpoint, mode=mode, kind='CROSS_BEFORE_COMMON_MASK',
                                        baseline=baseline, alternative=_side(point), height=_height(point)))
            continue
        counts['common_rows'] += 1
        for mode, (_, _, point) in zip(MODES, frame, strict=True):
            direction = _side(point)
            if direction in CROSSES:
                frequencies[mode][direction] += 1
            if mode == MODES[0]:
                continue
            change = _event_change(baseline, direction)
            if change:
                outcomes[mode][change] += 1
                changed.append(dict(endpoint=endpoint, mode=mode, kind=change, baseline=baseline, alternative=direction,
                                    baseline_height=_height(base), height=_height(point)))
            elif direction in CROSSES:
                outcomes[mode]['SAME_CLOCK_SAME_DIRECTION'] += 1
                delta = abs(D(_height(base)) - D(_height(point)))
                if delta:
                    outcomes[mode]['SHARED_ANCHOR_HEIGHT_CHANGED'] += 1
                    height_max[mode] = max(height_max[mode], delta)
                if (abs(D(_height(base))) <= 4) != (abs(D(_height(point))) <= 4):
                    outcomes[mode]['SHARED_ANCHOR_LEGACY_4PT_CHANGED'] += 1
        if endpoint in panels:
            if i == 0 or baseline not in CROSSES:
                raise ValueError('SEED15_REVIEW_PANEL_BASELINE_UNPROVEN')
            charts[endpoint] = _panel(panels[endpoint], evidence, rows, i, frame)
    if visited != set(old_events):
        raise ValueError('SEED15_BASELINE_EVENT_COVERAGE_DRIFT')
    earliest = rows[0]['bar_end'] if rows else None
    return dict(source=evidence, first_seed_row=earliest, counts=dict(counts),
                crosses={k: dict(v) for k, v in frequencies.items()}, differences={k: dict(v) for k, v in outcomes.items()},
                max_abs_height_delta={k: str(v) for k, v in height_max.items()}, changed_clocks=changed), charts


def _panel(item, evidence, rows, index, frame):
    panel = item['evidence']
    archived = panel['facts']
    row, base = rows[index], frame[0][2]
    window = panel['context']
    latest = rows[index + 1 - len(window):index + 1]
    fields = ('bar_end', 'trading_day', 'open', 'high', 'low', 'close', 'volume', 'dif', 'dea', 'histogram')
    ratio = D(row['volume']) / D(rows[index-1]['volume'])
    if (index + 1 < len(window) or len(latest) != len(window)
            or any(any(a[k] != b[k] for k in fields) for a, b in zip(latest, window, strict=True))
            or evidence['contract'] != archived['contract'] or baseline_identity(evidence, row) != archived['signal_source']
            or baseline_identity(evidence, rows[index-1]) != archived['previous_source']
            or _height(base) != archived['height_points'] or ratio != D(archived['volume_ratio'])):
        raise ValueError('SEED15_REVIEW_PANEL_SOURCE_DRIFT')
    modes = {mode: dict(cross=_side(point), height=_height(point), lines=lines)
             for mode, (_, lines, point) in zip(MODES, frame, strict=True)}
    return dict(case=item['case'], panel=item['panel'], base_chart_label=item['label'], source=archived['signal_source'],
                review_source_id=item['review_source_id'], reviewed_at=item['reviewed_at'], label_at_signal_time=None,
                contract=evidence['contract'], frequency=evidence['frequency'], end=row['bar_end'], volume_ratio=str(ratio),
                modes=modes, alternative_human_labels=None)


def baseline_identity(evidence, row):
    return f'{evidence["segment_id"]}:{evidence["frequency"]}:{row["bar_end"]}'


def _review_panels():
    raw = CHARTS.read_bytes()
    if sha256(raw).hexdigest() != review03.EVIDENCE_SHA256:
        raise ValueError('SEED15_C3_C5_EVIDENCE_DRIFT')
    charts = json.loads(raw)
    if charts['training_hash'] != TRAINING_SHA256:
        raise ValueError('SEED15_C3_C5_TRAINING_DRIFT')
    approval = review03.replay()
    reviewed_at = datetime.fromisoformat(approval['reviewed_at'])
    if (reviewed_at.utcoffset() is None or approval['answers_sha256'] != ANSWERS_SHA256
            or approval['evidence_sha256'] != review03.EVIDENCE_SHA256 or approval['items_sha256'] != review03.ITEMS_SHA256
            or approval['original_blind_scoring'] is not False or set(approval['cases']) != set(review03.CASE_IDS)):
        raise ValueError('SEED15_C3_C5_APPROVAL_IDENTITY')
    result = {}
    for case in review03.CASE_IDS:
        group = charts['charts'][case]
        confirmed = approval['cases'][case]
        if confirmed['status'] != 'APPROVED' or set(confirmed['panels']) != {'A', 'B'}:
            raise ValueError(f'SEED15_C3_C5_APPROVAL_REQUIRED {case}')
        for panel, evidence in zip(('A', 'B'), group['chart_a_b'], strict=True):
            record = confirmed['panels'][panel]
            facts = review03._facts(evidence['facts'])
            label, source_id = record['intersection_label'], record['review_source_id']
            case_review = ReviewedChartCase(case, panel, CrossChartReview(facts, reviewed_at, source_id, label))
            if (record['facts'] != evidence['facts'] or source_id != f'{ANSWERS_SHA256}:{case}:{panel}'
                    or record['label_at_signal_time'] is not None or label not in ('NEAR', 'FAR')
                    or case_label(facts, case_review, as_of=reviewed_at) != label
                    or case_label(facts, case_review, as_of=facts.confirmed_at) is not None):
                raise ValueError(f'SEED15_C3_C5_APPROVAL_LABEL_OR_CLOCK {case} {panel}')
            result[evidence['facts']['signal_source']] = dict(case=case, panel=panel, label=label, evidence=evidence,
                                                             event_hash=group['event_hash'], source_hash=group['source_hash'],
                                                             reviewed_at=approval['reviewed_at'], review_source_id=source_id)
    if len(result) != 6:
        raise ValueError('SEED15_C3_C5_SCOPE')
    binding = {k: approval[k] for k in ('answers_sha256', 'items_sha256', 'evidence_sha256', 'reviewed_at',
                                       'first_fold_profile_audit_sha256')}
    return result, binding | {'verified_profile_replay_sha256': payload_hash(approval)}


def _totals(blocks):
    return dict(counts=dict(sum((Counter(block['counts']) for block in blocks), Counter())),
                crosses={mode: dict(sum((Counter(b['crosses'][mode]) for b in blocks), Counter())) for mode in MODES},
                differences={mode: dict(sum((Counter(b['differences'][mode]) for b in blocks), Counter()))
                             for mode in MODES[1:]},
                max_abs_height_delta={mode: str(max((D(b['max_abs_height_delta'][mode]) for b in blocks), default=D(0)))
                                      for mode in MODES[1:]})


def replay(directory=OUTPUT):
    training, _ = read_training(TRAINING)
    if training['training_hash'] != TRAINING_SHA256:
        raise ValueError('SEED15_FIRST_FOLD_DRIFT')
    sealed = (directory / 'inputs-seal.json').read_bytes()
    if sha256(sealed).hexdigest() != INPUTS_SHA256:
        raise ValueError('SEED15_INPUTS_SEAL_CHANGED')
    authoritative = json.loads(sealed)
    if set(authoritative) != set(TRADING_PRODUCTS):
        raise ValueError('SEED15_INPUTS_SEAL_SCOPE')
    panels, review_binding = _review_panels()
    reviewed, reports, archives, missing, coverage = [], [], {}, [], {}
    for product in TRADING_PRODUCTS:
        original = training['training_source'][product]
        old = read_events(TRAINING, product, training['event_hashes'][product], original)
        try:
            data, archives[product] = read_product(product, directory)
        except FileNotFoundError:
            missing.append(dict(product=product, status='PREFIX_SHARD_UNAVAILABLE', unavailable_baseline_events=len(old)))
            for freq in FREQUENCIES:
                coverage[f'{product}:{freq}'] = _totals([]) | {'blocks': 0, 'status': 'PREFIX_SHARD_UNAVAILABLE'}
            continue
        if (authoritative[product] != archives[product] or data['source_hash'] != payload_hash(original)
                or not data['gaps'] and data['event_hash'] != training['event_hashes'][product]):
            raise ValueError('SEED15_TRAINING_SOURCE_HASH_DRIFT')
        by_block = {(b['segment_id'], b['frequency']): b for b in original}
        expected = {}
        for event in old:
            expected.setdefault((event['segment_id'], event['frequency']), {})[event['observed_at']] = event
        gaps = {(g['segment_id'], g['frequency']) for g in data['gaps']}
        loaded = set()
        for block in data['blocks']:
            source = block['source']
            identity = source['segment_id'], source['frequency']
            if identity in loaded or identity in gaps or by_block.get(identity) != source or source['status'] != 'VERIFIED':
                raise ValueError('SEED15_REPEATED_OR_UNPROVEN_BLOCK')
            loaded.add(identity)
            prefix = f'{identity[0]}:{identity[1]}:'
            scoped_panels = {key.removeprefix(prefix): value for key, value in panels.items() if key.startswith(prefix)}
            if any((it['source_hash'], it['event_hash']) != (data['source_hash'], training['event_hashes'][product])
                   for it in scoped_panels.values()):
                raise ValueError('SEED15_C3_C5_ORIGIN_DRIFT')
            report, found = compare_block(block, expected.get(identity, {}), scoped_panels)
            if set(found) != set(scoped_panels):
                raise ValueError('SEED15_REVIEW_PANEL_ENDPOINT_MISSING')
            reports.append(dict(product=product, **report))
            reviewed.extend(found.values())
        if not set(by_block) <= loaded | gaps:
            raise ValueError('SEED15_ORIGINAL_BLOCK_UNACCOUNTED')
        for item in data['gaps']:
            identity = item['segment_id'], item['frequency']
            missing.append(dict(product=product, unavailable_baseline_events=len(expected.get(identity, {})), **item))
        for freq in FREQUENCIES:
            cell = [x for x in reports if x['product'] == product and x['source']['frequency'] == freq]
            status = 'PREFIX_NOT_PROVEN' if any(f == freq for _, f in gaps) else 'VERIFIED'
            coverage[f'{product}:{freq}'] = _totals(cell) | {'blocks': len(cell), 'status': status}
    totals = _totals(reports)
    checked = sum(totals['crosses']['sma_window'].values())
    if checked + sum(x['unavailable_baseline_events'] for x in missing) != 4692:
        raise ValueError('SEED15_GLOBAL_FIRST_FOLD_DENOMINATOR')
    direction_groups = {f'{key}:{side}': {mode: item['crosses'][mode].get(cross, 0) for mode in MODES}
                        for key, item in coverage.items() for side, cross in zip(('LONG', 'SHORT'), CROSSES, strict=True)}
    return dict(policy=POLICY, training_hash=TRAINING_SHA256, variant_source_sha256=sha256(Path(seed14.__file__).read_bytes()).hexdigest(),
                seed_policy=MODES, inputs_sha256=INPUTS_SHA256, archive_seals=archives, groups=coverage,
                direction_groups=direction_groups,
                totals=totals, block_count=len(reports),
                blocks=reports, baseline_events_verified=checked, expected_baseline_events=4692,
                reviewed_panels=sorted(reviewed, key=lambda v: (v['case'], v['panel'])), expected_reviewed_panels=6,
                review03_binding=review_binding,
                evidence_gaps=missing, original_labels_reassigned=False, trade_rules_refit=False, orders=[])


def main():
    args = sys.argv[1:]
    raw = json.dumps(replay(), ensure_ascii=False, indent=2, sort_keys=True, allow_nan=False).encode() + b'\n'
    if args == ['--write']:
        _publish(REPORT, raw)
        print(sha256(raw).hexdigest())
    elif args:
        raise SystemExit('expected --write or no argument')
    else:
        sys.stdout.buffer.write(raw)


if __name__ == '__main__':
    main()
