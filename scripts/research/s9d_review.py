"""Reconcile A/B posted closes with the legacy two-day flat-start Plus controls."""

import csv
from collections import Counter
from datetime import datetime
from decimal import Decimal as D, localcontext
from hashlib import sha256
import re
import sys

from scripts.research import s8_reconcile as old
from s9d_inputs import OUT, START, TZ, read, require, error, plan
from guiyi_quant.htdy_paper.execution import LEGACY, INDEPENDENT

DAYS = ("2026-12-17", "2026-12-18")


def digest_inputs(snapshot):
    from app.backtest_center.codec import digest
    from s9d_native import signals

    if digest(snapshot["inputs"]) != snapshot["input_sha256"]:
        return False
    for p, item in snapshot["inputs"].items():
        s = signals(p, snapshot["frequencies"][p], snapshot["since"])
        if item["signal"] != digest(s):
            return False
        for part, (contract, minute, terms) in zip(
            s["segments"], item["slices"], strict=True
        ):
            if part["contract"] != contract:
                return False
            if (
                sha256(
                    (
                        OUT / "terms" / (part["start"] + "-" + contract + ".json")
                    ).read_bytes()
                ).hexdigest()
                != terms
            ):
                return False
            if (
                minute["data_files"][contract + ".h5"]
                != sha256(
                    (OUT / "bundle/h5/future" / (contract + ".h5")).read_bytes()
                ).hexdigest()
            ):
                return False
    return True


def extension():
    runs = {}
    summary = []
    contributions = []
    for uid in read("runs.json"):
        require(re.fullmatch("[a-f0-9]{64}", uid))
        file = OUT / "native" / f"{uid}.json.gz"
        raw = old.load(file)
        s, r = raw["snapshot"], raw["result"]
        clock = file.with_name(uid + ".minutes.gz")
        require(
            clock.resolve() == clock
            and sha256(clock.read_bytes()).hexdigest() == r["minute_sha"]
        )
        group, policy, start, t = s["group"], s["policy"], s["since"], s["slip"]
        require(
            uid == raw["run_id"]
            and s["initial"] == "flat"
            and s["capital"] == "200000"
            and s["through"] == DAYS[-1]
        )
        key = group, policy, start, t
        require(key not in runs)
        runs[key] = raw
        equity = peak = D(s["capital"])
        dd = D(0)
        counts = Counter()
        for a in r["attempts"]:
            for order in a["orders"]:
                counts[a["contract"], a["trading_day"]] += 1
        for (c, d), n in counts.items():
            rules = next(v for v in s["inputs"][c[:-4].lower()]["slices"] if v[0] == c)
            require(rules and n <= 600 and n * 3 <= 4000)
        require(digest_inputs(s), "INPUT_DRIFT")
        for product in sorted(s["inputs"]):
            parts = [v for v in r["fills"] if v["contract"][:-4].lower() == product]
            contributions.append(
                dict(
                    group=group,
                    policy=policy,
                    start=start,
                    tick=t,
                    product=product,
                    fills=len(parts),
                    net=sum(D(d["changes"][product]) for d in r["daily"]),
                    commission=sum(D(v["commission"]) for v in parts),
                    independent_cost=sum(D(v["execution_cost"]) for v in parts),
                    run_id=uid,
                )
            )
        for day in r["daily"]:
            equity += sum(map(D, day["changes"].values()))
            require(equity == D(day["after"]["equity"]), "SETTLEMENT")
            peak = max(peak, equity)
            dd = max(dd, 100 * (peak - equity) / peak)
        require(
            [d["day"] for d in r["daily"]]
            == (read("calendar.json")[:-1] if start == START else list(DAYS))
        )
        for f in r["fills"]:
            require(D(f["fee"]) == D(f["commission"]) + D(f["execution_cost"]))
            require((D(f["execution_cost"]) > 0) == (policy == INDEPENDENT))
            require(
                datetime.fromisoformat(f["signal_available_at"])
                < datetime.fromisoformat(f["native_order_at"])
                < datetime.fromisoformat(f["native_fill_at"])
            )
        summary.append(
            dict(
                group=group,
                policy=policy,
                start=start,
                tick=t,
                net=equity - D(s["capital"]),
                dd_pct=dd,
                fills=len(r["fills"]),
                closed=sum(v["status"] == "CLOSED" for v in r["trades"]),
                minutes=r["steps"],
                max_contract_day_orders=max(counts.values(), default=0),
                run_id=uid,
            )
        )
    expected = {
        (g, policy, start, t)
        for g in ("A", "B")
        for policy, start, t in (
            (LEGACY, DAYS[0], 1),
            (LEGACY, START, 1),
            (INDEPENDENT, START, 1),
            (INDEPENDENT, START, 2),
        )
    }
    require(set(runs) == expected)
    for group in ("A", "B"):
        fixed = runs[group, LEGACY, START, 1]["snapshot"]["inputs"]
        for tick in (1, 2):
            require(
                fixed == runs[group, INDEPENDENT, START, tick]["snapshot"]["inputs"],
                "PAIR_INPUTS",
            )
    require(len(contributions) == 48)
    for item in summary:
        rows = [r for r in contributions if r["run_id"] == item["run_id"]]
        require(
            sum(r["net"] for r in rows) == item["net"]
            and sum(r["fills"] for r in rows) == item["fills"]
        )
    old.publish("contributions.csv", contributions)
    old.publish("extension.csv", summary)
    return runs


def trading_terms():
    rows = []
    t = old.paper.terms
    for p in old.paper.PRODUCTS:
        for day in DAYS:
            (c,) = [r["contract"] for r in plan(p)["rank1"] if r["trading_day"] == day]
            root = old.paper.host.ROOT.parent / "terms" / day
            captured = t._read(root / f"{c}-trading.json")
            fee = captured["observed_fees"]["raw"]
            dated = t._read(root / f"{c}-dated_fees.json")["fees"]
            margin = t._read(root / f"{c}-margin.json")
            facts = read(f"rates/{c}.json")
            (r,) = [x for x in facts if x["trading_date"] == day]
            (after,) = [x for x in facts if x["trading_date"] == margin["successor"]]
            require(
                captured["day"] == margin["day"] == day
                and captured["contract"]
                == margin["contract"]
                == fee["order_book_id"]
                == c
            )
            fees = fee["commission_type"] == dated["commission_type"] == r[
                "commission_type"
            ] and all(
                D(dated[k]) == D(r[k]) == D(fee[k + "_ratio"])
                for k in (
                    "open_commission",
                    "close_commission",
                    "close_commission_today",
                )
            )
            matching = all(
                D(captured["parameters"][k]) == D(r[k]) and D(margin[k]) == D(after[k])
                for k in ("long_margin_ratio", "short_margin_ratio")
            )
            rows.append(dict(contract=c, day=day, fees=fees, margin=matching))
    old.publish("terms.csv", rows)


def original(a, day):
    at = int(
        datetime.fromisoformat(a["endpoint"]).astimezone(TZ).strftime("%Y%m%d%H%M%S")
    )
    (row,) = [
        r
        for r in read("minute/" + a["contract"] + ".json")
        if r[0] == at and r[1] == int(day.replace("-", ""))
    ]
    return (
        ",".join(
            k
            for j, k in [(2, "open"), (3, "high"), (4, "low"), (6, "volume")]
            if D(row[j]) != D(a["minute"][k])
        )
        or "MATCH"
    )


def pair(runs):
    paper = old.paper
    root = paper.host.ROOT
    pairs, executions, extra, products = [], [], [], []
    with (old.ROOT / "sprint8/reconcile/signals.csv").open(encoding="utf-8-sig") as f:
        signals = {
            (v["group"], v["contract"], v["endpoint"]): v for v in csv.DictReader(f)
        }
    for day in DAYS:
        close = paper.review(root, day)
        require(set(close["accounts"]) == {"A", "B"})
        for g, book in close["accounts"].items():
            require(book["policy_at_settlement"] == LEGACY)
            run = runs[g, LEGACY, DAYS[0], 1]
            r = run["result"]
            remain = old.native_orders(r).get(day, {}).copy()
            n = len(remain)
            (daily,) = [q for q in r["daily"] if q["day"] == day]
            matched = 0
            positions = {}
            for p, item in book["products"].items():
                positions.update(item["positions"])
                changes = D(daily["changes"][p])
                products.append(
                    dict(
                        day=day,
                        group=g,
                        product=p,
                        paper_net=item["net"],
                        native_net=changes,
                        delta=item["net"] - changes,
                    )
                )
                for a in item["attempts"]:
                    require(a["policy"] == LEGACY)
                    k = old.key(
                        a["contract"],
                        a["role"],
                        a["signal_end"],
                        "BUY" if a["delta"] > 0 else "SELL",
                    )
                    f = remain.pop(k, None) if a["fill"] else remain.get(k)
                    matched += bool(f and a["fill"])
                    executions.append(
                        dict(
                            day=day,
                            group=g,
                            sequence=a["sequence"],
                            contract=a["contract"],
                            role=a["role"],
                            signal=a["signal_end"],
                            confirmed=a["confirmed"],
                            received=a["received"],
                            created=a["created"],
                            submitted=a["submitted"],
                            endpoint=a["endpoint"],
                            minute=original(a, day),
                            roll_receipt=old.roll_receipt(root, day, a),
                            outcome=a.get("reason", "FILLED"),
                            price=(a["fill"] or {}).get("price", ""),
                            native_price=f["price"] if f else "",
                            native_endpoint=f["native_fill_at"] if f else "",
                            compare=old.differences(a, f) if f else "NO_MATCHING_FILL",
                        )
                    )
            change = sum(map(D, daily["changes"].values()))
            delta = book["daily_change"] - change
            require(
                sum(q["delta"] for q in products if q["group"] == g and q["day"] == day)
                == delta
            )
            pairs.append(
                dict(
                    day=day,
                    group=g,
                    paper_net=book["daily_change"],
                    native_net=change,
                    delta=delta,
                    paper_fills=book["fills"],
                    native_fills=n,
                    aligned=matched,
                    same_execution=sum(
                        q["compare"] in ("SAME_FILL_FIELDS", "confirmed")
                        for q in executions
                        if q["day"] == day and q["group"] == g
                    ),
                    same_fields=sum(
                        q["compare"] == "SAME_FILL_FIELDS"
                        for q in executions
                        if q["day"] == day and q["group"] == g
                    ),
                    position_match=int(positions == daily["after"]["positions"]),
                    paper_digest=book["settlement_digest"],
                    qualified=close["qualified_at_close"],
                    run_id=run["run_id"],
                )
            )
            for key, f in remain.items():
                extra.append(
                    dict(
                        day=day,
                        group=g,
                        contract=key[0],
                        role=key[1],
                        signal=key[2],
                        paper_observation=signals.get((g, key[0], key[2]), {}).get(
                            "status", "NOT_IN_ARCHIVE"
                        ),
                        side=key[3],
                        price=f["price"],
                        endpoint=f["native_fill_at"],
                    )
                )
    # Only settled dates are comparable. Current account totals include
    # a later trade in the still-unsettled session.
    with (old.ROOT / "sprint8/reconcile/executions.csv").open(
        encoding="utf-8-sig"
    ) as f:
        baseline = [r for r in csv.DictReader(f) if r["group"] in ("A", "B")]

    def identity(row):
        return tuple(
            str(row[k])
            for k in (
                "day",
                "group",
                "sequence",
                "contract",
                "role",
                "endpoint",
                "outcome",
            )
        )

    require(
        len(pairs) == 4
        and Counter(map(identity, executions)) == Counter(map(identity, baseline))
        and all(
            q["paper_fills"]
            == sum(
                r["outcome"] == "FILLED"
                for r in baseline
                if (r["group"], r["day"]) == (q["group"], q["day"])
            )
            for q in pairs
        )
        and len(executions) == len(baseline) == 13,
        "PAPER_BASELINE_DRIFT",
    )
    old.publish("pair.csv", pairs)
    old.publish("executions.csv", executions)
    old.publish("products.csv", products)
    if extra:
        old.publish("native_only.csv", extra)
    print(
        "A/B",
        len(executions),
        Counter(q["minute"] for q in executions),
        Counter(q["compare"] for q in executions),
        flush=True,
    )


if __name__ == "__main__":
    sys.excepthook = lambda t, e, tb: print("FAIL", error(e), flush=True)
    old.DEST = OUT
    with localcontext() as ctx:
        ctx.prec = 48
        pair(extension())
        trading_terms()
