"""Independent reconstruction from native fill cash flows, never count each exit as one trade."""

from collections import Counter, defaultdict
from datetime import date, timedelta
from decimal import Decimal as D, localcontext
from hashlib import sha256
import json
from pathlib import Path
from statistics import median
import sys

from lxj_report import (
    SCOPE,
    ROOT,
    BASE,
    MODEL,
    RUNNER,
    CAPITAL,
    DT,
    NAMES,
    require,
    write,
    read,
    digest,
    ratio,
    execution_tick,
    GUIDED_PRODUCTS,
)

HOME = ROOT / "output/lxj-managed/1y"
REPORT = HOME / "report"
MODES = ("control", "managed")
VERSIONS = {
    "original": RUNNER,
    "model": MODEL,
    "runner": sha256(
        Path(__file__).with_name("lxj_managed_native.py").read_bytes()
    ).hexdigest(),
    "policy": sha256(
        Path(__file__).with_name("lxj_management.py").read_bytes()
    ).hexdigest(),
}
ZERO = D(0)


def reconstruct(s, r, owners, plans):
    product = s["product"]
    mode = s["mode"]
    tick = s["slippage"]
    multiplier = GUIDED_PRODUCTS[product].multiplier
    account = r.get("report", r)
    attempts = {a["signal_id"]: a for a in account["attempts"]}
    require(len(attempts) == len(account["attempts"]), "DUPLICATE_SIGNAL")
    flows = account["native_fills"] if "report" in r else account["fills"]
    for a in attempts.values():
        if a["role"] == "SIGNAL_OPEN" and a["orders"]:
            require(
                plans[s["formula"], a["contract"], a["signal_bar_end"]]
                == [a["side"], a["branch"], a["reference"], a["stop"], a["target"]],
                "FORMULA",
            )
    ids = set()
    cycles = {}
    daily = defaultdict(D)
    executed = Counter()
    records = []
    qty = 0
    first_at = None
    prev_fill = None
    last_in_cycle = None
    for f in flows:
        a = attempts[f["signal_id"]]
        role = a["role"]
        q = f["quantity"]
        px = D(f["price"])
        fee = D(f["fee"])
        code = f["contract"]
        day = f["trading_day"]
        modeled = DT(f["modeled_fill_at"])
        actual = DT(f["native_fill_at"])
        known = DT(f["signal_available_at"])
        require(
            f["native_trade_id"] not in ids
            and owners[day] == code
            and a["requested"] == q > 0
            and a["role"] == f["role"],
            "IDENTITY",
        )
        ids.add(f["native_trade_id"])
        require(
            DT(a["signal_bar_end"]) + timedelta(seconds=2) == known < modeled < actual
            and (prev_fill is None or prev_fill < modeled),
            "FILL_TIME",
        )
        prev_fill = actual
        buy = 1 if f["side"] == "BUY" else -1
        require(
            buy * (px - D(f["reference_open"]))
            == tick * execution_tick(product, date.fromisoformat(day)),
            "SLIP",
        )
        (child,) = [
            c for c in a["orders"] if c.get("native_order_id") == f["native_order_id"]
        ]
        lo, cl, hi, cap = child["bounds"]
        opening = f["position_effect"] == "OPEN"
        require(
            (lo if opening else cl) <= q <= hi
            and child["filled"] == q
            and D(child["minute_volume"]) >= q
            and not child.get("candidate_guard"),
            "BOUNDS",
        )
        if opening:
            executed[day] += q
            require(cap is None or executed[day] <= cap, "GROSS_DAILY_LIMIT")
        if not qty:
            require(role == "SIGNAL_OPEN" and opening and q <= 10, "INITIAL")
            initial = q
            basis = px
            key = (code, a["signal_bar_end"], buy, f["modeled_fill_at"], px, q)
            require(key not in cycles, "DUPLICATE_CYCLE")
            first_at = None
            side = buy
            start_day = day
            first_target = a["target"]
            second_target = a["second"]
            added = 0
            reductions = 0
            partial_gain = False
            gross = fees = ZERO
            events = []
        else:
            require(
                code == key[0]
                and day == start_day
                and known > last_in_cycle
                and a["before"] == qty
                and abs(D(a["basis"]) - basis) < D("0.000001"),
                "POSITION",
            )
            if opening:
                require(
                    mode == "managed"
                    and first_at is not None
                    and known > first_at
                    and partial_gain
                    and added < 2
                    and role == f"ADD_{added + 1}"
                    and q == qty // 4
                    and side == buy
                    and (px - basis) * side > 0,
                    "ADD",
                )
                added += 1
                basis = (basis * qty + px * q) / (qty + q)
            else:
                require(
                    f["position_effect"] == "CLOSE_TODAY" and q <= qty and buy == -side,
                    "EXIT",
                )
                if role in ("FIRST", "SECOND"):
                    require(
                        mode == "managed"
                        and (role == "FIRST") == (reductions == 0)
                        and reductions < 2,
                        "ORDER_OF_EXITS",
                    )
                    cut = max(cl, 2 * initial // 5)
                    require(q == (cut if qty - cut >= cl else qty), "TRANCHE")
                    reductions += 1
                    if role == "FIRST":
                        require(q < qty, "FIRST_FULL")
                        first_at = actual
                        partial_gain = (px - basis) * side > 0
                    else:
                        require(second_target is not None, "SECOND_TARGET")
                else:
                    require(
                        q == qty and (role != "COST_STOP" or first_at is not None),
                        "CLOSE_ALL",
                    )
        last_in_cycle = actual
        qty += q if opening else -q
        gross -= buy * px * q * multiplier
        fees += fee
        events.append(f"{role} {q}@{px}")
        records.append(
            dict(
                合约=code,
                交易日=day,
                初始信号=key[1],
                动作=role,
                信号时刻=a["signal_bar_end"],
                执行时刻=f["modeled_fill_at"],
                回报时刻=f["native_fill_at"],
                成交方向=f["side"],
                手数=q,
                价格=px,
                手续费=fee,
                余量=qty,
                余仓均价=str(basis) if qty else "",
                成交ID=f["native_trade_id"],
            )
        )
        if not qty:
            pnl = gross - fees
            cycles[key] = dict(
                合约=code,
                交易日=day,
                初始信号=key[1],
                方向="多" if side == 1 else "空",
                入场时刻=key[3],
                入场价=key[4],
                起始手数=initial,
                第一目标=first_target,
                第二目标=second_target,
                终结时刻=f["modeled_fill_at"],
                最终原因=role,
                首次减仓=int(reductions > 0),
                首次减仓价差为正=int(partial_gain),
                二次减仓=int(reductions == 2),
                首次加仓=int(added > 0),
                二次加仓=int(added == 2),
                成本退出=int(role == "COST_STOP"),
                毛额=gross,
                手续费=fees,
                净额=pnl,
                动作=" → ".join(events),
            )
            daily[day] += pnl
    if "error" in r:
        require(
            r["error"] in ("SESSION_CLOSE_UNFILLED", "CANNOT_CERTIFY_DAILY_OPEN_COUNT"),
            "NOT_EXECUTION_FAILURE",
        )
        return (
            dict(状态=r["error"], 结算天数=len(r["settlements"]), 未平手数=qty),
            {},
            [],
        )
    require(
        qty == 0
        and account["terminal_position"] is None
        and len(account["native_settlements"]) >= len(owners) > 0
        and [e["trading_day"] for e in r["equity"]]
        == account["evaluation_trading_days"]
        == sorted(owners),
        "WINDOW",
    )
    balance = peak = CAPITAL
    dd = ZERO
    for row in r["equity"]:
        balance += daily[row["trading_day"]]
        require(abs(balance - D(row["equity"])) < D(".01"), "DAILY_EQUITY")
        peak = max(balance, peak)
        dd = max(dd, (peak - balance) / peak)
    require(
        abs(balance - CAPITAL - sum(D(t["net_pnl"]) for t in r["trades"])) < D(".01"),
        "FIFO",
    )
    return (
        dict(
            状态="完整" if cycles else "无成交",
            首次加仓申请=sum(a["role"] == "ADD_1" for a in attempts.values()),
            二次加仓申请=sum(a["role"] == "ADD_2" for a in attempts.values()),
            数量价格限制未申请=account["skips"].get("ADD_SIZE_OR_PRICE", 0),
            风险限制未申请=account["skips"].get("ADD_RISK", 0),
            结算天数=len(owners),
            未平手数=0,
            日结回撤百分比=ratio(dd, 1, 100),
            **stats(cycles.values()),
        ),
        cycles,
        records,
    )


def stats(cycles):
    c = list(cycles)
    pnls = [item["净额"] for item in c]
    pos = sum((x for x in pnls if x > 0), ZERO)
    neg = -sum((x for x in pnls if x < 0), ZERO)
    wins = sum(x > 0 for x in pnls)
    n = len(c)
    return dict(
        轮数=n,
        盈利轮数=wins,
        胜率百分比=ratio(wins, n, 100),
        利润因子=ratio(pos, neg),
        每轮净额=ratio(pos - neg, n),
        净额=pos - neg,
        **{
            k: sum(x[k] for x in c)
            for k in (
                "手续费",
                "首次减仓",
                "首次减仓价差为正",
                "二次减仓",
                "首次加仓",
                "二次加仓",
                "成本退出",
            )
        },
    )


def paired(left, right):
    matched = left.keys() & right.keys()
    delta = sum((right[k]["净额"] - left[k]["净额"] for k in matched), ZERO)
    other = sum((right[k]["净额"] for k in right.keys() - matched), ZERO) - sum(
        (left[k]["净额"] for k in left.keys() - matched), ZERO
    )
    return dict(
        完全相同入场轮数=len(matched),
        相同入场管理差额=delta,
        未匹配入场差额=other,
        净额差=delta + other,
    )


def get_run(path, src, owners, plans):
    item = read(path)
    s = item["snapshot"]
    if any(s.get(k) != v for k, v in VERSIONS.items()):
        return
    uid = item["run_id"]
    r = item["result"]
    require(
        digest(s) == uid
        and digest(r) == item["sha"]
        and path.name
        == f"{s['product']}-{s['formula']}-{s['slippage']}-{s['mode']}-{uid}.gz",
        "RUN",
    )
    source = src["data"]
    require(
        s["source"] == src["sha"]
        and s["start"] == "2025-12-03"
        and s["end"] == "2026-12-02"
        and D(s["capital"]) == CAPITAL
        and s["counts"] == source["stats"]
        and s["input_sha256"] == source["input_sha256"]
        and [v[:2] for v in s["native"]] == source["native"],
        "SNAPSHOT",
    )
    with localcontext() as ctx:
        ctx.prec = 40
        meta, cycles, records = reconstruct(s, r, owners, plans)
    identity = digest(
        {k: v for k, v in s.items() if k not in ("mode", "decision_policy")}
    )
    return dict(meta, 账户ID=uid), cycles, records, identity


def collect(partial=False):
    detail = []
    ledger = []
    audit = []
    pairs = []
    cycles = {}
    for p in SCOPE:
        src = read(BASE / "signals" / f"{p}.gz")
        raw = src["data"]
        calendar = json.loads((BASE / "selection" / f"{p}.json").read_bytes())
        require(
            calendar["sha256"] == digest(calendar["payload"]) == raw["input_sha256"]
            and digest(raw) == src["sha"]
            and raw["model"] == MODEL,
            "PIT",
        )
        owners = {r["trading_day"]: r["contract"] for r in calendar["payload"]["rank1"]}
        require(len(owners) == 242 and sorted(owners) == raw["days"], "CALENDAR")
        plans = {(k, c, at): v for k, c, d, at, *v in raw["plans"]}
        for t in (1, 2):
            for k, name in enumerate(NAMES, 1):
                base = dict(
                    每边跳数=t,
                    代码=p.upper(),
                    品种=GUIDED_PRODUCTS[p].label.split(" ·")[0],
                    策略=k,
                    名称=name,
                )
                results = {}
                for mode in MODES:
                    options = [
                        r
                        for f in (HOME / "accounts").glob(f"{p}-{k}-{t}-{mode}-*.gz")
                        if (r := get_run(f, src, owners, plans))
                    ]
                    if raw["errors"]:
                        require(
                            not options
                            and set(raw["errors"].values())
                            == {"PLUS_HISTORICAL_ORDER_RULES_UNVERIFIED"},
                            "TERMS",
                        )
                        results[mode] = (dict(状态="缺历史报单依据"), {}, [], None)
                    elif partial and not options:
                        continue
                    else:
                        require(len(options) == 1, f"RUN_COUNT {p} {t} {k} {mode}")
                        results[mode] = options[0]
                    meta, flows, fills, _ = results[mode]
                    tag = dict(base, 组别=mode)
                    audit.append(dict(tag, **meta))
                    detail.extend(dict(tag, **v) for v in flows.values())
                    ledger.extend(dict(tag, **v) for v in fills)
                if len(results) < 2:
                    continue
                (a, x, _, h1), (b, y, _, h2) = results.values()
                require(h1 == h2, "UNPAIRED_INPUT")
                line = dict(
                    base,
                    对照状态=a["状态"],
                    管理状态=b["状态"],
                    信号数=raw["stats"].get(f"{k}.signals", 0),
                )
                if "净额" in a and "净额" in b:
                    line.update(
                        首次加仓申请=b["首次加仓申请"],
                        二次加仓申请=b["二次加仓申请"],
                        对照净额=a["净额"],
                        管理净额=b["净额"],
                        对照轮数=a["轮数"],
                        管理轮数=b["轮数"],
                        **paired(x, y),
                    )
                    require(b["净额"] - a["净额"] == line["净额差"], "DIFFERENCE")
                    cycles[t, k, p] = (x, y)
                pairs.append(line)
        if partial:
            print(p, len(audit), len(pairs), len(detail))
    return audit, detail, ledger, pairs, cycles


def comparisons(pairs, cycles):
    summaries = []
    common = []
    rows = []
    for t in (1, 2):
        for k in range(10):
            scope = [
                z for z in pairs if z["每边跳数"] == t and (not k or z["策略"] == k)
            ]
            usable = [z for z in scope if "净额差" in z]
            label = NAMES[k - 1] if k else "全部"
            base = dict(每边跳数=t, 策略=k, 名称=label)

            def total(field):
                return sum(z[field] for z in usable)

            def combined(j):
                return stats(
                    v
                    for z in usable
                    for v in cycles[t, z["策略"], z["代码"].lower()][j].values()
                )

            a, b = combined(0), combined(1)
            require(
                total("对照净额") == a["净额"] and total("管理净额") == b["净额"], "SUM"
            )
            for name, x in zip(MODES, (a, b)):
                rows.append(dict(base, 组别=name, **x))
            delta = [z["净额差"] for z in usable if z["管理轮数"] or z["对照轮数"]]
            summaries.append(
                dict(
                    base,
                    完整配对=len(usable),
                    有交易配对=len(delta),
                    缺依据=sum(z["对照状态"] == "缺历史报单依据" for z in scope),
                    中断排除=sum(
                        z["对照状态"] != "缺历史报单依据" and "净额差" not in z
                        for z in scope
                    ),
                    改善=sum(v > 0 for v in delta),
                    恶化=sum(v < 0 for v in delta),
                    持平=sum(v == 0 for v in delta),
                    差额中位数=median(delta) if delta else None,
                    对照轮数=a["轮数"],
                    管理轮数=b["轮数"],
                    对照利润因子=a["利润因子"],
                    管理利润因子=b["利润因子"],
                    对照胜率百分比=a["胜率百分比"],
                    管理胜率百分比=b["胜率百分比"],
                    对照净额=a["净额"],
                    管理净额=b["净额"],
                    净额差=total("净额差"),
                    完全相同入场轮数=total("完全相同入场轮数"),
                    相同入场管理差额=total("相同入场管理差额"),
                    未匹配入场差额=total("未匹配入场差额"),
                    首次减仓=b["首次减仓"],
                    二次减仓=b["二次减仓"],
                    首次加仓申请=total("首次加仓申请"),
                    二次加仓申请=total("二次加仓申请"),
                    首次加仓=b["首次加仓"],
                    二次加仓=b["二次加仓"],
                    成本退出=b["成本退出"],
                )
            )
            if not k:
                continue
            for z in usable:
                left, right = cycles[t, k, z["代码"].lower()]
                for key in sorted(left.keys() | right.keys()):
                    x, y = left.get(key), right.get(key)
                    common.append(
                        dict(
                            base,
                            代码=z["代码"],
                            合约=key[0],
                            开仓信号=key[1],
                            方向=key[2],
                            初始入场=key[3],
                            成交价=key[4],
                            手数=key[5],
                            配对="同入场" if x and y else "仅对照" if x else "仅管理",
                            对照净额=x["净额"] if x else None,
                            管理净额=y["净额"] if y else None,
                            净贡献=(y["净额"] if y else ZERO)
                            - (x["净额"] if x else ZERO),
                            对照动作=x["动作"] if x else "",
                            管理动作=y["动作"] if y else "",
                        )
                    )
    return summaries, common, rows


def baseline(summaries, pairs):
    import csv

    with (BASE / "report" / "品种明细.csv").open(encoding="utf-8-sig") as f:
        prior = {
            (int(r["每边跳数"]), int(r["策略"]), r["代码"]): r
            for r in csv.DictReader(f)
        }
    out = []
    for row in summaries:
        k, t = row["策略"], row["每边跳数"]
        group = [
            (a, prior[t, a["策略"], a["代码"]])
            for a in pairs
            if a["每边跳数"] == t and (not k or a["策略"] == k) and "净额差" in a
        ]
        shared = [(a, b) for a, b in group if b["状态"] in ("完成", "无成交")]
        old = sum(D(b["净盈亏"]) for a, b in shared)
        first = sum(a["对照净额"] for a, b in shared)
        managed = sum(a["管理净额"] for a, b in shared)
        out.append(
            dict(
                每边跳数=t,
                策略=k,
                名称=row["名称"],
                三组都完成=len(shared),
                原最低手数净额=old,
                同仓对照净额=first,
                分批管理净额=managed,
                规模及路径变化=first - old,
                管理及路径变化=managed - first,
            )
        )
    return out


def fmt(x, precision=0):
    return "—" if x is None else f"{x:,.{precision}f}"


def table(headers, rows):
    return (
        '<div class="scroll"><table><thead><tr>'
        + "".join("<th>" + k + "</th>" for k in headers)
        + "</tr></thead><tbody>"
        + "".join(
            "<tr>" + "".join(f"<td>{value}</td>" for value in row) + "</tr>"
            for row in rows
        )
        + "</tbody></table></div>"
    )


def delta(number):
    return f'<span class="{"pos" if number > 0 else "neg" if number < 0 else "eq"}">{number:+,.2f}</span>'


def render(groups, pairs, old, files):
    html = [
        """<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>雷行健 · 持仓管理对照</title>
<style>
*{box-sizing:border-box}body{font:15px/1.65 -apple-system,BlinkMacSystemFont,"PingFang SC",sans-serif;color:#162f3a;background:#f5f6f4;margin:0}
main{max-width:1310px;margin:auto;padding:30px 3.5%}h1{font-size:clamp(28px,4vw,40px);letter-spacing:-1px;margin:8px 0}
h2{font-size:21px;margin:30px 0 4px}small,p{color:#50646a}p{margin:6px 0 14px}nav{position:sticky;top:0;z-index:5;padding:10px 0;background:#f5f6f4}
button,a{color:#135868;font:inherit}button{cursor:pointer;border-radius:7px;padding:7px 17px;border:1px solid #c9d9dc;background:white}button[aria-pressed=true]{background:#143e4e;color:white}a{margin-right:16px;white-space:nowrap}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(190px,1fr));gap:12px}.grid div,.scroll{background:white;border-radius:10px;border:1px solid #dde3e2;overflow:auto}
.grid div{padding:14px 18px}.grid strong{display:block;font-size:clamp(18px,2.2vw,25px);font-weight:620;font-variant-numeric:tabular-nums}
.scroll{max-height:72vh}table{white-space:nowrap;width:100%;border-collapse:collapse;font-variant-numeric:tabular-nums}td,th{border-bottom:1px solid #edf0ee;text-align:right;padding:10px 13px}th{position:sticky;top:0;background:#e5ecee;font-size:13px;z-index:2}
td:first-child,th:first-child{position:sticky;left:0;text-align:left;background:#fff;z-index:1}th:first-child{z-index:3;background:#e5ecee}
.pos{color:#ac3d28}.neg{color:#067559}.eq{color:#657478}tr:hover td{background:#f1f6f7}.warn{color:#916118}td small{display:block;font-size:11px}details{padding:16px;margin:24px 0;background:white}summary{cursor:pointer;font-weight:600}
</style><main><small>归一量化　 /　历史研究　 /　2025.12.03 — 2026.12.02</small>
<h1>分批止盈、保本与加仓的影响</h1>
<p>每个品种与策略单独使用 100 万元。两组以相同规则计算初始手数，最多 10 手，单笔计划风险上限 1%。对照组触及首目标后一次退出，管理组按成交进度管理余仓。所有金额为元，净额已扣手续费并计入不利滑点。</p>
<nav><button aria-pressed="true" onclick="show(1)">每边 1 跳</button> <button aria-pressed="false" onclick="show(2)">每边 2 跳</button>　<a href="#evidence">取数与口径</a></nav>"""
    ]
    for t in (1, 2):
        overall, *items = [r for r in groups if r["每边跳数"] == t]
        w = overall
        html.append(f"""<section id="t{t}" {"hidden" if t == 2 else ""}>
        <p>369 个品种与策略组合中，{w["完整配对"]} 对完成全年，其中 {w["有交易配对"]} 对发生交易。缺报单依据 {w["缺依据"]} 对，至少一侧中断 {w["中断排除"]} 对。未完成者不计收益。</p><div class="grid">""")
        for label, value in [
            ("一次退出", fmt(w["对照净额"], 2)),
            ("分批管理", fmt(w["管理净额"], 2)),
            ("净额变化", delta(w["净额差"])),
            ("改善 / 恶化 / 持平", f"{w['改善']} / {w['恶化']} / {w['持平']}"),
        ]:
            html.append(f"<div><small>{label}</small><strong>{value}</strong></div>")
        html.append(
            """</div><h2>九套策略对照</h2><p>同一组内按初次开仓到最终空仓计一轮。多个账户相加仅用于归因，不代表共享资金账户的收益。利润因子按整轮盈亏计算。</p>"""
        )
        html.append(
            table(
                [
                    "策略",
                    "配对",
                    "改善 / 恶化",
                    "对照轮数",
                    "管理轮数",
                    "对照净额",
                    "管理净额",
                    "净额变化",
                    "对照利润因子",
                    "管理利润因子",
                ],
                [
                    [
                        f"{r['策略']}　{r['名称']}",
                        r["完整配对"],
                        f"{r['改善']} / {r['恶化']}",
                        fmt(r["对照轮数"]),
                        fmt(r["管理轮数"]),
                        fmt(r["对照净额"], 2),
                        fmt(r["管理净额"], 2),
                        delta(r["净额差"]),
                        fmt(r["对照利润因子"], 3),
                        fmt(r["管理利润因子"], 3),
                    ]
                    for r in items
                ],
            )
        )
        html.append(
            f"""<h2>先看相同入场，再看后续机会</h2><p>共 {fmt(w["完全相同入场轮数"])} 轮初始成交一致，管理组相对对照组变化 {delta(w["相同入场管理差额"])} 元。其余未匹配交易的净贡献为 {delta(w["未匹配入场差额"])} 元，包括仓位占用、资金与日内停手差异。第一次加仓申请 {w["首次加仓申请"]} 次，成交 {w["首次加仓"]} 次。第二次申请 {w["二次加仓申请"]} 次，成交 {w["二次加仓"]} 次。申请数仅计手数与风险检查通过后的尝试。</p>"""
        )
        html.append(
            table(
                [
                    "策略",
                    "同入场轮数",
                    "同入场差额",
                    "未匹配差额",
                    "首次减仓",
                    "二次减仓",
                    "成本止损",
                    "首次加仓",
                    "二次加仓",
                ],
                [
                    [
                        r["名称"],
                        fmt(r["完全相同入场轮数"]),
                        delta(r["相同入场管理差额"]),
                        delta(r["未匹配入场差额"]),
                        r["首次减仓"],
                        r["二次减仓"],
                        r["成本退出"],
                        r["首次加仓"],
                        r["二次加仓"],
                    ]
                    for r in items + [overall]
                ],
            )
        )
        html.append(
            "<h2>41 个品种 · 管理组减对照组</h2><p>红色为净额增加，绿色为减少。下行列管理组轮数。悬停查看两组净额。</p>"
        )
        matrix = []
        for p in SCOPE:
            cells = [z for z in pairs if z["代码"] == p.upper() and z["每边跳数"] == t]
            line = [cells[0]["品种"] + " " + p.upper()]
            for z in cells:
                if "净额差" not in z:
                    line.append(
                        '<span class="warn" title="'
                        + z["对照状态"]
                        + " / "
                        + z["管理状态"]
                        + '">'
                        + ("缺依据" if z["对照状态"] == "缺历史报单依据" else "中断")
                        + "</span>"
                    )
                elif not z["管理轮数"] and not z["对照轮数"]:
                    line.append("无成交")
                else:
                    line.append(
                        f"""<span title="对照 {fmt(z["对照净额"], 2)}　管理 {fmt(z["管理净额"], 2)}">{delta(z["净额差"])}<small>{z["管理轮数"]} 轮</small></span>"""
                    )
            matrix.append(line)
        html.append(
            table(
                [
                    "品种",
                    "关键位",
                    "矩形",
                    "三角形",
                    "VWAP",
                    "均线",
                    "ABC",
                    "日内高低",
                    "陷阱",
                    "枢轴",
                ],
                matrix,
            )
        )
        html.append(
            "<h2>与上一轮最低手数比较</h2><p>只保留三个账户都完整的组合。第一步调整起始规模，第二步切换持仓管理，包含各自引起的后续交易路径变化。</p>"
        )
        html.append(
            table(
                [
                    "策略",
                    "共同样本",
                    "原最低手数",
                    "同仓对照",
                    "分批管理",
                    "规模及路径变化",
                    "管理及路径变化",
                ],
                [
                    [
                        z["名称"],
                        z["三组都完成"],
                        fmt(z["原最低手数净额"], 2),
                        fmt(z["同仓对照净额"], 2),
                        fmt(z["分批管理净额"], 2),
                        delta(z["规模及路径变化"]),
                        delta(z["管理及路径变化"]),
                    ]
                    for z in old
                    if z["每边跳数"] == t
                ],
            )
        )
        html.append("</section>")
    html.append("""<details id="evidence" open><summary>取数与口径</summary><p>使用原版 41 个品种的 242 日实月日历，保持入场信号不变。执行使用回测中心 RQAlpha Plus。归因按原始信号、实月、方向、入场时刻、成交价及手数匹配。每个滑点档独立取双方完成的交集。</p>
<p>按原书案例确定首、次目标各减初仓约四成，不足整手按规则处理。第一次部分成交后以持仓均价保护，回测 20MA 后最多加两次，按当前持仓四分之一向下取整。成本退出不能保证扣费后保本。未复现美股选股、盘口和主观裁量，未做样本外验证。</p>""")
    for name in files:
        html.append(f'<a href="{name}.csv">{name} CSV</a>')
    html.append(
        """</details></main><script>function show(t){[1,2].forEach(i=>{document.getElementById("t"+i).hidden=t!==i;document.querySelectorAll("button")[i-1].setAttribute("aria-pressed",String(t===i))})}</script></html>"""
    )
    (REPORT / "持仓管理对照.html").write_text("".join(html), encoding="utf8")


def main():
    partial = "--partial" in sys.argv
    accounts, detail, ledger, pairs, cycles = collect(partial)
    if partial:
        return
    require(len(accounts) == 1476 and len(pairs) == 738, "MATRIX_SIZE")
    summary, common, metrics = comparisons(pairs, cycles)
    prior = baseline(summary, pairs)
    REPORT.mkdir(exist_ok=True)
    outputs = {
        "九策略对照": summary,
        "品种配对": pairs,
        "原始规模对照": prior,
        "完全相同入场与未匹配贡献": common,
        "各组统计": metrics,
        "账户核对": accounts,
        "完整账户交易轮次": detail,
        "完整账户成交回报": ledger,
    }
    for title, rows in outputs.items():
        write(REPORT / (title + ".csv"), rows)
    render(summary, pairs, prior, outputs)
    for z in summary:
        if z["策略"] == 0:
            print(z)
    print(
        "cycles", len(detail), "fills", len(ledger), "paired or unmatched", len(common)
    )


if __name__ == "__main__":
    main()
