from hashlib import sha256

import pytest

from scripts.research import subing_adaptive_report58 as view


def test_all_profile_links_bound_to_same_index_and_periods():
    text = view.profiles()
    assert view.PROFILES+'.json' in text and '@DATA@' not in text
    manifest = view.p.read_index()
    assert all(item['sha256'] in text for item in manifest['segments'])
    manifest['segments'][0]['contract'] = 'JM9999'
    with pytest.raises(ValueError,match='SEGMENT'):
        view.pack(manifest,view.p.read_segment)


def test_all_accounts_link_to_checked_source_and_render_deterministically(tmp_path):
    text = view.accounts()
    assert view.BOOKS+'.json' in text and '@DATA@' not in text
    path = view.save(tmp_path,text)
    assert path.stem==sha256(text.encode()).hexdigest() and path==view.save(tmp_path,text)
    path.write_text('changed')
    with pytest.raises(ValueError,match='CONTENT'):
        view.save(tmp_path,text)
