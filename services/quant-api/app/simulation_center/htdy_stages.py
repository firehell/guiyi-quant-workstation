"""Cumulative forward checkpoints. Never advance on a partial or unsettled Paper day."""
from decimal import Decimal as D, localcontext

from guiyi_quant.htdy_paper import CAPITAL, FOUR_CAPS

from .htdy_drawdown import Curve, gap

MILESTONES = (5, 20, 60, 120)


def complete(row):
    return row["paper"] is not None and row["qualified"] and not row["issues"]


def activity(mark):
    signals = mark["signals"]
    fills = mark["fills"]
    products = {symbol: sum(s[1][:2].lower() == symbol for s in signals) for symbol in FOUR_CAPS}
    return dict(products=products, endpoints=len(signals), signals=sum(s[2] in ("buy", "sell") for s in signals),
                blocked=sum(s[2] == "blocked" for s in signals), fills=len(fills),
                commission=str(sum((D(f[5]) for f in fills), D(0))),
                slippage=str(sum((D(f[6]) for f in fills), D(0))))


def risk(window, side):
    daily, minute = Curve(), Curve()
    daily.add(CAPITAL)
    minute.add(CAPITAL)
    missing, daily_missing = [], []
    for row in window:
        mark = row[side]
        if not mark:
            daily_missing.append(row["day"])
            missing.append(dict(day=row["day"], **gap("缺少核验通过的日结")))
            continue
        value = D(mark["equity"])
        if value <= 0:
            daily_missing.append(row["day"])
            missing.append(dict(day=row["day"], **gap("日结权益非正，需复核")))
            continue
        daily.add(value)
        part = row.get(side + "_minute") or gap("缺少分钟原件")
        if "reason" in part:
            missing.append(dict(day=row["day"], **part))
        else:
            try:
                minute.merge(part)
            except (ArithmeticError, ValueError, LookupError, TypeError):
                missing.append(dict(day=row["day"], **gap("分钟摘要无效")))
        minute.add(value)
    return dict(daily=None if daily_missing else str(100 * daily.drop),
                intraday=None if missing else str(100 * minute.drop), gaps=missing)


def _report(window, valid, target):
    paired = [r for r in valid if r["native"] is not None]
    different = [r for r in paired if r["status"] == "DIFFERENCE"]
    report = dict(
        target=target, through=valid[-1]["day"], paired=len(paired),
        missing=[r["day"] for r in valid if r["native"] is None],
        excluded=[r["day"] for r in window if not complete(r)],
        different=[r["day"] for r in different],
        pending=[r["day"] for r in different if not r.get("analysis") or r["analysis"]["pending"]],
        mismatches={key: sum(bool(r[key]["paper_only"] or r[key]["native_only"]) for r in different)
                    for key in ("signals", "fills", "positions")},
        pnl_days=sum(D(r["delta"]["pnl"]) != 0 for r in different),
        # A cumulative delta is a balance at the cutoff, never a sum of daily balances.
        delta=valid[-1].get("delta"),
    )
    for side in ("paper", "native"):
        records = [r[side + "_activity"] for r in paired]
        counts = {key: sum(x[key] for x in records) for key in ("endpoints", "signals", "blocked", "fills")}
        costs = {key: str(sum((D(x[key]) for x in records), D(0))) for key in ("commission", "slippage")}
        report[side] = dict(paired={**counts, **costs} if paired else None,
                            cutoff=valid[-1][side],
                            risk=risk(window, side) if target >= 60 else None)
    report["actual_fills"] = sum(r["paper_activity"]["fills"] for r in valid)
    report["actual_endpoints"] = sum(r["paper_activity"]["endpoints"] for r in valid)
    report["endpoints_by_product"] = {symbol: sum(r["paper_activity"]["products"][symbol] for r in valid)
                                      for symbol in FOUR_CAPS}
    report["invalid"] = [r["day"] for r in valid if r["status"] == "INVALID"]
    if target >= 60:
        report["risk_delta"] = {}
        for key in ("daily", "intraday"):
            a, b = (report[side]["risk"][key] for side in ("paper", "native"))
            report["risk_delta"][key] = None if a is None or b is None else str(D(a) - D(b))
    return report


def stages(rows):
    valid, reports = [], []
    with localcontext() as ctx:
        ctx.prec = 38
        for i, row in enumerate(rows):
            if complete(row):
                valid.append(row)
                if len(valid) in MILESTONES:
                    reports.append(_report(rows[:i+1], valid, len(valid)))
    return dict(days=len(valid), paired=sum(r["native"] is not None for r in valid),
                different=sum(r["status"] == "DIFFERENCE" for r in valid),
                excluded=sum(r["paper"] is not None and not complete(r) for r in rows),
                reports=reports)
