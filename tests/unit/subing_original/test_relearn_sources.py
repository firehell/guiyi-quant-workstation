"""Archive indexing must preserve file identities and actual time bases."""
from pathlib import Path
import json

import pytest

from scripts.research import subing_relearn_sources as sources


def test_index_is_exactly_repeatable_and_rejects_overwrite(tmp_path, monkeypatch):
    store = tmp_path.resolve()
    monkeypatch.setattr(sources, 'OUT', store)
    target = store / 'receipt.json'
    sources.save(target, dict(b=2, a=1))
    sources.save(target, dict(a=1, b=2))
    with pytest.raises(ValueError, match='DRIFT'):
        sources.save(target, dict(a=2, b=2))
    assert json.loads(target.read_bytes()) == dict(a=1, b=2)
    with pytest.raises(ValueError, match='DRIFT'):
        sources.save(store.parent / 'wrong.json', {})


def test_packet_equality_never_uses_sizes_or_silently_merges_distinct_lessons(tmp_path, monkeypatch):
    root = tmp_path.resolve()
    monkeypatch.setattr(sources, 'OUT', root / 'index')
    monkeypatch.setattr(sources, 'SOURCE', root)
    monkeypatch.setattr(sources, 'ARCHIVE', root)
    for camp, count in ((1, 27), (2, 15), (3, 23)):
        d = root / f'{camp}.camp'
        d.mkdir()
        for i in range(1, count + 1):
            n = str(i) if camp == 3 and i >= 21 else f'{i:03}'
            (d / f'{n}.lesson.mp4').write_text(f'{camp}-{i:03}')
    for i in range(38):
        (d / f'{i}.docx').write_text(str(i))
    assets = [dict(course=int(p.name.split('.')[0]), name=p.name, sha256=sources.fingerprint(p))
              for p in d.iterdir()]
    (root / 'archive.json').write_text(json.dumps(dict(assets=assets)))
    (root / 'refined').mkdir()
    (root / 'refined' / 'rules.json').write_text('[]')
    monkeypatch.setattr(sources, 'review', lambda *args: ['indexed'])

    def timeline(path: Path):
        i = int(path.name.split('.')[0])
        return i + 7 if path.parent.name == '2.camp' and i < 15 else i if path.parent.name == '1.camp' else 71

    monkeypatch.setattr(sources, 'packets', timeline)
    sources.inventory(True)
    sources.inventory(False)
    rows = json.loads((sources.OUT / 'lessons.json').read_bytes())['lessons']
    assert len(rows) == 65 and rows[27]['duplicate'] == [1, 8] and not rows[27]['index']
    assert rows[41]['duplicate'] is None and rows[41]['index'] == ['indexed']
    (d / '21.lesson.mp4').write_text('changed')
    with pytest.raises(ValueError, match='DRIFT'):
        sources.inventory(False)
