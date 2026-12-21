"""Execution safety checks for option buyers. No order route, no mutation of the OEB9 model."""

from collections import defaultdict
from datetime import timedelta
from decimal import Decimal as D
from app.market_data.option_observation import PRODUCTS, book_status, check, local
from app.market_data.option_stream import SYMBOL
from app.simulation_center.option_paper import ACCOUNTS

VERSION = "oeb10-execution-check-v1"
WINDOWS = {"ma": (11, 15), "p": (1, 5), "ag": (6, 10)}


def loss_count(account):
    """Count completed groups in last-fill order, not legs, rejections or open positions."""
    remaining = defaultdict(int)
    groups = {}
    for r in account["逐笔"]:
        if r["手数"]:
            check(r["编号"] not in groups, "DUPLICATE_LEG")
            groups[r["编号"]] = r["组"]
            remaining[r["组"]] += r["手数"]
    net = defaultdict(D)
    losses = 0
    for _, _, k, side, n, amount, *_ in account["成交"]:
        g = groups[k]
        check(side in ("B", "S") and n > 0, "FILL")
        if side == "B":
            net[g] -= D(amount)
        else:
            remaining[g] -= n
            check(remaining[g] >= 0, "OVERSELL")
            net[g] += D(amount)
            if remaining[g] == 0:
                losses = losses + 1 if net[g] < 0 else 0
    check(sum(remaining.values()) == sum(z["余"] for z in account["逐笔"]), "HOLDINGS")
    return losses


def prepare(key, account, prior, report, plan, filters, day, observed):
    """Stage once before the scheduled order. Shared legs consume one limit."""
    check(key in ACCOUNTS and report["account"] == key, "SCOPE")
    lookup = {x["id"]: x for x in plan}
    groups = {}
    for f in filters:
        x = lookup[f["编号"]]
        c, p = x["option"], x["p"]
        entry = local(x["entry"])
        if (
            not f["通过"]
            or x["day"] != day
            or (p == "ag") != (key[:-1] == "AG")
            or entry <= local(observed)
        ):
            continue
        check(
            local(x["signal"]) <= local(observed)
            and local(x["signal"]) + timedelta(seconds=120) == entry
            and x["signal"] == f["信号"]
            and f["交易日"] == day
            and c == f["期权"]
            and SYMBOL.fullmatch(c)
            and D(x["strike"]) == int(D(x["strike"]))
            and c == x["u"] + x["cp"] + str(int(D(x["strike"])))
            and x["u"][:-4].lower() == p
            and x["candidate"] == f["候选"],
            "INTENT",
        )
        low, high = WINDOWS[p]
        check(low <= (local(x["expiry"]) - local(day)).days <= high, "WINDOW")
        gap = f.get("连续休市小时")
        blocked = set(report["hold_new"])
        # The 15-minute account projection does not observe intermediate exits.
        # A close can change cash and trigger loss scaling before the order.
        if any(z["余"] for z in account["逐笔"]) or D(report["premium_at_risk"]) != 0:
            blocked.add("POSITION_RECHECK_REQUIRED")
        if p != "ag":
            if (
                gap is None
                or gap == ""
                or not D(str(gap)).is_finite()
                or D(str(gap)) < 0
            ):
                blocked.add("UNKNOWN_NEXT_SESSION")
            elif D(str(gap)) >= 72:
                blocked.add("HOLIDAY")
        if any(r["编号"] == x["id"] for r in account["逐笔"]):
            blocked.add("DUPLICATE_SIGNAL")
        item = groups.setdefault(
            (entry, c),
            dict(
                account=key,
                product=p,
                contract=c,
                day=day,
                expiry=x["expiry"],
                entry=x["entry"],
                observed=observed.isoformat(),
                ids=[],
                equity=str(prior),
                cash=report["cash"],
                used=report["premium_at_risk"],
                losses=loss_count(account),
                blocks=[],
            ),
        )
        check(x["id"] not in item["ids"], "DUPLICATE_SIGNAL")
        item["ids"].append(x["id"])
        item["blocks"] = sorted(set(item["blocks"]) | blocked)
    for item in groups.values():
        # Separate collectors cannot atomically reserve one balance across two instruments.
        if len(groups) > 1:
            item["blocks"].append("SHARED_RESERVATION_REQUIRED")
    return list(groups.values())


def preflight(item, quote, now, *, halted, reconciled):
    """Evaluate a single, already grouped intent using facts visible strictly before entry."""
    key = item["account"]
    name = key[:-1]
    p = item["product"]
    eq, cash, used = (D(item[k]) for k in ("equity", "cash", "used"))
    entry = local(item["entry"])
    check(
        key in ACCOUNTS
        and (p == "ag") == (name == "AG")
        and p in PRODUCTS
        and SYMBOL.fullmatch(item["contract"])
        and item["contract"].startswith(p.upper())
        and len(set(item["ids"])) == len(item["ids"]) > 0
        and all(v.is_finite() for v in (eq, cash, used))
        and eq > 0
        and used >= 0
        and type(item["losses"]) is int
        and item["losses"] >= 0,
        "PROFILE",
    )
    issues = set(item["blocks"])
    if halted:
        issues.add("MANUAL_HALT")
    if not reconciled:
        issues.add("UNRECONCILED")
    if (
        not local(item["observed"])
        < entry
        <= local(now)
        <= entry + timedelta(seconds=60)
    ):
        issues.add("TIME_INVALID")
    a, b = WINDOWS[p]
    if not a <= (local(item["expiry"]) - local(item["day"])).days <= b:
        issues.add("EXPIRY")
    if not quote or (quote["symbol"], quote["day"]) != (item["contract"], item["day"]):
        issues.add("NO_STREAM_BOOK")
    else:
        at = local(quote["exchange_at"])
        if not at <= local(quote["received_at"]) < entry:
            issues.add("NOT_VISIBLE_BEFORE_ENTRY")
        age = D(str((entry - at).total_seconds()))
        if age > D(5 if name in ("B", "C") else 60):
            issues.add("STALE")
        bid, ask, bv, av, low, high = (
            D(quote[k]) for k in ("bid", "ask", "bv", "av", "low", "high")
        )
        status = book_status(bid, ask, bv, av, low, high, age)
        if status != "OK":
            issues.add(status)
        if quote["status"] != "OK":
            issues.add(quote["status"])
    budget = (
        eq * D(".03" if name == "C" else ".05")
        if p == "ma"
        else D(15000 if p == "ag" else 5000)
    )
    half = name != "AG" and item["losses"] >= (3 if name == "C" else 5)
    if half:
        budget /= 2
    planned = visible = 0
    reserve = D(0)
    if not issues:
        m = PRODUCTS[p]
        premium = ask * m
        costs = D(m) * int(key[-1]) + D(4 if p == "ag" else 1)
        included = costs if p == "ma" else D(0)
        room = max(D(0), eq / 10 - used) if name in ("A", "B") else eq
        planned = min(int(budget // (premium + included)), int(room // premium))
        if name == "AG":
            planned = min(1, planned)
        if not planned:
            issues.add(
                "TOTAL_PREMIUM_LIMIT" if room < premium else "ONE_LOT_OVER_BUDGET"
            )
        else:
            visible = min(planned, int(av))
            reserve = min(room, budget - included * planned)
            if cash < reserve + costs * planned:
                issues.add("CASH_SHORTFALL")
            if visible < planned:
                issues.add("INSUFFICIENT_ASK_DEPTH")
    return dict(
        version=VERSION,
        account=key,
        contract=item["contract"],
        entry=item["entry"],
        ids=item["ids"],
        checked_at=now.isoformat(),
        blocks=sorted(issues),
        budget=str(budget),
        halved=half,
        losses=item["losses"],
        planned=planned,
        visible=visible,
        premium_limit=str(reserve),
        checked_lots=0 if issues else planned,
        auto_order=False,
        broker_enabled=False,
        executable=False,
        scope="DRY_RUN",
    )
