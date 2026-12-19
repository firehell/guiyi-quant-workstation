"""Join only independently checked data into the read-only development projection."""

import csv
import io
from decimal import localcontext
from pathlib import Path
from tempfile import NamedTemporaryFile
from app.backtest_center.codec import digest, encode
from app.research_center.sprint_nine import COLUMNS, check, results, validate
from app.research_result_files import read_result_file, safe_result_root

ROOT = Path(__file__).resolve().parents[2] / "output"
BASE = ROOT / "sprint9"
FILES = dict(
    fit="fit/fit",
    factors="fit/factors",
    loss="loss/summary",
    causes="loss/causes",
    exit="loss/exit",
    capital="capital/summary",
    extension="execution/extension",
    pair="execution/pair",
    parts="execution/products",
    contributions="execution/contributions",
)


def build():
    payload = {}
    for name, stem in FILES.items():
        path = BASE / (stem + ".csv")
        safe_result_root(path.parent)
        rows = csv.DictReader(io.StringIO(read_result_file(path).decode("utf-8-sig")))
        payload[name] = [{k: r[k] for k in COLUMNS[name].split()} for r in rows]
    with localcontext() as ctx:
        ctx.prec = 48
        validate(payload)
    raw = encode(
        dict(version="s9_results_v1", payload=payload, sha256=digest(payload))
    ).encode()
    target = BASE / "results.json"
    check(not target.is_symlink() and len(raw) <= 2000000)
    with NamedTemporaryFile(dir=BASE, delete=False) as f:
        f.write(raw)
    Path(f.name).replace(target)
    check(results(ROOT) == payload)
    print({k: len(v) for k, v in payload.items()}, digest(payload))


if __name__ == "__main__":
    build()
