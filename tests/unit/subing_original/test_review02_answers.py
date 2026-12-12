from hashlib import sha256
import json

import pytest

from app.market_data.research_inputs import _wire, payload_hash
from scripts.research import subing_original_review02_answers as answers
from scripts.research import subing_original_review02_scope as scope


@pytest.fixture
def receipt(tmp_path, monkeypatch):
    bundle = {
        'mode': 'OWNER_APPROVED_AFTER_DRAFT', 'review_id': '20261212-02', 'page_id': '32d6b6f8268c',
        'original_blind_scoring': False, 'unreviewed': list(answers.UNREVIEWED_IDS),
        'source_sha256': {}, 'images_sha256': {}, 'answers': {},
    }

    def write(path, data):
        destination = tmp_path / path
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(data)
        return sha256(data).hexdigest()

    for path in answers.SOURCE_PATHS - answers.ITEM_GROUPS.keys():
        bundle['source_sha256'][str(path)] = write(path, b'locked source')
    for path, keys in answers.ITEM_GROUPS.items():
        items = []
        for key in keys:
            name = f'{key}.png'
            image = path.parent / name
            bundle['images_sha256'][str(image)] = write(image, key.encode())
            item = {'id': key, 'title': key, 'scenario': 'scenario', 'draft': 'draft', 'images': [name]}
            items.append(item)
            row = {'title': key, 'scenario': 'scenario', 'status': 'UNREVIEWED', 'images': [str(image)]}
            if key in answers.APPROVED_IDS:
                row.update(status='APPROVED', response='draft')
            bundle['answers'][key] = row
        bundle['source_sha256'][str(path)] = write(path, json.dumps(items).encode())

    def seal():
        new_hash = write(answers.ANSWERS, json.dumps(bundle).encode())
        monkeypatch.setattr(answers, 'ANSWERS_SHA256', new_hash)

    seal()
    return tmp_path, bundle, seal


def test_projection_excludes_all_six_unreviewed_questions(receipt):
    root, bundle, _ = receipt
    assert answers.read_answers(root=root) == bundle
    result = answers.approved_answers(root=root)
    assert tuple(result) == answers.APPROVED_IDS
    assert all('response' in answer for answer in result.values())
    assert not set(result).intersection(answers.UNREVIEWED_IDS)


@pytest.mark.parametrize('injection', ({'response': 'draft'}, {'label': 'NEAR'}, {'status': 'APPROVED'}))
def test_unreviewed_cannot_gain_an_answer_or_label_even_with_internal_hash_updated(receipt, injection):
    root, bundle, seal = receipt
    bundle['answers']['C3'].update(injection)
    seal()
    with pytest.raises(ValueError, match='REVIEW02_ANSWER_STATUS_OR_SOURCE_MISMATCH C3'):
        answers.approved_answers(root=root)


def test_approval_still_binds_response_to_approved_draft(receipt):
    root, bundle, seal = receipt
    bundle['answers']['A7']['response'] = 'changed response'
    seal()
    with pytest.raises(ValueError, match='REVIEW02_ANSWER_STATUS_OR_SOURCE_MISMATCH A7'):
        answers.approved_answers(root=root)


@pytest.mark.parametrize('artifact', ('answers', 'question', 'image'))
def test_byte_drift_stops_readback(receipt, artifact):
    root, bundle, _ = receipt
    path = {
        'answers': answers.ANSWERS,
        'question': next(iter(answers.ITEM_GROUPS)),
        'image': next(iter(bundle['images_sha256'])),
    }[artifact]
    (root / path).write_bytes((root / path).read_bytes() + b' ')
    with pytest.raises(ValueError, match='REVIEW02_SOURCE_HASH_MISMATCH'):
        answers.read_answers(root=root)


def test_unreviewed_portfolio_cases_reproduce_hypotheses_without_applying_them(monkeypatch):
    charts = {key: {'chart_a_b': [key, key]} for key in answers.UNREVIEWED_IDS[:3]}
    monkeypatch.setattr(scope, 'replay_chart', lambda key: {'event_id': key, 'entry_intent_created': False})
    evidence = _wire({
        'window': ['2023-01-01', '2023-12-31'],
        'charts': charts, 'position': scope.position_examples(), 'priority': scope.priority_examples(),
    })
    evidence['evidence_hash'] = payload_hash(evidence)
    result = scope.replay_c_p(evidence)
    assert tuple(result) == answers.UNREVIEWED_IDS
    assert {row['status'] for row in result.values()} == {'UNREVIEWED'}
    assert result['P3']['legacy_exact_quarter'] == {'1': None, '2': None, '3': None, '5': None, '6': None, '8': 2}
    assert result['P3']['rounding_rule_changed'] is False
    assert result['P4']['reviewed_order_used'] is False
    assert {row['status'] for row in result['P4']['existing_status_without_confirmed_order']} == {'WAIT_EVIDENCE'}
    assert result['P5']['funded_opportunity_selected_from_draft'] is False
