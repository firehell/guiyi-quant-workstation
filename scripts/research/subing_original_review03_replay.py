"""Run the three approved calibration groups without touching the pre-answer archives."""

from __future__ import annotations

from decimal import Decimal
from hashlib import sha256
import json
from pathlib import Path

from guiyi_quant import (
    subing_original_entry_v7, subing_original_feature_review_v3, subing_original_position_v3,
)
from scripts.research import (
    subing_original_review02_entry_replay as previous_entry,
    subing_original_review03_answers as answers,
    subing_original_review03_entry as entry,
    subing_original_review03_position as position,
    subing_original_review03_profiles as profiles,
)
from scripts.research.subing_original_review03 import ENTRY_SHA, OUTPUT, REPLAY, checked, save
from scripts.research.subing_original_batch6 import encoded


def _compare_earlier_examples(current):
    earlier = checked(REPLAY / 'entry-v6.json', ENTRY_SHA)
    if json.loads(json.dumps(previous_entry.replay(), default=str)) != earlier:
        raise ValueError('REVIEW03_BASELINE_ENTRY_DRIFT')
    old_mode = 'given_retrospective_technical_review'
    after = 'given_retrospective_chart_review'
    far = {}
    for name, row in [('A1', earlier['earlier_opened_calibration']['A1']), ('A7b', earlier['review02']['A7b'])]:
        facts = row['forecasts'][old_mode]['ACTUAL']['evidence']
        far[name] = {k: facts[k] for k in ('cross_height', 'near_zero')}
    far['A14'] = {k: current['A14']['evidence'][after][k] for k in ('cross_height', 'near_zero')}
    if any(row['near_zero'] != 'FAR' for row in far.values()):
        raise ValueError('REVIEW03_A14_ORIGINAL_CHART_MISMATCH')
    original = earlier['review02']['A9']['forecasts'][old_mode]
    new = current['A15']['forecasts'][after][subing_original_entry_v7.NINETY_SEVEN]
    actions = {}
    for result in (*original.values(), new):
        fact = result['evidence']
        if (result['intent'] is not None or fact['source_identity'] != new['evidence']['source_identity']
                or fact['previous_source_identity'] != new['evidence']['previous_source_identity']
                or Decimal(fact['actual_volume']) != 89471 or Decimal(fact['previous_volume']) != 88556):
            raise ValueError('REVIEW03_A9_SIGNAL_MISMATCH')
        actions[str(int(Decimal(fact['evaluated_volume'])))] = result['conditional_action']
    if actions != {'89471': 'OPEN_LONG', '88556': 'OPEN_LONG', '87670': 'OPEN_LONG',
                   '85899': 'OBSERVE', '84128': 'OBSERVE'}:
        raise ValueError('REVIEW03_A9_A15_SCENARIOS')
    return {'entry_v6_sha256': ENTRY_SHA, 'A14_original_charts': far,
            'A9_A15_conditional_by_volume': actions}


def replay():
    receipt = answers.read_answers()
    modules = (answers, entry, position, profiles, subing_original_entry_v7,
               subing_original_feature_review_v3, subing_original_position_v3)
    paths = [Path(__file__), *(Path(module.__file__) for module in modules)]
    opening = entry.replay()
    return {
        'mode': 'POST_ANSWER_CALIBRATION_ONLY', 'original_blind_scoring': False,
        'page_id': receipt['page_id'], 'recorded_at': receipt['recorded_at'],
        'answers_sha256': answers.ANSWERS_SHA256, 'approved': list(answers.APPROVED_IDS),
        'code_sha256': {path.name: sha256(path.read_bytes()).hexdigest() for path in paths},
        'profiles': profiles.replay(), 'position': position.replay(), 'entry': opening,
        'prior_cases': _compare_earlier_examples(opening['cases']),
    }


if __name__ == '__main__':
    target = OUTPUT / 'replay.json'
    raw = encoded(replay())
    save(target, raw)
    print(target, sha256(raw).hexdigest())
