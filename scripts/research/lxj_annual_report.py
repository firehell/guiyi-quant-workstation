"""Reconcile the three yearly panels and compare only like-for-like completed accounts."""

from collections import Counter, defaultdict
from functools import partial
import json
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED

from lxj_annual_calendar import HOME, DAYS, window, load
from lxj_period_report import (
    VERSIONS,
    PERIODS,
    PRODUCTS,
    grid,
    pin,
    collect,
    attribution,
)
from lxj_five_report import checks, MODES
from lxj_managed_report import stats
from lxj_report import SCOPE, NAMES, DT, require, digest, write
from lxj_period import warmup

YEARS = tuple(DAYS)
REPORT = HOME / "report"
ALL = tuple((p, k) for p in SCOPE for k in range(1, 10))
SCENARIOS = tuple((t, m) for t in (1, 2) for m in MODES)
ANNUAL = dict(
    VERSIONS,
    period_runner=VERSIONS["runner"],
    # Annual runner at 477e6bd8a before adding repeated primary segments.
    runner="82b1fa67c6a4852dc48fbf39902cea3d77f239915d760e6d9725c2fb68861693",
)


def source(p, f, *, year):
    home = HOME / str(year)
    s = load(p, year)
    src, owners, plans = checks(p, f, home=home, base=home, expected_days=DAYS[year])
    r = src["data"]
    ends = grid(s["sessions"], owners, f)
    require(
        len(ends) == r["bar_count"] and all(DT(tm) in ends for k, c, tm in plans),
        "GRID",
    )
    cal = json.loads((home / "calendar" / f"{p}.json").read_bytes())
    require(
        cal["sha256"] == digest(cal["payload"]) == r["calendar"]
        and cal["payload"]["input_sha256"] == digest(s)
        and r["period"] == ANNUAL["period"],
        "CALENDAR_ID",
    )
    sessions = cal["payload"]["sessions"] | s["sessions"]
    for part, (contract, since, h, n) in zip(s["segments"], r["extended"], strict=True):
        days = [d for d in sessions if since <= d < part["start"]]
        require(
            since == warmup(sessions, part["start"], int(f[:-1]))
            and contract == part["contract"]
            and len(h) == 64
            and n == len(grid(sessions, days, f)) >= 200,
            "WARMUP",
        )
    versions = ANNUAL
    if (p, year) == ("si", 2025):
        versions = dict(
            ANNUAL,
            runner="f8b2500ab392520dd0af0d6a8a4928e8c4ae2084d0847019b0d4b4759cf5b67c",
            segment_keys=[[x["contract"], x["start"], x["end"]] for x in s["segments"]],
        )
    if (p, year) in {("jm", 2024), ("sa", 2024), ("cj", 2024)}:
        versions = dict(
            ANNUAL, runner=pin("lxj_annual_native"), capacity_proof="15m_count"
        )
    return home, src, owners, plans, ends, versions, window(year)


def panel(year):
    if year == 2026:
        audit, cycles, inputs = collect()
    else:
        missing = {
            p
            for p in SCOPE
            if not (HOME / str(year) / "selection" / f"{p}.json").exists()
        }
        require(missing == {"ps"}, "UNEXPECTED_SELECTION_GAP")
        audit, cycles, inputs = collect(
            [p for p in SCOPE if p not in missing],
            annual_reader=partial(source, year=year),
        )
        for p in missing:
            for f in PERIODS:
                inputs.append(dict(代码=p.upper(), 周期=f, 状态="主力映射不足全年"))
                for k, name in enumerate(NAMES, 1):
                    for t, m in SCENARIOS:
                        audit[p, k, t, m, f] = dict(
                            代码=p.upper(),
                            策略=k,
                            名称=name,
                            每边跳数=t,
                            组别=m,
                            周期=f,
                            计划数=None,
                            状态="主力映射不足全年",
                        )
    require(len(audit) == 7380 and len(inputs) == 205, "INCOMPLETE_PANEL")
    for p in SCOPE:
        require(
            len({x.get("行情摘要") for x in inputs if x["代码"] == p.upper()}) == 1,
            "MARKET_DRIFT",
        )
    return audit, cycles, inputs


def intersection(panels, years, scenarios, periods, pairs=ALL):
    return [
        (p, k)
        for p, k in pairs
        if all(
            (p, k, t, m, f) in panels[y][1]
            for y in years
            for t, m in scenarios
            for f in periods
        )
    ]


def totals(panels, years, t, m, f, pairs):
    entries = []
    amounts = Counter()
    active = set()
    signals = 0
    by_year = Counter()
    drawdowns = []
    for y in years:
        a, c, _ = panels[y]
        for p, k in pairs:
            key = p, k, t, m, f
            entries.extend(c[key])
            signals += a[key]["计划数"]
            amounts[p] += a[key]["净额"]
            by_year[y] += a[key]["净额"]
            drawdowns.append(a[key]["日结回撤百分比"])
            if c[key]:
                active.add(p)
    r = stats(entries)
    require(sum(amounts.values()) == r["净额"], "TOTAL_DRIFT")
    ranked = sorted(
        (p for p in amounts if amounts[p] > 0), key=lambda p: (-amounts[p], p)
    )
    return dict(
        配对数=len(pairs),
        计划数=signals,
        有成交品种=len(active),
        盈利品种=len(ranked),
        盈利年度=sum(x > 0 for x in by_year.values()),
        最差账户回撤百分比=max(drawdowns, default=None),
        **r,
        贡献前三=" ".join(p.upper() for p in ranked[:3]),
        最大贡献额=amounts[ranked[0]] if ranked else None,
        剔除首位净额=r["净额"] - sum(amounts[p] for p in ranked[:1]),
        剔除前三净额=r["净额"] - sum(amounts[p] for p in ranked[:3]),
        剔除黄金净额=r["净额"] - amounts["au"],
    )


def compare(panels):
    summary = []
    products = []
    global_pairs = intersection(panels, YEARS, SCENARIOS, PERIODS)
    for t, m in SCENARIOS:
        same = intersection(panels, YEARS, [(t, m)], PERIODS)
        for y in (*YEARS, 0):
            years = (y,) if y else YEARS
            within = intersection(panels, years, [(t, m)], PERIODS)
            for f in PERIODS:
                available = intersection(panels, years, [(t, m)], [f])
                scopes = [
                    ("三年五周期", same),
                    ("全部六十组", global_pairs),
                    ("单周期", available),
                ]
                if y:
                    scopes.append(("当年五周期", within))
                for label, pairs in scopes:
                    for i, name in enumerate(("全部", *NAMES)):
                        subset = [(p, k) for p, k in pairs if not i or k == i]
                        tag = dict(
                            样本=label,
                            年度=y or "三年合计",
                            组别=m,
                            每边跳数=t,
                            周期=f,
                            策略=i,
                            名称=name,
                        )
                        summary.append(
                            dict(tag, **totals(panels, years, t, m, f, subset))
                        )
                        for p in SCOPE:
                            keys = [key for key in subset if key[0] == p]
                            detail = (
                                totals(panels, years, t, m, f, keys)
                                if keys
                                else dict(配对数=0)
                            )
                            products.append(
                                dict(tag, 代码=p.upper(), 品种=PRODUCTS[p], **detail)
                            )
    return summary, products


def details(panels):
    audit = []
    inputs = []
    trades = []
    for y, (a, c, src) in panels.items():
        inputs.extend(dict(年度=y, **r) for r in src)
        pairs = {
            (t, m): set(intersection(panels, YEARS, [(t, m)], PERIODS))
            for t, m in SCENARIOS
        }
        for key, r in a.items():
            p, k, t, m, f = key
            paired = int((p, k) in pairs[t, m])
            audit.append(dict(年度=y, 三年五周期配对=paired, **r))
            for event in c.get(key, ()):
                trades.append(
                    dict(
                        年度=y,
                        代码=p.upper(),
                        策略=k,
                        每边跳数=t,
                        组别=m,
                        周期=f,
                        三年五周期配对=paired,
                        账户ID=r["账户ID"],
                        **event,
                    )
                )
    return audit, inputs, trades


def annual_effects(panels):
    """Use identical product/strategy pairs across years, exits, slippages and periods."""
    pairs = intersection(panels, YEARS, SCENARIOS, PERIODS)
    keys = [(p, k, t, m, f) for p, k in pairs for t, m in SCENARIOS for f in PERIODS]
    rows = []
    for y in (*YEARS, 0):
        years = (y,) if y else YEARS
        entries = {
            key: [entry for year in years for entry in panels[year][1][key]]
            for key in keys
        }
        for r in attribution(entries):
            require(r["共同账户数"] == len(pairs), "ATTRIBUTION_SAMPLE")
            rows.append(dict(年度=y or "三年合计", **r))
    return rows


def render(summary, products, audit, inputs, titles):
    metrics = [
        "净额",
        "轮数",
        "利润因子",
        "胜率百分比",
        "每轮净额",
        "计划数",
        "手续费",
        "盈利年度",
        "最差账户回撤百分比",
    ]

    def selected(row, extra):
        return {k: row.get(k) for k in metrics + extra}

    cells = {}
    for r in summary:
        key = "|".join(
            map(
                str,
                (r["样本"], r["年度"], r["组别"], r["每边跳数"], r["周期"], r["策略"]),
            )
        )
        require(key not in cells, "DUPLICATE_SUMMARY")
        cells[key] = selected(
            r,
            [
                "配对数",
                "有成交品种",
                "盈利品种",
                "贡献前三",
                "剔除首位净额",
                "剔除前三净额",
                "剔除黄金净额",
            ],
        )
    prod = defaultdict(lambda: defaultdict(dict))
    for r in products:
        key = f"{r['样本']}|{r['组别']}{r['每边跳数']}|{r['年度']}|{r['策略']}"
        name = r["代码"] + " " + r["品种"]
        require(r["周期"] not in prod[key][name], "DUPLICATE_PRODUCT")
        prod[key][name][r["周期"]] = [r["配对数"], *(r.get(k) for k in metrics)]
    cover = []
    for y in YEARS:
        v = [r for r in audit if r["年度"] == y]
        c = Counter(r["状态"] for r in v)
        cover.append(
            [
                y,
                DAYS[y],
                c["完整"],
                c["无成交"],
                sum("账户ID" in r and "净额" not in r for r in v),
                c["缺报单依据"],
                c["主力映射不足全年"],
                sum(r.get("计划数", 0) for r in inputs if r["年度"] == y),
            ]
        )
    obj = dict(
        names=["全部策略", *NAMES],
        metrics=metrics,
        summary=cells,
        products=prod,
        coverage=cover,
    )
    template = Path(__file__).with_name("lxj_annual.html").read_text()
    return template.replace(
        "__DATA__",
        json.dumps(obj, ensure_ascii=False, default=str, separators=(",", ":")).replace(
            "<", r"\u003c"
        ),
    ).replace("__LINKS__", "".join(f'<a href="{t}.csv">{t} CSV</a>' for t in titles))


def main():
    panels = {y: panel(y) for y in YEARS}
    summary, products = compare(panels)
    audit, inputs, trades = details(panels)
    require(
        len(summary) == 3000
        and len(products) == 123000
        and len(audit) == 22140
        and len(inputs) == 615,
        "DIMENSION",
    )
    require(
        len({r["账户ID"] for r in audit if "账户ID" in r})
        == sum("账户ID" in r for r in audit),
        "DUPLICATE_RUN",
    )
    REPORT.mkdir(exist_ok=True, parents=True)
    files = {
        "策略年度对照": summary,
        "逐品种年度对照": products,
        "年度账户核对": audit,
        "行情与计划覆盖": inputs,
        "完整账户交易轮次": trades,
        "滑点与退出差额": annual_effects(panels),
    }
    for title, rows in files.items():
        write(REPORT / (title + ".csv"), rows)
    name = "雷行健三年分年度对照"
    (REPORT / (name + ".html")).write_text(
        render(summary, products, audit, inputs, files), encoding="utf-8"
    )
    with ZipFile(HOME / (name + ".zip"), "w", ZIP_DEFLATED) as z:
        for item in [name + ".html", *[k + ".csv" for k in files]]:
            z.write(REPORT / item, item)
    for y in YEARS:
        print(y, Counter(r["状态"] for r in audit if r["年度"] == y))
    for r in summary:
        if (
            r["样本"] == "三年五周期"
            and r["组别"] == "managed"
            and r["每边跳数"] == 1
            and not r["策略"]
        ):
            print(
                *(
                    r[k]
                    for k in (
                        "周期",
                        "年度",
                        "配对数",
                        "轮数",
                        "利润因子",
                        "净额",
                        "剔除前三净额",
                    )
                )
            )


if __name__ == "__main__":
    main()
