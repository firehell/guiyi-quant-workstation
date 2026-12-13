"""A19 diagnostic. Test an ordering of two observations, without fitting thresholds."""
from collections import Counter
from fractions import Fraction
import json

from scripts.research import subing_original_transfer22 as previous


def _evidence(chart, action):
    facts = chart['factors']
    return dict(identity=chart['review_identity'], day=facts['trading_day'], source=previous.old._physical(facts),
                background=facts['daily_background'], shape=facts['local_shape'],
                slope=Fraction(facts['local_ema21_change']),
                volume=Fraction(action['evaluated_volume']) / Fraction(facts['previous_volume']),
                action=action['action'], side=Fraction(facts['cross']['height_points']) > 0,
                actual=Fraction(action['evaluated_volume']) == Fraction(facts['actual_volume']))


def _compare(points, *, same_shape):
    counts, details = Counter(), []
    for target in points:
        # No answer from the same day, no mixing the two sides of the axis.
        votes = {'OPEN': [], 'OBSERVE': []}
        for other in points:
            if (target['day'] == other['day'] or target['source'] == other['source']
                    or target['side'] != other['side'] or target['background'] != other['background']
                    or same_shape and target['shape'] != other['shape']
                    or target['actual'] != other['actual']):
                continue
            if other['action'] == 'OPEN' and all(target[k] >= other[k] for k in ('slope', 'volume')):
                votes['OPEN'].append(other['identity'])
            if other['action'] == 'OBSERVE' and all(target[k] <= other[k] for k in ('slope', 'volume')):
                votes['OBSERVE'].append(other['identity'])
        choices = [choice for choice in votes if votes[choice]]
        decision = choices[0] if len(choices) == 1 else None
        status = 'ABSTAIN' if decision is None else 'MATCH' if decision == target['action'] else 'DIFFERENCE'
        counts[status] += 1
        details.append(dict(chart=target['identity'], day=target['day'], actual=target['actual'],
                            slope=str(target['slope']), volume=str(target['volume']), votes=votes,
                            observed=target['action'], inferred=decision, verdict=status))
    return dict(counts=dict(counts), rows=details)


def replay():
    content = previous.study.read(previous.study.OUT / 'entry/report.json', previous.ENTRY_SHA)
    charts = previous._examples(json.loads(content)['charts'])
    points = [_evidence(chart, action) for chart in charts.values() if not chart['blocked']
              for action in chart['actions']]
    # A4 is hypothetical and J3 is real volume. This counterexample is not an actual-action score.
    low = [p for p in points if p['volume'] < 1]
    a, = [p for p in low if p['identity'] == 'A4']
    j, = [p for p in low if p['identity'] == 'J3' and p['actual']]
    conflict = (not a['actual'] and a['action'] == 'OBSERVE' and j['action'] == 'OPEN'
                and a['volume'] > j['volume'] and a['slope'] > j['slope'])
    return dict(scope='JM2605_15M_CALIBRATION_ONLY', source=previous.ENTRY_SHA,
                non_monotone_across_scenarios=conflict, separate_scenarios=_compare(points, same_shape=False),
                also_match_shape=_compare(points, same_shape=True), independent_score=None, intent=None)


if __name__ == '__main__':
    print(json.dumps(replay(), sort_keys=True))
