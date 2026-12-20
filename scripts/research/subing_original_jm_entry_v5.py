"""Replay owner review 01 entry examples from unchanged question and market seals."""
from __future__ import annotations

import argparse
from dataclasses import asdict, replace
from datetime import datetime
from decimal import Decimal
import json
from pathlib import Path

from guiyi_quant.subing_original_entry_v4 import NearZeroReview
from guiyi_quant.subing_original_entry_v5 import (
    Ema21ShapeObservation, Ema21ShapeReview, POLICY, evaluate_jm_15m_long_v5,
)
from scripts.research import subing_original_batch6 as sealed
from scripts.research.subing_original_jm_entry_v4 import observation_from_rows

ROOT = Path(__file__).resolve().parents[2]
APPROVAL = ROOT / 'output/subing-original-owner-review/owner-review-01.json'
APPROVAL_SHA256 = '29238d4138f7d81d39dc8389636533552ed9269df0bdb93a43b68b37b5a1eb3b'
CHARTS = ROOT / 'output/subing-original-jm-entry-v4'


def entry_options(context, daily_rows, source):
    """Adapt a sealed prefix without consuming any review label."""
    previous, current = context[-2:]
    options = observation_from_rows(previous, current, daily_rows, source)
    o = options['observation']
    options['ema_shape_observation'] = Ema21ShapeObservation(
        o.contract, o.bar_end, o.confirmed_at, o.source_identity,
        o.previous_bar_end, o.previous_confirmed_at, o.previous_source_identity,
        Decimal(current['low']), Decimal(previous['close']),
    )
    return options


def _approval():
    raw = APPROVAL.read_bytes()
    if sealed.digest(raw) != APPROVAL_SHA256:
        raise ValueError('JM_ENTRY_V5_OWNER_APPROVAL_IDENTITY')
    approval = json.loads(raw)
    if approval['mode'] != 'OWNER_APPROVED_AFTER_DRAFT' or approval['original_blind_scoring'] is not False:
        raise ValueError('JM_ENTRY_V5_OWNER_APPROVAL_SCOPE')
    for name in ('A3', 'A4', 'A5', 'A6'):
        if approval['answers'][name]['status'] != 'APPROVED':
            raise ValueError('JM_ENTRY_V5_OWNER_ANSWER_UNAPPROVED')
    for path, expected in approval['source_sha256'].items():
        if sealed.digest((ROOT / path).read_bytes()) != expected:
            raise ValueError('JM_ENTRY_V5_OWNER_APPROVAL_SOURCE_MISMATCH')
    return approval, APPROVAL_SHA256


def _record(options, scenarios, approval, review_sha, *, review_shape=False):
    o = options['observation']
    market = evaluate_jm_15m_long_v5(**options)
    reviewed_at = datetime.fromisoformat(approval['recorded_at'])
    near = NearZeroReview(o.contract, o.bar_end, reviewed_at, review_sha, market.evidence.cross_height, 'NEAR', 'POST_HOC')
    shape = Ema21ShapeReview(o.contract, o.bar_end, reviewed_at, review_sha, o.source_identity,
                             o.previous_source_identity, 'STANDING_ABOVE_RISING', 'POST_HOC') if review_shape else None
    modes = {
        'market_only': {},
        'opt_in_market_inference': {'use_inner_support_assumption': True, 'use_ema_shape_assumption': True,
                                    'use_lower_volume_observe_assumption': True},
        'given_owner_technical_review': {'near_zero': near, 'ema_shape': shape, 'use_ema_shape_assumption': True},
    }
    return {mode: {scenario: asdict(evaluate_jm_15m_long_v5(**options, **settings, volume_scenario=scenario))
                   for scenario in scenarios} for mode, settings in modes.items()}


def entry_review_regression():
    approval, review_sha = _approval()
    cases = {}
    lock_path = CHARTS / 'questions-model-lock.json'
    lock = json.loads(lock_path.read_bytes())
    charts = json.loads((CHARTS / 'questions.json').read_bytes())
    if charts['question_lock_sha256'] != sealed.digest(lock_path.read_bytes()):
        raise ValueError('JM_ENTRY_V5_QUESTION_LOCK_MISMATCH')
    for chart in charts['questions']:
        if sealed.digest((CHARTS / f"{chart['id'].lower()}.png").read_bytes()) != chart['image_sha256']:
            raise ValueError('JM_ENTRY_V5_QUESTION_IMAGE_MISMATCH')
    for sample in lock['cases']:
        case = sample['id']
        source = lock['source_sha256']
        dailies = [{**row, 'ema21': row['ema']} for row in sample['daily_context']]
        options = entry_options(sample['context'], dailies, source)
        scenarios = ('ACTUAL', 'EQUAL_PREVIOUS')
        if case == 'A4':
            scenarios += ('NINETY_PERCENT_PREVIOUS',)
        cases[case] = {'cutoff': sample['cutoff'], 'owner': approval['answers'][case],
                       'scope': 'INTERSECTION_ONLY' if case == 'A3' else 'ENTRY',
                       'results': _record(options, scenarios, approval, review_sha, review_shape=case == 'A5')}
    last_day = ROOT / 'output/subing-original-batch6/blind/case-01.json'
    rejected = ROOT / 'output/subing-original-batch6/blind/case-02.json'
    accepted = ROOT / 'output/subing-original-full-blind/case-2026-03-02.json'
    for name, case_path in (('A6-2026-02-13', rejected), ('A6-2026-03-02', accepted)):
        raw = case_path.read_bytes()
        case = json.loads(raw)
        owner_raw = case_path.with_name(f'{case_path.stem}-owner-seal.json').read_bytes()
        if json.loads(owner_raw)['case_sha256'] != sealed.digest(raw):
            raise ValueError('JM_ENTRY_V5_HISTORICAL_CASE_MISMATCH')
        source = sealed.digest(raw)
        dailies = case.get('daily_context')
        if dailies is None:
            earlier_raw = last_day.read_bytes()
            earlier = json.loads(earlier_raw)['prior_daily']
            dailies = (earlier, case['prior_daily'])
        options = entry_options(case['context'], dailies, {'15m.json': source, '1d.json': source})
        if name == 'A6-2026-02-13':
            earlier, later = options['daily_context']
            earlier_source = f'{sealed.digest(earlier_raw)}:{earlier.bar_end.isoformat()}'
            options['daily_context'] = (replace(earlier, source_identity=earlier_source), later)
        cases[name] = {'cutoff': case['cutoff'], 'owner': approval['answers']['A6'],
                       'historical_owner_seal_sha256': sealed.digest(owner_raw),
                       'results': _record(options, ('ACTUAL', 'EQUAL_PREVIOUS'), approval, review_sha)}
    return {'policy': POLICY, 'owner_review_sha256': review_sha, 'original_blind_scoring': False,
            'mode': 'POST_ANSWER_ENTRY_REGRESSION', 'cases': cases}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--output', type=Path)
    args = p.parse_args()
    content = (json.dumps(entry_review_regression(), ensure_ascii=False, indent=2, sort_keys=True, default=str) + '\n').encode()
    if args.output:
        sealed.publish(args.output, content)
        print(args.output)
    else:
        print(content.decode(), end='')


if __name__ == '__main__':
    main()
