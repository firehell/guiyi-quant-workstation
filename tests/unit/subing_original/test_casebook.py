from datetime import datetime
from hashlib import sha256
from pathlib import Path

import pytest

from scripts.research import subing_original_casebook as casebook


@pytest.fixture(scope='module')
def book():
    return casebook.build()


def test_archived_groups_and_sources(book):
    assert book['summary'] == {
        'approval': 38, 'legacy': 8, 'training': 27, 'early-blind': 3,
        'holding': 4, 'chain': 1, 'retrospective': 1,
    }
    assert book['independently_scoreable'] == 0
    for row in book['cases'].values():
        assert row['independent_score'] is None and row['unscorable_reasons']
        assert all(source.split('#')[0] in book['source_manifest'] for source in row['sources'])
        assert all(link['id'] in book['cases'] for link in row['related'])
    assert not any('independent-07' in p or '2027' in p for p in book['source_manifest'])


def test_c01_namespaces_and_c04_correction(book):
    cases = book['cases']
    assert cases['nov-2026/C01']['contract'] == 'JM2501'
    assert cases['oct-2026/C01']['contract'] == 'JM2605'
    assert set(casebook.search(book, 'C01')) == {'oct-2026/C01', 'nov-2026/C01'}
    assert set(casebook.search(book, '  OCT-2026/C01 ')) == {'oct-2026/C01'}
    assert cases['oct-2026/C01']['human']['earlier_actions'] is None
    assert cases['nov-2026/C04']['human']['action'] == '申请全清'
    assert '持有、暂停加仓' in cases['nov-2026/C04']['human']['later_review']['response']
    assert cases['nov-2026/S01']['cutoff'] is None and cases['nov-2026/S01']['models'] == []


def test_drafts_training_and_early_blind_keep_own_denominators(book):
    cases = book['cases']
    assert cases['approval/C3']['human']['mode'] == 'OWNER_APPROVED_AFTER_DRAFT'
    assert not any(model['mode'] == 'ORIGINAL_PREANSWER' for model in cases['early-blind/FEB10']['models'])
    assert cases['early-blind/FEB12']['models'][0]['result']['actual_volume']['status'] == 'WAIT_CONFIRMATION'
    assert cases['early-blind/FEB13']['models'][0]['result']['equal_volume']['status'] == 'WAIT_CONFIRMATION'
    assert cases['given/B1']['models'][0]['result']['status'] == 'WAIT_EVIDENCE'
    assert cases['given/B1']['models'][1]['result']['intent']['quantity'] == 1
    assert any(link['id'] == 'approval/A12' for link in cases['training/A12c']['related'])
    a9 = cases['training/A9']
    for run in a9['models'].values():
        assert all(item['inference']['intent'] is None for item in run['decisions'])
        assert any(item['review']['counterfactual'] for item in run['decisions'])


def test_march_preserves_causal_scope_and_simulated_fills(book):
    chain = book['cases']['mar-2026/JM2605']
    assert chain['input']['execution_minutes_verified'] == 181
    assert chain['models']['frozen_entry']['actual_volume']['decision']['status'] == 'WAIT_CONFIRMATION'
    assert [a['action'] for a in chain['human']['night']] == ['HOLD', 'HOLD', 'CLEAR']
    assert chain['human']['handover']['action'] == 'HANDOVER'
    assert chain['models']['given_owner_simulated_closeout']['simulated'] is True
    assert not chain['models']['given_owner_simulated_closeout']['independent_model_trade_attribution']
    assert chain['models']['post_answer_replay']['strict']['fills'] == []
    fills = chain['models']['post_answer_replay']['opt_in']['fills']
    assert [fill['action'] for fill in fills] == ['OPEN', 'CLEAR']
    assert datetime.fromisoformat(fills[0]['fill_at']) > datetime.fromisoformat(chain['cutoff'])


def test_bad_source_and_prefix_fail_closed(tmp_path):
    path = Path('evidence.txt')
    (tmp_path / path).write_text('known\n---end---\nlater')
    archive = casebook.Archive(tmp_path)
    raw = b'known\n'
    expected = sha256(raw).hexdigest()
    assert archive.raw(path, expected, prefix=b'---end---') == raw
    with pytest.raises(ValueError, match='SOURCE_DRIFT'):
        archive.raw(path, expected)
    with pytest.raises(ValueError, match='SOURCE_BOUNDARY'):
        archive.raw(path, expected, prefix=b'absent')


def test_approved_figures_bind_profiles_and_reference_only_followups(book):
    cases = book['cases']
    for key, contract, frequency in (('C3', 'JM2401', '30m'), ('C4', 'JM2305', '60m'), ('C5', 'SA2309', '30m')):
        approval = cases[f'approval/{key}']
        assert (approval['contract'], approval['frequency'], approval['side']) == (contract, frequency, 'SHORT')
        assert [chart['panel'] for chart in approval['input']['market_charts']] == ['A', 'B']
        for chart in approval['input']['market_charts']:
            training = cases[f"training/{key}:{chart['panel']}"]
            assert datetime.fromisoformat(chart['bar_end']) == datetime.fromisoformat(training['cutoff'])
            assert chart['label_at_signal_time'] is None
            assert approval['id'] in casebook.search(book, chart['bar_end_beijing'])
    scenarios = cases['approval/C3']['models'][0]['result']['A']['scenarios']
    assert scenarios['ACTUAL']['conditional_action'] == 'OBSERVE'
    assert scenarios['EQUAL_PREVIOUS']['conditional_action'] == 'OPEN_SHORT'
    assert scenarios['EQUAL_PREVIOUS']['premise']['other_entry_conditions_met']
    for approval in (case for case in cases.values() if case['group'] == 'approval'):
        if approval['input']['figures']:
            assert approval['input']['market_charts']
            assert all(len(figure['embedded_sha256']) == 64 for figure in approval['input']['figures'])
    assert len(cases['approval/A14']['input']['market_cutoffs']) == 3
    for key in ('B2', 'B6', 'P3'):
        assert not cases[f'approval/{key}']['input']['market_cutoffs']
        assert cases[f'approval/{key}']['input']['market_charts'][0]['mode'].startswith('REFERENCE_ONLY')


def test_march_unanswered_step_is_a_reference_only(book):
    chain = book['cases']['mar-2026/JM2605']
    assert len(chain['input']['steps']) == 5
    assert all(step['human'] is not None for step in chain['input']['steps'])
    reference, = chain['input']['preanswer_reference_only']
    assert reference['mode'] == 'REFERENCE_ONLY_NOT_INDIVIDUALLY_ANSWERED'
    assert reference['cutoff'] == '2026-03-02T06:15:00+00:00'  # 14:15 Beijing
    assert all(step['cutoff'] != reference['cutoff'] for step in chain['input']['steps'])
    assert reference['later_answer_source'].endswith('/owner-annotation.json')


def test_query_requires_the_published_revision(book, tmp_path):
    target = tmp_path / 'casebook.json'
    target.write_bytes(casebook.serialize(book))
    assert casebook.read_published(target, book) is book
    target.write_bytes(casebook.serialize(dict(book, identity='ORIGINAL_ANSWERED_CASEBOOK_V1')))
    with pytest.raises(ValueError, match='PUBLISHED_DIFFERS_FROM_CHECKED_ARCHIVE'):
        casebook.read_published(target, book)
