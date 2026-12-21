from copy import deepcopy

import pytest

from scripts.research.subing_original_evidence import _merge


def example():
    receipt = dict(mode='OWNER_APPROVED_AFTER_DRAFT', original_blind_scoring=False,
                   recorded_at='2026-12-12T10:00:00+08:00', unreviewed=['C3'],
                   answers={'B8': dict(title='box', response='clear', status='APPROVED'),
                            'C3': dict(title='short', status='UNREVIEWED')})
    groups = [['group', 'jm', [['B8', 'box', 'break', 'clear', []], ['C3', 'short', 'cross', 'wait', []]]]]
    return receipt, groups


def test_approved_only_preserving_version_and_no_blind_score():
    index = {}
    receipt, groups = example()
    _merge(index, receipt, groups, '02')
    assert list(index) == ['B8']
    assert index['B8']['blind_score'] is None
    assert index['B8']['sheet'] == 'review-02.html'
    duplicate = deepcopy(index)
    with pytest.raises(ValueError, match='ANSWER_MISMATCH'):
        _merge(duplicate, receipt, groups, '03')


@pytest.mark.parametrize('change', ['pending', 'draft', 'score', 'clock', 'missing'])
def test_inconsistent_notes_cannot_be_reused(change):
    receipt, groups = example()
    if change == 'pending':
        receipt['answers']['C3']['response'] = 'wait'
    elif change == 'draft':
        groups[0][-1][0][3] = 'reduce'
    elif change == 'score':
        receipt['original_blind_scoring'] = True
    elif change == 'clock':
        receipt['recorded_at'] = '2026-12-12'
    else:
        groups[0][-1].pop()
    with pytest.raises(ValueError):
        _merge({}, receipt, groups, '02')
