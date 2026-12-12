"""Recompute accepted Review 02 JM entry charts and earlier opened calibration cases."""
from __future__ import annotations

import argparse
from dataclasses import asdict, replace
from datetime import datetime
from decimal import Decimal
import json
from pathlib import Path

from guiyi_quant import subing_original_entry_v6 as entry_module
from guiyi_quant.subing_original_entry_v4 import NearZeroReview
from guiyi_quant.subing_original_entry_v5 import Ema21ShapeReview
from guiyi_quant.subing_original_entry_v6 import (
    POLICY, ReviewedIntrabarRecovery, ReviewedVolumeContext, evaluate_jm_15m_long_v6,
)
from scripts.research import subing_original_batch6 as sealed
from scripts.research import subing_original_jm_calibration as archive
from scripts.research import subing_original_jm_entry_v5 as old_entry
from scripts.research.subing_original_jm_entry_v4 import _prefix
from scripts.research.subing_original_review02_answers import ANSWERS_SHA256, read_answers

ROOT = archive.ROOT
REVIEW_DIR = ROOT / 'output/subing-original-owner-review'
EARLIER_OWNER_PREFIX_SHA256 = 'b36033db896d9750d4b83900c39197f582445d9997638a3985cf9fdccdeb6c2c'
SCENARIOS = ('ACTUAL', 'EQUAL_PREVIOUS')
RESEARCH = {'use_inner_support_assumption': True, 'use_ema_shape_assumption': True,
            'use_lower_volume_observe_assumption': True}


def _read(path):
    raw = path.read_bytes()
    return json.loads(raw), sealed.digest(raw)


def _tech_options(options, at, source, *, near=None, shape=None, recovery=False):
    o = options['observation']
    result = {}
    if near:
        strict = evaluate_jm_15m_long_v6(**options)
        result['near_zero'] = NearZeroReview(o.contract, o.bar_end, at, source,
                                            strict.evidence.cross_height, near, 'POST_HOC')
    if shape:
        result['ema_shape'] = Ema21ShapeReview(o.contract, o.bar_end, at, source, o.source_identity,
                                               o.previous_source_identity, shape, 'POST_HOC')
    if recovery:
        result['recovery_review'] = ReviewedIntrabarRecovery(o.contract, o.bar_end, at, source, o.source_identity,
                                                              o.previous_source_identity, 'POST_HOC')
    return result


def _forecasts(options, scenarios, **technical):
    modes = {'strict_market_only': {}, 'opt_in_market_research': RESEARCH,
             'opt_in_a9_exact_points_research': RESEARCH | {'use_a9_volume_ladder_assumption': True}}
    out = {
        mode: {scenario: asdict(evaluate_jm_15m_long_v6(**options, **settings, volume_scenario=scenario))
               for scenario in scenarios}
        for mode, settings in modes.items()
    }
    if technical:
        per_scenario = technical.pop('per_scenario', {})
        out['given_retrospective_technical_review'] = {
            scenario: asdict(evaluate_jm_15m_long_v6(**options, **(RESEARCH | technical | per_scenario.get(scenario, {})),
                                                     volume_scenario=scenario))
            for scenario in scenarios
        }
    return out


def _new_cases(approval):
    charts = REVIEW_DIR / '02/a'
    lock, lock_sha = _read(charts / 'question-lock.json')
    items, items_sha = _read(charts / 'items.json')
    integrity, _ = _read(charts / 'integrity.json')
    if (lock_sha != integrity['question_lock_sha256'] or items_sha != integrity['items_sha256']
            or items != lock['items'] or lock['contract'] != archive.CONTRACT or lock['mode'] != 'OPENED_CALIBRATION_ONLY'
            or any(approval['answers'][i['id']]['response'] != i['draft'] for i in items)):
        raise ValueError('JM_ENTRY_V6_REVIEW_02_CHART_BINDING')
    at = datetime.fromisoformat(approval['recorded_at'])
    new_labels = {'A7a': 'NEAR', 'A7b': 'FAR', 'A8': 'NEAR', 'A9': 'NEAR'}
    shapes = {'A10a': 'JUST_RECLAIMED', 'A10b': 'STANDING_ABOVE_RISING'}
    cases = {}
    for key, fact in lock['facts'].items():
        item_key = key.rstrip('ab')
        artifact = charts / f'{key.lower()}.png'
        if archive.digest(artifact) != integrity['image_sha256'][artifact.name]:
            raise ValueError('JM_ENTRY_V6_REVIEW_02_IMAGE_MISMATCH')
        options = old_entry.entry_options(fact['context'], fact['daily_context'], lock['source_sha256'])
        o = options['observation']
        source = f'{ANSWERS_SHA256}:{item_key}'
        tech = _tech_options(options, at, source, near=new_labels.get(key), shape=shapes.get(key), recovery=key == 'A11')
        scenarios = ('ACTUAL',) if item_key in ('A7', 'A8') else SCENARIOS
        if key == 'A9':
            scoped_volumes = {
                'NINETY_FIVE_PERCENT_PREVIOUS': (Decimal(84128), 'INSUFFICIENT'),
                'NINETY_NINE_PERCENT_PREVIOUS': (Decimal(87670), 'ACCEPTABLE'),
            }
            scenarios += tuple(scoped_volumes)
            tech['per_scenario'] = {
                scenario: {'volume_review': ReviewedVolumeContext(
                    o.contract, o.bar_end, at, source, o.source_identity, o.previous_source_identity,
                    o.volume, o.previous_volume, quantity, scenario, assessment, 'POST_HOC',
                )} for scenario, (quantity, assessment) in scoped_volumes.items()
            }
        cases[key] = {
            'cutoff': o.bar_end, 'scope': 'INTERSECTION_ONLY' if item_key in ('A7', 'A8') else 'ENTRY',
            'approved_answer': approval['answers'][item_key]['response'], 'source_identity': source,
            'forecasts': _forecasts(options, scenarios, **tech),
        }
    return cases


def _older_open_archive():
    rows, rank1, source = archive.load_source()
    old_cal = ROOT / 'output/subing-original-batch6/entry/facts.json'
    batch6, old_cal_sha = _read(old_cal)
    if (batch6['contract'] != archive.CONTRACT or batch6['frequency'] != '15m'
            or batch6['source_sha256'] != {**source, 'rank1_mapping': archive.MAPPING_SHA}):
        raise ValueError('JM_ENTRY_V6_REVIEW_OLD_PHYSICAL_SOURCE')
    approved01, approval01_sha = old_entry._approval()
    locked01, _ = _read(old_entry.CHARTS / 'questions-model-lock.json')
    at = datetime.fromisoformat(approved01['recorded_at'])
    # Known before Review 01. The clock records when the later verified review package already existed.
    owner_cal_source = ROOT / 'docs/research/subing-original-owner-calibration.md'
    before_review02, _, _ = owner_cal_source.read_bytes().partition('## 2026-12-12 批注 02'.encode())
    if sealed.digest(before_review02) != EARLIER_OWNER_PREFIX_SHA256:
        raise ValueError('JM_ENTRY_V6_OLDER_OWNER_PREFIX_IDENTITY')
    domain_sha = EARLIER_OWNER_PREFIX_SHA256
    result = {}
    for index, (key, label, answers) in enumerate((
        ('A1', 'FAR', {'near_zero': 'FAR'}),
        ('A2', 'NEAR', {'near_zero': 'NEAR', 'ACTUAL': 'OBSERVE', 'EQUAL_PREVIOUS': 'OPEN_LONG'}),
    )):
        cutoff = archive.local({'bar_end': batch6['cases'][index]['cutoff']}).strftime('%Y-%m-%d %H:%M')
        context, daily = _prefix(rows, rank1, cutoff)
        options = old_entry.entry_options(context, daily, source)
        tech = _tech_options(options, at, f'{domain_sha}:{key}', near=label)
        result[key] = {'cutoff': options['observation'].bar_end,
                       'scope': 'INTERSECTION_ONLY' if key == 'A1' else 'ENTRY', 'answer': answers,
                       'source_sha256': old_cal_sha, 'forecasts': _forecasts(options, SCENARIOS, **tech)}
    for fact in locked01['cases']:
        key = fact['id']
        daily = [{**row, 'ema21': row['ema']} for row in fact['daily_context']]
        options = old_entry.entry_options(fact['context'], daily, locked01['source_sha256'])
        tech = _tech_options(options, at, f'{approval01_sha}:{key}', near='NEAR',
                             shape='STANDING_ABOVE_RISING' if key == 'A5' else None)
        scenarios = SCENARIOS + ('NINETY_PERCENT_PREVIOUS',) if key == 'A4' else SCENARIOS
        result[key] = {'cutoff': options['observation'].bar_end,
                       'scope': 'INTERSECTION_ONLY' if key == 'A3' else 'ENTRY',
                       'answer': approved01['answers'][key]['response'], 'source_sha256': approval01_sha,
                       'forecasts': _forecasts(options, scenarios, **tech)}
    return result


def _older_sealed_cases():
    data = ROOT / 'output'
    cases = (
        ('FEB10_FIFTH_01', 'subing-original-blind-v1/case-01'),
        ('FEB12_SIXTH_01', 'subing-original-batch6/blind/case-01'),
        ('A6_FEB13_SIXTH_02', 'subing-original-batch6/blind/case-02'),
        ('A6_MAR02_FULL_BLIND_01', 'subing-original-full-blind/case-2026-03-02'),
    )
    result = {}
    feb11 = None
    for key, path in cases:
        case, input_sha = _read(data / f'{path}.json')
        answer, answer_sha = _read(data / f'{path}-owner-seal.json')
        if (answer['case_sha256'] != input_sha or case['contract'] != archive.CONTRACT
                or case['frequency'] != '15m' or answer['near_zero'] != 'YES'):
            raise ValueError('JM_ENTRY_V6_REVIEW_SEALED_CASE_IDENTITY')
        daily = case.get('daily_context', [case['prior_daily']])
        if key == 'A6_FEB13_SIXTH_02':
            earlier, earlier_sha = feb11
            daily = (earlier, *daily)
        options = old_entry.entry_options(case['context'], daily, {'15m.json': input_sha, '1d.json': input_sha})
        if key == 'FEB12_SIXTH_01':
            feb11 = (case['prior_daily'], input_sha)
        if key == 'A6_FEB13_SIXTH_02':
            restored, current = options['daily_context']
            options['daily_context'] = (replace(restored, source_identity=f'{earlier_sha}:{restored.bar_end.isoformat()}'), current)
        tech = _tech_options(options, datetime.fromisoformat(answer['recorded_at']), answer_sha, near='NEAR')
        result[key] = {'cutoff': case['cutoff'], 'owner_seal_sha256': answer_sha,
                       'answer': {'near_zero': answer['near_zero'], 'ACTUAL': answer['actual_volume'],
                                  'EQUAL_PREVIOUS': answer['equal_volume']},
                       'forecasts': _forecasts(options, SCENARIOS, **tech)}
    return result


def replay():
    approval = read_answers()
    return {'policy': POLICY, 'owner_review_sha256': ANSWERS_SHA256, 'original_blind_scoring': False,
            'code_sha256': {path.name: archive.digest(path) for path in (Path(__file__), Path(entry_module.__file__))},
            'mode': 'POST_ANSWER_ENTRY_REGRESSION', 'review02': _new_cases(approval),
            'earlier_opened_calibration': {**_older_open_archive(), **_older_sealed_cases()}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    content = (json.dumps(replay(), ensure_ascii=False, indent=2, sort_keys=True, default=str) + '\n').encode()
    if args.output:
        sealed.publish(args.output, content)
        print(args.output)
    else:
        print(content.decode(), end='')


if __name__ == '__main__':
    main()
