"""Read-only view over the existing OEB10 forward ledger. Never open an exercise account."""

from datetime import datetime
from decimal import Decimal as D, localcontext
from hashlib import sha256
import json
import os
from pathlib import Path

from app.backtest_center.plus_reconcile import MONEY_CONTEXT
from app.core.env import PROJECT_ROOT
from app.market_data.option_observation import TZ, check, local
from app.market_data.option_stream import health
from app.simulation_center.option_controls import close_checks, POLICY
from app.simulation_center.option_paper import ACCOUNTS, replay, summaries
from guiyi_quant.htdy_paper.journal import inspect, journal

LOCK = "ebf24b97032f749e6da732eefb1edbe7269329045f586d2644a4bc247011af9f"
START = "2026-12-20T17:29:27+08:00"


def load(path):
    check(path.resolve() == path and path.is_file(), "READBACK_FILE")
    return json.loads(path.read_bytes())


def verified_accounts(root, state):
    folder = root / "模拟账户"
    profile = dict(
        version="oeb-local-account-v1",
        mode="实测",
        start=START,
        lock=LOCK,
        auto_order=False,
        initial="100000",
        accounts=list(ACCOUNTS),
    )
    report = load(folder / "账户.json")
    check(
        report["identity"] == profile
        and report["identity"]["auto_order"] is False
        and all(state[k] == profile[k] for k in ("lock", "start", "mode"))
        and set(state["accounts"]) == set(report["accounts"]) == set(ACCOUNTS),
        "PROFILE",
    )
    with journal(folder / "ledger.sqlite", readonly=True) as db:
        entries, digest = inspect(db, profile)
    days = [day for day, _ in entries[1:]]
    check(
        report["sha"] == digest
        and days == state["days"]
        and len(days) == report["days"]
        and report["through"] == state["through"] == (days[-1] if days else None),
        "PREFIX",
    )
    with localcontext(MONEY_CONTEXT):
        accounts = replay(profile, entries)
        actual = summaries(accounts, entries[-1][1].get("marks", {}))
    for k, a in actual.items():
        ref = state["accounts"][k]
        a["intraday_drawdown_pct"] = str(ref["盘中回撤"])
        check(
            report["accounts"][k] == a
            and D(a["intraday_drawdown_pct"]).is_finite()
            and (
                D(a["equity"]),
                D(a["realized"]),
                a["closed_groups"],
                a["fills"],
                sum(p["lots"] for p in a["positions"].values()),
            )
            == (
                D(ref["权益"]),
                D(ref["平仓净额"]),
                ref["完整组"],
                len(ref["成交"]),
                ref["未平手数"],
            ),
            "STATEMENT",
        )
    return report, entries, accounts


def read_stream(root, product, now):
    path = root / "订阅" / product / "status.json"
    request = path.with_name("request.json")
    if not request.exists() and not path.exists():
        return dict(product=product, status="NOT_STARTED")
    expected = load(request)
    check(
        expected["lock"] == LOCK
        and expected["symbols"]
        and all(c.startswith(product.upper()) for c in expected["symbols"]),
        "REQUEST",
    )
    if not path.exists():
        return dict(product=product, status="NO_STREAM")
    s = load(path)
    check(
        s["lock"] == LOCK and all(c.startswith(product.upper()) for c in s["symbols"]),
        "STREAM",
    )
    status = health(s, now, expected["day"], expected["symbols"])
    if local(now) >= local(expected["until"]) and local(now) < local(expected["end"]):
        status = "LEASE_EXPIRED"
    elif status == "SUBSCRIBED" and (
        s["start"] != expected["start"]
        or s["end"] != expected["end"]
        or set(s["confirmed"]) != set(expected["symbols"])
    ):
        status = "SUBSCRIPTION_PENDING"
    if status == "SUBSCRIBED" and s.get("check_error"):
        status = "CHECK_UNVERIFIED"
    books = []
    for symbol in s["confirmed"]:
        q = s["quotes"].get(symbol)
        if not q:
            books.append(dict(symbol=symbol, status="WAITING"))
            continue
        check(
            q["symbol"] == symbol
            and q["day"] == s["day"]
            and local(q["exchange_at"]) <= local(q["received_at"]) <= local(now),
            "STREAM_QUOTE",
        )
        age = int((local(now) - local(q["exchange_at"])).total_seconds())
        books.append(
            dict(
                symbol=symbol,
                status=status
                if status != "SUBSCRIBED"
                else "STALE"
                if age > 60
                else q["status"],
                age=age,
                delay_ms=q["delay_ms"],
                bid=q["bid"],
                ask=q["ask"],
                bv=q["bv"],
                av=q["av"],
            )
        )
    return dict(
        product=product,
        status=status,
        day=s["day"],
        updated=s["updated_at"],
        count=s["count"],
        books=books,
    )


def read_options():
    configured = os.environ.get("GUIYI_OPTION_STUDY_ROOT")
    output = Path(configured) if configured is not None else PROJECT_ROOT / "output"
    if configured is None and PROJECT_ROOT.parent.name.startswith("release-v"):
        from app.runtime_repository import repository_common_dir

        output = repository_common_dir(PROJECT_ROOT).parent / "output"
    check(output.is_absolute() and output.resolve() == output, "ROOT")
    root = output / "oeb-watch-20261220"
    stable = output / "oeb-stable-20261220"
    freeze = stable / "冻结.json"
    check(
        freeze.resolve() == freeze and sha256(freeze.read_bytes()).hexdigest() == LOCK,
        "FREEZE",
    )
    state = load(stable / "前瞻" / "实测进度.json")
    report, entries, accounts = verified_accounts(root, state)
    stop = root / "暂停新仓"
    halted = stop.exists() or stop.is_symlink()
    flags = close_checks(report, report["through"], halted)["accounts"]
    now = datetime.now(TZ)
    rows = []
    for k, account in accounts.items():
        all_fills = [
            f for _, batch in entries[1:] for f in batch["accounts"][k]["fills"]
        ]
        recent = [
            dict(
                contract=account.orders[f["id"]]["option"],
                **{
                    field: f[field]
                    for field in ("at", "side", "lots", "price", "cash", "depth", "id")
                },
            )
            for f in reversed(all_fills[-50:])
        ]
        rows.append(
            dict(key=k, **report["accounts"][k], alerts=flags[k], recent=recent)
        )
    streams = []
    for p in ("ma", "p", "ag"):
        try:
            streams.append(read_stream(root, p, now))
        except (
            ValueError,
            OSError,
            LookupError,
            TypeError,
            AttributeError,
            ArithmeticError,
        ):
            streams.append(dict(product=p, status="UNVERIFIED"))
    intraday = None
    path = root / "盘中风控" / "最新.json"
    if path.exists():
        try:
            live = load(path)
            check(
                live["lock"] == LOCK
                and live["policy"] == POLICY
                and live["auto_order"] is False
                and set(live["accounts"]) <= set(ACCOUNTS)
                and local(live["observed_at"]) <= local(now)
                and all(
                    r["broker_enabled"] is False
                    and r["auto_order"] is False
                    and r["account"] == k
                    for k, r in live["accounts"].items()
                ),
                "RISK_SCOPE",
            )
            intraday = dict(
                at=live["observed_at"],
                day=live["day"],
                accounts={
                    k: {
                        field: r.get("checks", {}) if field == "checks" else r[field]
                        for field in (
                            "hold_new",
                            "warnings",
                            "exit_review",
                            "equity_bid",
                            "entries",
                            "checks",
                        )
                    }
                    for k, r in live["accounts"].items()
                },
            )
        except (ValueError, OSError, LookupError, TypeError, AttributeError):
            intraday = dict(error="UNVERIFIED")
    return dict(
        source="OEB10_PAPER",
        auto_order=False,
        broker_enabled=False,
        halted=halted,
        start=START,
        days=report["days"],
        through=report["through"],
        sha=report["sha"],
        accounts=rows,
        streams=streams,
        intraday=intraday,
    )
