"""Read-only audit of the frozen native Plus run and same-window Paper executions."""
from collections import Counter
from datetime import datetime
from decimal import Decimal as D, localcontext
import gzip
from hashlib import sha256
import json
from pathlib import Path
import sys

from app.backtest_center.codec import digest
from app.backtest_center.plus_reconcile import MONEY_CONTEXT
from app.runtime_handover import runtime_directory
from app.simulation_center.htdy_forward_store import FOUR_PROFILE, books, identity, open_db, stamp
from app.simulation_center.htdy_paper import _fills
from guiyi_quant.htdy_paper import CAPITAL, FOUR, FOUR_CAPS, FOUR_MARGIN, frequencies, product, require
from guiyi_quant.htdy_paper.session import four_quantity
from scripts.research.htdy_paper_replay import events_from, rebuild


def verify(path, *, baseline):
    data = path.read_bytes()
    if baseline:
        require(sha256(data).hexdigest() == FOUR_PROFILE["archive_sha256"], "ARCHIVE_DRIFT")
    raw = json.loads(gzip.decompress(data))
    snap, result = raw["snapshot"], raw["result"]
    require(digest(snap) == raw["run_id"] and digest(result) == raw["sha"]
            and (not baseline or raw["run_id"] == FOUR_PROFILE["reference_run"]), "RUN_DRIFT")
    rules = {p: dict(family="e", cap=n, factor=3, brake=2) for p, n in FOUR_CAPS.items()}
    rules["eb"] = dict(family="fixed", cap=1, factor=0, brake=0)
    require(snap["frequencies"] == frequencies(FOUR) and snap["modes"] == dict.fromkeys(FOUR_CAPS, "both")
            and snap["dynamic"] == dict(family="by_product", products=rules)
            and D(snap["capital"]) == CAPITAL and D(snap["max_margin"]) == FOUR_MARGIN
            and snap["delay"] == 2 and snap["slip"] == 1 and snap["commission"] == "1"
            and snap["risk_policy"] == "none" and snap["policy"] == "shared_htdy_prefix_research_v3"
            and snap["reservation_policy"] == "native_accepted_open_v1", "PROFILE_DRIFT")
    entries = events_from(result)
    previous = peak = CAPITAL
    sizes = Counter()
    attempts = {a["signal_id"]: a for a in result["attempts"]}
    for day, event in entries:
        for f in event["fills"]:
            if f["role"] != "SIGNAL_OPEN":
                continue
            p = product(f["contract"])
            z = attempts[f["signal_id"]]["sizing"]
            unit, room = D(z["unit"]), D(z["room"])
            q = four_quantity(p, previous, peak, z["lo"], z["hi"], room, unit)
            require(z["day"] == day and D(z["eq"]) == previous and D(z["peak"]) == peak
                    and z["lo"] == f["minimum"] and q == z["qty"] == f["quantity"] and q * unit <= room,
                    "SIZE_DRIFT")
            f["checked_size"] = q
            sizes[p] += 1
        previous = D(event["settlement"]["after"]["equity"])
        peak = max(previous, peak)
    with localcontext(MONEY_CONTEXT):
        audit = rebuild(entries, 1, four=True)
    return raw, dict(run=raw["run_id"], openings=dict(sizes), **audit)


def compare(root, raw):
    """Match multisets, retaining missing/extra fills. Never infer parity from zero activity."""
    profile = identity(root, four=True)
    state, journal = books(root, profile)[FOUR].audit()
    db = open_db(root, profile, readonly=True)
    try:
        days = list(db.execute("SELECT day,qualified FROM days WHERE settled=1 ORDER BY day"))
    finally:
        db.close()
    expected = raw["result"]
    require(days and state.settled_day and [d["day"] for d in days] == [d["day"] for d in expected["daily"]]
            and state.settled_day.isoformat() == days[-1]["day"], "WINDOW_MISMATCH")
    actual = Counter((x["trading_day"], x["contract"], x["fill_at"], x["effect"], x["signed_quantity"],
                      D(x["price"]), D(x["commission"]), D(x["execution_cost"]))
                     for x in _fills(journal) if x["trading_day"] <= days[-1]["day"])
    native = Counter((x["trading_day"], x["contract"], stamp(datetime.fromisoformat(x["native_fill_at"])),
                      x["position_effect"].lower(), x["quantity"] * {"BUY": 1, "SELL": -1}[x["side"]],
                      D(x["price"]), D(x["commission"]), D(x["execution_cost"])) for x in expected["fills"])
    marks = {e["effect"]["day"][1]: e["effect"] for _, e in journal
             if e["operation"] == "mark" and e["effect"]["settlement"]}
    differences = [d["day"] for d in expected["daily"] if any(
        D(marks[d["day"]][k][1]) != D(d["after"][k]) for k in ("equity", "margin"))]
    excluded = [r["day"] for r in days if not r["qualified"]]
    status = "DIFFERENCE" if actual != native or differences else (
        "INCOMPLETE" if excluded or not actual else "FILLS_AND_MARKS_MATCH")
    return dict(status=status, account=profile["id"], matched=(actual & native).total(),
                paper_only=list((actual-native).elements()), native_only=list((native-actual).elements()),
                different_settlements=differences, unqualified_days=excluded)


if __name__ == "__main__":
    reference = Path(__file__).resolve().parents[2] / "output/htdy-four-v-six-20261220/runs"
    baseline = len(sys.argv) == 1
    path = reference / ("long1-" + FOUR_PROFILE["reference_run"] + ".json.gz") if baseline else Path(sys.argv[1])
    raw, audit = verify(path, baseline=baseline)
    report = {"historical_ledger_check" if baseline else "native_ledger_check": audit}
    if not baseline:
        report["forward"] = compare(runtime_directory() / "htdy-four-forward/accounts", raw)
    print(json.dumps(report, default=str))
