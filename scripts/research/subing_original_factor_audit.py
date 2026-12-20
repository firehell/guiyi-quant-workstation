"""Audit Original F1–F8 against opened JM2605 and the 2023 first-fold archives."""

from __future__ import annotations

import argparse
from collections import Counter
from dataclasses import asdict
from datetime import datetime
from decimal import Decimal as D
from hashlib import sha256
import json
from math import atan, degrees, isclose
from pathlib import Path
from types import SimpleNamespace

from app.market_data.domain import BarFrequency
from app.market_data.research_inputs import _wire, payload_hash
from guiyi_quant import subing_recent_structure as swings
from guiyi_quant.indicators import subing_macd, subing_price, subing_trend, subing_volume
from scripts.research import subing_original_blind as blind
from scripts.research import subing_original_review02_answers as approval02
from scripts.research import subing_original_review02_holding as holding
from scripts.research import subing_original_review02_scope as prior
from scripts.research.subing_original_feature_profiles import build_profile
from scripts.research.subing_original_review03_entry import replay as reviewed_entry_replay
from scripts.research.subing_original_review03_profiles import replay as reviewed_profiles_replay


ROOT = prior.answers.ROOT
VERSION = 'subing_original_factor_audit_v1'
PREFIX = Path('output/subing-original-feature-prefix-facts.json')
COVERAGE = Path('output/subing-phase2-first-batch/coverage-2023-final.json')
EXECUTION = Path('output/subing-phase2-first-batch/execution-inventory-2023-final.json')
COVERAGE_SHA = '8c078d991ad6d17280b92ac001aafef9543f5235b8e6aae6f160c18a0061dc33'
EXECUTION_SHA = '56c793f2038dd5468ad8894ab16dac4c1147126e012875c699b6c3cb95c84cde'
PREFIX_CHECKS = ('2025-12-22T15:00:00+00:00', '2025-12-23T03:00:00+00:00', '2026-01-15T03:30:00+00:00')
JM_RANK1_SINCE = '2025-12-05'


def need(ok, code):
    if not ok:
        raise ValueError(code)


def stamp(row):
    return datetime.fromisoformat(row['bar_end'])


def replay_lines(rows, frequency):
    bars = (SimpleNamespace(bar_end=stamp(row), close=D(row['close'])) for row in rows)
    values = list(blind.run_factors(BarFrequency(frequency), bars))
    counts, examples, prev = Counter(), {}, None
    for row, (_, factor) in zip(rows, values, strict=True):
        expected = tuple(row[key] for key in ('ema', 'dif', 'dea', 'hist'))
        need((factor.ema21, factor.dif, factor.dea, factor.macd) == expected, 'FACTOR_AUDIT_THS_LINE_MISMATCH')
        if prev is not None and all(v is not None for v in (*prev, factor.dif, factor.dea)):
            cross = subing_macd.cross_point(prev, factor.dif, factor.dea)
            p, q, dif, dea = map(lambda v: D(str(v)), (*prev, factor.dif, factor.dea))
            before, current = p - q, dif - dea
            direction = 'GOLDEN' if before <= 0 < current else 'DEATH' if before >= 0 > current else 'NONE'
            height = p + before / (before - current) * (dif - p) if direction != 'NONE' else None
            need(cross.cross == direction and (
                cross.height is None if height is None else abs(D(str(cross.height)) - height) <= D('1e-12')
            ), 'FACTOR_AUDIT_CROSS_INTERSECTION_MISMATCH')
            sign = '+' if height is not None and height > 0 else '-' if height is not None and height < 0 else 'ZERO'
            key = direction if height is None else f'{direction}:{sign}'
            counts[key] += 1
            examples.setdefault(key, {'bar_end': row['bar_end'], 'prior_lines': [p, q], 'lines': [dif, dea],
                                      'height_points': cross.height})
        prev = factor.dif, factor.dea
    return {'bars': len(rows), 'formula': values[-1][1].formula_version, 'counts': dict(counts), 'examples': examples}


def verify_pullback(prior_state, next_state, point, *, side, at, high, low, close, ema, atr, direction):
    """Compare the runtime-free research fields with the causal price relations."""
    if ema is None or atr is None or direction == 'UNKNOWN':
        need(point['qualified_hold'] is None and point['breakout'] is None
             and next_state.background_at is None and next_state.armed_at is None, 'FACTOR_AUDIT_PRICE_WARMUP')
        return
    sign = D(1 if side == 'LONG' else -1)
    tested, level = (low, high) if side == 'LONG' else (high, low)
    adverse, favorable = ('DOWN', 'UP') if side == 'LONG' else ('UP', 'DOWN')
    prior_bg, prior_level = prior_state.background_close, prior_state.armed_high
    touches = abs(tested - ema) <= D('.2') * atr
    qualifies = (touches and sign * (close - ema) > 0 and prior_bg is not None
                 and sign * (tested - prior_bg) < 0 and direction != adverse)
    broke = prior_level is not None and sign * (level - prior_level) > 0
    invalid = prior_level is not None and (sign * (close - ema) <= 0 or direction == adverse)
    need((point['touch'], point['qualified_hold'], point['breakout'], point['invalidated'])
         == (touches, qualifies, broke, invalid), 'FACTOR_AUDIT_PRICE_FORMULA')
    if qualifies:
        need(next_state.armed_high == level and next_state.armed_at == at.isoformat(),
             'FACTOR_AUDIT_PRICE_ARM')
    elif broke or invalid:
        need(next_state.armed_at is None, 'FACTOR_AUDIT_PRICE_CONSUMPTION')
    if broke:
        need(point['breakout_high'] == prior_level and point['breakout_source'] == prior_state.armed_at
             and datetime.fromisoformat(prior_state.armed_at) < at, 'FACTOR_AUDIT_PRICE_LOOKAHEAD')
    if prior_state.background_at:
        need(datetime.fromisoformat(prior_state.background_at) < at, 'FACTOR_AUDIT_PRICE_BACKGROUND_TIME')
    if direction == adverse:
        need(next_state.background_at is None and next_state.armed_at is None, 'FACTOR_AUDIT_PRICE_ADVERSE')
    elif direction == favorable and sign * (close - ema) > D('.2') * atr:
        need(next_state.background_at == at.isoformat() and next_state.background_close == close,
             'FACTOR_AUDIT_PRICE_BACKGROUND_UPDATE')


def replay_price(rows, frequency):
    """Recompute price, directional pullbacks/rebounds and the recent swing envelope."""
    contract = holding.CONTRACT
    trend = subing_trend.initial_state(contract, frequency)
    swing = swings.State(contract)
    shape = {side: subing_price.PullbackState(contract, side=side) for side in ('LONG', 'SHORT')}
    result, previous, ema_window = [], None, []
    for row in rows:
        at = stamp(row)
        high, low, close = (D(row[key]) for key in ('high', 'low', 'close'))
        trend, point = subing_trend.step(trend, contract=contract, frequency=frequency, bar_end=at,
                                         high=float(high), low=float(low), close=float(close))
        need(point.ema21 == row['ema'], 'FACTOR_AUDIT_EMA_PATH_MISMATCH')
        ema = D(str(point.ema21)) if point.ema21 is not None else None
        atr = D(str(point.atr14)) if point.atr14 is not None else None
        ema_window = (ema_window + [ema])[-5:] if ema is not None else []
        if len(ema_window) == 5 and atr:
            ols = sum((weight * value for weight, value in zip((-2, -1, 0, 1, 2), ema_window, strict=True)), D(0)) / 10
            angle = degrees(atan(float(ols / atr)))
            need(point.angle is not None and isclose(point.angle, angle, rel_tol=0, abs_tol=1e-9)
                 and point.direction == ('UP' if angle > 5 else 'DOWN' if angle < -5 else 'NEUTRAL'),
                 'FACTOR_AUDIT_TREND_OLS')
        price = subing_price.price_point(close, ema)
        expected_relation = 'UNKNOWN' if ema is None else 'ABOVE' if close > ema else 'BELOW' if close < ema else 'ON'
        need(price.relation == expected_relation and price.distance == (close - ema if ema is not None else None),
             'FACTOR_AUDIT_PRICE_LOCATION')
        earlier_swing = swing
        swing, structure = swings.step(swing, swings.Bar(at, high, low, close), contract=contract)
        if structure['pivot_confirmed_now']:
            pivot = swing.pivots[-1]
            center = swing.bars[2]
            neighbors = swing.bars[:2] + swing.bars[3:]
            high_pivot = all(center.high > item.high for item in neighbors)
            low_pivot = all(center.low < item.low for item in neighbors)
            need(high_pivot != low_pivot and pivot.side == ('HIGH' if high_pivot else 'LOW')
                 and pivot.price == (center.high if high_pivot else center.low)
                 and pivot.at == center.at < swing.bars[-2].at < pivot.confirmed_at == at,
                 'FACTOR_AUDIT_SWING_PIVOT')
        if structure['phase'] in ('BREAK_PENDING', 'BREAK_CONFIRMED'):
            need(earlier_swing.boundary_at is not None and earlier_swing.boundary_at < at
                 and (structure['lower'], structure['upper']) == (earlier_swing.lower, earlier_swing.upper),
                 'FACTOR_AUDIT_SWING_FROZEN_BOUNDARY')
        shapes = {}
        for side, state in shape.items():
            new, item = subing_price.observe(
                state, contract=contract, bar_end=at, high=high, low=low, close=close,
                ema21=ema, atr14=atr, trend_direction=point.direction, side=side,
            )
            verify_pullback(state, new, item, side=side, at=at, high=high, low=low, close=close,
                            ema=ema, atr=atr, direction=point.direction)
            shape[side] = new
            shapes[side] = item
        result.append({
            'bar_end': at, 'trading_day': row['trading_day'], 'ema21': ema,
            'ema_adjacent_change': ema - previous if ema is not None and previous is not None else None,
            'atr14': atr, 'trend': point.direction, 'angle': point.angle, 'price_location': price.relation,
            'high': high, 'low': low, 'close': close, 'swings': structure,
            'pivot': asdict(swing.pivots[-1]) if structure['pivot_confirmed_now'] else None, 'shapes': shapes,
        })
        previous = ema
    return result


def price_summary(rows, frequency):
    full = replay_price(rows, frequency)
    examples, rank1_examples, counts = {}, {}, Counter()

    def mark(key, row, extra):
        counts[key] += 1
        fact = {**{k: row[k] for k in ('bar_end', 'trading_day', 'ema21', 'ema_adjacent_change', 'atr14',
                                    'trend', 'price_location', 'close', 'high', 'low')}, **extra}
        examples.setdefault(key, fact)
        if row['trading_day'] >= JM_RANK1_SINCE:
            rank1_examples.setdefault(key, fact)

    for item in full:
        for side, facts in item['shapes'].items():
            for flag in ('qualified_hold', 'breakout', 'invalidated'):
                if facts[flag]:
                    mark(f'{side}:{flag}', item, facts)
            if facts['breakout'] and facts['invalidated']:
                mark(f'{side}:breakout_and_invalidated', item, facts)
        if item['pivot']:
            mark('pivot:' + item['pivot']['side'], item, item['pivot'])
        counts['price:' + item['price_location']] += 1
        counts['structure:' + item['swings']['phase']] += 1
    anchors = {entry['bar_end'] for entry in (*examples.values(), *rank1_examples.values())}
    anchors.update(datetime.fromisoformat(value) for value in PREFIX_CHECKS if value in {row['bar_end'] for row in rows})
    for index, item in enumerate(full):
        if item['bar_end'] in anchors:
            need(replay_price(rows[:index + 1], frequency)[-1] == item, 'FACTOR_AUDIT_PRICE_PREFIX_DRIFT')
    return {'bars': len(full), 'prefix_checks': len(anchors), 'counts': dict(counts),
            'scope': '30M_RESEARCH_ORIGINAL_DIAGNOSTICS' if frequency == '30m' else 'CROSS_PERIOD_RESEARCH_DIAGNOSTICS',
            'examples': examples, 'rank1_examples': rank1_examples}


def audit_volume(rows, review):
    state = subing_volume.initial_state(holding.CONTRACT, '30m')
    previous, counts = None, Counter()
    for row in rows:
        at, current = stamp(row), D(row['volume'])
        state, point = subing_volume.observe(state, contract=holding.CONTRACT, frequency='30m', bar_end=at, volume=current)
        need(point.previous == previous and point.ratio == (current / previous if previous else None)
             and point.effective is (current > previous if previous is not None else None), 'FACTOR_AUDIT_VOLUME_FORMULA')
        key = ('MISSING_PRIOR' if previous is None else 'LOWER' if current < previous
               else 'EQUAL' if current == previous else 'HIGHER')
        counts[key] += 1
        previous = current
    counterfactuals = [
        forecast for item in review['cases'].values() if 'forecasts' in item
        for scenario_set in item['forecasts'].values() for scenario, forecast in scenario_set.items()
        if scenario != 'ACTUAL'
    ]
    need(counterfactuals and all(row['intent'] is None for row in counterfactuals), 'FACTOR_AUDIT_WHAT_IF_INTENT')
    return {'actual_volume_relations_jm_30m': dict(counts), 'confirmed_replay_counterfactuals': len(counterfactuals),
            'counterfactual_intents': 0, 'zero_predecessor_and_missing_volume': 'UNIT_REGRESSION'}


def box_and_top(rows, lock):
    full = holding.factor_points(rows, '30m')
    index = {point.bar_end: i for i, point in enumerate(full)}
    need(len(index) == len(rows), 'FACTOR_AUDIT_STRUCTURE_CLOCK')
    phases, boxes, used_top = Counter(), {}, set()
    for i, point in enumerate(full):
        phases[point.range_phase] += 1
        if point.known_range:
            need(point.known_range.lower_proof.confirmed_bar_end < point.bar_end, 'FACTOR_AUDIT_BOX_LOOKAHEAD')
        if point.formed_range:
            formed = point.formed_range
            need(formed.lower_proof.confirmed_bar_end == point.bar_end and formed.lower_proof.lower < formed.upper,
                 'FACTOR_AUDIT_BOX_FORMATION')
            old = boxes.get(formed.box_id)
            if old is not None:
                need(formed.revision == old.revision + 1 and formed.lower_proof.confirmed_at > old.lower_proof.confirmed_at,
                     'FACTOR_AUDIT_BOX_REVISION')
                phases['BOX_REVISION'] += 1
            boxes[formed.box_id] = formed
            phases['BOX_CONFIRMED_OR_REVISED'] += 1
        if i and full[i - 1].known_range and not point.known_range:
            phases['BOX_INACTIVE'] += 1
        if point.first_close_below_range:
            boundary = point.known_range.lower_proof.lower
            need(D(rows[i - 1]['close']) >= boundary > D(rows[i]['close']), 'FACTOR_AUDIT_BOX_FIRST_CLOSE')
            phases['FIRST_CLOSE_BELOW_BOX'] += 1
        if point.newly_confirmed_top:
            proof = point.newly_confirmed_top
            need(proof.confirmed_bar_end == point.bar_end and index[proof.second_bar_end] + 2 == i
                 and proof.first_high < proof.second_high and proof.first_dif > proof.second_dif,
                 'FACTOR_AUDIT_TOP_CONFIRMATION')
            phases['TOP_CONFIRMED'] += 1
        if point.later_death_top:
            proof = point.later_death_top
            need(point.cross == 'DEATH' and proof.confirmed_bar_end < point.bar_end and proof.evidence_id not in used_top,
                 'FACTOR_AUDIT_TOP_DEATH_CLOCK')
            used_top.add(proof.evidence_id)
            phases['LATER_DEATH_AFTER_TOP'] += 1
    cases = {}
    for case in ('B8', 'B9'):
        seal = lock['cases'][case]
        points = []
        for at, archived in zip(seal['cutoffs'], seal['factor_at_cutoff'], strict=True):
            i = index[datetime.fromisoformat(at)]
            same_prefix = holding.factor_points(rows[:i + 1], '30m')
            need(full[i] == same_prefix[-1] and _wire(asdict(full[i])) == archived, f'FACTOR_AUDIT_{case}_PREFIX')
            points.append(archived)
        cases[case] = points
    need(cases['B8'][-1]['first_close_below_range'] and cases['B9'][-1]['later_death_top'],
         'FACTOR_AUDIT_OWNER_MARKS')
    return {'bars': len(rows), 'counts': dict(phases), 'verified_original_chart_cases': cases}


def check_profiles():
    profile_path = ROOT / prior.PROFILES
    archived = json.loads(profile_path.read_bytes())
    rebuilt = build_profile(ROOT / prior.TRAINING, prefix_path=ROOT / PREFIX)
    need(_wire(rebuilt) == archived, 'FACTOR_AUDIT_90_PROFILE_MISMATCH')
    review = reviewed_profiles_replay()
    expected_answer_scopes = {
        (fact['product'], fact['frequency'], fact['side']): detail['facts']['contract']
        for case in review['cases'].values() for detail in case['panels'].values()
        for fact in (detail['facts']['scope'],)
    }
    reports = []
    unknown_higher = Counter()
    for group in archived['cells']:
        for side, fact in group['directions'].items():
            scope = (group['product'], group['frequency'], side)
            labels = expected_answer_scopes.get(scope)
            upper = fact['marginal'].get('higher_trend', {})
            for state, count in upper.items():
                unknown_higher[state] += count
            reports.append({'product': scope[0], 'frequency': scope[1], 'side': side,
                            'crosses': fact['crosses'], 'case_pair_contract': labels,
                            'case_labels': ['NEAR', 'FAR'] if labels else [],
                            'original_general_boundary': 'UNCONFIRMED',
                            'higher_missing': upper.get('SOURCE_UNAVAILABLE', 0),
                            'higher_not_applicable': upper.get('NO_HIGHER_FREQUENCY', 0),
                            'research_pullback_cases': fact['continuous_prefix']['pullback_or_rebound']['qualified_hold'],
                            'research_swing_directions': fact['continuous_prefix']['structure']['structure_direction']})
    need(len(reports) == 90 and sum(bool(row['case_pair_contract']) for row in reports) == 3,
         'FACTOR_AUDIT_LABEL_SCOPE_CHANGED')
    return archived, reports, dict(unknown_higher)


def execution_coverage(profile):
    coverage = json.loads(approval02._checked_bytes(ROOT, COVERAGE, COVERAGE_SHA))
    terms = json.loads(approval02._checked_bytes(ROOT, EXECUTION, EXECUTION_SHA))
    need(len(coverage['products']) == len(terms['products']) == 15, 'FACTOR_AUDIT_EXECUTION_SCOPE')
    market_products = {row['product']: row for row in coverage['products']}
    for cell in profile['cells']:
        product = market_products[cell['product']]
        freq = cell['frequency']
        records = product['frequencies'][freq]
        need(product['mapping_status'] == 'VERIFIED' and len(records) == len(cell['segments'])
             and all(row['market_status'] == 'VERIFIED' and row['expected'] == row['price_bars']
                     and not row['quality_breaks'] and not row['nonpositive_price_endpoints'] for row in records)
             and [(s['contract'], s['since'], s['through']) for s in cell['segments']]
             == [(r['contract'], r['selected_since'], r['selected_through']) for r in records],
             'FACTOR_AUDIT_RANK1_SOURCE_MISMATCH')
    main = [segment for row in coverage['products'] for segment in row['frequencies']['1m']]
    old = [segment for row in coverage['products'] for segment in row['outgoing_leg_minutes']]
    need(all(row['market_status'] == 'VERIFIED' and row['expected'] == row['price_bars'] for row in main),
         'FACTOR_AUDIT_MAIN_MINUTE_GAP')
    max_unknown = Counter()
    for row in terms['products']:
        max_unknown.update(row['maximum_order_quantity_unreported'])
    return {'price_cells': len(profile['cells']), 'rank1_segments': len(main),
            'rank1_1m_bars': sum(row['price_bars'] for row in main), 'rank1_days': sum(r['trading_day_count'] for r in main),
            'outgoing_switch_days': len(old), 'outgoing_status': dict(Counter(r['market_status'] for r in old)),
            'retrospective_max_order_quantity_missing': dict(max_unknown),
            '15m_scope': 'NOT_A_FROZEN_FIRST_FOLD_FACTOR_FREQUENCY',
            'complete_original_execution': 'UNVERIFIED'}


def replay():
    tapes, open_sources = holding.read_archive()
    owner = approval02.read_answers()
    b_lock = approval02.DIRECTORY / '02/b/input-lock.json'
    b_evidence = json.loads(approval02._checked_bytes(ROOT, b_lock, owner['source_sha256'][str(b_lock)]))
    need(b_evidence['sources'] == open_sources, 'FACTOR_AUDIT_OPEN_SOURCE_MISMATCH')
    profile, groups, higher = check_profiles()
    factors = {
        'F1': {frequency: replay_lines(rows, frequency) for frequency, rows in tapes.items()},
        'F2': {'upper_context_counts': higher, 'original_ema': 'THS_SMA_INITIALIZED_EMA21',
               'adjacent_ema_change': 'EMA21_T_MINUS_EMA21_PREVIOUS',
               'trend_direction': 'RESEARCH_5_POINT_OLS_OVER_WILDER_ATR14'},
        'F3': audit_volume(tapes['30m'], reviewed_entry_replay()),
        'F4': {frequency: price_summary(tapes[frequency], frequency) for frequency in ('30m', '60m', '1d')},
        'F5': box_and_top(tapes['30m'], b_evidence),
        'F6': execution_coverage(profile),
        'F7': {'profile_hash': profile['profile_hash'], 'training_hash': profile['training_hash'],
               'profile_bytes_sha256': sha256((ROOT / prior.PROFILES).read_bytes()).hexdigest(),
               'continuous_research_bars': sum(sum(row['continuous_frames'].values()) for row in
                                               profile['continuous_prefix_source']['products'].values()),
               'crosses': sum(row['crosses'] for row in groups), 'direction_groups': len(groups)},
        'F8': {'scoped_pairs': sum(bool(row['case_pair_contract']) for row in groups),
               'groups_without_confirmed_pair': sum(not row['case_pair_contract'] for row in groups),
               'cases_are_post_hoc': True, 'groups': groups},
    }
    report = {'version': VERSION, 'mode': 'OPENED_DATA_FACTOR_AUDIT', 'approved_jm_archive_end': holding.THROUGH,
              'approved_jm_source_hashes': open_sources, 'production_read_performed': False,
              'decision_thresholds_changed': False, 'findings': factors}
    return _wire({**report, 'audit_hash': payload_hash(report)})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', required=True, type=Path)
    args = parser.parse_args()
    report = replay()
    with args.output.open('x', encoding='utf-8') as stream:
        json.dump(report, stream, ensure_ascii=False, indent=2, allow_nan=False)
        stream.write('\n')
    print('ORIGINAL_FACTORS_AUDITED', report['audit_hash'])


if __name__ == '__main__':
    main()
