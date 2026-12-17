"""Run the existing round-trip reconciliation on both periods, with matched inputs."""

from decimal import Decimal as D, localcontext
from hashlib import sha256
from pathlib import Path
import json
import sys

from lxj_managed_report import reconstruct, stats, VERSIONS, MODES
from lxj_report import (
    BASE,
    ROOT,
    SCOPE,
    NAMES,
    CAPITAL,
    read,
    require,
    write,
    digest,
    DT,
)

HOME = ROOT / "output/lxj-5m/1y"
REPORT = HOME / "report"
FREQ = ("1m", "5m")
CURRENT = dict(
    VERSIONS,
    parent=VERSIONS["runner"],
    runner=sha256(
        Path(__file__).with_name("lxj_five_native.py").read_bytes()
    ).hexdigest(),
    five=sha256(Path(__file__).with_name("lxj_five.py").read_bytes()).hexdigest(),
)


def checks(p, freq, *, home=HOME, base=BASE, expected_days=242):
    src = read(home / freq / "signals" / f"{p}.gz")
    r = src["data"]
    orig = json.loads((base / "selection" / f"{p}.json").read_bytes())
    require(
        orig["sha256"] == digest(orig["payload"]) == r["input_sha256"]
        and digest(r) == src["sha"]
        and r["five"] == CURRENT["five"]
        and r["model"] == CURRENT["model"]
        and r["frequency"] == freq
        and r["product"] == p,
        "SOURCE",
    )
    owners = {row["trading_day"]: row["contract"] for row in orig["payload"]["rank1"]}
    require(
        sorted(owners) == r["days"]
        and len(owners) == expected_days
        and r["prefix_bars"] >= r["bar_count"] // 2,
        "COVERAGE",
    )
    plans = {(k, c, tm): v for k, c, day, tm, *v in r["plans"] if owners[day] == c}
    require(
        len(plans)
        == len(r["plans"])
        == sum(r["stats"].get(f"{k}.signals", 0) for k in range(1, 10)),
        "PLANS",
    )
    if freq == "5m":
        require(all(DT(tm).minute % 5 == 0 for k, c, tm in plans), "OFF_GRID")
    return src, owners, plans


def load_account(
    path,
    source,
    owners,
    plans,
    *,
    versions=CURRENT,
    endpoints=None,
    window=("2025-12-03", "2026-12-02"),
):
    x = read(path)
    s = x["snapshot"]
    r = x["result"]
    uid = x["run_id"]
    data = source["data"]
    require(
        all(s[key] == v for key, v in versions.items())
        and uid == digest(s)
        and x["sha"] == digest(r)
        and path.name
        == f"{s['product']}-{s['formula']}-{s['slippage']}-{s['mode']}-{uid}.gz",
        "ACCOUNT_DRIFT",
    )
    require(
        s["source"] == source["sha"]
        and s["product"] == data["product"]
        and s["frequency"] == data["frequency"]
        and (s["start"], s["end"]) == window
        and D(s["capital"]) == CAPITAL
        and s["counts"] == data["stats"]
        and s["input_sha256"] == data["input_sha256"]
        and [v[:2] for v in s["native"]] == data["native"],
        "RUN_INPUT",
    )
    if endpoints is not None:
        for a in r.get("report", r)["attempts"]:
            require(
                a["role"] == "SESSION_CLOSE" or DT(a["signal_bar_end"]) in endpoints,
                "DECISION_OUTSIDE_SESSION_GRID",
            )
    if s["frequency"] == "5m":
        for a in r.get("report", r)["attempts"]:
            require(
                a["role"] == "SESSION_CLOSE" or DT(a["signal_bar_end"]).minute % 5 == 0,
                "DECISION_OFF_GRID",
            )
    with localcontext() as ctx:
        ctx.prec = 40
        meta, cycles, records = reconstruct(s, r, owners, plans)
    common = digest(
        {
            k: v
            for k, v in s.items()
            if k
            not in (
                "frequency",
                "source",
                "counts",
                "decision_policy",
                "mode",
                "runner",
                "period",
                "five_runner",
            )
        }
    )
    return dict(meta, 账户ID=uid, 回报数=len(records)), list(cycles.values()), common


def collect(partial):
    audit = []
    cycles = {}
    trades = []
    signals = []
    sources = []
    for p in SCOPE:
        pins = []
        hashes = {}
        for f in FREQ:
            if partial and not (HOME / f / "signals" / f"{p}.gz").exists():
                continue
            src, owners, plans = checks(p, f)
            d = src["data"]
            pins.append(d)
            sources.append(
                dict(
                    代码=p.upper(),
                    周期=f,
                    K线数量=d["bar_count"],
                    截断核对=d["prefix_bars"],
                    交易日=len(owners),
                    计划数=len(plans),
                    缺报单规则合约数=len(d["errors"]),
                    与上次行情摘要一致=d["prior_pins_match"],
                    行情摘要=digest(d["native"]),
                    输入摘要=src["sha"],
                )
            )
            if f == "5m":
                for k, c, day, at, side, branch, px, stop, target in d["plans"]:
                    signals.append(
                        dict(
                            代码=p.upper(),
                            策略=k,
                            交易日=day,
                            合约=c,
                            信号时刻=at,
                            方向=side,
                            分支=branch,
                            参考价=px,
                            保护位=stop,
                            第一目标=target,
                        )
                    )
            for t in (1, 2):
                for k, name in enumerate(NAMES, 1):
                    for mode in MODES:
                        tag = dict(
                            每边跳数=t,
                            周期=f,
                            组别=mode,
                            代码=p.upper(),
                            策略=k,
                            名称=name,
                        )
                        paths = list(
                            (HOME / f / "accounts").glob(f"{p}-{k}-{t}-{mode}-*.gz")
                        )
                        if d["errors"]:
                            require(
                                not paths
                                and set(d["errors"].values())
                                == {"PLUS_HISTORICAL_ORDER_RULES_UNVERIFIED"},
                                "TERMS",
                            )
                            meta = dict(状态="缺报单依据")
                        elif partial and not paths:
                            continue
                        else:
                            require(
                                len(paths) == 1, f"RUN_COUNT {p} {f} {mode} {k} {t}"
                            )
                            meta, entries, pin = load_account(
                                paths[0], src, owners, plans
                            )
                            require(
                                hashes.setdefault((k, t), pin) == pin,
                                "PRICE_OR_COST_DRIFT",
                            )
                            if "净额" in meta:
                                cycles[p, k, t, mode, f] = entries
                                trades.extend(dict(tag, **entry) for entry in entries)
                        audit.append(
                            dict(tag, 计划数=d["stats"].get(f"{k}.signals", 0), **meta)
                        )
        if len(pins) == 2:
            a, b = pins
            require(
                a["native"] == b["native"]
                and a["errors"] == b["errors"]
                and a["bar_count"] == 5 * b["bar_count"],
                "PERIOD_INPUT_DRIFT",
            )
        if partial:
            print(p, len(audit), len(trades))
    return audit, cycles, trades, signals, sources


def full(by_key, p, k, t, mode):
    return all("净额" in by_key[p, k, t, mode, f] for f in FREQ)


def compare(audit, cycles):
    by_key = {
        (r["代码"].lower(), r["策略"], r["每边跳数"], r["组别"], r["周期"]): r
        for r in audit
    }
    require(len(by_key) == len(audit) == 2952, "MATRIX")
    matrix = []
    summary = []
    comparisons = []
    for t in (1, 2):
        for mode in MODES:
            subset = []
            for k, name in enumerate(NAMES, 1):
                for p in SCOPE:
                    left, right = [by_key[p, k, t, mode, f] for f in FREQ]
                    z = dict(
                        每边跳数=t,
                        组别=mode,
                        代码=p.upper(),
                        策略=k,
                        名称=name,
                        一分钟状态=left["状态"],
                        五分钟状态=right["状态"],
                        一分钟信号=left["计划数"],
                        五分钟信号=right["计划数"],
                    )
                    if full(by_key, p, k, t, mode):
                        z.update(
                            一分钟净额=left["净额"],
                            五分钟净额=right["净额"],
                            净额差=right["净额"] - left["净额"],
                            一分钟轮数=left["轮数"],
                            五分钟轮数=right["轮数"],
                            一分钟日结回撤百分比=left["日结回撤百分比"],
                            五分钟日结回撤百分比=right["日结回撤百分比"],
                        )
                    subset.append(z)
            matrix.extend(subset)
            for k in range(10):
                part = [z for z in subset if not k or z["策略"] == k]
                matched = [z for z in part if "净额差" in z]
                traded = [z for z in matched if z["一分钟轮数"] or z["五分钟轮数"]]
                key = dict(
                    每边跳数=t, 组别=mode, 策略=k, 名称=NAMES[k - 1] if k else "全部"
                )
                paired = {}
                for f in FREQ:
                    rows = [
                        by_key[z["代码"].lower(), z["策略"], t, mode, f]
                        for z in matched
                    ]
                    result = stats(
                        entry
                        for z in matched
                        for entry in cycles[z["代码"].lower(), z["策略"], t, mode, f]
                    )
                    require(sum(r["净额"] for r in rows) == result["净额"], "NET")
                    paired[f] = result
                    summary.append(
                        dict(
                            key,
                            周期=f,
                            配对数=len(rows),
                            有交易=sum(bool(r["轮数"]) for r in rows),
                            盈利组合=sum(r["净额"] > 0 for r in rows),
                            亏损组合=sum(r["净额"] < 0 for r in rows),
                            **result,
                        )
                    )
                a, b = paired["1m"], paired["5m"]
                missing = sum(z["一分钟状态"] == "缺报单依据" for z in part)
                comparisons.append(
                    dict(
                        key,
                        完整配对=len(matched),
                        缺依据=missing,
                        中断排除=len(part) - len(matched) - missing,
                        至少一边成交=len(traded),
                        改善=sum(z["净额差"] > 0 for z in traded),
                        恶化=sum(z["净额差"] < 0 for z in traded),
                        持平=sum(z["净额差"] == 0 for z in traded),
                        一分钟轮数=a["轮数"],
                        五分钟轮数=b["轮数"],
                        一分钟净额=a["净额"],
                        五分钟净额=b["净额"],
                        净额差=b["净额"] - a["净额"],
                        一分钟利润因子=a["利润因子"],
                        五分钟利润因子=b["利润因子"],
                        一分钟胜率=a["胜率百分比"],
                        五分钟胜率=b["胜率百分比"],
                        一分钟每轮净额=a["每轮净额"],
                        五分钟每轮净额=b["每轮净额"],
                        手续费差=b["手续费"] - a["手续费"],
                    )
                )
    return matrix, summary, comparisons


def common_four(cycles):
    out = []
    for t in (1, 2):
        for k in range(10):
            valid = [
                (p, j)
                for p in SCOPE
                for j in range(1, 10)
                if (not k or j == k)
                and all((p, j, t, mode, f) in cycles for mode in MODES for f in FREQ)
            ]
            for mode in MODES:
                for f in FREQ:
                    info = stats(
                        entry for p, j in valid for entry in cycles[p, j, t, mode, f]
                    )
                    out.append(
                        dict(
                            每边跳数=t,
                            策略=k,
                            名称=NAMES[k - 1] if k else "全部",
                            四方共有=len(valid),
                            组别=mode,
                            周期=f,
                            **info,
                        )
                    )
    return out


def concentration(matrix, cycles):
    by_product = []
    monthly = []
    stress = []
    for mode in MODES:
        for t in (1, 2):
            matched = [
                z
                for z in matrix
                if z["每边跳数"] == t and z["组别"] == mode and "净额差" in z
            ]
            total = sum(z["五分钟净额"] for z in matched)
            for code in sorted({z["代码"] for z in matched}):
                cells = [z for z in matched if z["代码"] == code]
                net = sum(z["五分钟净额"] for z in cells)
                by_product.append(
                    dict(
                        组别=mode,
                        每边跳数=t,
                        代码=code,
                        完整策略数=len(cells),
                        一分钟净额=sum(z["一分钟净额"] for z in cells),
                        五分钟净额=net,
                        五分钟轮数=sum(z["五分钟轮数"] for z in cells),
                        去掉该品种后五分钟净额=total - net,
                    )
                )
            for f in FREQ:
                months = {}
                for cell in matched:
                    for trade in cycles[cell["代码"].lower(), cell["策略"], t, mode, f]:
                        months.setdefault(trade["交易日"][:7], []).append(trade)
                for month, entries in sorted(months.items()):
                    monthly.append(
                        dict(
                            组别=mode, 每边跳数=t, 周期=f, 月份=month, **stats(entries)
                        )
                    )
            valid = [
                (p, k)
                for p in SCOPE
                for k in range(1, 10)
                if all((p, k, sl, mode, f) in cycles for f in FREQ for sl in (1, 2))
            ]
            for f in FREQ:
                stress.append(
                    dict(
                        组别=mode,
                        每边跳数=t,
                        周期=f,
                        两档两周期共有=len(valid),
                        **stats(
                            entry
                            for p, k in valid
                            for entry in cycles[p, k, t, mode, f]
                        ),
                    )
                )
    return by_product, monthly, stress


def render(comparisons, matrix, four, files):
    from lxj_managed_report import fmt, table, delta
    from lxj_report import GUIDED_PRODUCTS

    page = [
        """<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>雷行健 · 1 分钟与 5 分钟</title>
<style>*{box-sizing:border-box}body{background:#f5f6f4;color:#193441;margin:0;font:15px/1.64 -apple-system,BlinkMacSystemFont,"PingFang SC",sans-serif}main{max-width:1370px;margin:auto;padding:32px 4%}
h1{font-size:clamp(27px,4vw,42px);margin:6px 0}h2{font-size:20px;margin:32px 0 6px}
nav{padding:10px 0;position:sticky;top:0;background:#f5f6f4;z-index:5}small,p,.eq{color:#5c7078}p{margin:6px 0 16px}
select{font:inherit;border:1px solid #afc1c7;color:#1e4653;background:white;border-radius:7px;padding:7px 12px}
a{color:#105f69;margin-right:14px;white-space:nowrap}.scroll,.grid div,details{background:white;border:1px solid #dce4e3;border-radius:10px}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(202px,1fr));gap:12px;margin:12px 0}
.grid div,details{padding:15px 18px}.grid strong{display:block;font-size:23px;font-variant-numeric:tabular-nums}
.scroll{overflow:auto;max-height:72vh}table{width:100%;border-collapse:collapse;font-variant-numeric:tabular-nums;white-space:nowrap}
th,td{text-align:right;border-bottom:1px solid #e7eeed;padding:10px 12px}th{position:sticky;top:0;z-index:2;font-size:13px;background:#e8f0ef}
td:first-child,th:first-child{position:sticky;left:0;text-align:left;background:white;z-index:1}th:first-child{z-index:3;background:#e8f0ef}
tr:hover td{background:#f5f9f9}.pos{color:#b03d28}.neg{color:#097352}.warn{color:#916229}td small{display:block;font-size:12px}
details{margin:20px 0}summary{cursor:pointer;font-weight:600}section[hidden]{display:none}
</style><main><small>归一量化　 /　历史对照　 /　2025.12.03 — 2026.12.02</small>
<h1>雷行健 · 从 1 分钟到 5 分钟</h1>
<p>每个品种与策略独立使用 100 万元，保留同一批实月数据、1 分钟撮合和 5 分钟背景。切换的是交易决策周期。下表净额均已扣费并计入不利滑点，单位为元。</p>
<nav><select id="mode" aria-label="持仓管理" onchange="show()"><option value="managed">分批管理</option><option value="control">一次退出</option></select>
<select id="tick" aria-label="不利滑点" onchange="show()"><option value="1">每边 1 跳</option><option value="2">每边 2 跳</option></select>　<a href="#rules">口径与数据</a></nav>"""
    ]
    for t in (1, 2):
        for mode in MODES:
            top, *items = [
                r for r in comparisons if r["组别"] == mode and r["每边跳数"] == t
            ]
            page.append(f"""<section id="{mode}{t}" {"" if t == 1 and mode == "managed" else "hidden"}>
            <p>369 对中有 {top["完整配对"]} 对完整，缺依据 {top["缺依据"]} 对，至少一边中断 {top["中断排除"]} 对。至少一个周期有成交的 {top["至少一边成交"]} 对中，{top["改善"]} 对改善，{top["恶化"]} 对恶化，{top["持平"]} 对持平。</p><div class="grid">""")
            for caption, v in [
                ("1 分钟净额", fmt(top["一分钟净额"], 2)),
                ("5 分钟净额", fmt(top["五分钟净额"], 2)),
                ("5 分钟减 1 分钟", delta(top["净额差"])),
                (
                    "完成交易轮数",
                    fmt(top["一分钟轮数"]) + " → " + fmt(top["五分钟轮数"]),
                ),
            ]:
                page.append(f"<div><small>{caption}</small><strong>{v}</strong></div>")
            page.append(
                f"""</div><p>5 分钟相对 1 分钟的手续费变化为 {delta(top["手续费差"])} 元，扣手续费前的盈亏变化为 {delta(top["净额差"] + top["手续费差"])} 元。两项均按各自真实模拟成交计算，保留滑点。独立净额合计不代表共享资金组合收益。</p><h2>九套策略的净盈亏</h2>"""
            )
            page.append(
                table(
                    [
                        "策略",
                        "配对",
                        "改善 / 恶化",
                        "1 分钟轮数",
                        "5 分钟轮数",
                        "1 分钟净额",
                        "5 分钟净额",
                        "净额变化",
                        "1 分钟利润因子",
                        "5 分钟利润因子",
                    ],
                    [
                        [
                            r["名称"],
                            r["完整配对"],
                            f"{r['改善']} / {r['恶化']}",
                            fmt(r["一分钟轮数"]),
                            fmt(r["五分钟轮数"]),
                            fmt(r["一分钟净额"], 2),
                            fmt(r["五分钟净额"], 2),
                            delta(r["净额差"]),
                            fmt(r["一分钟利润因子"], 3),
                            fmt(r["五分钟利润因子"], 3),
                        ]
                        for r in items + [top]
                    ],
                )
            )
            page.append(
                "<h2>交易质量</h2><p>初次建仓到最终空仓算一轮。利润因子为盈利轮次净额之和除以亏损轮次净额绝对值之和，分母为零时留空。</p>"
            )
            page.append(
                table(
                    [
                        "策略",
                        "1 分钟每轮净额",
                        "5 分钟每轮净额",
                        "1 分钟胜率 %",
                        "5 分钟胜率 %",
                        "手续费变化",
                    ],
                    [
                        [
                            r["名称"],
                            fmt(r["一分钟每轮净额"], 2),
                            fmt(r["五分钟每轮净额"], 2),
                            fmt(r["一分钟胜率"], 2),
                            fmt(r["五分钟胜率"], 2),
                            delta(r["手续费差"]),
                        ]
                        for r in items + [top]
                    ],
                )
            )
            page.append(
                "<h2>41 个品种 · 5 分钟净额</h2><p>上行是 5 分钟净额，下行是相对 1 分钟的变化。红色表示增加，绿色表示减少。悬停查看两个周期的净额和轮数。</p>"
            )
            rows = []
            for p in SCOPE:
                row = [GUIDED_PRODUCTS[p].label]
                for z in matrix:
                    if (z["组别"], z["每边跳数"], z["代码"]) != (mode, t, p.upper()):
                        continue
                    if "净额差" not in z:
                        row.append(
                            f"""<span class="warn" title="1 分钟 {z["一分钟状态"]}　5 分钟 {z["五分钟状态"]}">{"缺依据" if z["一分钟状态"] == "缺报单依据" else "中断"}</span>"""
                        )
                    elif z["一分钟轮数"] + z["五分钟轮数"] == 0:
                        row.append('<span class="eq">无成交</span>')
                    else:
                        value = fmt(z["五分钟净额"], 2) if z["五分钟轮数"] else "无成交"
                        row.append(
                            f"""<span title="1 分钟 {fmt(z["一分钟净额"], 2)} 元，{z["一分钟轮数"]} 轮　5 分钟 {fmt(z["五分钟净额"], 2)} 元，{z["五分钟轮数"]} 轮">{value}<small>{delta(z["净额差"])}</small></span>"""
                        )
                rows.append(row)
            page.append(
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
                    rows,
                )
            )
            page.append(
                "<h2>两个周期与两种退出都完成的组合</h2><p>下表限定四方共同样本，方便单独比较退出方式。与上方两两配对的样本可能不同。</p>"
            )
            page.append(
                table(
                    [
                        "周期",
                        "退出方式",
                        "四方配对",
                        "轮数",
                        "净额",
                        "每轮净额",
                        "利润因子",
                        "已付手续费",
                    ],
                    [
                        [
                            r["周期"],
                            "分批管理" if r["组别"] == "managed" else "一次退出",
                            r["四方共有"],
                            fmt(r["轮数"]),
                            fmt(r["净额"], 2),
                            fmt(r["每轮净额"], 2),
                            fmt(r["利润因子"], 3),
                            fmt(r["手续费"], 2),
                        ]
                        for r in four
                        if r["每边跳数"] == t and not r["策略"]
                    ],
                )
            )
            contrib = sorted(
                (
                    r
                    for r in files["品种贡献"]
                    if r["每边跳数"] == t and r["组别"] == mode
                ),
                key=lambda r: r["五分钟净额"],
                reverse=True,
            )
            months = [
                r
                for r in files["月度"]
                if r["组别"] == mode and r["每边跳数"] == t and r["周期"] == "5m"
            ]
            exclude_top = top["五分钟净额"] - sum(r["五分钟净额"] for r in contrib[:3])
            page.append(
                f"""<h2>5 分钟盈利集中度</h2><p>按品种合并本档所有配对策略。去掉贡献最高的三个品种，剩余净额为 {delta(exclude_top)} 元。在有成交的 {len(months)} 个自然月中，{sum(r["净额"] > 0 for r in months)} 个月盈利。首尾两个月为不完整月份。这里仅检验结果对个别品种的依赖，未据此筛选交易品种。</p>"""
            )
            page.append(
                table(
                    [
                        "品种",
                        "配对策略",
                        "1 分钟净额",
                        "5 分钟轮数",
                        "5 分钟净额",
                        "去掉该品种后 5 分钟净额",
                    ],
                    [
                        [
                            GUIDED_PRODUCTS[r["代码"].lower()].label,
                            r["完整策略数"],
                            fmt(r["一分钟净额"], 2),
                            r["五分钟轮数"],
                            fmt(r["五分钟净额"], 2),
                            fmt(r["去掉该品种后五分钟净额"], 2),
                        ]
                        for r in contrib
                    ],
                )
            )
            page.append(
                "<h2>相同账户集合下的滑点对照</h2><p>下表只取本退出方式中两个周期与两档滑点都完成的品种策略组合。即使使用相同集合，滑点变化仍可能导致无法成交和后续交易变化。</p>"
            )
            page.append(
                table(
                    ["周期", "每边跳数", "共有组合", "交易轮数", "利润因子", "净额"],
                    [
                        [
                            r["周期"],
                            r["每边跳数"],
                            r["两档两周期共有"],
                            fmt(r["轮数"]),
                            fmt(r["利润因子"], 3),
                            fmt(r["净额"], 2),
                        ]
                        for r in files["滑点共同样本"]
                        if r["组别"] == mode
                    ],
                )
            )
            page.append("</section>")
    page.append("""<details id="rules" open><summary>口径与数据</summary>
<p>5 分钟使用交易时段内连续的 5 根实月分钟聚合。开盘 15、30、90 分钟分别为 3、6、18 根。均线、成交量和分钟 ATR 按根数换算，日 ATR 不变。5 分钟决策在收盘后 2 秒可见，下一个可报单整分钟执行。开仓所在 K 线只以成交后的价格区间检查止盈止损。场末退出、已确认平仓重试仍按分钟。</p>
<p>决策数据与 1 分钟同批重算。单笔计划风险上限为账户资金的 1%，起始最多 10 手。手数、交易路径会随周期变化。统计包含两边均完整结算的账户，未对品种或策略筛优，未做样本外检验。两档滑点独立核算。</p>""")
    for name in files:
        page.append(f'<a href="{name}.csv">{name} CSV</a>')
    page.append(
        """</details></main><script>function show(){const id=document.getElementById('mode').value+document.getElementById('tick').value;document.querySelectorAll('section').forEach(s=>s.hidden=s.id!==id)}show()</script></html>"""
    )
    (REPORT / "雷行健五分钟对照.html").write_text("".join(page), encoding="utf-8")


def main():
    partial = "--partial" in sys.argv
    audit, cycles, trades, signals, sources = collect(partial)
    if partial:
        return
    matrix, summary, comparisons = compare(audit, cycles)
    four = common_four(cycles)
    products, months, stress = concentration(matrix, cycles)
    files = {
        "品种贡献": products,
        "月度": months,
        "滑点共同样本": stress,
        "周期对照": comparisons,
        "九策略统计": summary,
        "品种配对": matrix,
        "四组共同样本": four,
        "账户核对": audit,
        "完整账户交易轮次": trades,
        "五分钟计划": signals,
        "输入核对": sources,
    }
    REPORT.mkdir(exist_ok=True, parents=True)
    for name, items in files.items():
        write(REPORT / (name + ".csv"), items)
    render(comparisons, matrix, four, files)
    for z in comparisons:
        if not z["策略"]:
            print(z)
    print(len(audit), len(matrix), len(trades), len(signals))


if __name__ == "__main__":
    main()
