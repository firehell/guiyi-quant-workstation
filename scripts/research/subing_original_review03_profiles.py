"""Replay Review 03 C3–C5 using only the sealed 2023 first-fold archives."""

from __future__ import annotations

from dataclasses import asdict
from datetime import datetime
from decimal import Decimal
import json

from app.market_data.research_inputs import _wire, payload_hash
from guiyi_quant import subing_original_feature_review_v3 as policy
from guiyi_quant.subing_original_feature_review_v2 import ChartScope, CrossChartFacts, CrossChartReview
from scripts.research import subing_original_review02_scope as baseline
from scripts.research.subing_original_feature_review_audit import audit
from scripts.research.subing_original_feature_profiles import read_training


ROOT = baseline.answers.ROOT
CASE_IDS = ('C3', 'C4', 'C5')
EVIDENCE_SHA256 = '9c5eaddbeaa3dfa852d546a46ecf66f37fa1614e36dc096cd4090619743e6dfe'
ITEMS_SHA256 = '336d7587f5de57b76170ac1eb7ef58ccfb6dab191adf31ee2fb28254f60a299d'


def _facts(row):
    decimals = ('height_points', 'close', 'height_over_close', 'volume_ratio', 'close_minus_ema21')
    return CrossChartFacts(
        **{key: value for key, value in row.items()
           if key not in (*decimals, 'scope', 'bar_end', 'confirmed_at')},
        scope=ChartScope(**row['scope']), bar_end=datetime.fromisoformat(row['bar_end']),
        confirmed_at=datetime.fromisoformat(row['confirmed_at']),
        **{key: Decimal(row[key]) if row[key] is not None else None for key in decimals},
    )


def replay():
    from scripts.research.subing_original_review03_answers import ANSWERS_SHA256, read_answers

    approved = read_answers()
    reviewed_at = datetime.fromisoformat(approved['recorded_at'])
    artifact = baseline.C_FINAL_EVIDENCE
    evidence = json.loads(baseline.answers._checked_bytes(ROOT, artifact, EVIDENCE_SHA256))
    items = json.loads(baseline.answers._checked_bytes(ROOT, artifact.with_name('items.json'), ITEMS_SHA256))
    previous = audit(ROOT / baseline.TRAINING, ROOT / baseline.PROFILES)
    training, _ = read_training(ROOT / baseline.TRAINING)
    if (_wire(previous) != json.loads((ROOT / baseline.OLD_AUDIT).read_bytes())
            or previous['training_hash'] != evidence['training_hash']
            or evidence['evidence_hash'] != payload_hash({k: v for k, v in evidence.items() if k != 'evidence_hash'})
            or set(evidence['charts']) != set(CASE_IDS)):
        raise ValueError('REVIEW03_PROFILE_IDENTITY_CHANGED')
    drafts = {item['id']: item['draft'] for item in items if item['id'] in CASE_IDS}
    result = {}
    for key in CASE_IDS:
        answer = approved['answers'][key]
        if answer['status'] != 'APPROVED' or answer['response'] != drafts[key]:
            raise ValueError(f'REVIEW03_PROFILE_APPROVAL_REQUIRED {key}')
        chart_group = evidence['charts'][key]
        panels = {}
        for panel, label, archived in zip(('A', 'B'), ('NEAR', 'FAR'), chart_group['chart_a_b'], strict=True):
            baseline.replay_chart(archived)
            facts = _facts(archived['facts'])
            product = facts.scope.product
            if (chart_group['event_hash'] != training['event_hashes'][product]
                    or chart_group['source_hash'] != payload_hash(training['training_source'][product])):
                raise ValueError(f'REVIEW03_PROFILE_SOURCE_CHANGED {key}')
            review = CrossChartReview(facts, reviewed_at, f'{ANSWERS_SHA256}:{key}:{panel}', label)
            case = policy.ReviewedChartCase(key, panel, review)
            confirmed = policy.case_label(facts, case, as_of=reviewed_at)
            before_review = policy.case_label(facts, case, as_of=facts.confirmed_at)
            if confirmed != label or before_review is not None:
                raise ValueError(f'REVIEW03_PROFILE_LABEL_OR_CLOCK {key} {panel}')
            record = {
                'facts': asdict(facts),
                'intersection_label': confirmed, 'label_at_signal_time': before_review,
                'review_source_id': review.source_identity, 'scope': 'CHART_ONLY',
            }
            if key == 'C3':
                prior, current = (Decimal(row['volume']) for row in archived['context'][-2:])
                volume = {'previous_volume': prior, 'actual_volume': current}
                assumed = policy.AssumedC3Context(facts.contract, True, True)
                if policy.evaluate_c3(facts, case, as_of=reviewed_at, **volume) is not None:
                    raise ValueError('REVIEW03_C3_ASSUMPTION_REQUIRED')
                record.update(
                    scope='CASE_WITH_HYPOTHETICAL_ENTRY_PREMISE',
                    without_entry_premise=None,
                    scenarios={
                        scenario: asdict(policy.evaluate_c3(facts, case, as_of=reviewed_at,
                                                          scenario=scenario, premise=assumed, **volume))
                        for scenario in ('ACTUAL', 'EQUAL_PREVIOUS')
                    },
                )
            panels[panel] = record
        result[key] = {'status': 'APPROVED', 'answer': answer['response'], 'panels': panels}
    return _wire({
        'policy': policy.POLICY, 'answers_sha256': ANSWERS_SHA256, 'reviewed_at': reviewed_at,
        'evidence_sha256': EVIDENCE_SHA256, 'items_sha256': ITEMS_SHA256,
        'first_fold_profile_audit_sha256': previous['audit_hash'],
        'first_fold_direction_groups': len(previous['c1_c2']), 'original_blind_scoring': False,
        'cases': result,
    })
