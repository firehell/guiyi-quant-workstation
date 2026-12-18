"""Publish the complete, checked portfolio comparison; no synthetic account returns."""

from collections import Counter
import csv
from decimal import Decimal as D
import json
import os

from sprint_portfolio_audit import OUT, ROOT, check, load, sha

ZERO = D(0)
HT = ("al", "zn", "ta", "ur", "pk", "oi")
ALL = (*HT, "jm")
SCOPES = {"ALL": ALL, "HT": HT, **{p.upper(): (p,) for p in ALL}}


def total(values):
    return sum(values, ZERO)


def correlation(x, y):
    check(len(x) == len(y) > 1, "CORRELATION_LENGTH")
    n = len(x)
    mx, my = total(x) / n, total(y) / n
    a = [v - mx for v in x]
    b = [v - my for v in y]
    norm = (total(v * v for v in a) * total(v * v for v in b)).sqrt()
    return (
        round(total(u * v for u, v in zip(a, b, strict=True)) / norm, 8) if norm else ""
    )


def product(contract):
    p = contract[:-4].lower()
    check(p in ALL and contract[-4:].isdigit(), "PRODUCT")
    return p


def cohort(result):
    """Merge all reductions and end marks by original native entry before matching."""
    fills = {f["native_trade_id"]: f for f in result["fills"]}
    check(len(fills) == len(result["fills"]), "DUPLICATE_FILL")
    legs = {}
    qty = Counter()
    for t in result["trades"]:
        leg = fills[t["native_entry_id"]]
        check(
            leg["position_effect"] == "OPEN"
            and leg["contract"] == t["contract"]
            and leg["direction"] == t["direction"],
            "TRADE_ENTRY",
        )
        key = leg["contract"], leg["direction"], leg["signal_available_at"]
        r = legs.setdefault(
            key,
            dict(
                entry=leg["native_trade_id"],
                net=ZERO,
                closed=True,
                path=[
                    (
                        leg["native_fill_at"],
                        leg["quantity"],
                        D(leg["price"]),
                        D(leg["fee"]),
                    )
                ],
            ),
        )
        check(r["entry"] == leg["native_trade_id"], "AMBIGUOUS_SIGNAL")
        qty[r["entry"]] += t["quantity"]
        if t["status"] == "CLOSED":
            closing = fills[t["native_exit_id"]]
            check(
                closing["contract"] == leg["contract"]
                and closing["position_effect"] != "OPEN",
                "CLOSE_IDENTITY",
            )
            r["net"] += D(t["net_pnl"])
            r["path"].append(
                (
                    closing["native_fill_at"],
                    t["quantity"],
                    D(t["exit_price"]),
                    D(t["fees"]),
                )
            )
        else:
            check(t["status"] == "OPEN", "TRADE_STATUS")
            r["closed"] = False
            r["net"] += D(t["unrealized_pnl"]) - D(t["fees"])
            r["path"].append(
                (t["marked_at"], t["quantity"], D(t["mark_price"]), D(t["fees"]))
            )
    check(
        qty
        == Counter(
            {
                i: f["quantity"]
                for i, f in fills.items()
                if f["position_effect"] == "OPEN"
            }
        ),
        "OPEN_SIZE",
    )
    return legs


def account(group, capital, tick, raw):
    result = raw["result"]
    keys = dict(group=group, capital=capital, tick=tick)
    daily = result["daily"]
    products = set(daily[0]["changes"])
    combined = group in ("both", "risk")
    attribution = []
    pnl = {p: [D(d["changes"][p]) for d in daily] for p in products}
    per_margin = {p: [D(d["after"]["per_margin"][p]) for d in daily] for p in products}
    legs = cohort(result)
    reasons = {
        (
            a["contract"],
            "LONG" if a["side"] == 1 else "SHORT",
            a["signal_available_at"],
        ): a["reason"]
        for a in result["attempts"]
        if a.get("reason") == "ESTIMATED_MARGIN_LIMIT"
    }
    for scope, members in SCOPES.items():
        selected = products.intersection(members)
        if not selected:
            continue
        values = [total(pnl[p][i] for p in selected) for i in range(len(daily))]
        margins = [total(per_margin[p][i] for p in selected) for i in range(len(daily))]
        entries = [leg for k, leg in legs.items() if product(k[0]) in selected]
        fills = [f for f in result["fills"] if product(f["contract"]) in selected]
        check(
            abs(total(values) - total(leg["net"] for leg in entries)) <= D("0.00001"),
            "TRADE_SETTLEMENT_DELTA",
        )
        attribution.append(
            dict(
                **keys,
                scope=scope,
                net=total(values),
                commission=total(D(f["commission"]) for f in fills),
                slippage=total(D(f["execution_cost"]) for f in fills),
                opens=len(entries),
                closed=sum(leg["closed"] for leg in entries),
                rejected=sum(product(k[0]) in selected for k in reasons),
                loss_days=sum(v < 0 for v in values),
                held_days=sum(m > 0 for m in margins),
                peak_daily_margin_pct=round(
                    max(
                        m * 100 / D(d["after"]["equity"])
                        for m, d in zip(margins, daily, strict=True)
                    ),
                    4,
                ),
                run_id=raw["run_id"],
            )
        )
    overlap = []
    if combined:
        x = [total(pnl[p][i] for p in HT) for i in range(len(daily))]
        y = pnl["jm"]
        losses = [a + b for a, b in zip(x, y, strict=True) if a < 0 and b < 0]
        overlap.append(
            dict(
                **keys,
                days=len(daily),
                both_held_days=sum(
                    per_margin["jm"][i] > 0 and any(per_margin[p][i] > 0 for p in HT)
                    for i in range(len(daily))
                ),
                both_loss_days=len(losses),
                joint_loss=total(losses),
                correlation=correlation(x, y),
                run_id=raw["run_id"],
            )
        )
    return attribution, overlap, legs, reasons


def compare(keys, base, target, reasons):
    matched = base.keys() & target.keys()
    dropped = base.keys() - target.keys()
    extra = target.keys() - base.keys()
    changed = {
        k
        for k in matched
        if base[k]["path"] != target[k]["path"]
        or base[k]["net"] != target[k]["net"]
        or base[k]["closed"] != target[k]["closed"]
    }
    detail = []
    for k in sorted(dropped | extra | changed):
        b, t = base.get(k, {}), target.get(k, {})
        reason = reasons.get(k, "")
        detail.append(
            dict(
                **keys,
                contract=k[0],
                direction=k[1],
                signal_available_at=k[2],
                kind="changed" if k in changed else "new" if k in extra else "absent",
                target_rejection=reason,
                base_entry=b.get("entry", ""),
                target_entry=t.get("entry", ""),
                base_closed=b.get("closed", ""),
                target_closed=t.get("closed", ""),
                base_net=b.get("net", ""),
                target_net=t.get("net", ""),
                delta=t.get("net", ZERO) - b.get("net", ZERO),
            )
        )
    lines = []
    for scope, products in SCOPES.items():

        def selected(k):
            return product(k[0]) in products

        gone = [base[k]["net"] for k in dropped if selected(k)]
        added = [target[k]["net"] for k in extra if selected(k)]
        matched_delta = total(
            target[k]["net"] - base[k]["net"] for k in matched if selected(k)
        )
        avoided = -total(n for n in gone if n < 0)
        missed = total(n for n in gone if n > 0)
        delta = total(v["net"] for k, v in target.items() if selected(k)) - total(
            v["net"] for k, v in base.items() if selected(k)
        )
        check(delta == matched_delta + avoided - missed + total(added), "COHORT_DRIFT")
        lines.append(
            dict(
                **keys,
                scope=scope,
                matched=sum(map(selected, matched)),
                changed=sum(map(selected, changed)),
                matched_delta=matched_delta,
                avoided_n=sum(n < 0 for n in gone),
                avoided=avoided,
                missed_n=sum(n > 0 for n in gone),
                missed=missed,
                flat_n=sum(n == 0 for n in gone),
                new_n=len(added),
                new_net=total(added),
                delta=delta,
            )
        )
    return lines, detail


def publish(path, rows):
    check(rows and path.resolve() == path, "CSV_PATH_OR_EMPTY")
    tmp = path.with_suffix(f".{os.getpid()}.tmp")
    with tmp.open("x", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    tmp.replace(path)


def publish_verified(audited, blocked, dest, version):
    # Explicitly consume this single historical archive. Never choose the latest run.
    summary = dest / "summary.csv"
    initial = sha(summary)
    with summary.open(encoding="utf-8") as f:
        entries = list(csv.DictReader(f))
    check(
        len(entries) + len(blocked) == 32
        and entries == [{k: str(v) for k, v in r.items()} for r in audited],
        "INCOMPLETE_SUMMARY",
    )
    groups = {}
    for r in entries:
        groups[r["group"], int(r["capital"]), int(r["tick"])] = r
    attribution, overlap, comparison, affected = [], [], [], []
    for c in (200000, 1000000, 100000, 500000):
        for t in (1, 2):
            ledgers, rejections = {}, {}
            for g in ("ht", "jm", "both", "risk"):
                if (g, c, t) not in groups:
                    continue
                r = groups[g, c, t]
                p = OUT / f"{g}-{c}-{t}-{r['run_id']}.json.gz"
                check(p.relative_to(ROOT).as_posix() == r["artifact"], "ARCHIVE_PATH")
                raw = load(p)
                check(
                    raw["snapshot"]["policy"]
                    == f"htdy_A_jm_V5_independent_cost_{version}"
                    and raw["run_id"] == r["run_id"],
                    "PROFILE",
                )
                a, o, ledgers[g], rejections[g] = account(g, c, t, raw)
                attribution += a
                overlap += o
                total_line = a[0]
                check(
                    total_line["scope"] == "ALL"
                    and all(
                        D(total_line[k]) == D(r[k])
                        for k in ("net", "commission", "slippage", "closed", "rejected")
                    ),
                    "SUMMARY_DRIFT",
                )
            if "ht" in ledgers and "jm" in ledgers:
                check(
                    not ledgers["ht"].keys() & ledgers["jm"].keys(), "OVERLAPPING_KEYS"
                )
                # Separate rows only provide before/after transaction cohorts, never a combination NAV.
                ledgers["separate"] = ledgers["ht"] | ledgers["jm"]
            for before, after in (
                ("separate", "both"),
                ("separate", "risk"),
                ("both", "risk"),
            ):
                if before not in ledgers or after not in ledgers:
                    continue
                keys = dict(
                    baseline=before,
                    target=after,
                    capital=c,
                    tick=t,
                    target_run_id=groups[after, c, t]["run_id"],
                )
                a, b = compare(keys, ledgers[before], ledgers[after], rejections[after])
                comparison += a
                affected += b
    hashes = {"summary.csv": initial}
    if blocked:
        publish(dest / "blocked.csv", blocked)
        hashes["blocked.csv"] = sha(dest / "blocked.csv")
    for filename, rows in (
        ("attribution.csv", attribution),
        ("overlap.csv", overlap),
        ("comparison.csv", comparison),
        ("affected.csv", affected),
    ):
        publish(dest / filename, rows)
        hashes[filename] = sha(dest / filename)
    check(initial == sha(summary), "SUMMARY_CHANGED")
    tmp = dest / f"audit.{os.getpid()}.tmp"
    with tmp.open("x") as f:
        json.dump(
            dict(
                version=version, runs=len(audited), blocked=len(blocked), sha256=hashes
            ),
            f,
            sort_keys=True,
        )
    tmp.replace(dest / "audit.json")
    print("verified", len(attribution), len(overlap), len(comparison), len(affected))
