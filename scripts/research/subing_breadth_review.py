"""Collect only the two published, unanswered chart sets into a standalone local form."""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import re
from tempfile import TemporaryDirectory


ROOT = Path(__file__).resolve().parents[2]
ARCHIVE = Path("output/subing-dynamic-20261222")
INDEX_SHA = "8f11534fc729a763cb806973efe8fcf5838704c612ac139ccc8f7fe911affc16"
OUTPUT = ROOT / "output/subing-breadth-20261222/review.html"
TEMPLATE = Path(__file__).with_suffix(".html")
CASES = {"blind": [f"D{i:02}" for i in range(1, 13)], "holding": ["H01", "H02"]}
FIELDS = {"commitment", "page_sha256", "protocol"}


def check(ok, reason):
    if not ok:
        raise ValueError("BREADTH_REVIEW_" + reason)


def public_file(path, pin):
    check(path.resolve() == path and path.is_file(), "PATH")
    raw = path.read_bytes()
    check(sha256(raw).hexdigest() == pin, "SHA256")
    return raw.decode("utf-8")


def credentials(index, group):
    # Decode just the two publication receipts. Never deserialize account or chart decisions.
    start = '<script id="study" type="application/json">'
    check(index.count(start) == 1, "INDEX")
    body = index.split(start, 1)[1].split("</script>", 1)[0]
    matches = re.findall(r'"' + group + r'":(\{[^{}]{1,1024}\})', body)
    check(len(matches) == 1, "RECEIPT")
    item = json.loads(matches[0])
    check(item.keys() == FIELDS | {"scope", "page", "questions", "unanswered", "missing_slots", "independent_score"}
          and item["scope"] == "HISTORICAL_BLIND_PRESENTATION_ONLY"
          and item["page"] == (ARCHIVE / group / "public/index.html").as_posix()
          and item["questions"] == item["unanswered"] == len(CASES[group])
          and item["missing_slots"] == [] and item["independent_score"] is None
          and all(re.fullmatch("[0-9a-f]{64}", item[k]) for k in FIELDS), "SCOPE")
    return {key: item[key] for key in sorted(FIELDS)}


def panels(page, group, pin):
    check(re.findall(r'<code id="pin">([a-f0-9]{64})</code>', page) == [pin], "COMMITMENT")
    sections = re.findall(r'<section data-case="([^"]+)">(.*?)</section>', page, re.S)
    check([case for case, _ in sections] == CASES[group] and page.count("<section") == len(sections), "CASES")
    result = []
    for case, section in sections:
        # Preserve all public facts and the exact SVG, without copying the old controls or scripts.
        content, sep, _ = section.partition("<label>")
        check(sep and content.strip().startswith("<h2>" + case + "　")
              and content.strip().endswith("</p>" if group == "blind" else "</table>")
              and content.count("<table>") == content.count("</table>") == 1
              and content.count("<svg ") == content.count("</svg>") == 1
              and set(re.findall(r"<([\w:-]+)", content)) <= {
                  "h2", "p", "b", "svg", "g", "rect", "polyline", "path", "text", "title", "table", "td", "tr", "th"}
              and not re.search(r"<[^>]*\s(?:on\w+|href|src|id)\s*=", content, re.I), "CHART")
        result.append(f'<section id="{case}" data-group="{group}"><div class="chart">{content}</div></section>')
    return result


def render(root, index_sha):
    index = public_file(root / ARCHIVE / "index.html", index_sha)
    proofs, cards = {}, []
    for group in CASES:
        proof = proofs[group] = credentials(index, group)
        path = root / ARCHIVE / group / "public/index.html"
        cards.extend(panels(public_file(path, proof["page_sha256"]), group, proof["commitment"]))
    template = TEMPLATE.read_text(encoding="utf-8")
    check(template.count("@@PROOFS@@") == template.count("@@CARDS@@") == 1, "TEMPLATE")
    return template.replace("@@PROOFS@@", json.dumps(proofs, sort_keys=True)).replace(
        "@@CARDS@@", "\n".join(cards)).encode("utf-8")


def publish(path, raw, *, verify=False):
    check(path.resolve() == path, "OUTPUT")
    if not verify and not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(dir=path.parent) as temp:
            staged = Path(temp) / "review.html"
            staged.write_bytes(raw)
            os.link(staged, path)
    check(path.is_file() and path.read_bytes() == raw, "READBACK")
    return {"page": str(path), "page_sha256": sha256(raw).hexdigest(), "questions": sum(map(len, CASES.values()))}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="Verify the existing output without writing it")
    args = parser.parse_args()
    print(json.dumps(publish(OUTPUT, render(ROOT, INDEX_SHA), verify=args.check), ensure_ascii=False))
