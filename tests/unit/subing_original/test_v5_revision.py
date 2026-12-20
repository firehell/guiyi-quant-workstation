from decimal import Decimal as D

import pytest

from scripts.research import subing_v5_revision as rev
from scripts.research.subing_v5_minute_audit import differences


def test_split_original_and_additional_minute_discrepancies():
    a = (D(9), D(11), D(8), D(10), 1, 12, 10)
    b = (D(9), D(11), D(7), D(10), 1, 13, 10)
    c = (D(9), D(12), D(7), D(10), 1, 13, 10)
    assert list(differences(a, b, c, c)) == [
        ('扩查价差', '最高价', 11, 11, 12),
        ('原有价差', '最低价', 8, 7, 7),
        ('持仓量', '持仓量', 12, 13, 13),
    ]
    assert not list(differences(a, a, a, a))


@pytest.mark.parametrize("i", range(7))
def test_revised_minutes_must_match_every_field(i):
    row = (9, 11, 8, 10, 1, 12, 10)
    with pytest.raises(ValueError, match='REFRESH_CONFLICT'):
        list(differences(row, row, row, row[:i] + (row[i]+1,) + row[i+1:]))


def test_revision_rejects_unrelated_product_or_changed_scope(monkeypatch):
    monkeypatch.setattr(rev, 'scope', lambda: {'j': {'rank': 'expected'}})
    with pytest.raises(ValueError, match='REVISION_SCOPE'):
        rev.verified_native('jm', {}, rev.BUNDLE)
    with pytest.raises(ValueError, match='REVISION_SCOPE'):
        rev.verified_native('j', {'rank':'different', 'revision':rev.VERIFIED}, rev.BUNDLE)


def test_revision_never_reuses_default_bundle_or_unverified_hash(monkeypatch, tmp_path):
    monkeypatch.setattr(rev, 'scope', lambda: {'i': {}})
    monkeypatch.setattr(rev, 'REV', tmp_path)
    monkeypatch.setattr(rev, 'BUNDLE', tmp_path.resolve()/'bundle')
    selected = {'revision': rev.VERIFIED}
    with pytest.raises(ValueError, match='REVISION_BUNDLE'):
        rev.verified_native('i', selected, tmp_path/'other')
    (tmp_path/'verified.json').write_text('{}')
    with pytest.raises(ValueError, match='REVISION_CHANGED'):
        rev.verified_native('i', selected, rev.BUNDLE)
