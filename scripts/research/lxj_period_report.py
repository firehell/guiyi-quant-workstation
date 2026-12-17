"""Reconcile all five native runs before selecting a common comparison sample."""

from collections import Counter, defaultdict
from decimal import Decimal as D
from hashlib import sha256
from html import escape
import json
from pathlib import Path

from app.market_data.aggregation import SessionWindow, expected_intraday_ends
from lxj_five_report import checks, load_account, CURRENT, HOME as PRIOR, MODES, stats
from lxj_period import warmup
from lxj_report import ROOT, BASE, SCOPE, NAMES, DT, require, write, digest

HOME = ROOT / "output/lxj-periods/1y"
REPORT = HOME / "report"
PERIODS = ("1m", "5m", "15m", "30m", "60m")
STYLES = {"managed": "分批管理", "control": "一次退出"}
TERMS = "PLUS_HISTORICAL_ORDER_RULES_UNVERIFIED"


def pin(name):
    return sha256(Path(__file__).with_name(name + ".py").read_bytes()).hexdigest()


# Historical 1m / 5m runner and its parent modules at 4d342f607.
# Keep the exact identities even when the workstation changes account adapters.
BASELINE = dict(
    CURRENT,
    original="a94cb0106ebe622d5e32d98be7f89f65009771c5e6188b4ddc46067f1ee422b4",
    parent="e5d17180a17893c5cc5d997d3f4338456c6bbe77b5330334ee3c937a2fabb3d7",
    runner="d9b9455c876ca868ba6dd0221f8d4a7922e1e7384191871feccbd9f85746bb8a",
    rollover="9a892ca9bead7d04df1309f5689815b92567c6c50951c9e14db9da71a7143587",
)
VERSIONS = dict(
    BASELINE,
    runner=pin("lxj_period_native"),
    five_runner=BASELINE["runner"],
    period=pin("lxj_period"),
)


def grid(sessions, days, f):
    return set(
        expected_intraday_ends(
            tuple(
                SessionWindow(DT(a), DT(b))
                for d in sorted(days)
                for a, b in sessions[d]
            ),
            f,
        )
    )


def verify_source(p, f, selection, base):
    home = PRIOR if f in PERIODS[:2] else HOME
    source, owners, plans = checks(p, f, home=home)
    r = source["data"]
    for key in ("native", "errors", "days", "input_sha256"):
        require(base[key] == r[key], "SOURCE_DRIFT")
    endpoints = grid(selection["sessions"], owners, f)
    require(
        len(endpoints) == r["bar_count"]
        and all(DT(tm) in endpoints for k, c, tm in plans),
        "GRID",
    )
    if home == HOME:
        cal = json.loads((HOME / "calendar" / f"{p}.json").read_bytes())
        require(
            cal["sha"] == digest(cal["data"]) == r["calendar"]
            and cal["data"]["input_sha256"] == r["input_sha256"]
            and r["period"] == VERSIONS["period"],
            "CALENDAR_ID",
        )
        sessions = cal["data"]["sessions"] | selection["sessions"]
        for part, (contract, since, pin_id, n) in zip(
            selection["segments"], r["extended"], strict=True
        ):
            if contract == "EC2608" and f == "60m":
                from lxj_ec_warmup import daily_evidence

                daily_evidence(HOME.parent)
                require(
                    pin("lxj_ec_warmup")
                    == "7ff96bd7038db74e353413e68b1d382a694b3c80a6343a55734cb062b89ad78c"
                    and pin_id
                    == "f37cd4834fe396f110dcac97decd7cfed3fbae0cc718c53fb35ed6c135df9187",
                    "EC_WARMUP_ID",
                )
            days = [d for d in sessions if since <= d < part["start"]]
            require(
                since == warmup(sessions, part["start"], int(f[:-1]))
                and contract == part["contract"]
                and len(pin_id) == 64
                and n == len(grid(sessions, days, f)) >= 200,
                "WARMUP",
            )
    return home, source, owners, plans, endpoints


def collect(products=SCOPE, periods=PERIODS, *, annual_reader=None):
    audit = {}
    cycles = {}
    inputs = []
    for p in products:
        if annual_reader is None:
            selection = json.loads((BASE / "selection" / f"{p}.json").read_bytes())[
                "payload"
            ]
            base = checks(p, "5m")[0]["data"]
        costs = {}
        for f in periods:
            if annual_reader is None:
                home, src, owners, plans, ends = verify_source(p, f, selection, base)
                versions = BASELINE if home == PRIOR else VERSIONS
                dates = ("2025-12-03", "2026-12-02")
            else:
                home, src, owners, plans, ends, versions, dates = annual_reader(p, f)
            r = src["data"]
            inputs.append(
                dict(
                    代码=p.upper(),
                    周期=f,
                    交易日=len(owners),
                    实月数=len(r["native"]),
                    完成线=len(ends),
                    截断核验=r["prefix_bars"],
                    计划数=len(plans),
                    缺报单规则合约数=len(r["errors"]),
                    行情摘要=digest(r["native"]),
                    输入摘要=src["sha"],
                )
            )
            paths = defaultdict(list)
            for path in (home / f / "accounts").glob(f"{p}-*.gz"):
                _, k, t, mode, _ = path.name.split("-")
                paths[int(k), int(t), mode].append(path)
            require(
                sum(map(len, paths.values())) == (0 if r["errors"] else 36),
                f"ACCOUNT_COUNT {p} {f}",
            )
            for k, name in enumerate(NAMES, 1):
                for t in (1, 2):
                    for mode in MODES:
                        key = p, k, t, mode, f
                        tag = dict(
                            代码=p.upper(),
                            策略=k,
                            名称=name,
                            每边跳数=t,
                            组别=mode,
                            周期=f,
                            计划数=r["stats"].get(f"{k}.signals", 0),
                        )
                        if r["errors"]:
                            require(set(r["errors"].values()) == {TERMS}, "TERMS")
                            audit[key] = dict(tag, 状态="缺报单依据")
                            continue
                        (path,) = paths[k, t, mode]
                        meta, entries, stamp = load_account(
                            path,
                            src,
                            owners,
                            plans,
                            versions=dict(
                                versions,
                                formula=k,
                                mode=mode,
                                slippage=t,
                                decision_policy=f"lxj_{f}_size10_{mode}_v1",
                            ),
                            endpoints=ends,
                            window=dates,
                        )
                        require(
                            costs.setdefault((k, t), stamp) == stamp,
                            "COST_OR_MARKET_DRIFT",
                        )
                        if "净额" in meta:
                            cycles[key] = entries
                        audit[key] = dict(tag, **meta)
        print(p, len(audit), len(cycles), flush=True)
    return audit, cycles, inputs


def intersection(cycles, scenarios, products=SCOPE):
    return [
        (p, k)
        for p in products
        for k in range(1, 10)
        if all((p, k, t, mode, f) in cycles for t, mode, f in scenarios)
    ]


def summarize(audit, cycles):
    overview = []
    products = []
    monthly = []
    common = intersection(
        cycles, [(t, m, f) for t in (1, 2) for m in MODES for f in PERIODS]
    )
    for mode in STYLES:
        for t in (1, 2):
            same = intersection(cycles, [(t, mode, f) for f in PERIODS])
            for f in PERIODS:
                single = intersection(cycles, [(t, mode, f)])
                for label, sample in (
                    ("五周期", same),
                    ("二十组", common),
                    ("单周期", single),
                ):
                    for i, name in enumerate(("全部", *NAMES)):
                        cells = [
                            (p, k, t, mode, f) for p, k in sample if not i or i == k
                        ]
                        tag = dict(
                            样本=label, 组别=mode, 每边跳数=t, 周期=f, 策略=i, 名称=name
                        )
                        rows = [x for key in cells for x in cycles[key]]
                        total = stats(rows)
                        amounts = Counter()
                        rounds = Counter()
                        months = defaultdict(list)
                        for key in cells:
                            amounts[key[0]] += audit[key]["净额"]
                            rounds[key[0]] += len(cycles[key])
                        for x in rows:
                            months[x["交易日"][:7]].append(x)
                        ranked = sorted(
                            (p for p in amounts if amounts[p] > 0),
                            key=lambda p: -amounts[p],
                        )
                        require(sum(amounts.values()) == total["净额"], "SUM")
                        overview.append(
                            dict(
                                tag,
                                配对数=len(cells),
                                计划数=sum(audit[key]["计划数"] for key in cells),
                                有成交账户=sum(bool(cycles[key]) for key in cells),
                                有成交品种=sum(v > 0 for v in rounds.values()),
                                盈利品种=len(ranked),
                                盈利月份=sum(
                                    stats(v)["净额"] > 0 for v in months.values()
                                ),
                                成交月份=len(months),
                                **total,
                                最大贡献=ranked[0].upper() if ranked else "",
                                首位净额=amounts[ranked[0]] if ranked else None,
                                剔除首位净额=total["净额"]
                                - sum(amounts[p] for p in ranked[:1]),
                                前三贡献=" ".join(p.upper() for p in ranked[:3]),
                                剔除前三净额=total["净额"]
                                - sum(amounts[p] for p in ranked[:3]),
                                剔除黄金净额=total["净额"] - amounts["au"],
                            )
                        )
                        if label == "五周期":
                            for p in SCOPE:
                                keys = [key for key in cells if key[0] == p]
                                products.append(
                                    dict(
                                        tag,
                                        代码=p.upper(),
                                        配对数=len(keys),
                                        **(
                                            stats(
                                                x for key in keys for x in cycles[key]
                                            )
                                            if keys
                                            else {}
                                        ),
                                    )
                                )
                            for month, v in sorted(months.items()):
                                monthly.append(dict(tag, 交易月=month, **stats(v)))
    return overview, products, monthly


def attribution(cycles):
    """Compare costs and exits in the same accounts. Hold entry identity and size fixed."""
    common = intersection(
        cycles, [(t, m, f) for t in (1, 2) for m in MODES for f in PERIODS]
    )
    rows = []

    def matched(f, t, m, keep_price):
        out = {}
        for p, k in common:
            for x in cycles[p, k, t, m, f]:
                key = (
                    p,
                    k,
                    x["合约"],
                    x["初始信号"],
                    x["方向"],
                    x["入场时刻"],
                    x["起始手数"],
                    x["入场价"] if keep_price else None,
                )
                require(key not in out, "DUPLICATE_ROUND")
                out[key] = x["净额"]
        return out

    for f in PERIODS:
        for title, a, b in [
            ("分批 1→2 跳", (1, "managed"), (2, "managed")),
            ("一次 1→2 跳", (1, "control"), (2, "control")),
            ("1 跳 一次→分批", (1, "control"), (1, "managed")),
            ("2 跳 一次→分批", (2, "control"), (2, "managed")),
        ]:
            left, right = [matched(f, t, m, a[0] == b[0]) for t, m in (a, b)]
            both = left.keys() & right.keys()
            first = left.keys() - both
            second = right.keys() - both
            same = sum((right[key] - left[key] for key in both), D(0))
            only_left = sum((left[key] for key in first), D(0))
            only_right = sum((right[key] for key in second), D(0))
            total = sum(right.values(), D(0)) - sum(left.values(), D(0))
            require(same + only_right - only_left == total, "ATTRIBUTION")
            rows.append(
                dict(
                    周期=f,
                    对照=title,
                    共同账户数=len(common),
                    匹配轮数=len(both),
                    匹配净额差=same,
                    前组未匹配轮数=len(first),
                    前组未匹配净额=only_left,
                    后组未匹配轮数=len(second),
                    后组未匹配净额=only_right,
                    未匹配净额差=only_right - only_left,
                    总净额差=total,
                )
            )
    return rows


def fmt(x):
    if x is None:
        return "—"
    if isinstance(x, D):
        return f"{x:,.2f}"
    return escape(str(x))


def table(columns, rows):
    head = "".join(f"<th>{escape(label)}</th>" for label in columns)
    body = []
    for row in rows:
        values = []
        for key in columns.values():
            x = row.get(key)
            color = ""
            if isinstance(x, D) and "净额" in key and x:
                color = "pos" if x > 0 else "neg"
            values.append(f'<td class="{color}">{fmt(x)}</td>')
        body.append("<tr>" + "".join(values) + "</tr>")
    return f'<div class="scroll"><table><thead><tr>{head}</tr></thead><tbody>{"".join(body)}</tbody></table></div>'


PRODUCTS = dict(
    zip(
        "a ag al ao ap au c cf cj cu eb ec eg fg fu i j jd jm lc lh m ma ni oi p pk pp ps rb ru sa sc sh si sm sr ta ur v zn".split(),
        "豆一 白银 沪铝 氧化铝 苹果 黄金 玉米 棉花 红枣 沪铜 苯乙烯 集运欧线 乙二醇 玻璃 燃料油 铁矿石 焦炭 鸡蛋 焦煤 碳酸锂 生猪 豆粕 甲醇 沪镍 菜油 棕榈油 花生 聚丙烯 多晶硅 螺纹钢 橡胶 纯碱 原油 烧碱 工业硅 锰硅 白糖 PTA 尿素 PVC 沪锌".split(),
        strict=True,
    )
)


def matrix_html(products, audit):
    require(set(PRODUCTS) == set(SCOPE), "PRODUCT_LABELS")
    # All economics come from the paired rows. Keep the full signal universe visible separately.
    plans = Counter()
    missing = set()
    for (p, k, t, m, f), r in audit.items():
        if t == 1 and m == "managed":
            plans[p, k, f] = r["计划数"]
            plans[p, 0, f] += r["计划数"]
            if r["状态"] == "缺报单依据":
                missing.add(p)
    values = {
        m + str(t): [defaultdict(list) for _ in range(10)]
        for m in MODES
        for t in (1, 2)
    }
    for r in products:
        p, k, f = r["代码"].lower(), r["策略"], r["周期"]
        dest = values[r["组别"] + str(r["每边跳数"])][k][r["代码"]]
        require(PERIODS[len(dest)] == f, "COLUMN_ORDER")
        dest.append(
            [
                r.get(key)
                for key in (
                    "净额",
                    "轮数",
                    "胜率百分比",
                    "利润因子",
                    "每轮净额",
                    "手续费",
                    "盈利轮数",
                )
            ]
            + [plans[p, k, f], r["配对数"], "缺依据" if p in missing else "未配对"]
        )
    obj = dict(
        periods=PERIODS,
        strategies=["全部策略", *NAMES],
        products={k.upper(): v for k, v in PRODUCTS.items()},
        metrics=[
            "净额（元）",
            "成交轮数",
            "胜率（%）",
            "利润因子",
            "每轮净额（元）",
            "手续费（元）",
            "盈利轮数",
            "原始信号数（含未配对）",
        ],
        values=values,
    )
    template = Path(__file__).with_name("lxj_period_matrix.html").read_text()
    return template.replace(
        "__LXJ_DATA__",
        json.dumps(obj, default=str, ensure_ascii=False, separators=(",", ":")).replace(
            "<", r"\u003c"
        ),
    )


def render(overview, products, audit, effects=()):
    index = {
        (r["样本"], r["组别"], r["每边跳数"], r["周期"], r["策略"]): r for r in overview
    }

    def series(k=0, mode="managed", tick=1, sample="五周期"):
        return [index[sample, mode, tick, f, k] for f in PERIODS]

    def pivot(rows, key):
        out = {}
        for r in rows:
            data = out.setdefault(r[key], {key: r[key]})
            data[r["周期"]] = r.get("净额")
            data[r["周期"] + "轮"] = (
                f"{r['计划数']} / {r['轮数']}" if "计划数" in r else None
            )
        return list(out.values())

    summary = {
        "周期": "周期",
        "账户": "配对数",
        "有成交": "有成交账户",
        "轮数": "轮数",
        "胜率 %": "胜率百分比",
        "利润因子": "利润因子",
        "每轮净额": "每轮净额",
        "手续费": "手续费",
        "净额": "净额",
    }
    matrix = {"策略": "名称", **{f: f for f in PERIODS}}
    styles = """body{background:#f6f8fa;color:#122943;font:15px/1.7 system-ui;margin:0 auto;padding:3vw;max-width:1150px}h1{font-size:30px}h2{margin:36px 0 8px;font-size:21px}h3{margin:16px 0 6px}p{max-width:86ch}small,a{color:#24617b}.scroll{overflow-x:auto}table{border-collapse:collapse;width:100%;background:white;white-space:nowrap;font-variant-numeric:tabular-nums}td,th{padding:8px 12px;text-align:right;border-bottom:1px solid #e0e8ef}th{color:#fff;background:#163c52;font-weight:500}td:first-child,th:first-child{text-align:left}.pos{color:#036653}.neg{color:#b13929}summary{cursor:pointer;padding:10px 0;font-weight:600}a{display:inline-block;margin-right:16px}section{background:white;padding:12px 20px;border-left:5px solid #1c8688}"""
    missing = sorted({r["代码"] for r in audit.values() if r["状态"] == "缺报单依据"})
    failures = Counter(
        r["状态"]
        for r in audit.values()
        if "净额" not in r and r["状态"] != "缺报单依据"
    )
    doc = [
        '<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>雷行健九策略 · 五周期对照</title>',
        f"<style>{styles}</style><body><small>归一量化　/　回测中心　/　国内商品期货　　2025-12-03 至 2026-12-02</small><h1>雷行健九策略 · 五周期对照</h1>",
        f"<section><b>41 个品种　·　242 个交易日　·　五种决策周期　·　实月合约逐分钟撮合</b><p>每个品种和策略在每种情景各用独立 100 万元账户。净额单位为元，已计手续费及双边不利滑点。各账户相加仅供归因，无法代表单一组合的收益。全段为历史研究，未经样本外验证。</p><p>缺历史报单依据的品种为 {'、'.join(missing)}。五个周期共读回 {sum('账户ID' in r for r in audit.values()):,} 个账户，其中 {sum(failures.values())} 个中断。未成交的完整账户保留为零，缺依据和中断不计入配对。</p></section>",
        '<a href="#matrix">查看 41 品种交叉表 ↓</a>',
        "<h2>分批管理 · 单边 1 跳</h2><p>每行使用相同的品种与策略交集。轮数从初次建仓算到完全平仓，胜率与利润因子按扣费后整轮盈亏计算。</p>",
        table(summary, series()),
        "<h2>利润来自多少品种</h2><p>按品种汇总各策略，再分别扣除当期贡献最高的盈利品种。剔除仅用于衡量集中度，没有据此重新选品种或回测。</p>",
        table(
            {
                "周期": "周期",
                "成交品种": "有成交品种",
                "盈利品种": "盈利品种",
                "贡献前三": "前三贡献",
                "首位净额": "首位净额",
                "剔除首位": "剔除首位净额",
                "剔除前三": "剔除前三净额",
                "剔除黄金": "剔除黄金净额",
            },
            series(),
        ),
        "<h2>九套策略的净额与成交轮数</h2><h3>净额（元）</h3>",
        table(matrix, pivot([r for k in range(1, 10) for r in series(k)], "名称")),
        "<h3>配对账户的计划数 / 成交轮数</h3><p>同一时刻可能已有持仓，或受到收市、停手、报单和撮合条件限制。计划数不等于下单数。</p>",
        table(
            {"策略": "名称", **{f: f + "轮" for f in PERIODS}},
            pivot([r for k in range(1, 10) for r in series(k)], "名称"),
        ),
        "<p>均线、形态与成交量仍按根数计算。开盘陷阱需要 30 分钟内完成三个观察步骤，ABC 至少需要四根且限于开盘 90 分钟，矩形和三角形需要同一场内至少 21 根。长周期可能无法触发。轮数为零时，不能据此判断策略优劣。</p>",
        "<h2>退出方式与滑点</h2><p>以下四表进一步取全部 20 种情景都完整的品种与策略交集。滑点按单边计，切换滑点会影响仓位和后续交易机会。</p>",
    ]
    for mode, title in STYLES.items():
        for t in (1, 2):
            doc.extend(
                [
                    f"<h3>{title} · 单边 {t} 跳</h3>",
                    table(summary, series(0, mode, t, "二十组")),
                ]
            )
    if effects:
        doc.extend(
            [
                "<h3>同一批账户的差异从何而来</h3><p>差额均为后组减前组。按品种、策略、实月、信号、方向、入场时间和初始手数匹配。比较退出方式还要求入场价相同。匹配部分仍包含退出时机的变化。未匹配包含没有成交、入场手数不同或后续机会变化。</p>",
                table(
                    {
                        "周期": "周期",
                        "对照": "对照",
                        "匹配轮数": "匹配轮数",
                        "匹配净额差": "匹配净额差",
                        "未匹配净额差": "未匹配净额差",
                        "总净额差": "总净额差",
                    },
                    effects,
                ),
            ]
        )
    doc.append(matrix_html(products, audit))
    doc.append("<h2>复核明细</h2>")
    for title in (
        "周期与策略",
        "品种贡献",
        "月度",
        "账户核对",
        "输入核对",
        "完整账户交易轮次",
        "滑点与退出差额",
    ):
        doc.append(f'<a href="{title}.csv">{title} CSV</a>')
    doc.append("</body></html>")
    return "".join(doc)


def main():
    audit, cycles, inputs = collect()
    require(len(audit) == 7380 and len(inputs) == 205, "MATRIX")
    overview, products, monthly = summarize(audit, cycles)
    effects = attribution(cycles)
    REPORT.mkdir(exist_ok=True, parents=True)
    trades = []
    for key, row in audit.items():
        p, k, t, mode, f = key
        row["五周期配对"] = int(all((p, k, t, mode, w) in cycles for w in PERIODS))
        for item in cycles.get(key, ()):
            trades.append(
                dict(
                    代码=p.upper(),
                    策略=k,
                    每边跳数=t,
                    组别=mode,
                    周期=f,
                    账户ID=row["账户ID"],
                    **item,
                )
            )
    for title, rows in (
        ("周期与策略", overview),
        ("品种贡献", products),
        ("月度", monthly),
        ("滑点与退出差额", effects),
        ("账户核对", list(audit.values())),
        ("输入核对", inputs),
        ("完整账户交易轮次", trades),
    ):
        write(REPORT / (title + ".csv"), rows)
    (REPORT / "雷行健五周期对照.html").write_text(
        render(overview, products, audit, effects), encoding="utf-8"
    )
    print(Counter(r["状态"] for r in audit.values()))
    for r in overview:
        if r["样本"] == "五周期" and r["策略"] == 0:
            print(
                *(
                    r[k]
                    for k in (
                        "组别",
                        "每边跳数",
                        "周期",
                        "配对数",
                        "轮数",
                        "净额",
                        "利润因子",
                        "剔除前三净额",
                    )
                )
            )


if __name__ == "__main__":
    main()
