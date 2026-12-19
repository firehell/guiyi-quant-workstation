"""Read back only the four extension accounts, including their complete minute files."""

from decimal import Decimal as D
import json
from app.backtest_center.codec import digest
from s8tail_inputs import OUT, DAYS, START, END
from s8b_audit import check_fills, verify_margin, minutes, drawdown
from sprint_portfolio_audit import check, load, verify_decisions, verify_retries
from sprint_portfolio_attribution import account, compare, publish


def audit():
    summary = []
    rejected_orders = []
    groups = {}
    products = []
    overlap = []
    selection = json.loads((OUT / "selection.json").read_bytes())
    check(
        selection["legs"][-1]["part"]["end"]
        == selection["legs"][-1]["config"]["end"]
        == END
        and selection["item"]["rank"] == digest(selection["rank"]),
        "JM_LEGS",
    )
    paths = json.loads((OUT / "runs.json").read_bytes())
    for name in paths:
        path = OUT / name
        check(path.parent == OUT, "PATH")
        raw = load(path)
        s, r, uid = raw["snapshot"], raw["result"], raw["run_id"]
        label, tick = s["profile"], s["slip"]
        check(
            s["policy"] == "A_jm_V5_extension_flat_v1"
            and s["window"] == [START, END]
            and s["capital"] == 200000
            and (s["max_positions"], s["max_lots"], s["risk_policy"], s["delay"])
            == (7, 100, "none", 2)
            and s["inputs"]["jm"]["selection"] == digest(selection)
            and set(s["inputs"]["ht"]) == {"al", "oi", "pk", "ta", "ur", "zn"}
            and s["max_margin"] == ("0.3" if label == "risk" else "1")
            and name == f"{label}-{tick}-{uid}.json.gz"
            and s["input_sha256"] == digest(s["inputs"]),
            "IDENTITY",
        )
        days = [d["day"] for d in r["daily"]]
        check(
            days == [d["trading_day"] for d in selection["rank"]] == sorted(set(days))
            and (days[0], days[-1], len(days)) == (START, END, DAYS),
            "DAYS",
        )
        stats = minutes(OUT / (uid + ".minutes.gz"), r, days)
        verify_decisions(s["inputs"]["jm"]["events"], r["jm_applications"])
        verify_retries(r["attempts"])
        rejected = verify_margin(r["attempts"], 30 if label == "risk" else 100)
        rolls = {
            a["contract"]: b["trading_day"]
            for a, b in zip(selection["rank"], selection["rank"][1:])
            if a["contract"] != b["contract"]
        }
        for a in r["attempts"]:
            if a.get("reason") == "ESTIMATED_MARGIN_LIMIT":
                equity, committed, estimate = map(
                    D, [a["prior_equity"], a["committed"], a["estimated_margin"]]
                )
                rejected_orders.append(
                    dict(
                        tick=tick,
                        contract=a["contract"],
                        day=a["trading_day"],
                        signal_at=a["signal_available_at"],
                        equity=equity,
                        committed=committed,
                        increment=estimate,
                        alone_pct=estimate * 100 / equity,
                        combined_pct=(estimate + committed) * 100 / equity,
                    )
                )
        reductions = check_fills(r["fills"], 4, roll_days=rolls)
        equity = D(200000)
        changes = []
        for day in r["daily"]:
            check(
                set(day["changes"]) == {"al", "oi", "pk", "ta", "ur", "zn", "jm"},
                "UNIVERSE",
            )
            change = sum(map(D, day["changes"].values()))
            equity += change
            changes.append(change)
            check(equity == D(day["after"]["equity"]), "EQUITY")
        attrib, joint, legs, reasons = account(label, 200000, tick, raw)
        products.extend(attrib)
        overlap.extend(joint)
        check((label, tick) not in groups, "DUPLICATE")
        groups[label, tick] = (legs, reasons)
        jm = sum(D(d["changes"]["jm"]) for d in r["daily"])
        summary.append(
            dict(
                group=label,
                tick=tick,
                **drawdown(changes, D(200000)),
                **stats,
                ht_net=equity - D(200000) - jm,
                jm_net=jm,
                rejected=rejected,
                reductions=reductions,
                fills=len(r["fills"]),
                closed=sum(x["closed"] for x in legs.values()),
                both_loss_days=joint[0]["both_loss_days"],
                artifact=name,
                run_id=uid,
                input_sha=s["input_sha256"],
                source_sha=digest(s["source"]),
            )
        )
    check(
        set(groups) == {(g, t) for g in ("risk", "both") for t in (1, 2)}
        and len({(x["clock_sha"], x["input_sha"], x["source_sha"]) for x in summary})
        == 1,
        "PAIR",
    )
    details = []
    for t in (1, 2):
        base, _ = groups["both", t]
        target, reasons = groups["risk", t]
        _, rows = compare(dict(tick=t), base, target, reasons)
        details.extend(rows)
    for name, rows in (
        ("summary", summary),
        ("rejections", rejected_orders),
        ("products", products),
        ("overlap", overlap),
        ("affected", details),
    ):
        if rows:
            publish(OUT / (name + ".csv"), rows)
    print("verified", len(summary), len(details))


if __name__ == "__main__":
    audit()
