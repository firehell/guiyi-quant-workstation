"""Validated static results only. No database or account access from the view."""

from decimal import Decimal as D, localcontext
from itertools import product
from pathlib import Path
import json
import re

from app.backtest_center.codec import digest
from app.research_result_files import read_result_file, safe_result_root
from guiyi_quant.htdy_paper.execution import LEGACY, INDEPENDENT

CAUSES = (
    "cost",
    "roll",
    "delivery",
    "giveback",
    "early_reversal",
    "long_hold",
    "other",
)
TICKS = ("1", "2")
GROUPS = ("A", "B")
COLUMNS = {
    "fit": "product name period direction regime lots peak_margin net1 net2 dd2 closed2 worst2 verdict reason holdout entry15 entry_improved entry_history flags run1 run2 days folds positive_train winners_after_train",
    "factors": "product period regime study target days total insufficient main strict passed",
    "loss": "product tick closed wins losses loss_total net run_id",
    "causes": "product tick cause count loss",
    "exit": "case tick run_id net dd_pct minute_dd_pct delta closed",
    "capital": "window lots cap tick net dd_pct peak_margin_pct jm_net ht_net jm_attempts jm_opens jm_rejected jm_competition both_loss_days run_id",
    "parts": "day group product paper_net native_net delta",
    "contributions": "group policy start tick product fills net commission independent_cost run_id",
    "extension": "group policy start tick net dd_pct fills closed run_id",
    "pair": "day group paper_net native_net delta paper_fills native_fills aligned same_execution same_fields position_match run_id",
}


def check(test):
    if not test:
        raise ValueError("SPRINT_NINE_EVIDENCE")


def grid(rows, keys, expected):
    index = {tuple(r[k] for k in keys.split()): r for r in rows}
    check(len(index) == len(rows) and set(index) == set(expected))
    return index


def amount(v):
    d = D(v)
    check(d.is_finite() and abs(d) < D("1e12"))
    return d


def validate(data):
    check(set(data) == set(COLUMNS))
    for key, columns in COLUMNS.items():
        for row in data[key]:
            check(
                set(row) == set(columns.split())
                and all(isinstance(v, str) and len(v) < 1024 for v in row.values())
            )
            for k in ("run1", "run2", "run_id"):
                if k in row:
                    check(re.fullmatch("[a-f0-9]{64}", row[k]))
            for k in (
                "net",
                "net1",
                "net2",
                "dd_pct",
                "dd2",
                "minute_dd_pct",
                "peak_margin",
                "peak_margin_pct",
                "delta",
                "worst2",
                "loss",
                "loss_total",
            ):
                if k in row:
                    amount(row[k])
    fit = {r["product"]: r for r in data["fit"]}
    check(len(fit) == len(data["fit"]) == 43 and "PS" in fit)
    check(len({r["entry15"] for r in fit.values()}) == 1)
    for r in fit.values():
        check(r["entry15"] in ("主窗全量可复核", "待全量审计"))
        check(re.fullmatch("B?C?D?E?F?", r["entry_improved"]))
        if r["entry15"] == "待全量审计":
            check(not r["entry_improved"] and r["entry_history"] == "跨窗表待核对")
    check(
        all(
            re.fullmatch("[A-Z]{1,2}", p)
            and r["days"] == ("461" if p == "PS" else "726")
            and r["period"] == "60m"
            for p, r in fit.items()
        )
    )
    factors = grid(
        data["factors"],
        "product period regime study target",
        (
            (p, f, env, study, t)
            for p, f, env in product(
                fit,
                ("5m", "15m", "30m", "60m"),
                ("全部", "往返低波", "往返高波", "趋势低波", "趋势高波"),
            )
            for study, t in (
                ("原扫描", "幅度"),
                ("原扫描", "方向"),
                ("三指标", "方向"),
                ("三指标", "幅度"),
                ("三指标", "顺向强弱"),
            )
        ),
    )
    for r in factors.values():
        check(
            0
            <= int(r["strict"])
            <= int(r["main"])
            <= int(r["total"]) - int(r["insufficient"])
            <= int(r["total"])
        )
    losses = grid(data["loss"], "product tick", product(fit, TICKS))
    causes = grid(data["causes"], "product tick cause", product(fit, TICKS, CAUSES))
    for (p, t), r in losses.items():
        check(
            r["run_id"] == fit[p]["run" + t]
            and abs(amount(r["net"]) - amount(fit[p]["net" + t])) <= D("0.005")
        )
        split = [causes[p, t, k] for k in CAUSES]
        check(all(x["count"].isdigit() and amount(x["loss"]) >= 0 for x in split))
        check(
            sum(int(x["count"]) for x in split) == int(r["losses"]) <= int(r["closed"])
        )
        check(sum(amount(x["loss"]) for x in split) == amount(r["loss_total"]))
    exit_rows = grid(data["exit"], "case tick", product(("A", "giveback"), TICKS))
    for (_, t), r in exit_rows.items():
        check(amount(r["net"]) - amount(exit_rows["A", t]["net"]) == amount(r["delta"]))
    caps = grid(
        data["capital"],
        "window lots cap tick",
        product(("165", "561"), "1234", ("30", "100"), TICKS),
    )
    for r in caps.values():
        check(amount(r["jm_net"]) + amount(r["ht_net"]) == amount(r["net"]))
        check(
            0 <= int(r["jm_competition"]) <= int(r["jm_rejected"])
            and (r["cap"] == "30" or int(r["jm_rejected"]) == 0)
        )
    expected = [
        (g, policy, start, t)
        for g in GROUPS
        for policy, start, t in (
            (LEGACY, "2026-12-17", "1"),
            (LEGACY, "2026-12-03", "1"),
            (INDEPENDENT, "2026-12-03", "1"),
            (INDEPENDENT, "2026-12-03", "2"),
        )
    ]
    ext = grid(data["extension"], "group policy start tick", expected)
    pairs = grid(
        data["pair"], "group day", product(GROUPS, ("2026-12-17", "2026-12-18"))
    )
    products = ("al", "oi", "pk", "ta", "ur", "zn")
    parts = grid(
        data["parts"],
        "group day product",
        ((g, day, p) for g, day in pairs for p in products),
    )
    contributions = grid(
        data["contributions"],
        "run_id product",
        product([r["run_id"] for r in ext.values()], products),
    )
    for row in ext.values():
        detail = [contributions[row["run_id"], p] for p in products]
        check(sum(amount(x["net"]) for x in detail) == amount(row["net"]))
        check(sum(int(x["fills"]) for x in detail) == int(row["fills"]))
        check(
            all(
                all(x[k] == row[k] for k in ("group", "policy", "start", "tick"))
                for x in detail
            )
        )
    for (g, day), r in pairs.items():
        legs = [parts[g, day, p] for p in products]
        check(
            all(
                amount(x["paper_net"]) - amount(x["native_net"]) == amount(x["delta"])
                for x in legs
            )
        )
        check(
            all(
                sum(amount(x[k]) for x in legs) == amount(r[k])
                for k in ("paper_net", "native_net", "delta")
            )
        )
        check(r["run_id"] == ext[g, LEGACY, "2026-12-17", "1"]["run_id"])
        check(amount(r["paper_net"]) - amount(r["native_net"]) == amount(r["delta"]))
        check(
            0
            <= int(r["same_fields"])
            <= int(r["same_execution"])
            <= int(r["aligned"])
            <= min(int(r["paper_fills"]), int(r["native_fills"]))
        )
    for g in GROUPS:
        check(
            sum(amount(r["native_net"]) for (k, _), r in pairs.items() if k == g)
            == amount(ext[g, LEGACY, "2026-12-17", "1"]["net"])
        )
    runs = [
        r["run_id"] for k in ("loss", "exit", "capital", "extension") for r in data[k]
    ]
    check(len(runs) == len(set(runs)))
    return data


def results(root: Path):
    path = safe_result_root(root / "sprint9") / "results.json"
    raw = read_result_file(path)
    check(len(raw) <= 2_000_000)
    packet = json.loads(raw)
    check(
        packet["version"] == "s9_results_v1"
        and digest(packet["payload"]) == packet["sha256"]
    )
    with localcontext() as ctx:
        ctx.prec = 48
        return validate(packet["payload"])
