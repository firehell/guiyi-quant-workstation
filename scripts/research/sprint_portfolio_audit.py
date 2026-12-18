"""Audit the complete paired native archive. Does not start an engine or model fills."""

import argparse
from collections import Counter
import csv
from datetime import datetime
from decimal import Decimal as D
from hashlib import file_digest
import gzip
import json
from pathlib import Path
import os

from app.backtest_center.codec import digest
from app.backtest_center.native_plus import AVAILABILITY
from sprint_portfolio import ROOT, OUT


def check(ok, code):
    if not ok:
        raise ValueError(code)


def sha(path):
    check(path == path.resolve(), "UNSAFE_PATH")
    with path.open("rb") as f:
        return file_digest(f, "sha256").hexdigest()


def load(path):
    check(path == path.resolve(), "UNSAFE_PATH")
    with gzip.open(path) as f:
        raw = json.load(f)
    check(
        raw["run_id"] == digest(raw["snapshot"])
        and raw["sha"] == digest(raw["result"]),
        "SOURCE_DRIFT",
    )
    return raw


def economic(rows):
    return [
        (
            r["contract"],
            r["quantity"],
            r["direction"],
            r["position_effect"],
            r["native_order_at"],
            r["native_fill_at"],
            D(r["price"]),
            D(r["fee"]),
        )
        for r in rows
    ]


def verify_retries(attempts):
    for a in attempts:
        orders = a["orders"]
        for first, second in zip(orders, orders[1:]):
            previous_end = datetime.fromisoformat(first["candidate_bar_end"])
            submitted = datetime.fromisoformat(second["candidate_open_at"])
            check(
                first["position_effect"] != "OPEN"
                and first["filled"] == 0
                and submitted > previous_end + AVAILABILITY,
                "EXIT_RETRY_CLOCK",
            )


def verify_decisions(events, applications):
    check(len(events) == len(applications) > 0, "JM_APPLICATIONS")
    previous = None
    for signal, application in zip(events, applications, strict=True):
        t = datetime.fromisoformat(signal["at"])
        check(
            application == dict(signal, status=application["status"])
            and (previous is None or previous < t)
            and datetime.fromisoformat(signal["known60"]) < t
            and signal["origin"] == signal["at"]
            and signal["wait"] == 0
            and signal["v2"] is True
            and (
                signal["side"] == "LONG" or signal["side"] == signal["color"] == "SHORT"
            ),
            "JM_V5_DECISION",
        )
        previous = t


def verify_prefix(result, tick):
    uid = {
        1: "c0d69c930f1310f662148bfe0f7d958c6038984307030553dc9e6b33f176c1ae",
        2: "5e377b9a1a2acf2395b11566892b6b670117b6c16349589fe6f8134bb8bccd7b",
    }[tick]
    old = load(
        ROOT / "output/stage-review-20261218/回测原件" / f"A{tick}-{uid}.json.gz"
    )
    check(old["run_id"] == uid, "PRIOR_RUN")
    through = result["daily"][-1]["day"]
    old = old["result"]
    check(
        economic(result["fills"])
        == economic([r for r in old["fills"] if r["trading_day"] <= through]),
        "HT_PREFIX_TRADE_MISMATCH",
    )
    check(
        [(r["day"], r["after"]["equity"]) for r in result["daily"]]
        == [
            (r["day"], r["after"]["equity"])
            for r in old["daily"]
            if r["day"] <= through
        ],
        "HT_PREFIX_SETTLEMENT_MISMATCH",
    )


def summarize(path, raw):
    uid, snap, result = raw["run_id"], raw["snapshot"], raw["result"]
    capital, tick, label = snap["capital"], snap["slip"], snap["profile"]
    check(
        path == OUT / f"{label}-{capital}-{tick}-{uid}.json.gz"
        and snap["max_margin"] == ("0.3" if label == "risk" else "1"),
        "GROUP_IDENTITY",
    )
    stream = OUT / (uid + ".minutes.gz")
    check(sha(stream) == result["minute_sha"], "MINUTES_DRIFT")
    rows = result["daily"]
    days = [r["day"] for r in rows]
    check(
        len(days) == 561
        and days == sorted(set(days))
        and [days[0], days[-1]] == ["2023-12-04", "2026-03-31"],
        "DAYS",
    )
    fills = result["fills"]
    verify_retries(result["attempts"])
    if label != "ht":
        verify_decisions(snap["inputs"]["jm"]["events"], result["jm_applications"])
    check(len(set(f["native_trade_id"] for f in fills)) == len(fills), "DUP_TRADE")
    contracts = {"jm"} if label == "jm" else {"al", "zn", "oi", "ta", "ur", "pk"}
    if label in ("both", "risk"):
        contracts.add("jm")
    commission, slippage = D(0), D(0)
    opened, closed = Counter(), Counter()
    for f in fills:
        check(
            datetime.fromisoformat(f["signal_available_at"])
            < datetime.fromisoformat(f["native_order_at"])
            < datetime.fromisoformat(f["native_fill_at"]),
            "FILL_CLOCK",
        )
        check(D(f["fee"]) == D(f["commission"]) + D(f["execution_cost"]), "FILL_FEE")
        commission += D(f["commission"])
        slippage += D(f["execution_cost"])
        if f["position_effect"] == "OPEN":
            opened[f["native_trade_id"]] += f["quantity"]
    for tr in result["trades"]:
        if tr["status"] == "CLOSED":
            closed[tr["native_entry_id"]] += tr["quantity"]
    check(not (closed - opened), "EXIT_EXCEEDS_ENTRY")
    eq, peak, dd = D(capital), D(capital), D(0)
    jm = D(0)
    for r in rows:
        check(set(r["changes"]) == contracts, "UNEXPECTED_MEMBER")
        eq += sum(map(D, r["changes"].values()))
        jm += D(r["changes"].get("jm", "0"))
        check(eq == D(r["after"]["equity"]), "NET_DRIFT")
        peak = max(peak, eq)
        dd = max(dd, (peak - eq) * 100 / peak)
    mpeak, previous, count = D(0), "", 0
    with gzip.open(stream, "rt") as f:
        for line in f:
            at, day, e, m, cash, frozen, _ = line.split("|")
            check(
                previous < at and min(D(cash), D(frozen), D(m)) >= 0 and D(e) > 0,
                "INTRADAY",
            )
            mpeak = max(mpeak, D(m) * 100 / D(e))
            previous = at
            count += 1
    check(count == result["steps"] and day == days[-1], "MINUTE_COUNT")
    if label == "ht" and capital == 200000:
        verify_prefix(result, tick)
    rejected = sum(
        a.get("reason") == "ESTIMATED_MARGIN_LIMIT" for a in result["attempts"]
    )
    return dict(
        group=label,
        capital=capital,
        tick=tick,
        start=days[0],
        end=days[-1],
        days=len(days),
        net=eq - capital,
        dd_pct=round(dd, 4),
        peak_margin_pct=round(mpeak, 4),
        fills=len(fills),
        closed=sum(closed[k] == v for k, v in opened.items()),
        commission=commission,
        slippage=slippage,
        rejected=rejected,
        ht_net=eq - capital - jm,
        jm_net=jm,
        run_id=uid,
        artifact=str(path.relative_to(ROOT)),
    )


def source_pin(version):
    if version == "v1":
        # The original Htdy and JM paired archive predates the stricter JM retry guard.
        # The independent retry check below must pass even on that historical archive.
        return "78c216eb9fef0b0e766443894b28c8bb7de007e90d191ca9c0cb6c178081920f"
    check(version == "v2", "VERSION")
    return sha(Path(__file__).with_name("sprint_portfolio_native.py").resolve())


def verify_failure(record, version):
    check(record["steps"] > 0, "BLOCKED_STEP")
    stream = OUT / (record["run_id"] + ".incomplete.minutes.gz")
    if version == "v1":
        # Original callback persisted min_cash before Plus released the account.
        cash = D(record["min_cash"])
        check(cash < 0, "UNEXPLAINED_CASH_FAILURE")
        index = OUT / "failures-v1.sha256"
        check(
            sha(index)
            == "f1f708817bad1090c0d8a4af43e51557bb105be00f8dfb773c688b962e290ddd",
            "BLOCKED_ARCHIVE",
        )
        hashes = {p: h for h, p in (s.split() for s in index.read_text().splitlines())}
        path = OUT / (record["run_id"] + ".blocked.json")
        check(sha(path) == hashes[path.name], "BLOCKED_RECEIPT")
        expected = hashes[stream.name]
    else:
        balance = record["account"]
        cash = D(balance["cash"])
        check(
            min(cash, D(balance["margin"]), D(balance["frozen_cash"])) < 0
            or D(balance["total_value"]) <= 0,
            "BLOCKED_BALANCE",
        )
        expected = record["minute_sha"]
    check(sha(stream) == expected, "BLOCKED_STREAM")
    count = 0
    previous = ""
    minimum = D(record["snapshot"]["capital"])
    with gzip.open(stream, "rt") as f:
        for line in f:
            at, _, equity, margin, available, frozen, _ = line.split("|")
            check(
                previous < at < record["at"]
                and D(equity) > 0
                and min(D(margin), D(available), D(frozen)) >= 0,
                "BLOCKED_SEQUENCE",
            )
            minimum = min(minimum, D(available))
            previous = at
            count += 1
    check(
        count + 1 == record["steps"] and min(minimum, cash) == D(record["min_cash"]),
        "BLOCKED_CAUSE",
    )


def main(partial, version):
    code = source_pin(version)
    seen, rows, identity = set(), [], None
    retries = 0
    for path in sorted(OUT.glob("*-*-*-*.json.gz")):
        raw = load(path)
        snap = raw["snapshot"]
        if snap["source"]["sprint_portfolio_native"] != code:
            continue
        check(
            snap["policy"] == f"htdy_A_jm_V5_independent_cost_{version}"
            and digest(snap["inputs"]) == snap["input_sha256"],
            "POLICY_OR_INPUT",
        )
        group = (snap["profile"], snap["capital"], snap["slip"])
        check(group not in seen, "AMBIGUOUS_RUN")
        seen.add(group)
        pair = digest([snap["source"], snap["inputs"]])
        if not identity:
            identity = pair
        check(pair == identity, "INCOMPATIBLE_INPUT")
        row = summarize(path, raw)
        retries += sum(max(0, len(a["orders"]) - 1) for a in raw["result"]["attempts"])
        rows.append(row)
        print(*group, row["net"], row["dd_pct"], row["rejected"])
    expected = {
        (g, c, t)
        for g in ("jm", "ht", "both", "risk")
        for c in (200000, 1000000, 100000, 500000)
        for t in (1, 2)
    }
    blocked = []
    for path in sorted(OUT.glob("*.blocked.json")):
        check(path.resolve() == path, "BLOCK_PATH")
        record = json.loads(path.read_bytes())
        snap = record["snapshot"]
        if snap["source"]["sprint_portfolio_native"] != code:
            continue
        group = (snap["profile"], snap["capital"], snap["slip"])
        signature = record.pop("sha")
        stamp = datetime.fromisoformat(record["at"])
        check(
            record["run_id"] == digest(snap)
            and path.name == record["run_id"] + ".blocked.json"
            and signature == digest(record)
            and group not in seen
            and snap["policy"] == f"htdy_A_jm_V5_independent_cost_{version}"
            and digest([snap["source"], snap["inputs"]]) == identity
            and record["reason"] == "CASH_OR_MARGIN"
            and stamp.utcoffset() is not None
            and snap["window"][0] <= str(stamp.date()) <= snap["window"][1],
            "BLOCKED_IDENTITY",
        )
        verify_failure(record, version)
        seen.add(group)
        blocked.append(
            dict(
                group=group[0],
                capital=group[1],
                tick=group[2],
                reason=record["reason"],
                at=record["at"],
            )
        )
    check(seen and seen <= expected and (partial or seen == expected), "INCOMPLETE_SET")
    dest = OUT if version == "v1" else OUT / "v2"
    check(dest == dest.resolve(), "UNSAFE_REPORT_ROOT")
    dest.mkdir(exist_ok=True)
    tmp = dest / f"summary.{os.getpid()}.tmp"
    with tmp.open("x", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    # Never overwrite the full paired study with an in-progress projection.
    tmp.replace(dest / ("summary.csv" if seen == expected else "summary-partial.csv"))
    if seen == expected:
        from sprint_portfolio_attribution import publish_verified

        publish_verified(rows, blocked, dest, version)
    print(
        "verified",
        len(rows),
        "/",
        len(expected),
        "blocked",
        len(blocked),
        "retries",
        retries,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--partial", action="store_true")
    parser.add_argument("--version", choices=("v1", "v2"), default="v2")
    args = parser.parse_args()
    main(args.partial, args.version)
