"""Read completed native accounts, reconcile them, then publish one matched product matrix."""

import argparse
import csv
import gzip
import io
import json
import os
import re
import tempfile
from collections import Counter, defaultdict
from decimal import Decimal as D
from hashlib import sha256
from pathlib import Path

from app.backtest_center.codec import digest, encode
from app.research_result_files import read_result_file, safe_result_root
from app.services.strategy_center import subing
from scripts.research.subing_v5_audit import reconcile

ROOT = Path(__file__).resolve().parents[2]
OUTPUT = ROOT / "output/sprint43"
STRATEGIES = {"htdy": 726, "subing": 300, "donchian": 12}
CAPITAL = D("1000000")
EXTRA = ROOT / "output/htdy43-complete-20261218"


def additional_pairs():
    path = EXTRA / "summary.csv"
    if not path.exists():
        return {}
    rows = list(csv.DictReader(io.StringIO(read(path).decode("utf-8-sig"))))
    pairs = {(r["product"].upper(), int(r["ticks"])): r for r in rows}
    require(len(pairs) == len(rows), "SUPPLEMENT_ALIAS")
    for (p, t), r in pairs.items():
        require(
            p in ("A", "EB", "EG", "JD", "IC", "IM")
            and {t, 3 - t} == {1, 2}
            and (p, 3 - t) in pairs
            and r["status"] == "COMPLETED"
            and (r["start"], r["end"]) == ("2023-12-04", "2026-12-02"),
            "SUPPLEMENT_SCOPE",
        )
    return pairs


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def read(path):
    safe_result_root(path.parent)
    return read_result_file(path)


def publish(name, raw):
    safe_result_root(OUTPUT)
    OUTPUT.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=OUTPUT, delete=False) as f:
        f.write(raw)
    os.replace(f.name, OUTPUT / name)


def records(strategy):
    if strategy == "subing":
        raw = read(subing.ARCHIVE)
        require(sha256(raw).hexdigest() == subing.ARCHIVE_SHA256, "V5_CATALOG_CHANGED")
        for item in json.loads(raw)["items"]:
            for tick, key in ((1, "primary"), (2, "stress")):
                row = dict(
                    product=item["product"].upper(),
                    ticks=tick,
                    start=item["start"],
                    end=item["end"],
                )
                if item["status"] == "COMPLETE":
                    require(item[key]["slippage_ticks"] == tick, "V5_COST")
                    yield dict(row, **item[key], status="COMPLETED")
                else:
                    yield dict(row, status="BLOCKED", reason=item["status"])
    else:
        supplements = additional_pairs() if strategy == "htdy" else {}
        for r in csv.DictReader(
            io.StringIO(read(OUTPUT / strategy / "summary.csv").decode("utf-8-sig"))
        ):
            key = (r["product"], int(r["ticks"]))
            if key in supplements:
                require(r["status"] == "BLOCKED", "SUPPLEMENT_COLLISION")
                yield dict(
                    supplements.pop(key), product=key[0], ticks=key[1], supplement=True
                )
            else:
                yield dict(r, ticks=int(r["ticks"]))
        require(not supplements, "UNEXPECTED_SUPPLEMENT")


def native(strategy, row):
    p, t, uid = row["product"].lower(), row["ticks"], row["run_id"]
    require(re.fullmatch("[a-f0-9]{64}", uid), "RUN_ID")
    if strategy == "subing":
        path = ROOT / "output/subing-v5-universe/runs" / (uid + ".json")
    else:
        path = (EXTRA if row.get("supplement") else OUTPUT / strategy) / (
            (f"{p}-{t}-" if strategy == "htdy" else "") + uid + ".json.gz"
        )
        require(
            row["artifact"] == str(path.relative_to(ROOT))
            and D(row["capital"]) == CAPITAL,
            "ARCHIVE_PATH",
        )
    raw = read(path)
    pin = sha256(raw).hexdigest()
    if strategy != "subing":
        require(row["sha256"] == pin, "RAW_DIGEST")
    run = json.loads(raw if strategy == "subing" else gzip.decompress(raw))
    s, r = run["snapshot"], run["result"]
    h = digest(s)
    require(
        uid == run["run_id"] and digest(r) == run.get("sha", run.get("result_sha256")),
        "RUN_DIGEST",
    )
    if strategy == "donchian":
        require(
            s["execution_policy_version"] == "donchian_physical_next_minute_v2"
            and h == run["configuration_id"]
            and digest([h, run["result_sha256"]]) == uid
            and (s["direction"], s["stress"], s["params"])
            == ("both", 0 if t == 1 else 3, [20, 10]),
            "DONCHIAN_ID",
        )
        x = json.loads(
            read(ROOT / "output/phase1-donchian-202612" / f"scope-{p}-60m-input.json")
        )
        require(
            digest(x["payload"]) == x["sha256"] == run["input_manifest_sha256"]
            and (x["payload"]["product"], x["payload"]["frequency"]) == (p, "60m")
            and digest([x["sha256"], s["inputs"]]) == s["input_sha256"],
            "DONCHIAN_MARKET",
        )
    elif strategy == "htdy":
        require(
            h == uid
            and s["formula"] == "huotian_dayou_original_v0"
            and s["availability_policy"] == "completed_plus_2_seconds"
            and s["capital"] == "1000000"
            and s["decision_policy"]
            == "htdy_32_completed_h1_terminal_reverse_minimum_v1"
            and (s["product"], s["frequency"], s["slip"], s["execution_policy"])
            == (p, "60m", t, "htdy_single_independent_cost_v3"),
            "HTDY_ID",
        )
    else:
        require(
            h == uid
            and (s["product"], s["slippage_ticks"], s["decision_policy"], s["study"])
            == (p, t, subing.POLICY, subing.STUDY),
            "V5_ID",
        )
        reconcile(r, "V5")
    return r, s["input_sha256"], pin


def lifecycle(trades):
    # A reduced leg is not a separate independent win.
    pnl = defaultdict(D)
    opened = set()
    when = {}
    for trade in trades:
        key = (trade["contract"], trade["native_entry_id"])
        if trade["status"] == "CLOSED":
            pnl[key] += D(trade["net_pnl"])
            when[key] = max(when.get(key, ""), trade["exit_at"])
        else:
            require(trade["status"] == "OPEN", "TRADE_STATE")
            opened.add(key)
            pnl[key] += D(trade["unrealized_pnl"]) - D(trade["fees"])
    closed = [pnl[k] for k in sorted(set(pnl) - opened, key=lambda k: (when[k], k))]
    return closed, len(opened), sum(pnl.values(), D(0))


def lot_summary(trades):
    by_entry = defaultdict(list)
    for trade in trades:
        by_entry[trade["contract"], trade["native_entry_id"]].append(trade)
    by_size = defaultdict(list)
    for group in by_entry.values():
        size = sum(t["quantity"] for t in group)
        require(size > 0, "SIZE")
        by_size[size].extend(group)
    rows = []
    for size, group in sorted(by_size.items()):
        closed, opened, net = lifecycle(group)
        rows.append(
            dict(
                lots=size,
                closed=len(closed),
                open=opened,
                closed_net=str(sum(closed, D(0))),
                net=str(net),
            )
        )
    return rows


def loss_summary(trades, fills):
    # Assign each complete lifecycle once, by the final physical exit (including any earlier reductions).
    exits = {f["native_trade_id"]: f for f in fills if f["position_effect"] != "OPEN"}
    by_entry = defaultdict(list)
    for trade in trades:
        by_entry[trade["contract"], trade["native_entry_id"]].append(trade)
    values = defaultdict(list)
    for group in by_entry.values():
        closed, opened, net = lifecycle(group)
        if opened or net >= 0:
            continue
        last = max(group, key=lambda t: t["exit_at"])
        fill = exits[last["native_exit_id"]]
        require(
            len(closed) == 1 and last["contract"] == fill["contract"], "LOSS_UNBOUND"
        )
        values[last["direction"], fill["role"]].append(net)
    return [
        dict(direction=side, role=role, count=len(v), amount=str(sum(v)))
        for (side, role), v in sorted(values.items())
    ]


def diagnostics(result, closed, curve, reporting):
    daily = result["report"]["native_settlements"]
    quarters = defaultdict(D)
    underwater = longest = 0
    peak = CAPITAL
    margin = D(0)
    for i, day in enumerate(daily):
        eq = curve[i + 1]
        underwater = underwater + 1 if eq < peak else 0
        longest = max(longest, underwater)
        peak = max(peak, eq)
        date = day["trading_day"]
        quarters[date[:4] + "Q" + str((int(date[5:7]) - 1) // 3 + 1)] += eq - curve[i]
        require(eq > 0, "NON_POSITIVE_EQUITY")
        margin = max(margin, D(day["after"]["native_margin"]["repr"]) * 100 / eq)
    fills = result["report"]["native_fills"]
    fee = sum((D(f["fee"]) for f in fills), D(0))
    require(
        abs(fee + reporting - sum((D(d["fees"]) for d in daily), D(0))) < D(".01"),
        "FEE_MISMATCH",
    )
    slip = sum((D(f.get("execution_cost", "0")) for f in fills), D(0))
    wins = [x for x in closed if x > 0]
    losses = [x for x in closed if x < 0]
    gross = sum(wins, D(0))
    loss = sum(losses, D(0))
    orders = [o for a in result["report"]["attempts"] for o in a["orders"]]
    parts = loss_summary(result["trades"], fills)
    require(
        sum(x["count"] for x in parts) == len(losses)
        and sum(D(x["amount"]) for x in parts) == loss,
        "LOSS_TOTAL",
    )
    return dict(
        quarters={k: str(v) for k, v in quarters.items()},
        by_size=lot_summary(result["trades"]),
        by_loss=parts,
        longest_underwater=longest,
        terminal_underwater=underwater,
        peak_settlement_margin_pct=str(margin),
        commission=str(fee - slip),
        order_reporting_fees=str(reporting),
        independent_slippage=str(slip)
        if any("execution_cost" in f for f in fills)
        else None,
        submitted=len(orders),
        no_fill=sum(o["filled"] == 0 for o in orders),
        mean_trade=str((gross + loss) / len(closed)) if closed else None,
        payoff=str(-gross * len(losses) / loss / len(wins))
        if losses and wins
        else None,
        profit_factor=str(-gross / loss) if losses else None,
        top_share_pct=str(max(wins) * 100 / gross) if wins else None,
        losses=len(losses),
        loss_amount=str(loss),
        worst_trade=str(min(losses, default=D(0))),
    )


def stats(result, days):
    daily = result["report"]["native_settlements"]
    dates = [x["trading_day"] for x in daily]
    require(len(dates) == days and dates == sorted(set(dates)), "DAYS")
    peak = CAPITAL
    dd = D(0)
    curve = [CAPITAL]
    for x, y in zip(daily, result["equity"], strict=True):
        eq = D(y["equity"])
        require(
            x["trading_day"] == y["trading_day"]
            and D(x["previous_equity"]) == curve[-1]
            and abs(eq - D(x["equity"])) < D("0.00001"),
            "DAILY_MISMATCH",
        )
        peak = max(eq, peak)
        dd = max(dd, (peak - eq) / peak)
        curve.append(eq)
    closed, open_count, total = lifecycle(result["trades"])
    net = curve[-1] - CAPITAL
    reporting = sum((D(d.get("order_reporting_fees", 0)) for d in daily), D(0))
    require(reporting >= 0 and abs(total - net - reporting) < D(".01"), "PNL_MISMATCH")
    streak = worst = 0
    for v in closed:
        streak = streak + 1 if v < 0 else 0
        worst = max(streak, worst)
    cuts = [
        dict(
            train_start=dates[i - 242],
            start=dates[i],
            end=dates[i + 120],
            train_net=str(curve[i] - curve[i - 242]),
            test_net=str(curve[i + 121] - curve[i]),
        )
        for i in range(242, days - 120, 121)
    ]
    return dict(
        start=dates[0],
        end=dates[-1],
        days=days,
        net_pnl=str(net),
        max_drawdown_pct=str(dd * 100),
        closed=len(closed),
        open=open_count,
        without_best=str(net - max([D(0), *closed])),
        first_half=str(curve[days // 2] - CAPITAL),
        second_half=str(curve[-1] - curve[days // 2]),
        wins=sum(v > 0 for v in closed),
        loss_streak=worst,
        folds=cuts,
        fills=len(result["report"]["native_fills"]),
        calendar=digest(dates),
        **diagnostics(result, closed, curve, reporting),
    )


def label(pair):
    if any(x["status"] != "COMPLETED" for x in pair):
        return "缺证"
    if pair[0]["days"] < 30:
        return "短窗基准"
    good = sum(D(x["net_pnl"]) > 0 for x in pair)
    if good < 2:
        return "成本敏感" if good else "暂缓"
    if min(x["closed"] for x in pair) < 30:
        return "样本少"
    if all(
        D(x[k]) > 0 for x in pair for k in ("without_best", "first_half", "second_half")
    ):
        return "优先复验"
    return "观察"


def ps_windows():
    path = EXTRA / "ps.csv"
    if not path.exists():
        return []
    data = list(csv.DictReader(io.StringIO(read(path).decode("utf-8-sig"))))
    expected = {"2025-01-07": 461, "2025-12-03": 242}
    runs = []
    pairs = {}
    for row in data:
        start = row["start"]
        tick = int(row["ticks"])
        require(
            start in expected
            and row["end"] == "2026-12-02"
            and row["product"] == "PS"
            and row["status"] == "COMPLETED"
            and tick in (1, 2),
            "PS_WINDOW",
        )
        result, inputs, pin = native("htdy", dict(row, supplement=True, ticks=tick))
        detail = stats(result, expected[start])
        require(
            detail["start"] == start
            and detail["end"] == row["end"]
            and D(detail["net_pnl"]) == D(row["net_pnl"])
            and detail["closed"] == int(row["closed"])
            and detail["open"] == int(row["open"]),
            "PS_MISMATCH",
        )
        pair = pairs.setdefault(start, {})
        require(tick not in pair, "PS_DUPLICATE")
        pair[tick] = (inputs, detail["calendar"])
        runs.append(
            dict(
                detail,
                run_id=row["run_id"],
                input_sha256=inputs,
                sha256=pin,
                supplement=True,
                product="PS",
                strategy="htdy",
                ticks=tick,
                status="COMPLETED",
                assessment="异窗单列",
            )
        )
    require(
        pairs
        and all(set(pair) == {1, 2} and pair[1] == pair[2] for pair in pairs.values()),
        "PS_PAIR",
    )
    return runs


def build(strategy, products):
    rows = list(records(strategy))
    index = {(r["product"], r["ticks"]): r for r in rows}
    require(
        len(rows) == len(index) == 2 * len(products)
        and set(index) == {(p, t) for p in products for t in (1, 2)},
        "SCOPE",
    )
    for p in products:
        pair = []
        for t in (1, 2):
            row = index[p, t]
            item = dict(
                strategy=strategy,
                product=p,
                ticks=t,
                status=row["status"],
                start=row["start"],
                end=row["end"],
            )
            if row.get("supplement"):
                item["supplement"] = True
            if row["status"] == "BLOCKED":
                require(row["reason"] and not row.get("net_pnl"), "EXCLUSION")
                item["reason"] = row["reason"]
                if strategy == "htdy" and p == "PS" and t == 1:
                    windows = ps_windows()
                    if windows:
                        item["other_windows"] = windows
            else:
                require(row["status"] == "COMPLETED", "STATE")
                result, inputs, pin = native(strategy, row)
                detail = stats(result, STRATEGIES[strategy])
                require(
                    all(detail[k] == row[k] for k in ("start", "end"))
                    and all(detail[k] == int(row[k]) for k in ("closed", "open"))
                    and all(
                        abs(D(detail[k]) - D(row[k])) <= D(".005")
                        for k in ("net_pnl", "max_drawdown_pct")
                    ),
                    "SUMMARY_MISMATCH",
                )
                item.update(
                    detail, run_id=row["run_id"], input_sha256=inputs, sha256=pin
                )
            pair.append(item)
        if all(x["status"] == "COMPLETED" for x in pair):
            require(
                all(pair[0][k] == pair[1][k] for k in ("input_sha256", "calendar")),
                "PAIR_INPUT_DRIFT",
            )
        for r in pair:
            yield dict(r, assessment=label(pair))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", choices=STRATEGIES)
    args = parser.parse_args()
    products = [
        s.upper()
        for s in read(ROOT / "data/universe/active_products.txt").decode().split()
    ]
    require(len(products) == len(set(products)) == 43, "PRODUCT_SCOPE")
    all_rows = []
    for key in [args.check] if args.check else STRATEGIES:
        rows = list(build(key, products))
        print(
            key,
            Counter(r["assessment"] for r in rows[::2]),
            "fills",
            sum(r.get("fills", 0) for r in rows),
            "days",
            sum(r.get("days", 0) for r in rows),
            flush=True,
        )
        all_rows.extend(rows)
    if not args.check:
        buf = io.StringIO()
        writer = csv.DictWriter(
            buf,
            list(
                dict.fromkeys(
                    k
                    for r in all_rows
                    for k in r
                    if k
                    not in ("folds", "quarters", "by_size", "by_loss", "other_windows")
                )
            ),
            extrasaction="ignore",
        )
        writer.writeheader()
        writer.writerows(all_rows)
        publish("matrix.csv", buf.getvalue().encode("utf-8-sig"))
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(
            [
                "strategy",
                "product",
                "ticks",
                "lots",
                "closed",
                "open",
                "closed_net",
                "net_before_reporting",
                "run_id",
            ]
        )
        for row in all_rows:
            for b in row.get("by_size", []):
                w.writerow(
                    [
                        row["strategy"],
                        row["product"],
                        row["ticks"],
                        b["lots"],
                        b["closed"],
                        b["open"],
                        b["closed_net"],
                        b["net"],
                        row["run_id"],
                    ]
                )
        publish("lots.csv", buf.getvalue().encode("utf-8-sig"))
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(
            [
                "strategy",
                "product",
                "ticks",
                "direction",
                "final_exit",
                "losses",
                "amount",
                "all_losses",
                "all_closed",
                "run_id",
            ]
        )
        for r in all_rows:
            for b in r.get("by_loss", []):
                w.writerow(
                    [
                        r["strategy"],
                        r["product"],
                        r["ticks"],
                        b["direction"],
                        b["role"],
                        b["count"],
                        b["amount"],
                        r["losses"],
                        r["closed"],
                        r["run_id"],
                    ]
                )
        publish("losses.csv", buf.getvalue().encode("utf-8-sig"))
        publish(
            "matrix.json",
            encode(
                dict(
                    version="native_matrix_v1", sha256=digest(all_rows), items=all_rows
                )
            ).encode(),
        )


if __name__ == "__main__":
    main()
