"""Frozen holdout diagnostics for JM 30m/60m and SA 30m shorts."""

from collections import Counter
from fractions import Fraction
import json
from pathlib import Path

from guiyi_quant.subing_original_short_entry import evaluate_short_entry
from scripts.research import subing_original_blind_score18 as scoring
from scripts.research import subing_original_owner18 as owner
from scripts.research import subing_original_short_comparison as comparison
from scripts.research import subing_original_short_inputs as archive


POLICY = 'subing_original_short_entry23_conditions_v1'
OWNER = 'f4bc24c2df950004dd9d2b33da0a5d0c25a4f9c5021b34578a8b7787d9a7d071'
SCENARIOS = ('actual', 'equal')
ACTIONS = {'开空': 'OPEN_SHORT', '观察': 'OBSERVE', '放弃': 'DO_NOT_OPEN'}
GEOMETRY = {'近零': 'NEAR', '偏远': 'FAR'}


def _down(current, previous):
    close, ema, older = (comparison.numeric(row, key) for row, key in
                         ((current, 'close'), (current, 'ema21'), (previous, 'ema21')))
    return None if None in (close, ema, older) else close < ema < older


def _facts(event):
    o = comparison.observation(event)
    context, higher = event['context'], event['higher']
    if (context[-1]['source_identity'] != event['event_id'] or context[-1]['owned'] is not True
            or set(higher) != set(archive.HIGHER[event['frequency']])):
        raise ValueError('ENTRY23_CURRENT_SOURCE_DRIFT')
    archive._validate_rows(event, context, event['frequency'], upper=False)
    for frequency, rows in higher.items():
        archive._validate_rows(event, rows, frequency, upper=True)
    if archive.rebuild_cross(event) != event['facts'] or archive._qualification(event) != event['qualification']:
        raise ValueError('ENTRY23_PREFIX_DRIFT')
    local_down = _down(context[-1], context[-2])
    daily = higher.get('1d', ())
    daily_down = _down(daily[-1], daily[-2]) if o.daily is not None and len(daily) >= 2 else None
    ratio = Fraction(o.volume) / Fraction(o.previous_volume) if (
        o.volume is not None and o.volume > 0 and o.previous_volume is not None and o.previous_volume > 0) else None
    info = {name: event[name] for name in ('product', 'contract', 'frequency', 'side', 'trading_day', 'event_id')}
    return o, dict(info, bar_end=o.bar_end.isoformat(), input_sha256=comparison.digest(comparison.encoded(event)),
                   height=str(comparison.numeric(event['facts'], 'height_points')), close=None if o.close is None else str(o.close),
                   local_down=local_down, daily_down=daily_down, ratio=None if ratio is None else str(ratio),
                   gaps=event['qualification']['gaps'])


def freeze_model():
    """Rebuild all 14 known chart labels from their answer and question identities."""
    data = archive.load(expected_sha256=comparison.ARCHIVE)
    events = data['events']
    comparison.original_anchors(events)
    prior = json.loads(comparison.checked('output/subing-original-owner-review/03/replay.json', comparison.REVIEW))
    examples = []
    for code in ('C3', 'C4', 'C5'):
        for panel, cell in prior['profiles']['cases'][code]['panels'].items():
            _, evidence = _facts(events[cell['facts']['signal_source']])
            # C3 action answers assumed independently satisfied entry conditions.
            given = {'actual': 'OBSERVE', 'equal': 'OPEN_SHORT'} if (code, panel) == ('C3', 'A') else (
                {'equal': 'DO_NOT_OPEN'} if (code, panel) == ('C3', 'B') else {})
            examples.append(dict(evidence, id=f'{code}-{panel}', geometry=cell['intersection_label'],
                                 source=cell['review_source_id'], actions={}, given_actions=given))

    raw = {key: value for key, value in owner._archive().items() if key in scoring.K_IDS}
    _, reviewed, pending = owner._choices(raw)
    seal, _, selected = comparison.verify()
    first_received = min((receipt.recorded_at for _, receipt in raw.values()), default=None)
    if (seal != scoring.SEAL05 or tuple(c['id'] for c in reviewed) != scoring.K_IDS or pending
            or any(receipt.digest != OWNER for _, receipt in raw.values())):
        raise ValueError('ENTRY23_OWNER_APPROVAL_UNVERIFIED')
    # Validate 05 response order and identities only. The 04 scorer is never invoked.
    old = scoring._score05(reviewed, lock_prefix=seal[:12], received_at=first_received)
    if old['disposition'] != 'COMPLETE':
        raise ValueError('ENTRY23_OWNER_ANSWERS_INCOMPLETE')
    for cell, event in zip(reviewed, selected, strict=True):
        if cell['seen'] or cell['near'] not in GEOMETRY or any(cell[lane] not in ACTIONS for lane in SCENARIOS):
            raise ValueError('ENTRY23_INVALID_SHORT_ANSWER')
        _, evidence = _facts(event)
        examples.append(dict(evidence, id=cell['id'], source=f'{OWNER}:{cell["id"]}', geometry=GEOMETRY[cell['near']],
                             actions={lane: ACTIONS[cell[lane]] for lane in SCENARIOS}, given_actions={}))
    if len({(row['contract'], row['frequency'], row['bar_end']) for row in examples}) != 14:
        raise ValueError('ENTRY23_DUPLICATE_PHYSICAL_CHART')
    model = dict(policy=POLICY, market_sha256=comparison.ARCHIVE, prior_review_sha256=comparison.REVIEW,
                 short05_seal_sha256=seal, answer_sha256=OWNER, answer_at=first_received.isoformat(),
                 code_sha256=comparison.digest(Path(__file__).read_bytes()), examples=examples)
    return dict(model, model_sha256=comparison.digest(comparison.encoded(model)))


def _model_identity(model):
    digest = comparison.digest(comparison.encoded({key: value for key, value in model.items() if key != 'model_sha256'}))
    if (model['policy'], model['market_sha256'], model['answer_sha256'], model['model_sha256']) != (
        POLICY, comparison.ARCHIVE, OWNER, digest,
    ):
        raise ValueError('ENTRY23_MODEL_DIGEST')


def _scope(row):
    return row['product'], row['frequency'], row['side']


def _signed_pair(row):
    return Fraction(row['height']), Fraction(row['close'])


def _dominates(target, donor, label):
    h, close = _signed_pair(target)
    prior, old_close = _signed_pair(donor)
    if not h * prior > 0:
        return False
    a, b = (abs(h), abs(h) / close), (abs(prior), abs(prior) / old_close)
    return all(left <= right if label == 'NEAR' else left >= right for left, right in zip(a, b, strict=True))


def _matching_donors(facts, examples):
    return tuple(row for row in examples if _scope(row) == _scope(facts)
                 and row['trading_day'] != facts['trading_day'] and row['event_id'] != facts['event_id'])


def _decision(o, facts, near, donors, near_support, *, lane, strict):
    ratio = Fraction(facts['ratio']) if facts['ratio'] is not None and lane == 'actual' else (
        Fraction(1) if facts['ratio'] is not None else None)
    quantity = o.volume if lane == 'actual' else o.previous_volume

    def result(status, reason, matched=()):
        return dict(status=status, reasons=(reason,), geometry='UNPROVEN' if strict else near,
                    actual_volume=o.volume, previous_volume=o.previous_volume,
                    evaluated_volume=quantity if ratio is not None else None, volume_ratio=str(ratio) if ratio is not None else None,
                    counterfactual=lane == 'equal', intent=None, donors=tuple(row['id'] for row in matched),
                    donor_sources=tuple(row['source'] for row in matched))

    if strict:
        baseline = evaluate_short_entry(o, as_of=o.confirmed_at, equal_volume=lane == 'equal')
        status = 'DO_NOT_OPEN' if baseline.status == 'NO_OPEN_SHORT' else baseline.status
        return result(status, baseline.reasons[0])
    if facts['gaps'] or ratio is None or None in (facts['local_down'], facts['daily_down']):
        return result('WAIT_EVIDENCE', 'COMPLETED_SAME_CONTRACT_PREFIX_DIRECTION_OR_VOLUME_UNPROVEN')
    if near == 'UNPROVEN':
        return result('WAIT_EVIDENCE', 'SIGNED_DUAL_DISTANCE_UNPROVEN_OR_CONFLICTING')
    if near == 'FAR':
        matched = tuple(row for row in donors if row['geometry'] == 'FAR'
                        and row['actions'].get(lane) == 'DO_NOT_OPEN' and _dominates(facts, row, 'FAR'))
        return (result('DO_NOT_OPEN', 'SAME_SCOPE_SAME_LANE_FAR_REFUSAL', matched) if matched
                else result('WAIT_EVIDENCE', 'FAR_GEOMETRY_WITHOUT_SAME_LANE_ACTION_ANCHOR'))
    if not (facts['local_down'] and facts['daily_down']):
        return result('WAIT_EVIDENCE', 'ACTION_DONOR_DIRECTION_CONTEXT_NOT_MATCHED')
    matched = tuple(row for row in donors if row['geometry'] == 'NEAR' and row['actions'].get(lane)
                    and row['local_down'] and row['daily_down'] and _signed_pair(row)[0] * _signed_pair(facts)[0] > 0)
    if lane == 'equal':
        actions = {row['actions'][lane] for row in matched}
        if len(actions) != 1:
            return result('WAIT_EVIDENCE', 'EQUAL_LANE_ACTION_CONFLICT' if actions else 'EQUAL_LANE_ACTION_UNPROVEN', matched)
        applicable = tuple(row for row in matched if _dominates(facts, row, 'NEAR'))
        return (result(next(iter(actions)), 'SAME_SCOPE_EQUAL_LANE_NEAR_ACTION', applicable) if applicable
                else result('WAIT_EVIDENCE', 'EQUAL_LANE_ACTION_DONOR_TOO_CLOSE_TO_ZERO'))

    def region(value):
        return (value > 1) - (value < 1)

    matched = tuple(row for row in matched if region(Fraction(row['ratio'])) == region(ratio))
    actions = {row['actions'][lane] for row in matched}
    if len(actions) != 1:
        return result('WAIT_EVIDENCE', 'ACTUAL_LANE_ACTION_CONFLICT' if actions else 'ACTUAL_LANE_VOLUME_REGION_UNPROVEN', matched)
    action, = actions
    applicable = tuple(row for row in matched if _dominates(facts, row, 'NEAR') and (
        Fraction(row['ratio']) <= ratio if ratio < 1 else ratio <= Fraction(row['ratio'])
    ))
    if not applicable:
        return result('WAIT_EVIDENCE', 'OUTSIDE_ACTUAL_LANE_ANCHORED_DISTANCE_OR_VOLUME_RANGE')
    if action == 'OPEN_SHORT':
        if _scope(facts) != ('jm', '60m', 'SHORT') or Fraction(facts['height']) >= 0 or ratio <= 1:
            return result('WAIT_EVIDENCE', 'ACTUAL_OPEN_TRANSFER_SCOPE_UNPROVEN')
        if len(near_support) < 2:
            return result('WAIT_EVIDENCE', 'SHORT22_TWO_INDEPENDENT_NEAR_GEOMETRIES_REQUIRED')
        return result(action, 'SHORT22_BOUNDED_ACTUAL_EXPANSION_RESEARCH', applicable)
    return result(action, 'ACTUAL_LANE_SAME_VOLUME_REGION_BOUNDED_RESEARCH', applicable)


def predict(event, *, model):
    """Consume a 05-shaped market event only. Even historical targets exclude their entire day."""
    _model_identity(model)
    o, facts = _facts(event)
    donors = _matching_donors(facts, model['examples'])
    distances = {label: tuple(row['id'] for row in donors if facts['close'] is not None
                             and row['geometry'] == label and _dominates(facts, row, label))
                 for label in ('NEAR', 'FAR')}
    supported = tuple(label for label, keys in distances.items() if keys)
    near = supported[0] if len(supported) == 1 else 'UNPROVEN'
    return dict(policy=POLICY, input_sha256=facts['input_sha256'], model_sha256=model['model_sha256'],
                event_id=facts['event_id'], trading_day=facts['trading_day'], scope=_scope(facts),
                geometry_donors=distances, eligible_donors=tuple(row['id'] for row in donors),
                local_down=facts['local_down'], daily_down=facts['daily_down'],
                strict={lane: _decision(o, facts, near, donors, distances['NEAR'], lane=lane, strict=True) for lane in SCENARIOS},
                research={lane: _decision(o, facts, near, donors, distances['NEAR'], lane=lane, strict=False) for lane in SCENARIOS},
                intent=None)


def replay():
    model = freeze_model()
    events = archive.load(expected_sha256=comparison.ARCHIVE)['events']
    cases, counts = {}, Counter()
    for row in model['examples']:
        output = predict(events[row['event_id']], model=model)
        for mode in ('strict', 'research'):
            for lane, label in row['actions'].items():
                action = output[mode][lane]['status']
                verdict = 'abstain' if action == 'WAIT_EVIDENCE' else 'agree' if action == label else 'differ'
                counts[f'{mode}_{lane}_{verdict}'] += 1
        cases[row['id']] = dict(output=output, owner_geometry=row['geometry'], owner_actions=row['actions'],
                                owner_given_actions=row['given_actions'])
    return dict(model_sha256=model['model_sha256'], mode='POST_ANSWER_CALIBRATION_LEAVE_TRADING_DAY_OUT',
                cases=cases, counts=dict(counts), independent_score=None, intent=None)


if __name__ == '__main__':
    print(json.dumps(replay(), default=str, sort_keys=True, ensure_ascii=False))
