from dataclasses import replace
from datetime import UTC, datetime, timedelta
import json

import pytest

from scripts.research import subing_original_blind_score18 as scorer


SEALED = datetime(2026, 1, 1, tzinfo=UTC)
RENDERED = SEALED + timedelta(minutes=1)
RECEIVED = RENDERED + timedelta(minutes=1)
LOCK = 'a' * 64
INTAKE = dict(lock_prefix=LOCK[:12], received_at=RECEIVED)


@pytest.fixture
def papers(monkeypatch):
    long = {'N1': {'near': {'primary': 'NEAR'}},
            'N2': {'actual': {'primary': 'ABSTAIN'}},
            'N3': {'equal': {'primary': 'OPEN_LONG'}}}
    short = {question: {
        'near': {'confirmed': 'ABSTAIN', 'research': 'NEAR', 'mirror': 'FAR'},
        'actual': {'confirmed': 'ABSTAIN', 'research': 'OPEN_SHORT', 'mirror': 'OBSERVE'},
        'equal': {'confirmed': 'DO_NOT_OPEN', 'research': 'OBSERVE', 'mirror': 'OPEN_SHORT'},
    } for question in scorer.K_IDS}
    long, short = (scorer._Paper(LOCK, SEALED, RENDERED, v) for v in (long, short))
    monkeypatch.setattr(scorer, '_load04', lambda: long)
    monkeypatch.setattr(scorer, '_load05', lambda: short)
    return long, short


@pytest.mark.parametrize('paper_id', ('04', '05'))
def test_blank_never_discloses_any_prediction(papers, paper_id):
    result = getattr(scorer, '_score' + paper_id)()
    assert result['state'] == 'PENDING'
    assert result['pending'] == list(scorer.N_FIELDS if paper_id == '04' else scorer.K_IDS)
    assert all(cell == {'status': 'PENDING'} for item in result['items'].values() for cell in item.values())
    assert all(not any(stats.values()) for column in result['metrics'].values() for stats in column.values())
    assert 'prediction' not in json.dumps(result)


def test_04_only_explicit_actual_answer_reveals_the_actual_cell(papers):
    result = scorer._score04([{'id': 'N1', 'choice': '算近零'}, {'id': 'N3', 'choice': '先观察'}], **INTAKE)
    assert result['items']['N1']['near']['columns'] == {'primary': {'prediction': 'NEAR', 'outcome': 'AGREE'}}
    assert result['items']['N2']['actual'] == {'status': 'PENDING'}
    assert result['items']['N3']['equal']['columns'] == {'primary': {'prediction': 'OPEN_LONG', 'outcome': 'DISAGREE'}}
    assert 'ABSTAIN' not in json.dumps(result)
    actual = scorer._score04([{'id': 'N2', 'choice': '开多'}], **INTAKE)
    assert actual['items']['N2']['actual'] == {'status': 'SCORED', 'human': 'OPEN_LONG',
        'columns': {'primary': {'prediction': 'ABSTAIN', 'outcome': 'ABSTAIN'}}}
    assert actual['metrics']['primary']['actual'] == dict(eligible=1, agree=0, disagree=0, abstain=1)
    assert not any(actual['metrics']['primary']['near'].values())
    assert not any(actual['metrics']['primary']['equal'].values())


def test_04_chart_wide_seen_does_not_disclose_other_cells(papers):
    result = scorer._score04([{'id': 'N1', 'choice': '算近零', 'seen': True}, {'id': 'N2', 'choice': '开多'}], **INTAKE)
    assert result['items']['N2']['actual'] == {'status': 'SEEN'}
    assert all(not any(metrics.values()) for metrics in result['metrics']['primary'].values())
    assert 'prediction' not in json.dumps(result)


def test_05_keeps_columns_and_three_dimensions_independent(papers):
    scored = scorer._score05([{'id': 'K01', 'near': '近零', 'actual': '观察', 'equal': '开空'}], **INTAKE)
    assert set(scored['metrics']) == set(scorer.COLUMNS05)
    assert scored['items']['K01']['actual']['columns'] == {
        'confirmed': {'prediction': 'ABSTAIN', 'outcome': 'ABSTAIN'},
        'research': {'prediction': 'OPEN_SHORT', 'outcome': 'DISAGREE'},
        'mirror': {'prediction': 'OBSERVE', 'outcome': 'AGREE'},
    }
    assert scored['metrics']['confirmed']['actual'] == dict(eligible=1, agree=0, disagree=0, abstain=1)
    assert scored['metrics']['mirror']['near'] == dict(eligible=1, agree=0, disagree=1, abstain=0)
    assert scored['metrics']['mirror']['equal'] == dict(eligible=1, agree=1, disagree=0, abstain=0)
    assert scored['pending'] == list(scorer.K_IDS[1:])
    assert all(x == {'status': 'PENDING'} for x in scored['items']['K02'].values())


def test_05_seen_skipped_uncertain_and_missing_are_not_scored(papers, monkeypatch):
    _, short = papers
    missing = {**short.predictions, 'K03': {'near': short.predictions['K03']['near']}}
    monkeypatch.setattr(scorer, '_load05', lambda: replace(short, predictions=missing))
    result = scorer._score05([
        {'id': 'K01', 'seen': True, 'near': '近零', 'actual': '开空', 'equal': '开空'},
        {'id': 'K02', 'skipped': True},
        {'id': 'K03', 'near': '不确定', 'actual': '开空', 'equal': '放弃'},
    ], **INTAKE)
    assert all(v == {'status': 'SEEN'} for v in result['items']['K01'].values())
    assert all(v == {'status': 'UNREVIEWED'} for v in result['items']['K02'].values())
    assert result['items']['K03'] == {'near': {'status': 'UNCERTAIN'}, 'actual': {'status': 'MISSING_EVIDENCE'},
                                      'equal': {'status': 'MISSING_EVIDENCE'}}
    assert all(not any(stats.values()) for column in result['metrics'].values() for stats in column.values())
    assert 'prediction' not in json.dumps(result)


@pytest.mark.parametrize(('board', 'rows'), [
    ('04', [{'id': 'B13', 'choice': '算近零'}]),
    ('04', [{'id': 'N2', 'choice': '开空'}]),
    ('04', [{'id': 'N2', 'choice': '开多'}, {'id': 'N2', 'choice': '先观察'}]),
    ('05', [{'id': 'K02', 'actual': '开空'}]),
    ('05', [{'id': 'K01', 'skipped': True}, {'id': 'K03', 'actual': '开空'}]),
    ('05', [{'id': 'K01', 'skipped': True, 'actual': '开空'}]),
    ('05', [{'id': 'K01', 'actual': '不确定', 'direction': 'SHORT'}]),
    ('05', [{'id': 'K01', 'actual': '开多'}]),
])
def test_wrong_scope_choice_duplicate_or_order_fails_closed(papers, board, rows):
    with pytest.raises(ValueError, match='QUESTION_ORDER_OR_SCOPE|HUMAN_CHOICE'):
        getattr(scorer, '_score' + board)(rows, **INTAKE)


@pytest.mark.parametrize(('kwargs', 'reason'), [
    ({'lock_prefix': 'b' * 12, 'received_at': RECEIVED}, 'SUBMISSION_SEAL'),
    ({'lock_prefix': LOCK[:11], 'received_at': RECEIVED}, 'SUBMISSION_SEAL'),
    ({'lock_prefix': None, 'received_at': RECEIVED}, 'ANSWER_ORDER'),
    ({'lock_prefix': LOCK, 'received_at': RENDERED}, 'ANSWER_ORDER'),
    ({'lock_prefix': LOCK, 'received_at': RECEIVED.replace(tzinfo=None)}, 'ANSWER_ORDER'),
    ({'lock_prefix': LOCK, 'received_at': datetime(2060, 1, 1, tzinfo=UTC)}, 'ANSWER_ORDER'),
])
def test_receipt_must_follow_publication_with_matching_seal(papers, kwargs, reason):
    with pytest.raises(ValueError, match=reason):
        scorer._score04([{'id': 'N2', 'choice': '开多'}], **kwargs)


def test_reversed_model_seal_publication_is_rejected_even_when_blank(papers, monkeypatch):
    long, _ = papers
    monkeypatch.setattr(scorer, '_load04', lambda: replace(long, sealed_at=RECEIVED))
    with pytest.raises(ValueError, match='PUBLICATION_ORDER'):
        scorer._score04()


def test_wrong_column_cannot_masquerade_as_the_original(papers, monkeypatch):
    _, short = papers
    wrong = {**short.predictions, 'K01': {'actual': {'mirror': 'OPEN_SHORT'}}}
    monkeypatch.setattr(scorer, '_load05', lambda: replace(short, predictions=wrong))
    with pytest.raises(ValueError, match='COLUMN_SCOPE'):
        scorer._score05([{'id': 'K01', 'actual': '开空'}], **INTAKE)


@pytest.mark.parametrize('paper_id', ('04', '05'))
@pytest.mark.parametrize(('choice', 'cell_status'), [(None, 'UNREVIEWED'), ('不确定', 'UNCERTAIN')])
def test_complete_but_skipped_or_uncertain_is_not_reviewed(papers, paper_id, choice, cell_status):
    keys = tuple(scorer.N_FIELDS) if paper_id == '04' else scorer.K_IDS
    fields = ('choice',) if paper_id == '04' else scorer.DIMENSIONS
    rows = [{'id': item, 'skipped': True} if choice is None else {'id': item, **dict.fromkeys(fields, choice)}
            for item in keys]
    result = getattr(scorer, '_score' + paper_id)(rows, **INTAKE)
    assert result['state'] == 'NO_ELIGIBLE_JUDGMENT' and result['disposition'] == 'COMPLETE'
    assert result['cell_status_counts'] == {cell_status: len(keys) * len(fields)}
    assert result['pending'] == []
    assert 'prediction' not in json.dumps(result)


def test_full_disposition_with_partial_evidence_is_not_fully_reviewed(papers):
    rows = [{'id': 'N1', 'skipped': True}, {'id': 'N2', 'choice': '开多'}, {'id': 'N3', 'choice': '不确定'}]
    result = scorer._score04(rows, **INTAKE)
    assert result['state'] == 'PARTIAL' and result['disposition'] == 'COMPLETE'
    assert result['cell_status_counts'] == {'UNREVIEWED': 1, 'SCORED': 1, 'UNCERTAIN': 1}
    fully_answered = scorer._score04([{'id': 'N1', 'choice': '算近零'}, {'id': 'N2', 'choice': '开多'},
                                      {'id': 'N3', 'choice': '先观察'}], **INTAKE)
    assert fully_answered['state'] == 'REVIEWED' and fully_answered['disposition'] == 'COMPLETE'
    assert fully_answered['cell_status_counts'] == {'SCORED': 3}
