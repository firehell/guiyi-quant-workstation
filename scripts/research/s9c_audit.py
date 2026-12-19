"""Reconcile native evidence; compare actual account paths without rescaling trades."""

from collections import Counter, defaultdict
import csv
from decimal import Decimal as D
from hashlib import sha256
import gzip
import json
from pathlib import Path
import sys

from app.backtest_center.codec import digest
from s8b_audit import check_fills, drawdown, minutes, reduction_groups, verify_margin
from s9c_capital import CAPITAL, OUT, ROOT, VERSION, control, old
from sprint_compare import execution, submissions
from sprint_portfolio_attribution import ALL, account, compare, product, publish
from sprint_portfolio_audit import check, load, sha, verify_decisions, verify_retries

WINDOWS = {165: ["2026-04-01", "2026-12-02"], 561: ["2023-12-04", "2026-03-31"]}


def classify(attempt, cap):
    prior, committed, estimate = (
        D(attempt[key]) for key in ("prior_equity", "committed", "estimated_margin")
    )
    check(verify_margin([attempt], cap) == 1, "NOT_REJECTED")
    return dict(
        cause="standalone" if estimate * 100 > prior * cap else "competition",
        equity=prior,
        committed=committed,
        increment=estimate,
        alone_pct=round(estimate * 100 / prior, 6),
        combined_pct=round((estimate + committed) * 100 / prior, 6),
    )


def compressed_content(path):
    with gzip.open(path) as f:
        h = sha256()
        for chunk in iter(lambda: f.read(1048576), b""):
            h.update(chunk)
    return h.hexdigest()


def prior_match(keys, raw, path):
    with (old.OUT / "summary.csv").open() as f:
        (row,) = [
            r
            for r in csv.DictReader(f)
            if all(int(r[k]) == keys[k] for k in ("lots", "cap", "tick"))
        ]
    base = load(ROOT / row["artifact"])
    b, t = base["result"], raw["result"]
    stream = old.OUT / (base["run_id"] + ".minutes.gz")
    check(
        row["run_id"] == base["run_id"]
        and base["snapshot"]["policy"] == old.VERSION
        and base["snapshot"]["input_sha256"] == raw["snapshot"]["input_sha256"]
        and sha(stream) == b["minute_sha"],
        "OLD_CONTROL",
    )
    return dict(
        **keys,
        base_id=base["run_id"],
        base_artifact=row["artifact"],
        submissions_same=submissions(b) == submissions(t),
        fills_same=execution(b) == execution(t),
        settlements_same=b["daily"] == t["daily"],
        minutes_same=compressed_content(stream) == compressed_content(path),
        net_delta=D(t["daily"][-1]["after"]["equity"])
        - D(b["daily"][-1]["after"]["equity"]),
    )


def reconcile(path, window, lots, cap, tick, baseline, tables):
    raw = load(path)
    uid, snap, result = raw["run_id"], raw["snapshot"], raw["result"]
    keys = dict(window=window, lots=lots, cap=cap, tick=tick, run_id=uid)
    check(
        snap["window"] == WINDOWS[window]
        and snap["capital"] == CAPITAL
        and snap["slip"] == tick
        and D(snap["max_margin"]) == D(cap) / 100
        and (
            snap["max_positions"],
            snap["max_lots"],
            snap["risk_policy"],
            snap["delay"],
        )
        == (7, 100, "none", 2)
        and snap["input_sha256"] == digest(snap["inputs"])
        and set(snap["inputs"]["ht"]) == set(ALL) - {"jm"},
        "IDENTITY",
    )
    if lots == 4:
        check(
            baseline["run_id"] == uid
            and snap["policy"]
            == (old.VERSION if window == 561 else "A_jm_V5_extension_flat_v1"),
            "FOUR_CONTROL",
        )
    else:
        check(
            snap["control_run"] == baseline["run_id"]
            and snap["policy"] == VERSION
            and snap["source"]["s9c_capital"]
            == sha(Path(__file__).with_name("s9c_capital.py"))
            and (snap["jm_lots"], snap["cap_pct"]) == (lots, cap)
            and path.name == f"d{window}-jm{lots}-cap{cap}-{tick}-{uid}.json.gz",
            "TARGET",
        )
    daily = result["daily"]
    days = [r["day"] for r in daily]
    check(
        days == sorted(set(days))
        and len(days) == window
        and [days[0], days[-1]] == WINDOWS[window],
        "DAYS",
    )
    rolls = None
    if window == 165:
        selection = json.loads(
            (old.OUT.parent / "extension/selection.json").read_bytes()
        )
        rank = selection["rank"]
        check(
            snap["inputs"]["jm"]["selection"] == digest(selection)
            and days == [r["trading_day"] for r in rank],
            "RANK",
        )
        rolls = {
            a["contract"]: b["trading_day"]
            for a, b in zip(rank, rank[1:])
            if a["contract"] != b["contract"]
        }
    stream = path.parent / (uid + ".minutes.gz")
    stats = minutes(stream, result, days)
    verify_decisions(snap["inputs"]["jm"]["events"], result["jm_applications"])
    attempts = result["attempts"]
    verify_retries(attempts)
    reductions = check_fills(result["fills"], lots, roll_days=rolls)
    check(sum(reduction_groups(result, lots).values()) == reductions, "REDUCTIONS")
    pnl, equity = [], D(CAPITAL)
    for d in daily:
        check(set(d["changes"]) == set(ALL), "SCOPE")
        pnl.append(sum(map(D, d["changes"].values())))
        equity += pnl[-1]
        check(equity == D(d["after"]["equity"]), "SETTLEMENT")
    attrs, joint, legs, reasons = account(
        "risk" if cap == 30 else "both", CAPITAL, tick, raw
    )
    total = attrs[0]
    (jm,) = [r for r in attrs if r["scope"] == "JM"]
    check(
        verify_margin(attempts, cap) == len(reasons) == total["rejected"]
        and total["net"] == equity - CAPITAL,
        "RECONCILE",
    )
    statuses = Counter(a["status"] for a in result["jm_applications"])
    for status, count in sorted(statuses.items()):
        tables["applications"].append(dict(**keys, status=status, count=count))
    counter = Counter()
    jm_attempts = 0
    for a in attempts:
        if a.get("role") == "OPEN" and a.get("action") == "OPEN":
            jm_attempts += 1
            check(a["requested"] == lots, "JM_ATTEMPT_SIZE")
        if a.get("reason") != "ESTIMATED_MARGIN_LIMIT":
            continue
        detail = classify(a, cap)
        side = "JM" if product(a["contract"]) == "jm" else "HT"
        if side == "JM":
            check(a["requested"] == lots, "JM_REJECTION_SIZE")
        counter[side, detail["cause"]] += 1
        tables["rejections"].append(
            dict(
                **keys,
                scope=side,
                contract=a["contract"],
                day=a["trading_day"],
                signal_at=a["signal_available_at"],
                direction=a["side"],
                **detail,
            )
        )
    row = dict(
        **keys,
        **drawdown(pnl, D(CAPITAL)),
        **stats,
        jm_net=jm["net"],
        ht_net=total["net"] - jm["net"],
        jm_signals=len(result["jm_applications"]),
        jm_queued=statuses["QUEUED"],
        jm_attempts=jm_attempts,
        jm_opens=jm["opens"],
        jm_closed=jm["closed"],
        jm_reductions=reductions,
        jm_rejected=jm["rejected"],
        rejected=total["rejected"],
        jm_standalone=counter["JM", "standalone"],
        jm_competition=counter["JM", "competition"],
        ht_standalone=counter["HT", "standalone"],
        ht_competition=counter["HT", "competition"],
        fills=len(result["fills"]),
        closed=total["closed"],
        commission=total["commission"],
        slippage=total["slippage"],
        both_loss_days=joint[0]["both_loss_days"],
        joint_loss=joint[0]["joint_loss"],
        input_sha=snap["input_sha256"],
        source_sha=digest(snap["source"]),
        artifact=str(path.relative_to(ROOT)),
    )
    if lots == 4:
        check(
            all(
                D(row[k]) == D(baseline[k])
                for k in (
                    "net",
                    "dd_pct",
                    "jm_net",
                    "ht_net",
                    "fills",
                    "closed",
                    "rejected",
                )
            ),
            "BASELINE_RECHECK",
        )
    elif window == 561:
        tables["old_size"].append(prior_match(keys, raw, stream))
    tables["summary"].append(row)
    print(
        "CHECKED",
        window,
        lots,
        cap,
        tick,
        row["net"],
        row["dd_pct"],
        row["jm_opens"],
        row["jm_rejected"],
    )
    return row, legs, reasons


def pair(axis, base, target, tables):
    b, old_legs, _ = base
    t, legs, reasons = target
    keys = {k: t[k] for k in ("window", "lots", "cap", "tick", "run_id")}
    keys.update(axis=axis, base_id=b["run_id"])
    changes, detail = compare(keys, old_legs, legs, reasons)
    check(
        abs(changes[0]["delta"] - (t["net"] - b["net"])) <= D("0.00001"), "ATTRIBUTION"
    )
    timing = {
        k
        for k in old_legs.keys() & legs.keys()
        if old_legs[k]["closed"] != legs[k]["closed"]
        or [part[0] for part in old_legs[k]["path"]]
        != [part[0] for part in legs[k]["path"]]
    }
    for row in detail:
        key = row["contract"], row["direction"], row["signal_available_at"]
        row["timing_changed"] = key in timing if row["kind"] == "changed" else ""
    tables["affected"].extend(detail)
    tables["cohorts"].extend(changes)
    tables["comparison"].append(
        dict(
            **keys,
            jm_timing_changed=sum(product(k[0]) == "jm" for k in timing),
            ht_timing_changed=sum(product(k[0]) != "jm" for k in timing),
            **{
                k + "_delta": t[k] - b[k]
                for k in (
                    "net",
                    "dd_pct",
                    "minute_dd_pct",
                    "peak_margin_pct",
                    "jm_net",
                    "ht_net",
                    "jm_opens",
                    "jm_rejected",
                    "rejected",
                )
            },
        )
    )


def stability(rows):
    """Count signs within the four independent comparisons; do not add or chain PnL."""
    for lots in (1, 2, 3):
        for cap in (30, 100):
            cells = {
                (r["window"], r["tick"]): r
                for r in rows
                if r["axis"] == "direct_vs_four"
                and r["lots"] == lots
                and r["cap"] == cap
            }
            check(
                set(cells) == {(w, t) for w in WINDOWS for t in (1, 2)}, "MISSING_CELL"
            )
            yield dict(
                lots=lots,
                cap=cap,
                cells=len(cells),
                more_opens=sum(r["jm_opens_delta"] > 0 for r in cells.values()),
                lower_peak_margin=sum(
                    r["peak_margin_pct_delta"] < 0 for r in cells.values()
                ),
                lower_dd=sum(r["dd_pct_delta"] < 0 for r in cells.values()),
                higher_net=sum(r["net_delta"] > 0 for r in cells.values()),
                higher_net_nonworse_dd=sum(
                    r["net_delta"] > 0 and r["dd_pct_delta"] <= 0
                    for r in cells.values()
                ),
            )


def main(windows):
    tables = defaultdict(list)
    for window in windows:
        groups = {}
        for cap in (30, 100):
            for tick in (1, 2):
                baseline, path = control(window, cap, tick)
                for lots in (4, 1, 2, 3):
                    if lots < 4:
                        (path,) = OUT.glob(
                            f"d{window}-jm{lots}-cap{cap}-{tick}-*.json.gz"
                        )
                    groups[lots, cap, tick] = reconcile(
                        path, window, lots, cap, tick, baseline, tables
                    )
        check(
            len(groups) == 16
            and len({(r["clock_sha"], r["input_sha"]) for r, _, _ in groups.values()})
            == 1
            and len({r["source_sha"] for r, _, _ in groups.values() if r["lots"] != 4})
            == 1,
            "PAIR_INPUT",
        )
        for (lots, cap, tick), target in groups.items():
            if cap == 30:
                pair("cap30_vs_unlimited", groups[lots, 100, tick], target, tables)
            if lots < 4:
                pair("direct_vs_four", groups[4, cap, tick], target, tables)
            if tick == 2:
                pair("stress_vs_one", groups[lots, cap, 1], target, tables)
    if set(windows) == set(WINDOWS):
        tables["stability"].extend(stability(tables["comparison"]))
    for name, rows in tables.items():
        publish(OUT / (name + ".csv"), rows)
    print("AUDITED", {k: len(v) for k, v in tables.items()})


if __name__ == "__main__":
    main((165,) if sys.argv[1:] == ["--tail-only"] else (165, 561))
