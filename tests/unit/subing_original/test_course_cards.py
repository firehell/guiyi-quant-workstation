"""Check the report contract without depending on a local copy of the course."""
from collections import Counter
from hashlib import sha256

import pytest

from scripts.research import subing_course_cards as deck


@pytest.fixture
def fixture_deck(tmp_path, monkeypatch):
    digest = sha256()
    for key in sorted(deck._REVIEW):
        raw = f'# {key}标题\n\n规则身份：{key}\n\n## 动作\n动作正文\n## 例外\n例外正文\n'.encode()
        (tmp_path / f'{key}.md').write_bytes(raw)
        digest.update(f'{key}:{sha256(raw).hexdigest()}\n'.encode())
    monkeypatch.setattr(deck, 'RULES', tmp_path)
    monkeypatch.setattr(deck, 'CARDS_SHA256', digest.hexdigest())
    return tmp_path


def test_course_identity_and_scope(fixture_deck):
    rows = deck.cards()
    assert len(rows) == len({r['id'] for r in rows}) == 132
    assert {int(r['id'][1:4]) for r in rows} == set(range(1, 24))
    assert Counter(r['status'] for r in rows) == {
        '已实现明确子动作': 26, '人工补证或代理': 41, '缺规则未做': 49, '非交易主体': 16}
    assert all(set(r) == {'id', 'title', 'status', 'detail'} for r in rows)
    assert rows[0]['title'] == 'c001_r01标题' and rows[-1]['detail'].startswith('第23课')
    by_id = {r['id']: r['status'] for r in rows}
    assert by_id['c001_r03'] == deck.MISSING  # A delayed first entry is not an addition.
    assert by_id['c008_r06'] == deck.PROXY
    assert by_id['c012_r03'] == deck.ACTION
    assert by_id['c023_r05'] == deck.OTHER


def test_exception_drift_or_wrong_identity_blocks_report(fixture_deck):
    path = fixture_deck / 'c003_r01.md'
    original = path.read_text()
    path.write_text(original.replace('例外正文', '例外修改'))
    with pytest.raises(ValueError, match='CARDS_CHANGED'):
        deck.cards()
    path.write_text(original.replace('规则身份：c003_r01', '规则身份：c003_r02'))
    with pytest.raises(ValueError, match='CARD_FORMAT'):
        deck.cards()
    path.rename(fixture_deck / 'c003_r99.md')
    with pytest.raises(ValueError, match='CARDS_SCOPE'):
        deck.cards()
