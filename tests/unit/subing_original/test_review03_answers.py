from copy import deepcopy

import pytest

from scripts.research import subing_original_review03_answers as answers


def example():
    receipt = {
        'mode': 'OWNER_APPROVED_AFTER_DRAFT', 'review_id': '20261212-03', 'page_id': '052f17b41678',
        'recorded_at': '2026-12-12T22:00:00+08:00', 'original_blind_scoring': False,
        'previous_answers_sha256': answers.previous.ANSWERS_SHA256, 'unreviewed': [],
        'answers': {key: dict(status='APPROVED', title=key, response=f'example {key}')
                    for key in answers.APPROVED_IDS},
    }
    sheet = {
        'page_id': receipt['page_id'], 'question_sha256': answers.LOCK_SHA, 'original_blind_scoring': False,
        'groups': [(group, '', [[key, key, '', f'example {key}'] for key in answers.APPROVED_IDS
                                 if key.startswith(group)]) for group in ('C', 'P', 'A')],
    }
    return receipt, sheet


def test_exact_ten_confirmations_on_new_sheet_only():
    receipt, sheet = example()
    assert tuple(receipt['answers']) == ('C3', 'C4', 'C5', 'P3', 'P4', 'P5', 'A12', 'A13', 'A14', 'A15')
    answers._verify_scope(receipt, sheet)
    assert answers.previous.UNREVIEWED_IDS == tuple(receipt['answers'])[:6]


@pytest.mark.parametrize('field,value', [
    ('page_id', '32d6b6f8268c'), ('original_blind_scoring', True), ('unreviewed', ['P3']),
    ('recorded_at', '2026-12-12T22:00:00'), ('previous_answers_sha256', 'other'),
])
def test_no_mixing_approvals_or_clock(field, value):
    receipt, sheet = example()
    with pytest.raises(ValueError, match='SCOPE_MISMATCH'):
        answers._verify_scope({**receipt, field: value}, sheet)


def test_draft_drift_duplicate_or_unapproved_row_rejected():
    receipt, sheet = example()
    clone = deepcopy(sheet)
    clone['groups'][0][2].append(clone['groups'][0][2][0])
    with pytest.raises(ValueError, match='SCOPE_MISMATCH'):
        answers._verify_scope(receipt, clone)
    for update in ({'response': 'different'}, {'status': 'UNREVIEWED'}, {'title': 'A15'}):
        changed = deepcopy(receipt)
        changed['answers']['A12'].update(update)
        with pytest.raises(ValueError, match='APPROVAL_MISMATCH A12'):
            answers._verify_scope(changed, sheet)


def test_local_review03_replay_has_no_future_labels_or_counterfactual_intents():
    if not (answers.ROOT / answers.ANSWERS).is_file():
        pytest.skip('requires the local Review 03 reply and opened charts')
    from scripts.research.subing_original_review03_replay import replay

    result = replay()
    assert tuple(result['approved']) == answers.APPROVED_IDS
    assert not any(result[key]['original_blind_scoring'] for key in ('position', 'profiles', 'entry'))
    for key, case in result['profiles']['cases'].items():
        for panel, row in case['panels'].items():
            assert row['label_at_signal_time'] is None
            assert row['intersection_label'] == ('NEAR' if panel == 'A' else 'FAR')
            assert ('scenarios' in row) == (key == 'C3')
    for case in result['entry']['cases'].values():
        for mode, scenarios in case.get('forecasts', {}).items():
            for name, decision in scenarios.items():
                if name != 'ACTUAL' or mode == 'given_retrospective_chart_review':
                    assert decision['intent'] is None
    assert result['prior_cases']['A9_A15_conditional_by_volume']['85899'] == 'OBSERVE'
    sizing = result['position']['cases']['P3']['sizes']
    assert {r['risk_sizing']['quantity']: r['new_floor'] for r in sizing} == {1: 0, 2: 0, 3: 0, 5: 1, 6: 1, 8: 2}
    assert result['position']['simulated_execution_performed'] is False
