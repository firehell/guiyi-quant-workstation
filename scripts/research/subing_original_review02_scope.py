"""Recheck the unopened C/P decisions using prior research and archived Review 02 inputs."""

from __future__ import annotations

import argparse
from collections import Counter
from dataclasses import asdict
from datetime import date, datetime
from decimal import Decimal
import json
from pathlib import Path

from app.market_data.research_inputs import _wire, payload_hash
from guiyi_quant.subing_original.entry import EntryObservation
from guiyi_quant.subing_original.exits import ExitObservation
from guiyi_quant.subing_original_feature_review_v2 import cross_chart_facts, previous_extreme_broken, seen_labels
from scripts.research import subing_original_review02_answers as answers
from scripts.research.subing_original_feature_review_audit import audit
from scripts.research.subing_original_jm_entry_v5 import APPROVAL_SHA256
from scripts.research.subing_original_review02_portfolio import CONTEXT_BARS, position_examples, priority_examples


C_FINAL_EVIDENCE = answers.DIRECTORY / '02/c-final/evidence.json'
OLD_AUDIT = Path('output/subing-original-feature-review-audit-v2.json')
TRAINING = Path('output/subing-phase2-s03-fold01-training')
PROFILES = Path('output/subing-original-feature-profiles-final/profiles.json')


def replay_chart(chart):
    """Recompute the chart features only. A pending review supplies no technical label."""
    facts = chart['facts']
    scope = facts['scope']
    context = chart['context']
    clock = [datetime.fromisoformat(row['bar_end']) for row in context]
    at = datetime.fromisoformat(facts['confirmed_at'])
    if (
        len(clock) != CONTEXT_BARS or any(value.utcoffset() is None for value in clock)
        or any(a >= b for a, b in zip(clock, clock[1:])) or clock[-1] != at
        or not all('2023-01-01' <= row['trading_day'] <= '2023-12-31' for row in context)
        or chart['answer'] is not None or chart['reviewed_labels']
    ):
        raise ValueError('REVIEW02_UNREVIEWED_CHART_SCOPE')
    earlier, current = context[-2:]
    earlier_at, current_at = clock[-2:]
    product, frequency, side = (scope[key] for key in ('product', 'frequency', 'side'))
    contract = facts['contract']
    prior_source = facts['previous_source']
    source = facts['signal_source']
    segment, signal_clock = source.split(f':{frequency}:', 1)
    if (signal_clock != current_at.isoformat() or prior_source != f'{segment}:{frequency}:{earlier_at.isoformat()}'
            or side != 'SHORT' or current['trading_day'] != chart['trading_day']):
        raise ValueError('REVIEW02_UNREVIEWED_CHART_IDENTITY')

    entry = EntryObservation(
        product, contract, frequency, date.fromisoformat(current['trading_day']), current_at, at, source,
        cross='DEATH', dif=Decimal(str(current['dif'])), dea=Decimal(str(current['dea'])),
        previous_dif=Decimal(str(earlier['dif'])), previous_dea=Decimal(str(earlier['dea'])),
        close=Decimal(current['close']), ema21=Decimal(current['ema21']),
        volume=Decimal(current['volume']), previous_volume=Decimal(earlier['volume']),
        previous_bar_end=earlier_at, previous_confirmed_at=earlier_at, previous_source_identity=prior_source,
    )
    reproduced = cross_chart_facts(entry, as_of=at)
    if reproduced is None or _wire(asdict(reproduced)) != facts:
        raise ValueError('REVIEW02_UNREVIEWED_FACT_DRIFT')
    exit_bar = ExitObservation(
        product, contract, frequency, current_at, at, entry.close, earlier_at, Decimal(earlier['low']),
        Decimal(earlier['high']), entry.ema21,
    )
    breached = previous_extreme_broken(exit_bar, 'SHORT', as_of=at)
    if breached is not chart['short_previous_high_broken']:
        raise ValueError('REVIEW02_UNREVIEWED_PREVIOUS_HIGH_DRIFT')
    return {
        'event_id': source, 'intersection': reproduced.height_points, 'volume_ratio': reproduced.volume_ratio,
        'previous_high_broken': breached, 'reviewed_labels': sorted(seen_labels(reproduced.scope, (), as_of=at)),
        'entry_intent_created': False,
    }


def replay_c_p(evidence):
    body = {key: value for key, value in evidence.items() if key != 'evidence_hash'}
    if (evidence['evidence_hash'] != payload_hash(body)
            or evidence['window'] != ['2023-01-01', '2023-12-31']
            or set(evidence['charts']) != set(answers.UNREVIEWED_IDS[:3])):
        raise ValueError('REVIEW02_UNREVIEWED_EVIDENCE_IDENTITY')
    position, priority = position_examples(), priority_examples()
    if (_wire(position) != evidence['position'] or _wire(priority) != evidence['priority']
            or position['mode'] != 'HYPOTHETICAL_ONLY' or priority['mode'] != 'HYPOTHETICAL_ONLY'):
        raise ValueError('REVIEW02_UNREVIEWED_HYPOTHESIS_DRIFT')
    result = {}
    for key, case in evidence['charts'].items():
        charts = [replay_chart(chart) for chart in case['chart_a_b']]
        if len(charts) != 2:
            raise ValueError('REVIEW02_UNREVIEWED_CHART_PAIR_MISSING')
        result[key] = {'status': 'UNREVIEWED', 'charts': charts}
    result['P3'] = {
        'status': 'UNREVIEWED', 'comparison_reproduced': True,
        'legacy_exact_quarter': {str(row['risk_sizing']['quantity']): row['current_exact_quarter']
                                 for row in position['numbers']},
        'rounding_rule_changed': False,
    }
    result['P4'] = {
        'status': 'UNREVIEWED', 'hypothetical_comparisons_reproduced': True,
        'existing_status_without_confirmed_order': priority['without_peer_order'],
        'reviewed_order_used': False,
    }
    result['P5'] = {
        'status': 'UNREVIEWED', 'hypothetical_comparison_reproduced': True,
        'funded_opportunity_selected_from_draft': False, 'reviewed_order_used': False,
    }
    return result


def build_scope(root: Path = answers.ROOT):
    root = root.resolve()
    owner = answers.read_answers(root=root)
    prior = json.loads(answers._checked_bytes(root, answers.DIRECTORY / 'owner-review-01.json', APPROVAL_SHA256))
    if any(prior['answers'][key]['status'] != 'APPROVED' for key in ('C1', 'C2', 'P1', 'P2')):
        raise ValueError('REVIEW02_PREVIOUS_C_P_SCOPE')

    archived = json.loads((root / OLD_AUDIT).read_bytes())
    previous = audit(root / TRAINING, root / PROFILES)
    if _wire(previous) != archived:
        raise ValueError('REVIEW02_PREVIOUS_C_P_AUDIT_DRIFT')
    evidence = json.loads(answers._checked_bytes(root, C_FINAL_EVIDENCE, owner['source_sha256'][str(C_FINAL_EVIDENCE)]))
    if evidence['training_hash'] != previous['training_hash']:
        raise ValueError('REVIEW02_FIRST_FOLD_MISMATCH')
    result = {
        'answers_sha256': answers.ANSWERS_SHA256, 'page_id': owner['page_id'], 'review_id': owner['review_id'],
        'sources_verified': len(owner['source_sha256']), 'images_verified': len(owner['images_sha256']),
        'approved': list(answers.APPROVED_IDS), 'unreviewed': list(answers.UNREVIEWED_IDS),
        'original_blind_scoring': owner['original_blind_scoring'],
        'confirmed_policy_01': {
            'answers_sha256': APPROVAL_SHA256,
            'audit_hash': previous['audit_hash'],
            'chart_scopes': dict(Counter(row['selection_status'] for row in previous['c1_c2'])),
            'p1': previous['p1'], 'p2': previous['p2'],
        },
        'archived_policy_02_evidence_hash': evidence['evidence_hash'],
        'unreviewed_replay': replay_c_p(evidence),
    }
    return {**result, 'scope_hash': payload_hash(result)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', required=True, type=Path)
    args = parser.parse_args()
    scope = build_scope()
    with args.output.open('x', encoding='utf-8') as stream:
        json.dump(_wire(scope), stream, ensure_ascii=False, indent=2, allow_nan=False)
        stream.write('\n')
    print('REVIEW02_SCOPE_VERIFIED', scope['scope_hash'])


if __name__ == '__main__':
    main()
