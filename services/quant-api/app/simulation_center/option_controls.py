"""Read-only execution checks. No broker adapter. Do not feed the decisions into OEB9."""

from collections import defaultdict
from datetime import timedelta
from decimal import Decimal as D

from app.market_data.option_observation import PRODUCTS, check, local
from app.simulation_center.option_paper import ACCOUNTS

POLICY = "oeb-option-observation-risk-v1"


def blockers(account, quote, asof, day, symbol):
    if not quote:
        return ["MISSING_BOOK"]
    if quote.get("day") != day or quote.get("symbol") != symbol:
        return ["BOOK_SCOPE"]
    if quote["status"] != "OK":
        return [quote["status"]]
    age = local(asof) - local(quote["exchange_at"])
    if age < timedelta(0):
        return ["FUTURE_QUOTE"]
    if age > timedelta(seconds=5 if account[:-1] in ("B", "C") else 60):
        return ["STALE"]
    return []


def examine(
    key, a, plans, filters, tape, now, prior_equity, *, halted=False, reconciled=True
):
    check(key in ACCOUNTS and D(prior_equity) > 0, "CONTROL_PROFILE")
    group = key[:-1]
    day = tape["day"]
    reasons = set()
    if halted:
        reasons.add("MANUAL_HALT")
    if not reconciled:
        reasons.add("UNRECONCILED")
    if any((c.lower().startswith("ag")) == (group == "AG") for c in tape["errors"]):
        reasons.add("DATA_GAP")
    if local(now) < local(tape["asof"]):
        reasons.add("CLOCK_REGRESSION")
    lookup = {x["id"]: x for x in plans}
    check(len(lookup) == len(plans), "DUPLICATE_SIGNAL")
    pending = defaultdict(int)
    order_ids = set()
    cost = D(0)
    positions = {}
    for row in a["逐笔"]:
        k = row["编号"]
        x = lookup[k]
        c = x["option"]
        check(
            k not in order_ids
            and c == row["期权"]
            and (x["p"] == "ag") == (group == "AG"),
            "ACCOUNT_SCOPE",
        )
        order_ids.add(k)
        if not row["余"]:
            continue
        check(0 < row["余"] <= row["手数"], "EXPOSURE")
        pending[c] += row["余"]
        cost += D(row["每手"]) * row["余"]
        positions[c] = x
    exposure = cost * 100 / D(prior_equity)
    warnings = set()
    exits = {}
    mark = D(0)
    cash = D(a["成交"][-1][6]) if a["成交"] else D(100000)
    used = D(a["成交"][-1][7]) if a["成交"] else D(0)
    if cash < 0 or used != cost:
        reasons.add("CASH_EXPOSURE_MISMATCH")
    if exposure > 10 and group != "AG":
        warnings.add("PREMIUM_ABOVE_10PCT")
    for c, n in pending.items():
        x = positions[c]
        q = tape["quotes"].get(c)
        issues = blockers(key, q, now, day, c)
        if day >= x["expiry"]:
            issues.append("EXPIRY_UNRESOLVED")
        elif (local(x["expiry"]) - local(day)).days <= 1:
            warnings.add("EXPIRY_NEAR")
        if q and q.get("bv", 0) < n:
            issues.append("EXIT_DEPTH")
        if day > x["day"]:
            warnings.add("CARRIED_POSITION")
        if issues:
            reasons.add("EXIT_REVIEW")
            mark = None
        elif mark is not None:
            mark += D(q["bid"]) * n * PRODUCTS[x["p"]]
        exits[c] = dict(lots=n, expiry=x["expiry"], issues=issues)
    if mark is not None and mark < cost:
        warnings.add("OPEN_PREMIUM_LOSS")
    entries = {}
    check(
        {f["编号"] for f in filters} == set(lookup) and len(filters) == len(lookup),
        "FILTER_SET",
    )
    for f in filters:
        k = f["编号"]
        x = lookup[k]
        if x["day"] != day or (x["p"] == "ag") != (group == "AG") or not f["通过"]:
            continue
        c = x["option"]
        q = tape["quotes"].get(c)
        issues = blockers(key, q, now, day, c)
        entry = local(x["entry"])
        if not x["day"] <= x["expiry"] or x["p"] not in PRODUCTS or f["期权"] != c:
            issues.append("CONTRACT_MISMATCH")
        if group != "AG":
            gap = f.get("连续休市小时")
            if gap is None or gap == "" or D(str(gap)) < 0:
                issues.append("UNKNOWN_NEXT_SESSION")
            elif D(str(gap)) >= 72:
                issues.append("HOLIDAY")
        if day >= x["expiry"]:
            issues.append("EXPIRY")
        if k in order_ids:
            issues.append("ALREADY_HANDLED")
        if group not in f.get("账户", []):
            issues.append("NOT_ADMITTED")
        if local(now) < entry:
            issues.append("NOT_DUE")
        elif local(now) >= entry + timedelta(seconds=60):
            issues.append("WINDOW_ELAPSED")
        if q and q.get("exchange_at") and local(q["exchange_at"]) <= entry:
            issues.append("NO_POST_ORDER_QUOTE")
        # This is only an upper bound. The frozen allocator additionally reserves cash
        # and shares available lots across legs. There is never an instruction to buy.
        if q and q["status"] == "OK":
            m = PRODUCTS[x["p"]]
            one = D(q["ask"]) * m
            if x["p"] == "ma":
                one += D(m) * int(key[-1]) + 1
                budget = D(prior_equity) * D("0.03" if group == "C" else "0.05")
            else:
                budget = D(15000 if group == "AG" else 5000)
            if cash < one:
                issues.append("CASH_SHORTFALL")
            if one > budget:
                issues.append("ONE_LOT_OVER_BUDGET")
            if group in ("A", "B") and cost + D(q["ask"]) * m > D(prior_equity) / 10:
                issues.append("TOTAL_PREMIUM_LIMIT")
        entries[k] = dict(
            contract=c,
            deadline=(entry + timedelta(seconds=60)).isoformat(),
            blocks=sorted(set(issues) | reasons),
        )
    return dict(
        account=key,
        policy=POLICY,
        auto_order=False,
        broker_enabled=False,
        scope="OBSERVATION_ONLY",
        hold_new=sorted(reasons),
        warnings=sorted(warnings),
        entries=entries,
        exit_review=exits,
        cash=str(cash),
        equity_bid=str(cash + mark) if mark is not None else None,
        zero_premium_equity=str(cash),
        premium_at_risk=str(cost),
        premium_pct=str(exposure),
        visible_exit_value=str(mark) if mark is not None else None,
    )


def close_checks(report, until, halted):
    result = {}
    for key, a in report["accounts"].items():
        alerts = []
        if halted:
            alerts.append("MANUAL_HALT")
        if D(a["cash"]) < 0 or D(a["equity"]) <= 0:
            alerts.append("ACCOUNT_DEFICIT")
        if a["positions"]:
            alerts.append("OVERNIGHT_EXPOSURE")
        for pos in a["positions"].values():
            if until >= pos["expiry"]:
                alerts.append("EXPIRY_UNRESOLVED")
            elif (local(pos["expiry"]) - local(until)).days <= 1:
                alerts.append("EXPIRY_NEAR")
        if D(a["premium"]) > D(a["equity"]) / 10 and key[:-1] != "AG":
            alerts.append("PREMIUM_ABOVE_10PCT")
        result[key] = sorted(set(alerts))
    return dict(
        policy=POLICY,
        scope="OBSERVATION_ONLY",
        auto_order=False,
        broker_enabled=False,
        through=until,
        sha=report["sha"],
        accounts=result,
    )
