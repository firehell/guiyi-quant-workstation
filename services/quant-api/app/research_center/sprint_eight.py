"""Read-only, immutable projections. No access to execution databases on requests."""

import json
import re
from pathlib import Path

from app.research_result_files import read_result_file, safe_result_root
from app.research_center.sprint_paper import check, digest, validate


def _read(root: Path, kind: str):
    path = safe_result_root(root / "sprint8") / (kind + ".json")
    raw = read_result_file(path)
    check(len(raw) <= 2_000_000)
    packet = json.loads(raw)
    check(packet["version"] == f"s8_{kind}_v1")
    check(packet["sha256"] == digest(packet["payload"]))
    return packet["payload"]


def retired(root: Path):
    data = _read(root, "paper")
    archive = validate(data["archive"])
    check(archive["shared"]["days"] == [])
    accounts = data["inactive"]
    check(set(accounts) == {"CAP30", "UNCAPPED"})
    for book in accounts.values():
        check(book == dict(capital="200000", entries=0, fills=0, positions={}))
    days = archive["days"]
    check(all(set(d["accounts"]) == {"A", "B", "B_SECTOR"} for d in days))
    stop = data["sector_stop"]
    check(stop["entries"] >= days[0]["accounts"]["B_SECTOR"]["settlement_sequence"])
    return {
        "days": [dict(trading_day=d["trading_day"], checked_at=d["checked_at"],
                      issues=d["issues"], qualified_at_close=d["qualified_at_close"],
                      accounts={"B_SECTOR": d["accounts"]["B_SECTOR"]}) for d in days],
        "shared": accounts,
        "sector_stop": stop,
    }


def results(root: Path):
    data = _read(root, "results")
    sizes = dict(universe=20, capital=48, factors=24, extension=4, dated=10)
    check(set(data) == {*sizes, "coverage"})
    for key, size in sizes.items():
        rows = data[key]
        check(len(rows) == len({r["run_id"] for r in rows}) == size)
        check(all(re.fullmatch(r"[a-f0-9]{64}", r["run_id"]) for r in rows))
    grid = data["coverage"]
    products = {r["product"] for r in grid}
    check(len(products) == 43 and len(grid) == 258)
    check({(r["strategy"], r["product"], r["ticks"]) for r in grid} ==
          {(s, p, t) for s in ("htdy", "subing", "donchian") for p in products for t in ("1", "2")})
    additions = {r["run_id"] for r in grid if r["original"] != r["current"]}
    check(additions == {r["run_id"] for r in data["dated"]})
    check(sum(r["current"] == "COMPLETED" for r in grid) == 164)
    return data
