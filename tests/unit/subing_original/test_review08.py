"""The eight public calibration charts cannot replace or unlock any independent question."""
from base64 import b64decode
from hashlib import file_digest, sha256
import json
from xml.etree import ElementTree

from scripts.research import subing_original_review08 as review
from scripts.research import subing_original_lesson21 as lesson


def test_review_uses_only_visible_prices_and_no_preselected_answers():
    cards = review.cards()
    assert len(cards) == 8 and [c['basis'] for c in cards] == ['SMA21']*3 + ['EMA21']*5
    assert len([c for c in cards[:3] if c['note']]) == 2
    for c in cards:
        assert c['upper_time'] < c['at']
        tree = ElementTree.fromstring(b64decode(c['image'].split(',')[1], validate=True))
        visible = ''.join(tree.itertext())
        assert c['basis'] in visible and c['at'][5:] in visible and 'OPEN_SHORT' not in visible
    raw = review.build(cards)
    assert raw == review.PAGE.read_bytes()
    assert sha256(raw).hexdigest() == '606b85af35e93b253446cd7f01a0eb191c804f105419470dadb394d2cc740c19'
    assert raw.count(b'<article ') == 8 and raw.count(b'<select>') == 16
    assert all(key not in raw for key in (b'selected', b'fetch(', b'localStorage', b'XMLHttpRequest', b'<form'))


def test_course_index_sources_are_pinned_and_ordered():
    scope = (
        ('002', 9, 'e568ce61a633910d9e248d2583efbd1601ff24e5ab926805e131e3345aef0d67'),
        ('003', 11, 'f5676df101a874e6734e035daad6261c8c5d1b7343bfc42b94a505207f4f501a'),
        ('008', 13, 'b92f46425230d29a9d2c0817db4fecbc119e11a2a4f4026dfad4fcd4a1489918'),
        ('018', 11, '2ed47bad44ffc13f273deec86ce7dae0037d7f5baae3efe712e6a80750ba9e37'),
        ('022', 11, '001252ea99aa05bb2e86de26d651b3a90f82639f5c514bda0498c26d9862d0c6'),
    )
    for n, count, pin in scope:
        group = [(lesson.OUT.parent / f'course-index/{n}-{i*300}.json').read_bytes() for i in range(count)]
        assert sha256(b''.join(group)).hexdigest() == pin
        first = json.loads(group[0])
        assert first['video'].startswith(n + '.')
        with (lesson.VIDEO.parent / first['video']).open('rb') as stream:
            assert file_digest(stream, 'sha256').hexdigest() == first['source']
        for index, raw in enumerate(group):
            clip = json.loads(raw)
            assert clip['source'] == first['source'] and clip['start'] == index*300 and clip['segments']
