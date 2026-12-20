"""Read-only audit of the frozen native Plus run and same-window Paper executions."""
from collections import Counter
from datetime import datetime
from decimal import Decimal as D, localcontext
import gzip
from hashlib import sha256
import json
from pathlib import Path
import argparse
import os
from tempfile import NamedTemporaryFile

from app.simulation_center.htdy_drawdown import native_minutes
from app.simulation_center.htdy_daily import (binding, checksum, minute_file, paper_days, read_minutes,
                                                   report_path, read_native, read_comparison)
from guiyi_quant.htdy_paper.journal import canonical, private_parent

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
        days = list(db.execute("SELECT day,qualified FROM days WHERE settled=1 AND day<=? ORDER BY day", (raw["result"]["daily"][-1]["day"],)))
    finally:
        db.close()
    expected = raw["result"]
    require(days and state.settled_day and [d["day"] for d in days] == [d["day"] for d in expected["daily"]]
            and state.settled_day.isoformat() >= days[-1]["day"], "WINDOW_MISMATCH")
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


def native_day(raw, inputs, profile):
    """Only project the final day, from the exact four signal streams processed by Plus."""
    snap, result = raw["snapshot"], raw["result"]
    daily = result["daily"]
    day = daily[-1]["day"]
    require(snap["since"] == daily[0]["day"] and snap["through"] == day
            and snap["max_positions"] == 6 and snap["overlay"]["values"] == [6, 4, 0, 3, 1, 2]
            and snap["overlay"]["policy"] == "two_days_unit_positions_v1"
            and set(inputs) == set(snap["inputs"]) == set(FOUR_CAPS), "COMPARISON_SCOPE")
    signals = {}
    start = datetime.fromisoformat(profile["activated"])
    for p, packet in inputs.items():
        require(digest(packet) == snap["inputs"][p] and packet["frequency"] == "60m"
                and packet["product"] == p and packet["since"] == snap["since"]
                and packet["through"] == day, "COMPARISON_SOURCE")
        mapping = {x["trading_day"]: x["contract"] for x in packet["rank1"]}
        require(list(mapping) == [x["day"] for x in daily], "COMPARISON_CALENDAR")
        expected = {i for i, item in enumerate(packet["history"]) if item[1] in mapping
                    and datetime.fromisoformat(item[0]) > start}
        for i, contract, directions in packet["signals"]:
            require(i in expected and i >= 31 and directions in ([], ["buy"], ["sell"]), "COMPARISON_ENDPOINT")
            expected.remove(i)
            end, td = packet["history"][i][:2]
            at = datetime.fromisoformat(end)
            require(at.utcoffset() is not None and mapping[td] == contract and product(contract) == p,
                    "COMPARISON_CONTRACT")
            if td == day:
                key = stamp(at), contract
                require(key not in signals, "COMPARISON_DUPLICATE")
                signals[key] = (directions or ["none"])[0]
        require(not expected and any(product(c) == p for _, c in signals), "COMPARISON_COVERAGE")
    after = daily[-1]["after"]
    fills = [[stamp(datetime.fromisoformat(x["native_fill_at"])), x["contract"], x["position_effect"].lower(),
              x["quantity"] * {"BUY": 1, "SELL": -1}[x["side"]], x["price"], x["commission"], x["execution_cost"]]
             for x in result["fills"] if x["trading_day"] == day]
    require(all(datetime.fromisoformat(x["native_fill_at"]) > start for x in result["fills"]),
            "COMPARISON_BEFORE_ACTIVATION")
    triggers = []
    attempts = {x["signal_id"]: x for x in result.get("attempts", [])}
    for f in result["fills"]:
        if f["trading_day"] != day or f.get("role") != "SIGNAL_OPEN":
            continue
        attempt = attempts[f["signal_id"]]
        signal_end = datetime.fromisoformat(attempt["signal_bar_end"])
        require(signal_end.utcoffset() is not None and signal_end > start, "COMPARISON_TRIGGER")
        triggers.append([stamp(datetime.fromisoformat(f["native_fill_at"])), f["contract"],
                         stamp(signal_end), f["role"]])
    return dict(equity=after["equity"], margin=after["margin"], fills=fills, triggers=triggers,
                signals=[[*k, v] for k, v in sorted(signals.items())],
                positions=[[c, qty, after["prices"][product(c)][0]] for c, qty in sorted(after["positions"].items())])


def _publish_once(path, record):
    with NamedTemporaryFile(dir=path.parent) as temp:
        temp.write(canonical(dict(record=record, sha256=checksum(record))).encode())
        temp.flush()
        os.fsync(temp.fileno())
        try:
            os.link(temp.name, path)
        except FileExistsError:
            pass


def publish(root, raw, inputs, run_path):
    profile = identity(root, four=True)
    daily = raw["result"]["daily"]
    day = daily[-1]["day"]
    days, marks = paper_days(root, profile)
    require([x["day"] for x in days if x["day"] <= day and x["settled"]] == [x["day"] for x in daily],
            "WINDOW_MISMATCH")
    paper = marks[day]
    record = dict(binding=binding(profile, day, paper), run_id=raw["run_id"],
                  previous=daily[-2]["after"]["equity"] if len(daily) > 1 else str(CAPITAL),
                  native=native_day(raw, inputs, profile))
    if "minute_sha" in raw["result"]:
        record["minute_sha"] = raw["result"]["minute_sha"]
    # The sibling stream belongs to this exact Run. Summaries are immutable with the daily record.
    scope = json.loads(next(d["scope"] for d in days if d["day"] == day))
    minute_path = run_path.with_suffix("").with_suffix(".minutes.gz")
    minute = native_minutes(minute_path, raw["result"], scope, datetime.fromisoformat(profile["activated"]))
    path = report_path(profile, day)
    private_parent(path, create=True)
    first = dict(record, gap=minute) if "reason" in minute else record
    _publish_once(path, first)
    persisted = read_native(profile, day, paper)
    require(persisted and {k: v for k, v in persisted.items() if k != "gap"} == record, "COMPARISON_CONFLICT")
    if "reason" not in minute:
        _publish_once(minute_file(profile, day), dict(daily=checksum(persisted), minute=minute))
        require(read_minutes(profile, day, persisted) == minute, "COMPARISON_MINUTE_CONFLICT")
    minute = read_minutes(profile, day, persisted)
    row = next(x for x in read_comparison()["days"] if x["day"] == day)
    require(row.get("run_id") == raw["run_id"], "COMPARISON_READBACK")
    return dict(day=day, run=raw["run_id"], saved=True, minute=minute, status=row["status"], analysis=row["analysis"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("run", type=Path, nargs="?")
    parser.add_argument("--publish", type=Path, metavar="SIGNAL_INPUTS_JSON_GZ")
    args = parser.parse_args()
    reference = Path(__file__).resolve().parents[2] / "output/htdy-four-v-six-20261220/runs"
    baseline = args.run is None
    require(not (baseline and args.publish), "FORWARD_RUN_REQUIRED")
    path = reference / ("long1-" + FOUR_PROFILE["reference_run"] + ".json.gz") if baseline else args.run
    raw, audit = verify(path, baseline=baseline)
    report = {"historical_ledger_check" if baseline else "native_ledger_check": audit}
    if not baseline:
        root = runtime_directory() / "htdy-four-forward/accounts"
        report["forward"] = compare(root, raw)
        if args.publish:
            with gzip.open(args.publish) as stream:
                report["comparison"] = publish(root, raw, json.load(stream), path)
    print(json.dumps(report, default=str))
