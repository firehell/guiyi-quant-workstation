"""Compare frozen entry features against already answered Original charts."""
from collections import Counter, defaultdict
from datetime import datetime
from decimal import Decimal
from hashlib import sha256
import json

from scripts.research import subing_adaptive_learning41 as learning
from scripts.research import subing_original_short_comparison as short
from scripts.research import subing_original_short_inputs as archive


ROOT = learning.ROOT
INPUTS = {
    'charts': ('subing-original-evidence-37/entry/report.json',
               '3a7063f57277b0617c2a837fc8ab2969a70c9b6ed227b7d88a36e91cfc337a11'),
    'prefix': ('subing-original-evidence-35/prefix/0def551ceea247d95e58ff409bbe6b39ec95d611eb9a2327cfeb57f43cfec8cc.json',
               '0def551ceea247d95e58ff409bbe6b39ec95d611eb9a2327cfeb57f43cfec8cc'),
    'learning': ('subing-adaptive-41/learning/a04c8867f8c0366af21f4bce128debd79ad8511c82e615620b1c716bc171050c.json',
                 'a04c8867f8c0366af21f4bce128debd79ad8511c82e615620b1c716bc171050c'),
    'answers': ('subing-original-evidence-39/short/report.json',
                'fb1003d66a93fc197ef8905a2d34b154be30d9753e3bd78a90779c89e3a4b595'),
    'seal': ('subing-original-evidence-35/short/private/predictions.json',
             '69fa6734ffa773cae21ed737f7fc94906548c5e1252acbd8e812247c0656e807'),
}
AT = datetime.fromisoformat
LAST = AT('2026-03-17T01:45:00+00:00')
D = Decimal
SCOPE = ('jm', 'JM2605', '15m')


def _require(condition, code):
    if not condition:
        raise ValueError(f'CALIBRATION43_{code}')


def _load(name):
    path, digest = INPUTS[name]
    raw = (ROOT / 'output' / path).read_bytes()
    _require(sha256(raw).hexdigest() == digest, f'{name.upper()}_HASH')
    return json.loads(raw)


def _grade(label, value):
    if label is None:
        return 'NO_LABEL'
    if value in (None, 'UNPROVEN', 'WAIT_EVIDENCE'):
        return 'ABSTAIN'
    return 'MATCH' if label == value else 'DIFFERENCE'


def _physical_charts(charts, prefix, registered):
    _require(prefix and AT(prefix[-1]['bar_end']) == LAST, 'PREFIX_END')
    recorded = {}
    for window in registered['windows'].values():
        for row in window['decisions']:
            at = AT(row['at'])
            if at <= LAST:
                _require(at not in recorded, 'DECISION_DUPLICATE')
                recorded[at] = row
    targets = {AT(row['market']['bar_end']): (key, row['market'], row['group'].split(':')[0])
               for key, row in charts.items()
               if tuple(row['market'][field] for field in ('product', 'contract', 'frequency')) == SCOPE}
    _require(len(targets) == sum(chart['market']['contract'] == 'JM2605' for chart in charts.values()), 'TARGET_COUNT')
    prior, seen = defaultdict(list), {}
    for target in learning.market_crosses(prefix, contract=SCOPE[1], frequency=SCOPE[2], source=INPUTS['prefix'][1]):
        at, side, height = target['at'], target['side'], target['height']
        group = (side, (height > 0) - (height < 0))
        if at in targets:
            key, expected, chart_side = targets.pop(at)
            _require((side, height, target['close'], target['trading_day'].isoformat()) ==
                     (chart_side, D(expected['height']), D(expected['close']), expected['trading_day'])
                     and target['known_at'] <= AT(expected['confirmed_at']), 'CHART_IDENTITY')
            geometry, evidence = learning._learn(target, prior[group])
            votes = {horizon: {scale: evidence[horizon]['scales'][scale] for scale in ('price', 'atr20')}
                     for horizon in ('20', '60')}
            decision = recorded.get(at)
            if decision is not None:
                _require((decision['side'], D(decision['crossing']), D(decision['market_features']['close']),
                          decision['geometry']) == (side, height, target['close'], geometry), 'REGISTERED_IDENTITY')
                _require(at <= AT(decision['known_at']) and all(
                    result == decision['history'][horizon]['scales'][scale]
                    for horizon, by_scale in votes.items() for scale, result in by_scale.items()
                ), 'REGISTERED_GEOMETRY_VOTES')
            seen[key] = dict(geometry=geometry, price_distance=target['values']['price'], votes=votes,
                             registered=decision)
        prior[group].append(target)
    _require(not targets, 'CHART_MISSING_PHYSICAL_CROSS')
    return seen


def _upper_witness(event, item):
    frequency = '60m' if event['frequency'] == '30m' else '1d'
    rows = event['higher'].get(frequency, ())
    if len(rows) < 2 or any(row['ema21'] is None for row in rows[-2:]):
        return None
    previous, upper = rows[-2:]
    current = event['context'][-1]
    _require(AT(previous['bar_end']) <= AT(previous['confirmed_at']) < AT(upper['bar_end']) <=
             AT(upper['confirmed_at']) < AT(current['bar_end']), 'UPPER_STRICT_BEFORE')
    _require(all(row['contract'] == event['contract'] and row['frequency'] == frequency
                 for row in (previous, upper)), 'UPPER_PHYSICAL_SCOPE')
    _require((frequency, upper['bar_end'], upper['confirmed_at'], D(upper['close']), D(upper['ema21'])) ==
             (item['upper']['frequency'], item['upper']['closed_at'], item['upper']['confirmed_at'],
              D(item['upper']['close']), D(item['upper']['ema21'])), 'UPPER_IDENTITY')
    ema = D(upper['ema21'])
    return dict(frequency=frequency, known_at=upper['confirmed_at'], previous_known_at=previous['confirmed_at'],
                upper_delta=D(upper['close'])-ema, current_delta=D(current['close'])-ema,
                slope=ema-D(previous['ema21']))


def _short_charts(items, records, events):
    keys = {f'V{index:02d}' for index in range(1, 7)}
    _require(set(items) == set(records) == keys, 'SHORT_CASE_SET')
    last = max(AT(item['at']) for item in items.values())
    splits = defaultdict(list)
    for event in events.values():
        at = AT(event['observed_at'])
        if at >= last:
            continue
        height = D(event['facts']['height_points'])
        identity = tuple(event[key] for key in ('product', 'contract', 'segment_id', 'frequency', 'side'))
        splits[(*identity, height.compare(0))].append(at)
    output = {}
    for key in sorted(keys):
        item, record = items[key], records[key]
        event = events[record['event']]
        _require(record['input_sha256'] == item['input_sha256'] == short.digest(short.encoded(event))
                 and (event['product'], event['contract'], event['frequency'], event['observed_at'], event['side']) ==
                 (item['product'], item['contract'], item['frequency'], item['at'], 'SHORT')
                 and event['trading_day'][:7] in ('2023-01', '2023-02'), 'SHORT_IDENTITY')
        identity = tuple(event[field] for field in ('product', 'contract', 'segment_id', 'frequency', 'side'))
        height = D(event['facts']['height_points'])
        previous = sum(at < AT(event['observed_at']) for at in splits[(*identity, height.compare(0))])
        upper = _upper_witness(event, item)
        answer = item['answers']
        _require(set(answer) == {'near', 'actual', 'equal'} and
                 all(field['status'] == 'SCORED' for field in answer.values()), 'SHORT_ANSWER')
        reason = answer['actual']['reason']
        if reason == learning.A27 and upper is not None:
            _require(upper['upper_delta'] > 0, 'SHORT_A27_IDENTITY')
        output[key] = dict(identity=identity, at=item['at'], height=height, raw_volume_ratio=item['volume_ratio'],
                           prior_in_open_fold=previous, history_status='LISTING_PREFIX_UNPROVEN',
                           upper=upper, local_slope=item['local_ema_delta'], old_reason=reason,
                           candidate_scope='OUT_OF_SCOPE', labels={field: data['human'] for field, data in answer.items()})
    return output


def replay():
    learning.check_plan()
    charts, prefix, registered = (_load(name) for name in ('charts', 'prefix', 'learning'))
    _require(registered['plan'] == learning.PLAN and registered['policy'] == 'subing_adaptive_learning41_v1', 'LEARNING_POLICY')
    features = _physical_charts(charts['cases'], prefix['bars'], registered)
    answered, seal = (_load(name) for name in ('answers', 'seal'))
    _require(answered['seal_sha256'] == INPUTS['seal'][1], 'ANSWER_SEAL')
    short_charts = _short_charts(answered['items'], seal['data']['records'],
                                archive.load(expected_sha256=short.ARCHIVE)['events'])
    cases, counts = {}, Counter()
    for key, row in charts['cases'].items():
        market, group = row['market'], row['group']
        geometry_label = row['original_geometry']
        actual = row['actions']['actual']
        detail = features.get(key)
        decision = detail['registered'] if detail is not None else None
        geometry_grade = ('OUT_OF_SCOPE' if detail is None else _grade(geometry_label, detail['geometry']))
        outcome04 = ('OUT_OF_SCOPE' if detail is None else 'ACTION_UNPROVEN' if decision is None
                     else _grade(actual['original_action'], decision['relative04']))
        outcome05 = ('OUT_OF_SCOPE' if detail is None or not group.startswith('SHORT:') else
                     'ACTION_UNPROVEN' if decision is None else 'NON_A27' if decision['base_reason'] != learning.A27
                     else _grade(actual['original_action'], decision['trend05']))
        if geometry_label is not None:
            counts[f'geometry04:{group}:{geometry_grade}'] += 1
        if actual['original_action'] is not None:
            counts[f'actual04:{outcome04}'] += 1
        counts[f'trend05:{outcome05}'] += 1
        cases[key] = dict(contract=market['contract'], at=market['bar_end'], group=group, label_geometry=geometry_label,
                          label_actual=actual['original_action'], historical_geometry=row['geometry']['geometry'],
                          historical_lanes={lane: data['original_action'] for lane, data in row['actions'].items()
                                            if data['original_action'] is not None},
                          physical04=detail, geometry04_grade=geometry_grade, actual04_grade=outcome04,
                          trend05_grade=outcome05, volume=actual['volume'])
    return dict(scope='ALREADY_ANSWERED_RETROSPECTIVE_ONLY', independent_score=None, intent=None,
                inputs={name: digest for name, (_, digest) in INPUTS.items()} | {'short_archive': short.ARCHIVE},
                a23_correction=charts['a23'], charts=cases, short_charts=short_charts, counts=dict(counts))


if __name__ == '__main__':
    print(json.dumps(replay(), ensure_ascii=False, indent=2, sort_keys=True, default=str))
