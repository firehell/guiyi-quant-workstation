"""Read-only HTDY local Paper day review. Defaults to the last posted settlement.

With PYTHONPATH=.:services/quant-api:packages/quant-core:scripts/research use
services/quant-api/.venv/bin/python scripts/run_research.py scripts/research/sprint_paper.py
[--day YYYY-MM-DD] [--markdown]. Use --publish alone for the local web snapshot.
No service, trading or notification writes.
"""

import argparse
from collections import Counter
from contextlib import closing
from dataclasses import replace
from datetime import date
from decimal import Decimal as D, localcontext
import json
from pathlib import Path
import sys
from tempfile import NamedTemporaryFile

from app.backtest_center.codec import digest, encode
from app.research_center import sprint_paper as web
from app.research_result_files import safe_result_root
from app.simulation_center.htdy_forward_store import (
    GROUPS as GROUPS,
    books,
    identity,
    open_db,
    stamp,
    summary,
)
from app.simulation_center.htdy_paper import _fills
from guiyi_quant.htdy_paper import (
    CAPITAL,
    PRODUCTS,
    SHARED_PRODUCTS,
    SHARED_LIMITS,
    frequencies,
    product,
    require,
)
from guiyi_quant.htdy_paper.execution import INDEPENDENT, LEGACY
from guiyi_quant.htdy_paper.journal import journal
from guiyi_quant.htdy_paper.local import _restore
from guiyi_quant.htdy_paper.session import ROLL_EVIDENCE
from guiyi_quant.paper import execution_fill_price
from scripts.research import htdy_forward as host, htdy_forward_terms as terms


def _unfilled(bar, delta, policy, *, jm_open=False):
    """Classify an audited no-fill only, retaining the actual pricing policy."""
    if not bar.session_open:
        return "SESSION_CLOSED"
    if abs(delta) > bar.volume:
        return "VOLUME_INSUFFICIENT"
    quote = replace(bar, slippage_ticks=0) if policy == INDEPENDENT else bar
    price = execution_fill_price("OPEN" if delta > 0 else "CLOSE", quote)
    if price is None:
        return "PRICE_LIMIT"
    if jm_open and bar.low <= price <= bar.high:
        # Replay has already checked the stop and strategy budget at this open.
        return "JM_OPEN_RECHECK"
    require(not bar.low <= price <= bar.high, "PAPER_UNEXPLAINED_NO_FILL")
    return "OUTSIDE_MINUTE_RANGE"


def _observations(db, day, group, contracts, rows, commands):
    query = """
        SELECT o.source, o.status, o.signal, b.symbol, b.period, b.endpoint, b.confirmed, b.received
        FROM observations o LEFT JOIN bars b ON o.day=b.day AND o.source=b.source
        WHERE o.day=? AND o.book=? ORDER BY o.source
    """
    signals = {
        key.split("signal/", 1)[1]
        for key in commands
        if key.startswith(("signal/", "defer/signal/"))
    }
    for item in db.execute(query, (day, group)):
        symbol, status, source = item["symbol"], item["status"], item["source"]
        require(status != "WAIT", "PAPER_UNRESOLVED_OBSERVATION")
        require(
            symbol in rows
            and item["period"] == ("1m" if symbol == "jm" else rows[symbol]["period"]),
            "PAPER_SIGNAL_SOURCE_MISSING",
        )
        row = rows[symbol]
        row["observations"][status] += 1
        if not item["signal"]:
            require(
                status.startswith("BLOCKED:")
                or (symbol == "jm" and status == "NO_SIGNAL"),
                "PAPER_SIGNAL_MISSING",
            )
            continue
        raw = json.loads(item["signal"])
        obs = _restore(raw)
        confirmed = item["confirmed"]
        if symbol == "jm":
            # The joint V5 observation is available only once every coincident timeframe is known.
            confirmed = db.execute(
                "SELECT max(confirmed) FROM bars WHERE day=? AND symbol='jm' AND endpoint=? AND period IN ('1m','15m','30m','60m')",
                (day, item["endpoint"]),
            ).fetchone()[0]
        require(
            obs.group == group
            and str(obs.day) == day
            and obs.contract == contracts[symbol]
            and obs.period == row["period"]
            and obs.source_id == source
            and stamp(obs.end) == item["endpoint"]
            and stamp(obs.confirmed) == confirmed
            and stamp(obs.seen) == item["received"],
            "PAPER_SIGNAL_UNBOUND",
        )
        require(
            bool(obs.directions) == (status != "NO_SIGNAL"), "PAPER_DIRECTION_MISMATCH"
        )
        if obs.directions and (symbol != "jm" or obs.action == "OPEN"):
            row["signals"][obs.directions[0]] += 1
        if status != "NO_SIGNAL" and not status.startswith("BLOCKED:"):
            signals.discard(source)
            event = commands.get("signal/" + source) or commands.get(
                "defer/signal/" + source
            )
            require(
                event
                and event["facts"]["signal"] == raw
                and event["effect"][1]["role"] == status,
                "PAPER_DECISION_UNBOUND",
            )
    require(not signals, "PAPER_OBSERVATION_MISSING")
    for symbol, row in rows.items():
        count = db.execute(
            "SELECT count(*) FROM bars WHERE day=? AND symbol=? AND period=?",
            (day, symbol, "1m" if symbol == "jm" else row["period"]),
        ).fetchone()[0]
        require(count == sum(row["observations"].values()), "PAPER_OBSERVATION_MISSING")


def _settlement(entries, day):
    for index, (_, event) in enumerate(entries):
        if (
            event["operation"] == "mark"
            and event["effect"]["settlement"]
            and event["effect"]["day"][1] == day
        ):
            return index + 1, _restore(event["effect"])
    raise ValueError("PAPER_SETTLEMENT_MISSING")


def _execution(db, scope, entries, seq, fills, rows):
    event = entries[seq - 1][1]
    bar = _restore(event["facts"]["bar"])
    prior = entries[seq - 2][1]["state"][1]
    pending = next(
        x[1]
        for x in prior["pending"][1]
        if x[1]["terms"][1]["contract"] == bar.contract
    )
    decision = pending["decision"][1]
    policy = prior.get("execution_policy", LEGACY)
    p, at = product(bar.contract), stamp(bar.bar_end)
    row = rows[p]
    require(at in scope["sessions"][p], "PAPER_SESSION_UNBOUND")
    if decision["role"] == "ROLL_CLOSE":
        require(
            ROLL_EVIDENCE.fullmatch(bar.source_id)
            and decision["successor"] == scope["contracts"][p],
            "PAPER_ROLL_SOURCE_MISSING",
        )
    else:
        require(
            scope["contracts"][p] == bar.contract
            and db.execute(
                "SELECT 1 FROM bars WHERE source=? AND day=? AND symbol=? AND period='1m' AND endpoint=? AND confirmed=?",
                (bar.source_id, str(bar.day), p, at, stamp(bar.confirmed_at)),
            ).fetchone(),
            "PAPER_MINUTE_MISSING",
        )
    fill = fills.get(seq)
    signal = decision.get("observation")
    created = _restore(pending["created"])
    submitted = bar.bar_end - host.MINUTE
    require(
        created < submitted and _restore(pending["expected_end"]) == bar.bar_end,
        "PAPER_EXECUTION_CLOCK",
    )
    if signal:
        obs = _restore(signal)
        require(
            obs.seen <= created and obs.contract == bar.contract,
            "PAPER_ATTEMPT_UNBOUND",
        )
    attempt = dict(
        signal_id=obs.source_id if signal else None,
        signal_end=stamp(obs.end) if signal else None,
        confirmed=stamp(obs.confirmed) if signal else None,
        received=stamp(obs.seen) if signal else None,
        created=stamp(created),
        submitted=stamp(submitted),
        known=stamp(bar.confirmed_at),
        terms=bar.terms_id,
        minute={
            k: str(getattr(bar, k))
            for k in (
                "open",
                "low",
                "high",
                "volume",
                "tick_size",
                "multiplier",
                "slippage_ticks",
            )
        },
        sequence=seq,
        contract=bar.contract,
        role=decision["role"],
        endpoint=at,
        delta=decision["delta"],
        policy=policy,
        source=bar.source_id,
        fill=fill,
    )
    if fill:
        require(fill["execution_policy"] == policy, "PAPER_POLICY_MISMATCH")
        row["commission"] += D(fill["commission"])
        row["execution_cost"] += D(fill["execution_cost"])
        row["fills"] += 1
        row["net"] -= D(fill["price"]) * fill["signed_quantity"] * bar.multiplier + D(
            fill["fee"]
        )
    else:
        attempt["reason"] = _unfilled(
            bar,
            decision["delta"],
            policy,
            jm_open=p == "jm" and decision["role"] == "SIGNAL_OPEN",
        )
        row["no_fill"][attempt["reason"]] += 1
    row["attempts"].append(attempt)


def _account(db, book, day, previous, scope, root, now):
    group = book.initial.group
    state, entries = book.audit()
    totals = summary(state, entries)
    end, closing_mark = _settlement(entries, day)
    start = 0
    opening, carried = CAPITAL, ()
    if previous:
        start, prior = _settlement(entries, previous)
        opening, carried = prior["equity"], prior["positions"]
    recorded = [
        r["day"]
        for r in db.execute(
            "SELECT day FROM days WHERE settled=1 AND day<=? ORDER BY day", (day,)
        )
    ]
    require(
        [d for d in totals["daily_equity"] if d <= day] == recorded
        and start < end
        and D(totals["daily_equity"][day]) == closing_mark["equity"],
        "PAPER_MARK_CONFLICT",
    )
    contracts = scope["contracts"]
    rows = {
        p: dict(
            contract=contracts[p],
            period=frequencies(group)[p],
            signals=Counter(),
            observations=Counter(),
            decisions=Counter(),
            rejections=Counter(),
            no_fill=Counter(),
            attempts=[],
            fills=0,
            expired=0,
            positions={},
            net=D(0),
            commission=D(0),
            execution_cost=D(0),
        )
        for p in frequencies(group)
    }
    _observations(db, day, group, contracts, rows, dict(entries[start:end]))
    fills = {f["sequence"]: f for f in _fills(entries[:end]) if f["trading_day"] == day}
    plans = []
    for seq in range(start + 1, end + 1):
        event = entries[seq - 1][1]
        op = event["operation"]
        if op == "execute":
            require(event["facts"]["bar"][1]["day"][1] == day, "PAPER_DAY_MISMATCH")
            _execution(db, scope, entries, seq, fills, rows)
        elif op in {"plan", "defer", "roll_close"}:
            decision = event["effect"][1]
            contract = (
                decision.get("contract") or decision["observation"][1]["contract"]
            )
            row = rows[product(contract)]
            row["decisions"][decision["role"]] += 1
            if op == "plan":
                facts = _restore(event["facts"])
                signal = facts["signal"]
                terms_at = facts["terms"]
                plans.append(
                    dict(
                        sequence=seq,
                        contract=contract,
                        source=signal.source_id,
                        signal_end=stamp(signal.end),
                        confirmed=stamp(signal.confirmed),
                        received=stamp(signal.seen),
                        created=stamp(facts["now"]),
                        candidate=stamp(facts["expected_end"]),
                        terms=terms_at.source_id,
                        side=signal.directions[0] if signal.directions else None,
                        role=decision["role"],
                        delta=decision["delta"],
                        reason=decision["reason"],
                    )
                )
            if decision["role"] == "REJECT":
                row["rejections"][decision["reason"]] += 1
        elif op == "expire":
            rows[product(event["effect"]["contract"])]["expired"] += 1
    # Reconcile the day's change from signed fills and the two physical settlement inventories.
    for sign, positions in ((-1, carried), (1, closing_mark["positions"])):
        for lot in positions:
            row = rows[product(lot["contract"])]
            row["net"] += sign * lot["mark"] * lot["signed"] * lot["multiplier"]
            if sign > 0:
                row["positions"][lot["contract"]] = lot["signed"]
    change = closing_mark["equity"] - opening
    require(
        sum(r["net"] for r in rows.values()) == change
        and sum(r["fills"] for r in rows.values()) == len(fills),
        "PAPER_DAILY_RECONCILIATION_FAILED",
    )
    dated = terms.fee_review(
        root.parent / "terms",
        date.fromisoformat(day),
        contracts,
        entries[start:end],
        now,
    )
    warnings = {
        c: detail["status"]
        for c, detail in dated.items()
        if detail["fills"]
        and (detail["status"] != "FEE_MATCH" or D(detail["difference"]) != 0)
    }
    with journal(book.path, readonly=True) as source:
        tip = source.execute("SELECT sha FROM events WHERE seq=?", (end,)).fetchone()[0]
        require(
            source.execute("SELECT event_count FROM paper_binding").fetchall()
            == [(len(entries),)],
            "FORWARD_SNAPSHOT_CHANGED",
        )
    return dict(
        settlement_sequence=end,
        settlement_digest=tip,
        execution_boundary=book.initial.activated
        if group in SHARED_LIMITS
        else host.execution_start(entries[:end]),
        plans=plans,
        policy_at_settlement=entries[end - 1][1]["state"][1].get(
            "execution_policy", LEGACY
        ),
        opening_equity=opening,
        closing_equity=closing_mark["equity"],
        daily_change=change,
        margin=closing_mark["margin"],
        available=closing_mark["available"],
        commission=sum(r["commission"] for r in rows.values()),
        execution_cost=sum(r["execution_cost"] for r in rows.values()),
        fills=len(fills),
        dated_fee_checks=dated,
        fee_alerts=warnings,
        products=rows,
    )


def review(root, requested=None, *, shared=False):
    profile = identity(root, shared=shared)
    with closing(open_db(root, profile, readonly=True)) as db, localcontext() as ctx:
        ctx.prec = 38
        db.execute("BEGIN")
        now = host.utc()
        day = db.execute(
            "SELECT * FROM days WHERE (? IS NULL AND settled=1) OR day=? ORDER BY day DESC LIMIT 1",
            (requested, requested),
        ).fetchone()
        require(day is not None, "PAPER_DAY_MISSING")
        require(day["settled"] == 1, "PAPER_SETTLEMENT_PENDING")
        issues = json.loads(day["issues"])
        require(
            isinstance(issues, list)
            and all(isinstance(issue, str) and issue for issue in issues)
            and day["qualified"] == int(not issues),
            "PAPER_QUALIFICATION_MISMATCH",
        )
        trading_day = day["day"]
        previous = db.execute(
            "SELECT day, settled FROM days WHERE day<? ORDER BY day DESC LIMIT 1",
            (trading_day,),
        ).fetchone()
        require(
            not previous or previous["settled"] == 1,
            "PAPER_PREVIOUS_SETTLEMENT_PENDING",
        )
        scope = json.loads(day["scope"])
        require(
            set(scope["contracts"]) == set(SHARED_PRODUCTS if shared else PRODUCTS)
            and all(product(c) == p for p, c in scope["contracts"].items()),
            "PAPER_SCOPE_INVALID",
        )
        accounts = {
            g: _account(
                db,
                b,
                trading_day,
                previous["day"] if previous else None,
                scope,
                root,
                now,
            )
            for g, b in books(root, profile).items()
        }
        require(
            len(
                {
                    (v["policy_at_settlement"], v["execution_boundary"])
                    for v in accounts.values()
                }
            )
            == 1,
            "PAPER_BOUNDARY_MISMATCH",
        )
        checks = host.limit_checks(
            terms, root, date.fromisoformat(trading_day), scope["contracts"], now
        )
        return dict(
            source="SHARED_LOCAL_PAPER" if shared else "HTDY_LOCAL_PAPER",
            profile=profile["id"],
            trading_day=trading_day,
            checked_at=stamp(now),
            issues=issues,
            qualified_at_close=bool(day["qualified"]),
            limit_checks=checks,
            accounts=accounts,
        )


def markdown(data):
    groups = {}
    for issue in data["issues"]:
        path, _, reason = issue.rpartition(":")
        groups.setdefault(reason, []).append(path.upper())
    lines = [
        f"# 火天大有本地 Paper 日复盘 · {data['trading_day']}",
        "",
        f"核验时间 {data['checked_at']}，账户组 {data['profile']}。",
        "按账本日结核算。旧版滑点已在价格中，新版独立扣费。下表金额均为元。",
        "日结时计入连续配对样本。"
        if data["qualified_at_close"]
        else "**日结时未计入连续配对样本。**",
        "事后检查通过。"
        if web.verified(day=data)
        else "事后复核未计入有效样本，详见日结异常、手续费及限额检查。",
        "限额复核 "
        + (
            "、".join(f"{p.upper()} {v}" for p, v in data["limit_checks"].items())
            or "无适用合约"
        ),
        "",
        "按异常类型汇总" if groups else "未记录异常",
        *(f"- {reason} {'、'.join(paths)}" for reason, paths in groups.items()),
    ]
    for group in data["accounts"]:
        account = data["accounts"][group]
        lines.extend(
            [
                "",
                f"## {group} · {account['policy_at_settlement']}",
                "",
                f"日结权益 {account['closing_equity']}，当日增减 {account['daily_change']}，保证金 {account['margin']}。",
                f"手续费 {account['commission']}，独立滑点 {account['execution_cost']}。"
                + (
                    "成交费率待核或有差异 " + str(account["fee_alerts"])
                    if account["fee_alerts"]
                    else (
                        "当日成交手续费复核一致。"
                        if account["fills"]
                        else "当日无成交。"
                    )
                ),
                "",
                "净贡献按品种汇总，含换月时旧合约的盈亏。多空信号按已记录的观察统计，缺口期间信号未知。",
                "",
                "|当日主力|周期|观察|多/空信号|拒绝|未成交|成交|期末持仓|品种净贡献|",
                "|---|---|---:|---:|---:|---:|---:|---|---:|",
            ]
        )
        for row in account["products"].values():
            held = (
                "、".join(f"{c} {n:+} 手" for c, n in row["positions"].items()) or "空"
            )
            lines.append(
                f"|{row['contract']}|{row['period']}|{sum(row['observations'].values())}|"
                f"{row['signals']['buy']}/{row['signals']['sell']}|{sum(row['rejections'].values())}|"
                f"{sum(row['no_fill'].values())}|{row['fills']}|{held}|{row['net']}|"
            )
        for row in account["products"].values():
            for attempt in row["attempts"]:
                fill = attempt["fill"]
                result = (
                    f"{fill['effect']} {fill['signed_quantity']} 手 @ {fill['price']}"
                    if fill
                    else attempt["reason"]
                )
                lines.append(
                    f"\n- #{attempt['sequence']} {attempt['contract']} {attempt['role']} {result}"
                )
            if (
                row["rejections"]
                or row["expired"]
                or any(s.startswith("BLOCKED:") for s in row["observations"])
            ):
                lines.append(
                    f"\n- {row['contract']} 拒绝 {dict(row['rejections'])}，过期 {row['expired']}，"
                    f"观察状态 {dict(row['observations'])}"
                )
        lines.append(
            f"\n日结序号 {account['settlement_sequence']}，摘要 `{account['settlement_digest']}`。"
        )
    return "\n".join(lines)


def limit_pairs(books):
    """A rejected intent is not a missed trade. Bind to the same signal and eligible minute."""
    free = books["UNCAPPED"]
    pairs = []
    for plan in books["CAP30"]["plans"]:
        if plan["reason"] != "ESTIMATED_MARGIN_LIMIT":
            continue
        fields = (
            "source",
            "contract",
            "signal_end",
            "confirmed",
            "side",
            "terms",
            "candidate",
        )
        matches = [
            other
            for other in free["plans"]
            if all(plan[k] == other[k] for k in fields)
            and other["role"] == "SIGNAL_OPEN"
        ]
        require(len(matches) <= 1, "AMBIGUOUS_FREE_PLAN")
        outcome = "NO_MATCHING_OPEN"
        if matches:
            (other,) = matches
            attempts = [
                a
                for a in free["products"][product(plan["contract"])]["attempts"]
                if a["signal_id"] == plan["source"]
                and a["contract"] == plan["contract"]
                and a["role"] == other["role"]
                and a["delta"] == other["delta"]
                and a["created"] == other["created"]
                and a["endpoint"] == other["candidate"]
            ]
            require(len(attempts) <= 1, "AMBIGUOUS_FREE_ATTEMPT")
            outcome = (
                "NO_ATTEMPT"
                if not attempts
                else "FILLED"
                if attempts[0]["fill"]
                else "UNFILLED"
            )
        pairs.append(
            dict(
                contract=plan["contract"],
                side=plan["side"],
                signal_end=plan["signal_end"],
                candidate=plan["candidate"],
                outcome=outcome,
            )
        )
    return pairs


def _collect(root, shared, *, moves=False):
    """Reconcile each posted day. A failed or interrupted refresh leaves the old file intact."""
    profile = identity(root, shared=shared)
    with closing(open_db(root, profile, readonly=True)) as db:
        days = [
            r["day"]
            for r in db.execute(
                "SELECT day FROM days WHERE settled=1 ORDER BY day DESC"
            )
        ]
    require(days or shared, "PAPER_DAY_MISSING")
    items = []
    for day in days:
        item = review(root, day, shared=shared)
        require(item["profile"] == profile["id"], "PAPER_PROFILE_CHANGED")
        applies = [
            p
            for p, row in next(iter(item["accounts"].values()))["products"].items()
            if row["contract"] in host.LIMIT_CONTRACTS
        ]
        require(set(applies) == set(item["limit_checks"]), "PAPER_LIMIT_CHECK_MISSING")
        if shared:
            item["limits"] = limit_pairs(item["accounts"])
        for account in item["accounts"].values():
            del account["dated_fee_checks"]
            del account["plans"]
            # A switch can occur after old-policy fills in an incomplete trading day.
            if account["policy_at_settlement"] == INDEPENDENT:
                account["fills_by_policy"] = Counter(
                    event["policy"]
                    for row in account["products"].values()
                    for event in row["attempts"]
                    if event["fill"]
                )
            for row in account["products"].values():
                if shared or moves:
                    row["moves"] = [
                        [a["contract"], a["fill"]["signed_quantity"]]
                        for a in row["attempts"]
                        if a["fill"]
                    ]
                del row["attempts"]
        items.append(item)
    with closing(open_db(root, identity(root, shared=shared), readonly=True)) as db:
        actual = [
            r["day"]
            for r in db.execute(
                "SELECT day FROM days WHERE settled=1 ORDER BY day DESC"
            )
        ]
    require(
        days == actual and profile == identity(root, shared=shared),
        "FORWARD_SNAPSHOT_CHANGED",
    )
    return profile["id"], json.loads(json.dumps(items, default=str, allow_nan=False))


def publish(root, output, *, shared_root=None):
    _, items = _collect(root, False)
    if shared_root is not None:
        profile, shared = _collect(shared_root, True)
        web.compare(items)
        web.compare(shared)
        payload = dict(days=items, shared=dict(profile=profile, days=shared))
        snapshot = web.validate(
            dict(version=web.FIVE, **payload, sha256=digest(payload))
        )
    else:
        snapshot = web.validate(
            dict(version=web.VERSION, days=items, sha256=digest(items))
        )
    raw = encode(snapshot).encode()
    require(len(raw) <= web.MAX_SIZE, "PAPER_SNAPSHOT_TOO_LARGE")
    path = output / web.FILE
    safe_result_root(path.parent)
    path.parent.mkdir(parents=True, exist_ok=True)
    require(not path.is_symlink(), "PAPER_UNSAFE_SNAPSHOT")
    if shared_root is None and path.exists():
        require(web.review(output)["version"] == web.VERSION, "PAPER_FIVE_REQUIRED")
    with NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        tmp.write(raw)
    Path(tmp.name).replace(path)
    return dict(
        days=len(items), latest=items[0]["trading_day"], sha256=snapshot["sha256"]
    )


def bind_calendar(days):
    """Make omitted posted days break the active sample even when no gap row exists."""
    targets = [item for item in days[:-1]
               if item["accounts"]["A"]["policy_at_settlement"] == INDEPENDENT]
    if not targets:
        return
    from scripts.research.htdy_forward_feed import Feed

    with closing(Feed()) as feed, feed._market() as (market, _):
        for item in targets:
            day = date.fromisoformat(item["trading_day"])
            previous = {market.previous_trading_day(p, day) for p in PRODUCTS}
            require(len(previous) == 1 and max(previous) < day, "PAPER_CALENDAR_MISMATCH")
            item["previous_market_day"] = str(previous.pop())


def publish_active(root, output):
    """Refresh A/B only. Keep the five-account and retirement archives immutable."""
    import fcntl

    path = output / web.ACTIVE_FILE
    safe_result_root(path.parent)
    path.parent.mkdir(parents=True, exist_ok=True)
    lockfile = path.parent / ".active.lock"
    require(not lockfile.is_symlink(), "PAPER_UNSAFE_SNAPSHOT")
    with lockfile.open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        _, days = _collect(root, False, moves=True)
        bind_calendar(days)
        web.active_sample(days)
        snapshot = dict(version=web.VERSION, days=days, sha256=digest(days))
        web.active_projection(snapshot)
        old = web.active_review(output)["days"]
        require(len(old) <= len(days), "PAPER_SNAPSHOT_REGRESSION")
        for a, b in zip(reversed(old), reversed(days)):
            require(a["trading_day"] == b["trading_day"] and a["profile"] == b["profile"]
                    and all(a["accounts"][g]["settlement_digest"] == b["accounts"][g]["settlement_digest"]
                            for g in GROUPS), "PAPER_SNAPSHOT_FORK")
        raw = encode(snapshot).encode()
        require(len(raw) <= web.MAX_SIZE and not path.is_symlink(), "PAPER_UNSAFE_SNAPSHOT")
        with NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
            tmp.write(raw)
        Path(tmp.name).replace(path)
        require(web.active_review(output)["sha256"] == snapshot["sha256"], "PAPER_SNAPSHOT_CHANGED")
        return dict(days=len(days), latest=days[0]["trading_day"], pair=days[0]["pair"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--day", type=lambda value: date.fromisoformat(value).isoformat()
    )
    parser.add_argument("--markdown", action="store_true")
    parser.add_argument(
        "--shared", action="store_true", help="inspect just the two shared accounts"
    )
    parser.add_argument(
        "--publish",
        action="store_true",
        help="refresh all settled days in the local research page",
    )
    args = parser.parse_args()
    if args.publish and (args.markdown or args.day or args.shared):
        parser.error("--publish requires all settled days and JSON output")
    shared_root = host.BASE.parent / "shared-forward" / "accounts"
    try:
        if args.publish:
            print(
                encode(
                    publish_active(
                        host.ROOT,
                        Path(__file__).resolve().parents[2] / "output",
                    )
                )
            )
            return 0
        result = review(
            shared_root if args.shared else host.ROOT, args.day, shared=args.shared
        )
        print(
            markdown(result)
            if args.markdown
            else json.dumps(result, default=str, ensure_ascii=False, indent=2)
        )
    except Exception as exc:
        print(host.code(exc), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
