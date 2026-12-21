"""Select unlabelled chart examples within first-fold scopes and audit simultaneous inputs."""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from decimal import Decimal
import json
from pathlib import Path

from app.market_data.research_inputs import _wire, payload_hash
from guiyi_quant.subing_original_feature_review_v2 import POLICY as CHART_POLICY
from guiyi_quant.subing_original_position_v2 import POLICY as POSITION_POLICY
from guiyi_quant.subing_original_priority_v2 import POLICY as PRIORITY_POLICY
from guiyi_quant.trading_universe import TRADING_PRODUCTS

from scripts.research.subing_jm_zero_axis import quantiles
from scripts.research.subing_original_feature_profiles import (
    EXPECTED_CELLS, FREQUENCIES, SIDES, read_events, read_training,
)

VERSION = 'subing_original_feature_review_audit_v1'


def _chart(event):
    frame = event['factor_frame']
    close, height = map(Decimal, (frame['close'], frame['crossing_height']))
    previous_extreme_name = 'previous_high' if event['side'] == 'SHORT' else 'previous_low'
    previous = frame[previous_extreme_name]
    breached = None
    if previous is not None:
        previous_value = Decimal(previous)
        breached = close > previous_value if event['side'] == 'SHORT' else close < previous_value
    return {
        'event_id': event['event_id'], 'contract': event['contract'], 'trading_day': event['trading_day'],
        'observed_at': event['observed_at'], 'height_points': height, 'close': close,
        'height_over_close': height / close, 'volume_ratio': frame['volume_ratio'],
        'previous_extreme': {'field': previous_extreme_name, 'value': previous, 'breached': breached},
        'review': 'UNLABELLED',
    }


def _select_scope(events):
    charts = [_chart(event) for event in events]
    distances = [abs(chart['height_points']) for chart in charts]
    cutoffs = quantiles(distances, (25, 75))
    samples = {}
    if charts and cutoffs['p25'] != cutoffs['p75']:
        samples = {
            slot: next(chart for chart, distance in zip(charts, distances) if distance == value)
            for slot, value in cutoffs.items()
        }
    return {
        'events': len(events),
        'local_absolute_height_points': cutoffs,
        'selection_status': 'UNLABELLED_CONTRAST' if samples else 'CONTRAST_UNAVAILABLE',
        'selected': samples,
        'previous_extreme': dict(Counter(
            {True: 'BREACHED', False: 'HELD', None: 'UNAVAILABLE'}[chart['previous_extreme']['breached']]
            for chart in charts
        )),
    }


def audit(training_dir, profile_path):
    training, _ = read_training(training_dir)
    profile = json.loads(profile_path.read_bytes())
    profile_body = {key: value for key, value in profile.items() if key != 'profile_hash'}
    cells = {(row['product'], row['frequency']): row for row in profile['cells']}
    if (profile['profile_hash'] != payload_hash(profile_body) or profile['training_hash'] != training['training_hash']
            or profile['event_hashes'] != training['event_hashes'] or cells.keys() != EXPECTED_CELLS
            or len(profile['cells']) != len(cells)):
        raise ValueError('ORIGINAL_REVIEW_PROFILE_IDENTITY_MISMATCH')

    simultaneous = defaultdict(list)
    records = []
    for product in TRADING_PRODUCTS:
        events = read_events(training_dir, product, training['event_hashes'][product], training['training_source'][product])
        for event in events:
            simultaneous[event['observed_at']].append(event)
        for frequency in FREQUENCIES:
            for side in SIDES:
                subset = [row for row in events if row['frequency'] == frequency and row['side'] == side]
                if len(subset) != cells[product, frequency]['directions'][side]['crosses']:
                    raise ValueError(f'ORIGINAL_REVIEW_PROFILE_COHORT_MISMATCH {product} {frequency} {side}')
                records.append({'product': product, 'frequency': frequency, 'side': side, **_select_scope(subset)})

    multiple = [rows for rows in simultaneous.values() if len({row['product'] for row in rows}) > 1]
    higher_coverage = sum(all(
        any(frame['trend_direction'] in ('UP', 'DOWN', 'NEUTRAL') for frame in row['higher_context'])
        for row in rows
    ) for rows in multiple)
    result = {
        'version': VERSION, 'window': training['window'], 'training_hash': training['training_hash'],
        'profile_hash': profile['profile_hash'], 'c1_c2': records,
        'policies': {'chart': CHART_POLICY, 'position': POSITION_POLICY, 'priority': PRIORITY_POLICY},
        'p1': {'case_positions': 'USER_ILLUSTRATION_ONLY', 'per_event_stop_and_budget': 'NOT_ARCHIVED'},
        'p2': {'coincident_cross_product_timestamps': len(multiple),
               'timestamps_with_known_upper_direction_for_each_cross': higher_coverage,
               'per_opportunity_same_time_funding': 'NOT_ARCHIVED',
               'reviewed_peer_orders': 'NOT_ARCHIVED'},
    }
    return {**result, 'audit_hash': payload_hash(result)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--training', type=Path, required=True)
    parser.add_argument('--profiles', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    report = audit(args.training, args.profiles)
    with args.output.open('x', encoding='utf-8') as stream:
        json.dump(_wire(report), stream, ensure_ascii=False, indent=2, allow_nan=False)
        stream.write('\n')
    print('ORIGINAL_FEATURE_REVIEW_AUDITED', len(report['c1_c2']), report['audit_hash'])


if __name__ == '__main__':
    main()
