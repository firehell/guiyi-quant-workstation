"""Cross-chart diagnostics for the opened calibration set. Never an executable entry."""
from collections import Counter
from fractions import Fraction
import json

from scripts.research import subing_original_calibration18 as old
from scripts.research import subing_original_short22 as study

ENTRY_SHA = '8c4d08984b40d5490b21d6d36e22a809c1b0667b4bc74d31720963119414ae80'


def _examples(charts):
    cases = {}
    for key, row in charts.items():
        facts = row['facts']
        if facts['cross']['scope'] != dict(product='jm', frequency='15m', side='LONG'):
            raise ValueError('TRANSFER22_SCOPE')
        if 'owner_review' in row:
            answer = row['owner_review']
            near = old.GEOMETRY[answer['geometry']]
            # "不开" based on slope is not a vote for waiting on volume.
            actions = [dict(action={'开多': 'OPEN', '观察': 'OBSERVE'}[answer[level]], evaluated_volume=qty)
                       for level, qty in old._lots(facts).items() if answer[level] in ('开多', '观察')]
        else:
            near, actions = row['historical_near_zero'], row['historical_owner_actions']
        cases[key] = dict(factors=facts, review_identity=key, near_zero=near, actions=actions,
                          blocked=row['market_only']['actual']['status'] == 'DO_NOT_OPEN')
    return cases


def _compare(cases):
    geometry, volume, details = Counter(), Counter(), {}
    for key, row in cases.items():
        facts = row['factors']
        day = facts['trading_day']
        donors = [other for other in cases.values() if other['factors']['trading_day'] != day
                  and old._physical(other['factors']) != old._physical(facts)]
        near, axes, zone = old._evidence(facts, donors)
        if row['near_zero']:
            geometry['ABSTAIN' if near not in ('NEAR', 'FAR') else
                     'AGREE' if near == row['near_zero'] else 'DISAGREE'] += 1
        votes = []
        for action in row['actions']:
            ratio = Fraction(action['evaluated_volume']) / Fraction(facts['previous_volume'])
            verdict = old._which(zone, ratio, 'OBSERVE', 'OPEN')
            volume['ABSTAIN' if verdict not in ('OPEN', 'OBSERVE') else
                   'AGREE' if verdict == action['action'] else 'DISAGREE'] += 1
            votes.append(dict(ratio=str(ratio), inferred=verdict, owner=action['action']))
        details[key] = dict(day=day, geometry=near, actual_geometry=row['near_zero'], volume=votes,
                            donors=sorted(d['review_identity'] for d in donors),
                            axes={name: axis['result'] for name, axis in axes.items()},
                            max_observe=zone['at_lo'], min_open=zone['at_hi'])
    return dict(geometry=geometry, volume=volume, details=details)


def replay():
    data = json.loads(study.read(study.OUT / 'entry/report.json', ENTRY_SHA))
    cases = _examples(data['charts'])
    # Keep geometry votes even if the slope veto prevents an entry.
    screened = {k: dict(row, actions=[] if row['blocked'] else row['actions']) for k, row in cases.items()}
    return dict(source=ENTRY_SHA, historical=_compare(cases), without_vetoed_volume=_compare(screened),
                independent_score=None, intent=None)


if __name__ == '__main__':
    print(json.dumps(replay(), ensure_ascii=False, indent=2))
