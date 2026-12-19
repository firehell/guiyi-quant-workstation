"""Read native records, validate the original control cells and attribute paired changes."""

import argparse
from collections import Counter
from datetime import datetime
from decimal import Decimal as D
import gzip
from hashlib import file_digest, sha256
import json
from statistics import median

from app.backtest_center.codec import digest
from app.research_center.product_matrix import portfolios
from s8b_capital import OUT, ROOT, CAPITAL, VERSION, grid
from sprint_compare import execution, submissions, raw as previous
from sprint_portfolio_attribution import ALL, SCOPES, account, compare, product, publish
from sprint_portfolio_audit import check, load, sha, verify_decisions, verify_retries


def drawdown(changes, initial):
    value = peak = initial
    dd = D(0)
    trough = underwater = recovery = negative = streak = 0
    for i, move in enumerate(changes, 1):
        value += move
        check(value > 0, "NONPOSITIVE_EQUITY")
        peak = max(value, peak)
        current = (peak - value) * 100 / peak
        if current > dd:
            dd, trough = current, i
        underwater = underwater + 1 if current else 0
        recovery = max(underwater, recovery)
        negative = negative + 1 if move < 0 else 0
        streak = max(streak, negative)
    return dict(
        net=value - initial,
        dd_pct=round(dd, 4),
        trough_index=trough,
        longest_underwater=recovery,
        terminal_underwater=underwater,
        loss_day_streak=streak,
    )


def periods(days):
    years = sorted({d[:4] for d in days})
    for y in years:
        indexes = [i for i, d in enumerate(days) if d.startswith(y)]
        yield "year_" + y, indexes[0], indexes[-1] + 1
    yield "prefix", 0, 242
    for start in range(242, len(days), 121):
        end = min(len(days), start + 121)
        label = "fold" if end - start == 121 else "tail"
        yield f"{label}_{start + 1}", start, end


def rolling(days, equity, width):
    """Slide over one continuous settled account; never reset capital or positions."""
    check(0 < width <= len(days) == len(equity) - 1, "ROLLING_SPAN")
    changes = [equity[end] - equity[end - width] for end in range(width, len(equity))]
    start = changes.index(min(changes))
    return dict(
        width=width,
        windows=len(changes),
        positive=sum(x > 0 for x in changes),
        worst=min(changes),
        worst_start=days[start],
        worst_end=days[start + width - 1],
        median=median(changes),
        best=max(changes),
    )


def verify_margin(attempts, cap):
    count = 0
    for attempt in attempts:
        if attempt.get("reason") != "ESTIMATED_MARGIN_LIMIT":
            continue
        prior, committed, estimate = map(
            D,
            (
                attempt["prior_equity"],
                attempt["committed"],
                attempt["estimated_margin"],
            ),
        )
        check(
            cap < 100
            and not attempt["orders"]
            and prior > 0
            and committed >= 0
            and estimate > 0
            and (estimate + committed) * 100 > prior * cap,
            "BAD_MARGIN_REJECTION",
        )
        count += 1
    return count


def check_fills(fills, lots, *, roll_days=None):
    held = Counter()
    ids = set()
    reductions = 0
    for f in fills:
        check(f["native_trade_id"] not in ids, "DUP_TRADE")
        ids.add(f["native_trade_id"])
        check(
            datetime.fromisoformat(f["signal_available_at"])
            < datetime.fromisoformat(f["native_order_at"])
            < datetime.fromisoformat(f["native_fill_at"]),
            "FILL_CLOCK",
        )
        check(D(f["fee"]) == D(f["commission"]) + D(f["execution_cost"]), "FILL_FEE")
        if product(f["contract"]) != "jm":
            continue
        key = f["contract"], f["direction"]
        qty = f["quantity"]
        check(type(qty) is int and qty > 0, "JM_QUANTITY")
        if f["position_effect"] == "OPEN":
            check(
                f["role"] == "OPEN" and not sum(held.values()) and qty == lots,
                "JM_OPEN_SIZE",
            )
            held[key] = qty
        else:
            check(
                f["position_effect"] in ("CLOSE", "CLOSE_TODAY") and qty <= held[key],
                "JM_EXIT_SIZE",
            )
            held[key] -= qty
            if f["role"] == "ROLL_CLOSE_OLD":
                check(
                    not held[key]
                    and roll_days
                    and roll_days.get(f["contract"]) == f["trading_day"],
                    "JM_ROLL_EXIT",
                )
            else:
                check(
                    f["role"] == ("REDUCE" if held[key] else "CLEAR"),
                    "JM_REDUCE_OR_CLEAR",
                )
            reductions += int(f["role"] == "REDUCE")
    return reductions


def reduction_groups(result, lots):
    """The native V5 manager has distinct first/second high and EMA/quarter rules."""
    from guiyi_quant.subing_original_holding22 import SHORT_FIRST, SHORT_SECOND
    from scripts.research.subing_original_quarter89 import REDUCE as quarter

    orders = {}
    for a in result["attempts"]:
        if a["role"] == "REDUCE":
            check(a["signal_id"] not in orders, "AMBIGUOUS_REDUCTION")
            orders[a["signal_id"]] = a
    counts = Counter()
    for f in result["fills"]:
        if f["role"] != "REDUCE":
            continue
        a = orders[f["signal_id"]]
        side = f["direction"]
        sign = 1 if side == "LONG" else -1
        before = sign * f["positions_before"][f["contract"]]
        after = sign * f["positions_after"][f["contract"]]
        reasons = a["reasons"]
        qty = f["quantity"]
        check(
            a["contract"] == f["contract"]
            and a["side"] == sign
            and reasons
            and 0 < after < before <= lots
            and before - after == qty == a["requested"],
            "REDUCTION_DETAIL",
        )
        if SHORT_FIRST in reasons:
            check((side, lots, before, after) == ("SHORT", 4, 4, 3), "FIRST_HIGH")
        if SHORT_SECOND in reasons:
            check((side, lots, before, after) == ("SHORT", 4, 3, 1), "SECOND_HIGH")
        if quarter in reasons:
            check(side == "LONG" and qty == before // 4, "FIRST_LOW_QUARTER")
        counts[side, "|".join(reasons), before, qty, after] += 1
    return counts


def minutes(path, expected, days, failure=None):
    check(sha(path) == expected["minute_sha"], "MINUTES_DIGEST")
    count = 0
    calendar = []
    peak = floor = D(CAPITAL)
    dd = margin_peak = frozen_peak = D(0)
    prior = ""
    clock = sha256()
    with gzip.open(path, "rt") as f:
        for line in f:
            at, day, e, m, c, fz, _ = line.split("|")
            equity, margin, cash, frozen = map(D, (e, m, c, fz))
            check(
                prior < at and equity > 0 and min(margin, cash, frozen) >= 0,
                "MINUTE_RECORD",
            )
            if not calendar or calendar[-1] != day:
                calendar.append(day)
            clock.update(f"{at}|{day}\n".encode())
            prior = at
            count += 1
            peak = max(peak, equity)
            dd = max(dd, 100 * (peak - equity) / peak)
            margin_peak = max(margin_peak, 100 * margin / equity)
            floor = min(floor, cash)
            frozen_peak = max(frozen_peak, frozen)
    if failure is not None:
        balance = failure["account"]
        check(
            (
                min(D(balance[k]) for k in ("cash", "margin", "frozen_cash")) < 0
                or D(balance["total_value"]) <= 0
            )
            and prior < failure["at"]
            and count + 1 == failure["steps"]
            and min(floor, D(balance["cash"])) == D(failure["min_cash"]),
            "BLOCKED_CLOCK",
        )
        return None
    check(
        count == expected["steps"]
        and calendar == days
        and floor == D(expected["min_cash"])
        and frozen_peak == D(expected["max_frozen"]),
        "MINUTE_SERIES",
    )
    return dict(
        min_cash=floor,
        max_frozen=frozen_peak,
        minute_dd_pct=round(dd, 4),
        peak_margin_pct=round(margin_peak, 4),
        steps=count,
        clock_sha=clock.hexdigest(),
    )


def control(raw, path, old):
    prior, minute_sha = previous(old)
    with gzip.open(path, "rb") as f:
        check(file_digest(f, "sha256").hexdigest() == minute_sha, "CONTROL_STREAM")
    check(prior["snapshot"]["inputs"] == raw["snapshot"]["inputs"], "CONTROL_INPUTS")
    a, b = raw["result"], prior["result"]
    check(
        execution(a) == execution(b)
        and submissions(a) == submissions(b)
        and a["daily"] == b["daily"]
        and a["jm_applications"] == b["jm_applications"],
        "CONTROL_CHANGED",
    )
    return prior["run_id"]


def verify(raw, old, tables):
    s, result, uid = raw["snapshot"], raw["result"], raw["run_id"]
    lots, cap, tick = s["jm_lots"], s["cap_pct"], s["slip"]
    keys = dict(lots=lots, cap=cap, tick=tick, run_id=uid)
    stream = OUT / (uid + ".minutes.gz")
    control_id = control(raw, stream, old) if old else ""
    daily = result["daily"]
    days = [r["day"] for r in daily]
    check(
        len(days) == 561
        and days == sorted(set(days))
        and (days[0], days[-1]) == ("2023-12-04", "2026-03-31"),
        "DAYS",
    )
    verify_retries(result["attempts"])
    verify_decisions(s["inputs"]["jm"]["events"], result["jm_applications"])
    reductions = check_fills(result["fills"], lots)
    groups = reduction_groups(result, lots)
    check(sum(groups.values()) == reductions, "REDUCTION_COUNT")
    for (side, reasons, before, qty, after), count in sorted(groups.items()):
        tables["reductions"].append(
            dict(
                **keys,
                side=side,
                reasons=reasons,
                before=before,
                filled=qty,
                after=after,
                count=count,
            )
        )
    series = minutes(stream, result, days)
    pnl, jm, equity = [], [], [D(CAPITAL)]
    for d in daily:
        check(set(d["changes"]) == set(ALL), "UNEXPECTED_MEMBER")
        pnl.append(sum(map(D, d["changes"].values())))
        jm.append(D(d["changes"]["jm"]))
        equity.append(equity[-1] + pnl[-1])
        check(equity[-1] == D(d["after"]["equity"]), "EQUITY")
    for label, start, end in periods(days):
        tables["folds"].append(
            dict(
                **keys,
                label=label,
                start=days[start],
                end=days[end - 1],
                days=end - start,
                jm_net=sum(jm[start:end]),
                **drawdown(pnl[start:end], equity[start]),
            )
        )
    for width in (121, 242):
        tables["rolling"].append(dict(**keys, **rolling(days, equity, width)))
    attrs, overlap, legs, rejected = account(
        "both" if cap == 100 else "risk", CAPITAL, tick, raw
    )
    tables["attribution"].extend(dict(r, lots=lots, cap=cap) for r in attrs)
    check(verify_margin(result["attempts"], cap) == len(rejected), "MARGIN_COUNT")
    jm_row = next(a for a in attrs if a["scope"] == "JM")
    all_row = attrs[0]
    stats = drawdown(pnl, D(CAPITAL))
    check(stats["net"] == all_row["net"] and jm_row["net"] == sum(jm), "ATTRIBUTION")
    joint = {
        k: v
        for k, v in overlap[0].items()
        if k in ("both_held_days", "both_loss_days", "joint_loss", "correlation")
    }
    row = dict(
        **keys,
        **stats,
        **series,
        **joint,
        ht_net=stats["net"] - sum(jm),
        jm_net=sum(jm),
        jm_closed=jm_row["closed"],
        jm_reductions=reductions,
        rejected=all_row["rejected"],
        jm_rejected=jm_row["rejected"],
        fills=len(result["fills"]),
        closed=all_row["closed"],
        commission=all_row["commission"],
        slippage=all_row["slippage"],
        baseline_run=control_id,
    )
    print(
        "AUDITED",
        lots,
        cap,
        tick,
        row["net"],
        row["dd_pct"],
        row["jm_closed"],
        control_id[:8],
    )
    return row, legs, rejected


def compare_runs(tables, axis, baseline, current):
    base, ledger, _ = baseline
    target, legs, rejected = current
    keys = {k: target[k] for k in ("lots", "cap", "tick", "run_id")}
    keys["base_id"] = base["run_id"]
    changes, detail = compare(keys, ledger, legs, rejected)
    check(
        abs(changes[0]["delta"] - (target["net"] - base["net"])) <= D("0.00001"),
        "COHORT_TOTAL",
    )
    # A different lot count mechanically changes fees and PnL. Count changed
    # execution timestamps separately from quantity or price changes.
    timing = {
        k
        for k in ledger.keys() & legs.keys()
        if [t[0] for t in ledger[k]["path"]] != [t[0] for t in legs[k]["path"]]
        or ledger[k]["closed"] != legs[k]["closed"]
    }
    for row in changes:
        row["timing_changed"] = sum(
            product(k[0]) in SCOPES[row["scope"]] for k in timing
        )
    for row in detail:
        key = row["contract"], row["direction"], row["signal_available_at"]
        row["timing_changed"] = key in timing if row["kind"] == "changed" else ""
    tables[axis + "comparison"].extend(changes)
    tables[axis + "affected"].extend(detail)


def main(partial=False):
    controls = {
        (4, {"both": 100, "risk": 30}[r["group"]], int(r["tick"])): r
        for r in portfolios(ROOT / "output", "v2")["items"]
        if r["capital"] == str(CAPITAL) and r["group"] in ("risk", "both")
    }
    check(len(controls) == 4, "BASELINES")
    tables = {
        k: []
        for k in ("summary", "attribution", "folds", "rolling", "blocked", "reductions")
    }
    for axis in ("", "size_", "cost_"):
        tables[axis + "comparison"] = []
        tables[axis + "affected"] = []
    records = {}
    source = sha(ROOT / "scripts/research/s8b_capital.py")
    pin = None
    seen = set()
    for path in sorted([*OUT.glob("*.json.gz"), *OUT.glob("*.blocked.json")]):
        failed = path.name.endswith(".blocked.json")
        raw = json.loads(path.read_bytes()) if failed else load(path)
        s, uid = raw["snapshot"], raw["run_id"]
        key = lots, cap, tick = s["jm_lots"], s["cap_pct"], s["slip"]
        pair = digest([s["source"], s["inputs"]])
        if not pin:
            pin = pair
        label = f"jm{lots}-cap{cap}-{tick}"
        check(
            path.resolve() == path
            and key in grid()
            and key not in seen
            and uid == digest(s)
            and pair == pin
            and s["profile"] == label
            and s["source"]["s8b_capital"] == source
            and s["input_sha256"] == digest(s["inputs"])
            and s["policy"] == VERSION
            and s["window"] == ["2023-12-04", "2026-03-31"]
            and s["capital"] == CAPITAL
            and D(s["max_margin"]) == D(cap) / 100
            and s["risk_policy"] == "none"
            and (s["max_positions"], s["max_lots"], s["delay"]) == (7, 100, 2),
            "GROUP",
        )
        seen.add(key)
        if failed:
            check(
                raw.pop("sha") == digest(raw)
                and key not in controls
                and path.name == uid + ".blocked.json"
                and raw["reason"] == "CASH_OR_MARGIN",
                "BLOCKED_RUN",
            )
            minutes(OUT / (uid + ".incomplete.minutes.gz"), raw, None, raw)
            tables["blocked"].append(
                dict(
                    lots=lots,
                    cap=cap,
                    tick=tick,
                    run_id=uid,
                    at=raw["at"],
                    reason=raw["reason"],
                    min_cash=raw["min_cash"],
                )
            )
            continue
        check(path.name == f"{label}-{uid}.json.gz", "ARCHIVE_PATH")
        row, legs, rejected = verify(raw, controls.get(key), tables)
        row["artifact"] = str(path.relative_to(ROOT))
        tables["summary"].append(row)
        records[key] = (row, legs, rejected)
    check(seen and (partial or seen == set(grid())), "INCOMPLETE_SET")
    check(len({row["clock_sha"] for row in tables["summary"]}) == 1, "CLOCK_DRIFT")
    for key, current in records.items():
        lots, cap, tick = key
        for axis, prior in [
            ("", (lots, 100, tick)),
            ("size_", (4, cap, tick)),
            ("cost_", (lots, cap, 1)),
        ]:
            if key != prior and prior in records:
                compare_runs(tables, axis, records[prior], current)
    dest = OUT / "partial" if partial else OUT
    check(dest.resolve() == dest, "AUDIT_OUTPUT")
    dest.mkdir(exist_ok=True)
    for name, values in tables.items():
        if values:
            publish(dest / (name + ".csv"), values)
    print(
        "COMPLETE", len(records), "BLOCKED", len(tables["blocked"]), "INPUT_CODE", pin
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--partial", action="store_true")
    main(parser.parse_args().partial)
