"""Fit and leave-one-chart-out replay on already opened Original entry reviews."""
from __future__ import annotations

import argparse
from collections import Counter
from dataclasses import asdict
from datetime import datetime
from decimal import Decimal
from hashlib import sha256
import json
from pathlib import Path

from guiyi_quant import subing_original_learned_entry as learned
from guiyi_quant.subing_original_feature_review_v2 import ChartScope, CrossChartFacts
from guiyi_quant.subing_original_learned_entry import EntryFactors, ReviewedEntryExample, ReviewedVolumeAction
from scripts.research import subing_original_jm_calibration as archive
from scripts.research import subing_original_jm_entry_v5 as approved01
from scripts.research import subing_original_review03_entry as review03
from scripts.research.subing_original_jm_entry_v4 import _prefix
from scripts.research.subing_original_review02_answers import ANSWERS_SHA256 as REVIEW02_ANSWERS, read_answers as read02
from scripts.research.subing_original_review03_answers import ANSWERS_SHA256 as REVIEW03_ANSWERS, read_answers as read03

ROOT = archive.ROOT
OWNER = ROOT / 'output/subing-original-owner-review'
DEFAULT_OUTPUT = ROOT / 'output/subing-original-entry-study-v2'
V6_REPLAY_SHA = '3d763ded292c292b958236ee85ff0cd9cb574627041d582eb8141391c283c936'
REVIEW03_REPLAY_SHA = '9b7a060b44b9ea04d075284b8768b570a427fb16a852c5e70a8fdb0b7fb4b93b'
EARLIER_OWNER_PREFIX_SHA = 'b36033db896d9750d4b83900c39197f582445d9997638a3985cf9fdccdeb6c2c'
REVIEW03_LOCK_SHA = '81cfe31ba6290d127c6462b52de3ca15ee33b916a2e35c8f770173ab96c8cf2c'


def _checked(path, expected):
    raw = path.read_bytes()
    if sha256(raw).hexdigest() != expected:
        raise ValueError(f'ORIGINAL_ENTRY_STUDY_SOURCE_DRIFT {path.name}')
    return json.loads(raw)


def _to_market(chart, source):
    normalized = dict(chart)
    for key in ('context', 'daily_context'):
        normalized[key] = [dict(row, ema=row.get('ema', row.get('ema21'))) for row in chart[key]]
    options = review03._options(normalized, source)
    factors = learned.market_entry_factors(**options, as_of=options['observation'].confirmed_at)
    if factors is None or ('cross_height' in chart and factors.cross.height_points != Decimal(str(chart['cross_height']))):
        raise ValueError('ORIGINAL_ENTRY_STUDY_RECOMPUTE_CROSS_MISMATCH')
    return factors


def _example(chart, source, identity, label, *, actual=None, equal=None, alternatives=()):
    factors = _to_market(chart, source)
    actions = [ReviewedVolumeAction(factors.actual_volume, False, actual)] if actual else []
    if equal:
        actions.append(ReviewedVolumeAction(factors.previous_volume, True, equal))
    actions.extend(ReviewedVolumeAction(Decimal(quantity), True, action) for quantity, action in alternatives)
    return ReviewedEntryExample(factors, identity, label, tuple(actions))


def _from_verified_archive():
    rows, rank, source = archive.load_source()
    earlier = (ROOT / 'docs/research/subing-original-owner-calibration.md').read_bytes().partition('## 2026-12-12 批注 02'.encode())[0]
    if sha256(earlier).hexdigest() != EARLIER_OWNER_PREFIX_SHA:
        raise ValueError('ORIGINAL_ENTRY_STUDY_EARLIER_OWNER_EVIDENCE_DRIFT')
    cases = {
        'A1': ('2025-12-08 13:45', 'FAR', None, None),
        'A2': ('2026-01-13 11:15', 'NEAR', 'OBSERVE', 'OPEN'),
        'ZERO-A': ('2025-12-18 14:30', 'NEAR', None, None),
        'ZERO-B': ('2026-01-07 11:15', 'NEAR', None, None),
    }
    for key, (at, label, actual, equal) in cases.items():
        context, daily = _prefix(rows, rank, at)
        yield key, _example({'context': context, 'daily_context': daily, 'cutoff': context[-1]['bar_end']},
                            source, f'{EARLIER_OWNER_PREFIX_SHA}:{key}', label, actual=actual, equal=equal)


def _from_review01():
    answer, digest = approved01._approval()
    path = approved01.CHARTS / 'questions-model-lock.json'
    lock = _checked(path, answer['source_sha256'][str(path.relative_to(ROOT))])
    cases = {'A3': (None, ()), 'A4': ('OPEN', ((47713, 'OBSERVE'),)), 'A5': ('OPEN', ())}
    for chart in lock['cases']:
        key = chart['id']
        local = dict(chart, daily_context=[dict(row, ema21=row['ema']) for row in chart['daily_context']])
        actual, alternatives = cases[key]
        yield key, _example(local, lock['source_sha256'], f'{digest}:{key}', 'NEAR', actual=actual,
                            equal='OPEN' if actual else None, alternatives=alternatives)


def _from_review02():
    approved = read02()
    relative = 'output/subing-original-owner-review/02/a/question-lock.json'
    lock = _checked(ROOT / relative, approved['source_sha256'][relative])
    cases = {
        'A7a': ('NEAR', None, ()), 'A7b': ('FAR', None, ()), 'A8': ('NEAR', 'OPEN', ()),
        'A9': ('NEAR', 'OPEN', ((84128, 'OBSERVE'), (85899, 'OBSERVE'), (87670, 'OPEN'))),
        'A10a': (None, 'OBSERVE', ()), 'A10b': (None, 'OPEN', ()), 'A11': (None, 'OBSERVE', ()),
    }
    for key, chart in lock['facts'].items():
        label, actual, alternatives = cases[key]
        identity = f'{REVIEW02_ANSWERS}:{key}'
        if key == 'A8':
            # A8 reviewed the intersection separately; DEC11 supplied the earlier two actions.
            identity += f':{EARLIER_OWNER_PREFIX_SHA}:DEC11-ENTRY'
        if key == 'A9':
            identity += f':{REVIEW03_ANSWERS}:A15'
        yield key, _example(chart, lock['source_sha256'], identity, label,
                            actual=actual, equal=actual, alternatives=alternatives)


def _from_review03(batch):
    lock = _checked(OWNER / '03/question-lock.json', REVIEW03_LOCK_SHA)
    for key, label in (('A13a', 'NEAR'), ('A13b', 'FAR'), ('A14', 'FAR')):
        chart = lock['charts'][key]
        yield key, _example(chart, lock['archive'], f'{REVIEW03_ANSWERS}:{key}', label)
    historical = _checked(OWNER / '02/replay/entry-v6.json', V6_REPLAY_SHA)['earlier_opened_calibration']
    locations = (
        ('A12a', 'FEB10_FIFTH_01', 'subing-original-blind-v1/case-01'),
        ('A12b', 'FEB12_SIXTH_01', 'subing-original-batch6/blind/case-01'),
        ('A12c', 'A6_FEB13_SIXTH_02', 'subing-original-batch6/blind/case-02'),
        ('MAR02', 'A6_MAR02_FULL_BLIND_01', 'subing-original-full-blind/case-2026-03-02'),
    )
    actions = {'NO_OPEN_LONG': 'OBSERVE', 'OPEN_LONG': 'OPEN'}
    for chart_name, key, relative in locations:
        path = ROOT / 'output' / f'{relative}-owner-seal.json'
        review_sha = historical[key]['owner_seal_sha256']
        seal = _checked(path, review_sha)
        facts = _checked(ROOT / 'output' / f'{relative}.json', seal['case_sha256'])
        if seal['near_zero'] != 'YES':
            raise ValueError(f'ORIGINAL_ENTRY_STUDY_SEALED_LABEL {key}')
        daily_sha = facts['provenance']['daily_prefix_source_sha256'] if chart_name == 'MAR02' else REVIEW03_LOCK_SHA
        chart = facts if chart_name == 'MAR02' else lock['charts'][chart_name]
        yield chart_name, _example(chart, {'15m.json': seal['case_sha256'], '1d.json': daily_sha},
                                   f'{review_sha}:{REVIEW03_ANSWERS}:A12' if chart_name != 'MAR02' else review_sha,
                                   'NEAR', actual=actions[seal['actual_volume']], equal=actions[seal['equal_volume']])
    for key in ('C3', 'C4', 'C5'):
        for side, panel in batch['profiles']['cases'][key]['panels'].items():
            raw = panel['facts']
            numeric = ('height_points', 'close', 'height_over_close', 'volume_ratio', 'close_minus_ema21')
            cross = CrossChartFacts(**(raw | {'scope': ChartScope(**raw['scope']),
                                             'bar_end': datetime.fromisoformat(raw['bar_end']),
                                             'confirmed_at': datetime.fromisoformat(raw['confirmed_at'])}
                                       | {name: Decimal(raw[name]) if raw[name] is not None else None for name in numeric}))
            factors = EntryFactors(cross, '', None, None)
            # The C3 action also assumed higher-period support. C3–C5 contribute only technical labels.
            yield f'{key}:{side}', ReviewedEntryExample(factors, panel['review_source_id'], panel['intersection_label'])


def training_cases() -> dict[str, ReviewedEntryExample]:
    approved = read03()
    batch = _checked(OWNER / '03/replay.json', REVIEW03_REPLAY_SHA)
    if batch['answers_sha256'] != REVIEW03_ANSWERS or set(approved['answers']) != set(batch['approved']):
        raise ValueError('ORIGINAL_ENTRY_STUDY_REVIEW03_SCOPE')
    return dict((*_from_verified_archive(), *_from_review01(), *_from_review02(), *_from_review03(batch)))


def _score(expected, actual):
    if actual in ('WAIT_EVIDENCE', 'UNCONFIRMED'):
        return 'ABSTAIN'
    return 'MATCH' if actual == expected else 'DIFFERENCE'


def study(cases):
    model = learned.fit_entry_model(tuple(cases.values()))
    rows = {}
    summary = {group: {name: Counter() for name in ('geometry', 'actual_action', 'counterfactual_action')}
               for group in ('training_replay', 'leave_one_chart_out')}
    for name, row in cases.items():
        holdout = learned.fit_entry_model(tuple(other for key, other in cases.items() if key != name))
        factors = row.factors
        as_of = factors.cross.confirmed_at
        result = {'training_label': asdict(row), 'runs': {}}
        for group, fitted in (('training_replay', model), ('leave_one_chart_out', holdout)):
            scored = {'geometry': None, 'decisions': []}
            actual = learned.evaluate_learned_entry(fitted, factors, as_of=as_of)
            if row.near_zero:
                verdict = _score(row.near_zero, actual.near_zero)
                scored['geometry'] = {'expected': row.near_zero, 'inferred': actual.near_zero, 'score': verdict}
                summary[group]['geometry'][verdict] += 1
            for label in row.actions:
                inference = (learned.evaluate_learned_entry(fitted, factors, as_of=as_of,
                             counterfactual_volume=label.evaluated_volume) if label.counterfactual else actual)
                verdict = _score(label.action, inference.status)
                category = 'counterfactual_action' if label.counterfactual else 'actual_action'
                summary[group][category][verdict] += 1
                scored['decisions'].append({'review': asdict(label), 'inference': asdict(inference), 'score': verdict})
            result['runs'][group] = scored
        rows[name] = result
    return model, {
        'policy': learned.POLICY, 'model_sha256': model.model_sha256, 'training_sha256': model.training_sha256,
        'classification': 'TRAINING_REPLAY_AND_LEAVE_ONE_OPENED_CHART_OUT', 'original_blind_scoring': False,
        'inference_contract': {
            'output': learned.OUTPUT_CONTRACT, 'executable': False,
            'scope': 'SEPARATE_PRODUCT_FREQUENCY_AND_SIDE',
            'geometry': 'SIGNED_INNER_NEAR_AND_OBSERVED_FAR_SPAN; AT_LEAST_TWO_CHARTS_PER_LABEL_AND_SIGN',
            'entry': 'SIGNED_CROSS_THEN_DAILY_CONTEXT_THEN_ADJACENT_VOLUME_AND_LOCAL_STRUCTURE',
            'volume': 'BOUNDED_REVIEWED_RATIO_SPAN_PER_TECHNICAL_REGIME; AT_LEAST_TWO_CHARTS_WITHOUT_CONFLICT',
            'clock': 'COMPLETED_HISTORICAL_ENDPOINT_PROXY; MODEL WAS FIT AFTER_ALL_INCLUDED_ANSWERS',
            'lone_opening_context': 'NO_GENERALIZATION', 'hypothetical_execution': False,
        },
        'label_denominators': {
            'unique_charts': len(cases), 'geometry': sum(row.near_zero is not None for row in cases.values()),
            'actual_action': sum(not action.counterfactual for row in cases.values() for action in row.actions),
            'counterfactual_action': sum(action.counterfactual for row in cases.values() for action in row.actions),
        },
        'summary': summary, 'scope_counts': {
            f'{p.scope.product}:{p.scope.frequency}:{p.scope.side}': p.training_charts for p in model.profiles
        }, 'cases': rows,
    }


def _write(path, value):
    with path.open('x', encoding='utf-8') as stream:
        json.dump(value, stream, ensure_ascii=False, indent=2, sort_keys=True, allow_nan=False, default=str)
        stream.write('\n')


def capture(output):
    model, report = study(training_cases())
    output.mkdir(parents=True, exist_ok=False)
    _write(output / 'model.json', learned.entry_model_payload(model))
    _write(output / 'report.json', report | {'code_sha256': {Path(module.__file__).name: archive.digest(Path(module.__file__))
                for module in (learned,)} | {Path(__file__).name: archive.digest(Path(__file__))}})
    return model, report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args()
    model, report = capture(args.output)
    print(model.model_sha256, report['summary'])


if __name__ == '__main__':
    main()
