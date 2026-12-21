"""Adapter called by the local OEB10 observer. All writes stay under output."""

import json
import os
from datetime import datetime
from decimal import Decimal as D
from functools import lru_cache
from hashlib import sha256
from pathlib import Path
from tempfile import NamedTemporaryFile

import pandas as pd
from app.market_data.option_observation import (
    TZ,
    check,
    fetch_live,
    itm,
    local,
    observe,
)
from app.simulation_center.option_controls import POLICY, close_checks, examine
from app.simulation_center.option_paper import ACCOUNTS, commit
from app.simulation_center.option_workspace import LOCK, START, verified_accounts

from scripts.research import oeb_plus

ROOT = Path(__file__).resolve().parents[1] / "output" / "oeb-watch-20261220"


def save(path, value):
    publish_text(
        path,
        json.dumps(value, ensure_ascii=False, allow_nan=False, indent=2, default=str),
    )


def publish_text(path, text):
    check(path.resolve() == path and path.is_relative_to(ROOT), "LOCAL_PATH")
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with NamedTemporaryFile("w", dir=path.parent, delete=False) as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())
    os.replace(f.name, path)


def market(v, active, plan, accounts, read, now, stamp, *, sample=False):
    """Read selected physical legs, plus a near strike per supported direction in quiet windows."""
    check(v.lock == LOCK and not v.test, "PROFILE")
    day = v.asof
    dst = ROOT / ("演练" if sample else "行情") / day
    check(dst.resolve() == dst, "PATH")
    path = dst / "最新.json"
    old = json.loads(path.read_bytes()) if path.exists() else {}
    previous = old.get("prefixes", {})
    data = dict(
        lock=LOCK,
        day=day,
        asof=now.isoformat(),
        products={},
        quotes={},
        errors={},
        prefixes=dict(previous),
    )
    for p, (win, main, e, u) in active.items():
        try:
            w = v.h.maps[p][day]
            check(
                (str(e), u, win.contract.upper()) == (w["e"], w["u"], w["c"]), "MAPPING"
            )
            row = data["products"][p] = dict(
                main=w["c"],
                underlying=u,
                expiry=str(e),
                bar_end=datetime.fromtimestamp(main[-1][3], TZ).isoformat(),
            )
            codes = set()
            # A carried leg keeps its original contract even beyond the last entry window.
            held = {z["编号"] for a in accounts.values() for z in a["逐笔"] if z["余"]}
            for x in plan:
                if x["p"] != p or (x["day"] != day and x["id"] not in held):
                    continue
                symbol = itm(
                    v.chain[x["u"], x["expiry"], x["cp"]],
                    p,
                    x["u"],
                    x["expiry"],
                    x["day"],
                    x["cp"],
                    x["spot"],
                )
                check(symbol == x["option"] and day <= x["expiry"], "LEG")
                codes.add(symbol)
            if not codes and (sample or v.today[p, day]):
                values = v.fut[u, day]
                check(values[-1][3] == main[-1][3], "UNDERLYING_CLOCK")
                row["spot"] = str(D(str(values[-1][7])))
                for cp in {"ma": "CP", "p": "C", "ag": "P"}[p]:
                    codes.add(
                        itm(v.chain[u, str(e), cp], p, u, str(e), day, cp, row["spot"])
                    )
            for c in sorted(codes):
                try:
                    args = (c, day, v.calendar[p][day], now, previous.get(c))
                    if any(x["option"] == c and x["day"] == day for x in plan):
                        fact = observe(read(c, day)[0], *args)
                    else:
                        fact = fetch_live(v.h.api(), v.h.left, *args)
                    data["quotes"][c] = fact
                    data["prefixes"][c] = fact
                except Exception as exc:
                    data["errors"][c] = public_error(exc)
        except Exception as exc:
            data["errors"][p] = public_error(exc)
    data["observed_at"] = datetime.now(TZ).isoformat()
    save(dst / (stamp + ".json"), data)
    if not data["errors"]:
        save(path, data)
    return data


def public_error(exc):
    import re

    return str(exc) if re.fullmatch("OPTION_[A-Z_]+", str(exc)) else type(exc).__name__


FORWARD = ROOT.parent / "oeb-stable-20261220" / "前瞻"


def validated_frame(path, source):
    actual = oeb_plus.local_file(path)
    check(
        source[str(path.relative_to(ROOT.parents[1]))]
        == sha256(actual.read_bytes()).hexdigest(),
        "SOURCE_SHA",
    )
    return pd.read_parquet(actual)


def events_for(state, folder, mode):
    days = state["days"]
    check(
        days == sorted(set(days)) and (days[-1] if days else None) == state["through"],
        "CALENDAR",
    )
    profile = dict(
        version="oeb-local-account-v1",
        mode=mode,
        start=state["start"],
        lock=LOCK,
        auto_order=False,
        initial="100000",
        accounts=list(ACCOUNTS),
    )
    days_data = {
        day: dict(
            day=day,
            accounts={key: dict(orders=[], fills=[]) for key in ACCOUNTS},
            marks={},
            signals=[],
        )
        for day in days
    }

    def read(name):
        return json.loads(oeb_plus.local_file(folder / name).read_bytes())

    plan = read("signals.json")
    check(
        plan["events"] == state["signals"] and len(plan["plan"]) == state["candidates"],
        "SIGNAL_SOURCE",
    )
    signals = {x["id"]: x for x in plan["plan"]}
    filters = {r["编号"]: r for r in read("filters.json")}
    check(
        len(signals) == state["candidates"] and filters.keys() == signals.keys(),
        "SIGNAL_ID",
    )
    for k, x in signals.items():
        f = filters[k]
        check(
            f["期权"] == x["option"]
            and f["交易日"] == x["day"]
            and f["信号"] == x["signal"]
            and local(x["signal"]) > local(state["start"]),
            "FILTER_SOURCE",
        )
        days_data[x["day"]]["signals"].append(
            dict(
                id=k,
                option=x["option"],
                signal=x["signal"],
                qualified=f["通过"],
                admitted=f.get("账户", []),
                status="QUOTED"
                if f["状态"] in ("退出待观察", "有双边报价")
                else f["状态"],
            )
        )
    for batch in days_data.values():
        batch["signals"].sort(key=lambda x: x["id"])
    cases = {}
    if read("legs.json"):
        path = folder / "legs.json"
        pin = sha256(path.read_bytes()).hexdigest()
        paths = oeb_plus.read_cases(path, pin)
        oeb_plus.verify(folder / "native.json.gz", pin, paths)
        cases = {z["x"]["id"]: z for z in paths}
    checked = set()
    market = FORWARD / "行情" if mode == "实测" else ROOT.parent / "oeb-oos-20261220"

    @lru_cache(maxsize=16)
    def ticks(c, d):
        frame = validated_frame(market / "tick" / f"{c}_{d}.parquet", state["source"])
        check(
            set(frame.order_book_id) == {c}
            and frame.datetime.is_monotonic_increasing
            and set(frame.trading_date.dt.strftime("%Y-%m-%d")) == {d},
            "QUOTE_SOURCE",
        )
        return frame

    for key, account in state["accounts"].items():
        rows = account["逐笔"]
        table = {z["编号"]: z for z in rows}
        check(
            len(rows) == len(table) and key == account["账户"] + str(account["跳"]),
            "ACCOUNT_TAG",
        )
        native = {}
        for k, z in table.items():
            x = signals[k]
            day = x["day"]
            symbol = x["option"]
            check(
                z["期权"] == symbol
                and z["开仓日"] == day
                and key[:-1] in filters[k].get("账户", [])
                and filters[k]["通过"] == 1,
                "ENTRY_ACCEPTANCE",
            )
            group = signals[z["组"]]
            check(
                (x["entry"], symbol, z["预定手数"])
                == (group["entry"], group["option"], table[z["组"]]["预定手数"]),
                "GROUP",
            )
            order = {
                k: x[k]
                for k in (
                    "id",
                    "day",
                    "p",
                    "signal",
                    "entry",
                    "option",
                    "expiry",
                    "u",
                    "cp",
                    "strike",
                )
            }
            order.update(group=z["组"], requested=z["预定手数"], status=z["状态"])
            days_data[day]["accounts"][key]["orders"].append(order)
            if z["手数"] and not z["余"]:
                doc = cases[z["撮合"]]
                checked.add(z["撮合"])
                check(
                    doc["qty"] == z["手数"]
                    and doc["x"]["id"].startswith(k + "_")
                    and all(
                        doc["x"][a] == x[a]
                        for a in (
                            "option",
                            "entry",
                            "day",
                            "expiry",
                            "signal",
                            "cp",
                            "u",
                        )
                    ),
                    "NATIVE_LEG",
                )
                native[k] = [
                    (local(r["at"]), side, n, D(r["px"]))
                    for r, side, n in [
                        (doc["buy"], "B", doc["qty"]),
                        *((q, "S", q["qty"]) for q in doc["sells"]),
                    ]
                ]
        for day, at, k, side, n, amount, cash, used in account["成交"]:
            z = table[k]
            c = z["期权"]
            frame = ticks(c, day)
            quotes = frame[frame.datetime == local(at)]
            check(
                len(quotes) > 0
                and len(quotes[["a1", "a1_v", "b1", "b1_v"]].drop_duplicates()) == 1,
                "QUOTE_AMBIGUOUS",
            )
            q = quotes.iloc[0]
            px, depth = (q.a1, q.a1_v) if side == "B" else (q.b1, q.b1_v)
            check(
                q.a1 >= q.b1 > 0 and min(q.a1_v, q.b1_v) > 0 and int(depth) == depth,
                "QUOTE_INVALID",
            )
            if k in native:
                check(
                    native[k] and native[k].pop(0) == (local(at), side, n, D(str(px))),
                    "PLUS_PATH",
                )
            if side == "B":
                check(z["手数"] == n and local(z["开仓"]) == local(at), "ENTRY_LOTS")
            days_data[day]["accounts"][key]["fills"].append(
                dict(
                    id=k,
                    side=side,
                    day=day,
                    at=at,
                    price=str(px),
                    lots=n,
                    depth=int(depth),
                    cash=cash,
                    used=used,
                    amount=amount,
                )
            )
        check(not any(native.values()), "NATIVE_INCOMPLETE")
    check(checked == set(cases), "UNLINKED_NATIVE")
    # Prior closing marks must remain identical when a later day completes an open path.
    holdings = {key: {} for key in ACCOUNTS}
    for day, batch in days_data.items():
        for key, orders in batch["accounts"].items():
            for fill in orders["fills"]:
                k = fill["id"]
                c = signals[k]["option"]
                holdings[key][c] = (
                    holdings[key].get(c, 0)
                    + (1 if fill["side"] == "B" else -1) * fill["lots"]
                )
            for c, n in holdings[key].items():
                if not n or c in batch["marks"]:
                    continue
                m = validated_frame(
                    market / "limit" / f"{c}_{day}.parquet", state["source"]
                )
                check(
                    len(m) == 1
                    and m.iloc[0].order_book_id == c
                    and str(m.iloc[0].date)[:10] == day
                    and m.iloc[0].settlement > 0,
                    "SETTLEMENT",
                )
                batch["marks"][c] = str(m.iloc[0].settlement)
    return profile, [("profile", profile), *days_data.items()]


def sync(*, sample=False):
    mode = "演练" if sample else "实测"
    check(
        sha256(
            oeb_plus.local_file(FORWARD.parent / "冻结.json").read_bytes()
        ).hexdigest()
        == LOCK,
        "FREEZE",
    )
    state = json.loads(oeb_plus.local_file(FORWARD / (mode + "进度.json")).read_bytes())
    check(
        state["lock"] == LOCK
        and state["mode"] == mode
        and state["start"] == ("2026-12-02T23:59:59+08:00" if sample else START),
        "STATE",
    )
    folder = FORWARD / mode / (state["through"] or "2026-12-18")
    check(
        state == json.loads(oeb_plus.local_file(folder / "result.json").read_bytes()),
        "SNAPSHOT",
    )
    profile, events = events_for(state, folder, mode)
    dst = ROOT / ("演练账户" if sample else "模拟账户")
    result = commit(dst / "ledger.sqlite", profile, events, state["accounts"])
    save(dst / "账户.json", result)
    return result


def halted():
    # Absence is the normal research-only state. Never authorizes real orders.
    path = ROOT / "暂停新仓"
    return path.exists() or path.is_symlink()


def controls_close(ledger):
    check(
        ledger["identity"]["mode"] == "实测" and ledger["identity"]["lock"] == LOCK,
        "CONTROL_SCOPE",
    )
    status = close_checks(ledger, ledger["through"], halted())
    save(ROOT / "模拟账户" / "盘后风控.json", status)
    render_close(ledger, status)
    return status["accounts"]


def matched(state):
    try:
        verified_accounts(ROOT, state)
        return True
    except Exception:
        return False


def controls_live(state, tape, plan, accounts, filters, stamp):
    now = datetime.now(TZ)
    check(tape["lock"] == LOCK and state["mode"] == "实测", "LIVE_PROFILE")
    ready = matched(state)
    paused = halted()
    risk = {
        k: examine(
            k,
            a,
            plan,
            filters,
            tape,
            now,
            state["accounts"][k]["权益"],
            halted=paused,
            reconciled=ready,
        )
        for k, a in accounts.items()
    }
    try:
        checks = stage_checks(state, tape, now, accounts, plan, filters, risk)
    except Exception as exc:
        checks = {"error": public_error(exc)}
        for report in risk.values():
            report["hold_new"].append("CHECK_UNVERIFIED")
    record = dict(
        auto_order=False,
        lock=LOCK,
        policy=POLICY,
        observed_at=now.isoformat(),
        day=tape["day"],
        accounts=risk,
    )
    dst = ROOT / "盘中风控"
    save(dst / tape["day"] / (stamp + ".json"), record)
    save(dst / "最新.json", record)
    changed = {}
    for key, r in risk.items():
        blocked = sorted(set(r["hold_new"] + r["warnings"]))
        if blocked:
            changed[key] = blocked
    return dict(账本匹配=ready, 暂停新仓=paused, 需核对=changed, 执行核验限制=checks)


def render_close(ledger, status):
    """A short local statement, separate from the intraday indications and exercise."""
    lines = [
        "# 临期期权买方 · 盘后模拟账户",
        "",
        f"最后核对交易日 {ledger['through'] or '暂无'} · 冻结后已核对 {ledger['days']} 个完整交易日",
        "",
        "只做研究模拟，未接券商。每套从 100,000 元独立起算，金额单位为元。单边 1 跳计入首 30 组，2 跳单独列作对照，白银单列。各行不可相加。",
        "",
        "| 账户 | 单边跳数 | 已平组 | 持仓手数 | 权利金占用 | 现金 | 权益 | 已平净额 | 手续费 | 滑点 | 盘中最大回撤 |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    warnings = []
    for key, r in ledger["accounts"].items():
        qty = sum(p["lots"] for p in r["positions"].values())
        fields = ["premium", "cash", "equity", "realized", "fees", "slippage"]
        values = " | ".join(f"{D(r[k]):,.2f}" for k in fields)
        name = {"AG": "白银"}.get(key[:-1], key[:-1])
        lines.append(
            f"| {name} | {key[-1]} | {r['closed_groups']} | {qty} | {values} | {D(r['intraday_drawdown_pct']):.2f}% |"
        )
        if status["accounts"][key]:
            warnings.append(f"- {key}  {'、'.join(status['accounts'][key])}")
        for cid, p in r["positions"].items():
            warnings.append(
                f"- {key}  {cid}  {p['contract']}  剩余 {p['lots']} 手，到期日 {p['expiry']}"
            )
    lines.extend(
        [
            "",
            "## 持仓与风控",
            "",
            *(
                warnings
                or ["当前账本无未平仓或盘后告警。未收到新的完整交易日时不评价收益。"]
            ),
            "",
            "盘中最大回撤取自第十批前瞻日结记录。现金、权益、未平持仓和完整组按账本重放核对。",
            "",
            "[账户明细](账户.json) · [盘后风控](盘后风控.json) · [观察口径](../运行说明.md)",
            "",
        ]
    )
    publish_text(ROOT / "模拟账户" / "账户总览.md", "\n".join(lines))


def decision_path(key, symbol, entry):
    from app.simulation_center.option_preflight import VERSION

    token = sha256(json.dumps([VERSION, LOCK, key, symbol, entry]).encode()).hexdigest()
    return ROOT / "执行核验" / (token + ".json")


def stage_checks(state, tape, now, accounts, plan, filters, risk):
    from app.simulation_center.option_preflight import prepare, VERSION

    pending = []
    results = {}
    plans = {x["id"]: x for x in plan}
    for key, a in accounts.items():
        items = prepare(
            key,
            a,
            state["accounts"][key]["权益"],
            risk[key],
            plan,
            filters,
            tape["day"],
            now,
        )
        pending.extend(items)
        reviewed = risk[key]["checks"] = {}
        for k in risk[key]["entries"]:
            x = plans[k]
            if local(x["entry"]) > local(now):
                continue
            path = decision_path(key, x["option"], x["entry"])
            if not path.exists():
                reviewed[k] = dict(blocks=["NO_TIMELY_CHECK"], checked_lots=0)
            else:
                check(path.resolve() == path, "CHECK_PATH")
                data = json.loads(path.read_bytes())
                r = data["result"]
                check(
                    data["lock"] == LOCK
                    and r["account"] == key
                    and r["contract"] == x["option"]
                    and r["entry"] == x["entry"]
                    and k in r["ids"]
                    and r["version"] == VERSION
                    and r["executable"] is False
                    and r["auto_order"] is False
                    and r["broker_enabled"] is False,
                    "CHECK_SCOPE",
                )
                reviewed[k] = r
            if reviewed[k]["blocks"]:
                results.setdefault(key, {})[k] = reviewed[k]["blocks"]
    save(
        ROOT / "执行核验" / "待核.json",
        dict(
            lock=LOCK,
            version=VERSION,
            day=tape["day"],
            created=now.isoformat(),
            through=state["through"],
            items=pending,
        ),
    )
    return results


def check_due(batch, stream, now):
    """Called by the sole collector before processing the first post-deadline update."""
    from app.simulation_center.option_preflight import VERSION, preflight

    check(batch["lock"] == LOCK and batch["version"] == VERSION, "CHECK_VERSION")
    pending = ROOT / "执行核验" / "待核.json"
    check(pending.resolve() == pending, "CHECK_PATH")
    with pending.open("rb") as f:
        if json.load(f) != batch:
            return
        persisted = datetime.fromtimestamp(os.fstat(f.fileno()).st_mtime, TZ)
    if batch["day"] != stream["day"]:
        return
    ready = None
    for item in batch["items"]:
        c = item["contract"]
        if c not in stream["confirmed"] or local(now) < local(item["entry"]):
            continue
        path = decision_path(item["account"], c, item["entry"])
        if path.exists():
            continue
        if ready is None:
            state = json.loads(
                oeb_plus.local_file(FORWARD / "实测进度.json").read_bytes()
            )
            ready = state["through"] == batch["through"] and matched(state)
        quote = stream["quotes"].get(c)
        if local(persisted) >= local(item["entry"]):
            item = dict(item, blocks=[*item["blocks"], "LATE_INTENT"])
        result = preflight(item, quote, now, halted=halted(), reconciled=ready)
        if json.loads(pending.read_bytes()) != batch:
            return
        save(
            path,
            dict(
                lock=LOCK,
                generation=stream["generation"],
                request=item,
                quote=quote,
                result=result,
            ),
        )
