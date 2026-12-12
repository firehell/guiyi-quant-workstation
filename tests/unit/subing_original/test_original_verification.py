from pathlib import Path

import pytest

from scripts.research.subing_original_verification import DOCS, tally


def test_reviewed_tally_requires_a_complete_exclusive_partition():
    criteria = (DOCS / 'subing-original-acceptance.md').read_text()
    text = (DOCS / 'subing-original-verification-07.md').read_text()
    result = tally(criteria, text)
    assert result['total'] == 40 and result['minimum'] == 36
    assert result['reviewed_pass'] + len(result['pending']) == 40
    assert result['percent'] == result['reviewed_pass'] * 2.5
    for invalid in ('', 'H8', 'R1 R1', 'R9'):
        with pytest.raises(ValueError):
            tally(criteria, text.replace('R1 R2 R4', f'{invalid} R2 R4'))


def test_recorded_evidence_links_point_to_local_files():
    import re

    page = DOCS / 'subing-original-verification-07.md'
    for name in re.findall(r'\]\(([^)]+)\)', page.read_text()):
        if name.startswith('../../output/'):
            continue
        assert (Path(page).parent / name).is_file()
