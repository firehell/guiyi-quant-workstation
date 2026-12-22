"""The combined page is a projection of two authenticated public documents only."""
from hashlib import sha256
import json
import re

import pytest

from scripts.research import subing_breadth_review as review


def sha(raw):
    return sha256(raw.encode()).hexdigest()


def fixture(root, mutate=None):
    folder = root / review.ARCHIVE
    index = {"other": {"outcome": "REPORT_ONLY"}}
    for group, ids in review.CASES.items():
        path = folder / group / "public/index.html"
        path.parent.mkdir(parents=True)
        pin = sha(group + "-proof")
        opening = "<p>首根交易区间和随后收盘</p>" if group == "blind" else ""
        blocks = [
            f'<section data-case="{case}"><h2>{case}　公开题图</h2><svg viewBox="0 0 1 1">'
            f'<title>{case}-candle</title></svg><table><tr><td>均线</td></tr></table>'
            f'{opening}<label>OLD_CONTROL</label></section>' for case in ids
        ]
        page = f'<code id="pin">{pin}</code>' + "".join(blocks) + "<script>OLD_SCRIPT</script>"
        info = dict(scope="HISTORICAL_BLIND_PRESENTATION_ONLY", page=path.relative_to(root).as_posix(),
                    questions=len(ids), unanswered=len(ids), protocol=sha(group), commitment=pin,
                    missing_slots=[], independent_score=None)
        if mutate and group == "blind":
            page = mutate(info, page)
        path.write_text(page)
        index[group] = dict(info, page_sha256=sha(page))
    data = json.dumps(index, separators=(",", ":"))
    raw = f'<script id="study" type="application/json">{data}</script>'
    (folder / "index.html").write_text(raw)
    return sha(raw)


def test_only_public_chart_sections_and_pins_appear_in_order(tmp_path):
    pin = fixture(tmp_path)
    result = review.render(tmp_path, pin).decode()
    cases = [*review.CASES["blind"], *review.CASES["holding"]]
    assert len(set(cases)) == 14
    assert re.findall(r'<section id="([^"]+)"', result) == cases
    assert all(result.count(f"<title>{case}-candle</title>") == 1 for case in cases)
    assert all(sha(group+"-proof") in result for group in review.CASES)
    assert all(s not in result for s in ("REPORT_ONLY", "OLD_CONTROL", "OLD_SCRIPT", "@@CARDS@@", "@@PROOFS@@"))
    assert "default-src 'none'" in result and "<script src=" not in result and "fetch(" not in result


@pytest.mark.parametrize("field,value", [
    ("scope", "other"), ("page", "/outside/public/index.html"), ("unanswered", 11),
    ("missing_slots", ["D01"]), ("independent_score", 0), ("protocol", "bad"),
    ("commitment", "f"*64), ("other", "not-in-receipt"),
])
def test_receipt_identity_and_answered_or_incomplete_sets_fail_closed(tmp_path, field, value):
    def mutate(info, page):
        info[field] = value
        return page

    with pytest.raises(ValueError, match="SCOPE|COMMITMENT"):
        review.render(tmp_path, fixture(tmp_path, mutate))


@pytest.mark.parametrize("old,new", [
    ('data-case="D01"', 'data-case="D03"'), ("D01　", "D02　"), ("<svg ", "<script>"),
    ("<td>", '<td onclick="bad()">'), ("<label>", "<span>"), ("</svg>", "</svg><svg></svg>"),
])
def test_duplicate_missing_or_active_content_is_rejected(tmp_path, old, new):
    pin = fixture(tmp_path, lambda info, page: page.replace(old, new))
    with pytest.raises(ValueError, match="CASES|CHART"):
        review.render(tmp_path, pin)


def test_published_bytes_must_match_both_pins_and_symlinks_are_not_opened(tmp_path):
    pin = fixture(tmp_path)
    with pytest.raises(ValueError, match="SHA256"):
        review.render(tmp_path, "0"*64)
    path = tmp_path / review.ARCHIVE / "holding/public/index.html"
    path.write_text("changed")
    with pytest.raises(ValueError, match="SHA256"):
        review.render(tmp_path, pin)
    target = tmp_path / "different"
    path.rename(target)
    path.symlink_to(target)
    with pytest.raises(ValueError, match="PATH"):
        review.render(tmp_path, pin)


def test_readback_only_and_idempotent_publication_do_not_overwrite(tmp_path):
    raw = review.render(tmp_path, fixture(tmp_path))
    page = tmp_path / "target/review.html"
    with pytest.raises(ValueError, match="READBACK"):
        review.publish(page, raw, verify=True)
    assert not page.exists()
    receipt = review.publish(page, raw)
    before = page.stat().st_mtime_ns
    assert receipt["questions"] == 14 and receipt["page_sha256"] == sha256(raw).hexdigest()
    assert review.publish(page, raw) == review.publish(page, raw, verify=True) == receipt
    with pytest.raises(ValueError, match="READBACK"):
        review.publish(page, raw + b"changed")
    assert page.read_bytes() == raw and page.stat().st_mtime_ns == before
