"""Retrospective price diagnostics. This module has no order or return simulator."""

from collections import Counter, defaultdict
import csv
from decimal import Decimal as D
from hashlib import sha256
import json
from pathlib import Path
from statistics import median
from zipfile import ZipFile, ZIP_DEFLATED

from lxj_stop_paths import OUT, H, DT, key, check, stops, HOME
from lxj_model import NAMES
from lxj_report import write, ratio

REPORT = OUT / "report"
WINDOWS = (*H, "场末")
SAMPLES = (
    "全部止损",
    "净亏损",
    "可判别",
    "净亏损且满60分钟",
    "可判别且满60分钟",
    "全部且满60分钟",
)
DIMS = (
    "年度",
    "周期",
    "策略名",
    "方向",
    "代码",
    "形态",
    "时段",
    "环境",
    "持仓时长",
    "开仓状态",
    "入场后盈亏比",
    "平仓位置",
    "盈亏",
    "原目标状态",
)
HITS = ("触入场", "触目标", "顺向一R", "逆向一R", "收复入场")


def load(path):
    with path.open(encoding="utf-8-sig") as f:
        yield from csv.DictReader(f)


def move(side, price, anchor, tick):
    return side * (price - anchor) / tick


def order(first, second):
    return (
        "未触及"
        if not first and not second
        else "逆向先到"
        if not first
        else "顺向先到"
        if not second or first < second
        else "同分钟"
        if first == second
        else "逆向先到"
    )


def describe(r):
    s = 1 if r["方向"] == "多" else -1
    entry, ref, stop, target, base, tick = [
        D(r[k])
        for k in (
            "入场价",
            "信号价",
            "初始止损",
            "第一目标",
            "平仓分钟开盘",
            "最小变动",
        )
    ]
    check(
        D(r["平仓参考价"]) == base
        and DT(r["首次碰止损分钟末"]) <= DT(r["止损决策线末"]) < DT(r["终结时刻"]),
        "PRICE_CLOCK",
    )
    r["净额"] = D(r["净额"])
    r["盈亏"] = "净亏损" if r["净额"] < 0 else "净盈利" if r["净额"] > 0 else "持平"
    r["策略名"] = NAMES[int(r["策略"]) - 1]
    r["入场前触界"] = (
        "是" if int(r["开仓前已触止损"]) or int(r["开仓前已触目标"]) else "否"
    )
    if (entry - stop) * s <= 0:
        state = "成交已到止损或更差"
    elif (target - entry) * s <= 0:
        state = "成交已到目标或更远"
    elif (D(r["首笔参考开盘"]) - stop) * s <= 0:
        state = "开盘已碰止损但成交在内"
    elif r["入场前触界"] == "是":
        state = "等候成交时曾触界"
    else:
        state = "未见入场前越界"
    r["开仓状态"] = state
    prior = s * (D(r["最高" if s == 1 else "最低"]) - target) >= 0
    r["原目标状态"] = "持仓期间曾到目标" if prior else "持仓期间未到目标"
    r["平仓位置"] = (
        "已在目标或更好"
        if s * (base - target) >= 0
        else "已在入场或更好"
        if s * (base - entry) >= 0
        else "不及入场"
    )
    r["可判别"] = int(
        state == "未见入场前越界"
        and not prior
        and r["平仓位置"] == "不及入场"
        and r["净额"] < 0
    )
    r["原风险跳"] = abs(ref - stop) / tick
    n = int(r["持有分钟"])
    r["持仓时长"] = (
        "1至5分钟"
        if n <= 5
        else "6至15分钟"
        if n <= 15
        else "16至30分钟"
        if n <= 30
        else "超过30分钟"
    )
    r["剩余分钟"] = int(r["剩余分钟"])
    for k in HITS:
        r[k] = int(r[k]) if r[k] else None
        check(not r[k] or 1 <= r[k] <= r["剩余分钟"], "HIT_CLOCK")
    for h in WINDOWS:
        val = r["场末收盘" if h == "场末" else f"收盘{h}"]
        check(bool(val) == (h == "场末" or r["剩余分钟"] >= h), "HORIZON")
        r[f"{h}相对平仓开盘跳"] = move(s, D(val), base, tick) if val else None
        r[f"{h}相对入场跳"] = move(s, D(val), entry, tick) if val else None
    r["相对目标门槛跳"] = move(s, target, base, tick)
    r["相对信号门槛跳"] = move(s, ref, base, tick)
    r["相对止损门槛跳"] = move(s, stop, base, tick)
    r["平仓开盘与止损"] = (
        "比止损位更差"
        if r["相对止损门槛跳"] > 0
        else "比止损位更好"
        if r["相对止损门槛跳"] < 0
        else "等于止损位"
    )
    r["场末路径"] = route(r["触入场"], r["触目标"], r["逆向一R"])
    r["对称一R首触"] = order(r["顺向一R"], r["逆向一R"])
    return r


def route(entry, target, adverse):
    if not target:
        return "仅触入场未到目标" if entry else "未触入场与目标"
    if not adverse or target < adverse:
        return "目标先于额外逆行一R"
    if adverse == target:
        return "目标与逆行一R同分钟"
    return "先逆行一R后到目标"


def collect():
    original = stops()
    path = OUT / "fills.csv"
    check(
        sha256(path.read_bytes()).hexdigest()
        == "fe736dcde6b84411848b160b3bf9f9266ad9f519b86ed53fbf2c50a762bf5b11",
        "FILL_HASH",
    )
    fills = {key(r): r for r in load(path)}
    paths = {}
    digest = sha256()
    for y, p in sorted({(r["年度"], r["代码"].lower()) for r in original}):
        part = OUT / "paths" / f"{y}-{p}.csv"
        digest.update(sha256(part.read_bytes()).digest())
        for r in load(part):
            check(key(r) not in paths, "DUPLICATE")
            paths[key(r)] = r
    check(
        digest.hexdigest()
        == "a9367d409b548cfead9b1a316cee56a5b03bd12003641813e6345354a3c088cf",
        "PATH_HASH",
    )
    data = [describe(r | fills.pop(key(r)) | paths.pop(key(r))) for r in original]
    check(
        not fills
        and not paths
        and sum(r["净额"] < 0 for r in data) == 41958
        and sum(min(D(0), r["净额"]) for r in data) == D("-72714916.02725"),
        "PREVIOUS",
    )
    return data


def samples(r):
    yield "全部止损"
    full = r["剩余分钟"] >= 60
    if full:
        yield "全部且满60分钟"
    if r["净额"] < 0:
        yield "净亏损"
        if full:
            yield "净亏损且满60分钟"
    if r["可判别"]:
        yield "可判别"
        if full:
            yield "可判别且满60分钟"


def metrics(r, h):
    delta = r[f"{h}相对平仓开盘跳"]
    if delta is None:
        return None
    limit = r["剩余分钟"] if h == "场末" else h
    entry, target, up, down, recovered = [
        r[k] if r[k] and r[k] <= limit else None for k in HITS
    ]
    touch = order(up, down)
    back = r[f"{h}相对入场跳"] >= 0
    at_goal = delta >= r["相对目标门槛跳"]
    check(not back or recovered, "CLOSE_ENTRY")
    check(not at_goal or target, "CLOSE_GOAL")
    return (
        delta,
        delta > 0,
        delta < 0,
        delta == 0,
        delta > -1,
        back,
        at_goal,
        delta >= r["相对信号门槛跳"],
        delta >= r["相对止损门槛跳"],
        bool(entry),
        bool(recovered),
        bool(target),
        bool(down),
        bool(target and (not down or target < down)),
        bool(target and down and target > down),
        bool(target and target == down),
        touch == "顺向先到",
        touch == "逆向先到",
        touch == "同分钟",
        touch == "未触及",
        bool(entry and not back),
        bool(target and not at_goal),
        bool(entry and (not down or entry < down)),
        bool(entry and down and entry > down),
        bool(entry and entry == down),
        bool(entry and not down),
    )


LABELS = (
    "顺向",
    "逆向",
    "持平",
    "优于平仓成交",
    "期末收复入场",
    "期末达到目标",
    "期末收复信号",
    "期末收复止损",
    "曾触入场",
    "曾收复入场",
    "曾触目标",
    "曾逆行一R",
    "先到目标",
    "先逆行后到目标",
    "目标逆行同分钟",
    "对称顺向先到",
    "对称逆向先到",
    "对称同分钟",
    "对称均未到",
    "触入场后期末失守",
    "触目标后期末失守",
    "先触入场",
    "先逆行后触入场",
    "入场逆行同分钟",
    "触入场且未逆行一R",
)


def summarize(data):
    partitions = defaultdict(list)
    for i, r in enumerate(data):
        for sample in samples(r):
            partitions[sample, "全部", "全部"].append(i)
            if "满60分钟" not in sample:
                for dim in DIMS:
                    partitions[sample, dim, r[dim]].append(i)
                partitions[sample, "策略与周期", r["策略名"] + " " + r["周期"]].append(
                    i
                )
                partitions[sample, "年度与周期", r["年度"] + " " + r["周期"]].append(i)
    summary = []
    for h in WINDOWS:
        measurements = [metrics(r, h) for r in data]
        for (sample, dim, name), inds in partitions.items():
            values = [measurements[i] for i in inds if measurements[i] is not None]
            n = len(values)
            result = dict(
                样本=sample,
                维度=dim,
                分组=name,
                观察=h,
                样本轮数=len(inds),
                可观察=n,
                不足时长=len(inds) - n,
            )
            deltas = [v[0] for v in values]
            result.update(
                平均顺向跳=ratio(sum(deltas), n),
                中位顺向跳=median(deltas) if n else None,
            )
            for j, k in enumerate(LABELS, 1):
                count = sum(v[j] for v in values)
                result[k] = count
                result[k + "率"] = ratio(count, n, 100)
            check(
                result["顺向"] + result["逆向"] + result["持平"] == n
                and result["曾触目标"]
                == result["先到目标"]
                + result["先逆行后到目标"]
                + result["目标逆行同分钟"]
                and sum(result[k] for k in LABELS[15:19]) == n
                and result["曾触入场"]
                == result["先触入场"]
                + result["先逆行后触入场"]
                + result["入场逆行同分钟"],
                "SPLIT",
            )
            summary.append(result)
    return summary


def breakdown(data):
    counts = defaultdict(Counter)
    for r in data:
        for sample in samples(r):
            for dim in (
                "场末路径",
                "开仓状态",
                "平仓位置",
                "原目标状态",
                "入场前触界",
                "持仓时长",
                "盈亏",
                "亏损分解",
                "对称一R首触",
                "平仓开盘与止损",
                "触止损至平仓分钟",
            ):
                a = counts[sample, dim, r[dim]]
                a["轮数"] += 1
                a["原净额"] += r["净额"]
                a["原亏损额"] -= min(D(0), r["净额"])
    return [dict(样本=k, 维度=d, 分组=n, **v) for (k, d, n), v in counts.items()]


def render(summary, parts):
    columns = [
        "分组",
        "观察",
        "样本轮数",
        "可观察",
        "顺向率",
        "逆向率",
        "持平率",
        "曾触入场率",
        "期末收复入场率",
        "曾触目标率",
        "先到目标率",
        "期末达到目标率",
        "对称顺向先到率",
        "对称逆向先到率",
        "平均顺向跳",
        "中位顺向跳",
        "曾逆行一R率",
        "曾收复入场率",
        "期末收复信号率",
        "期末收复止损率",
        "优于平仓成交率",
        "先触入场率",
        "先逆行后触入场率",
        "入场逆行同分钟率",
    ]
    obj = dict(samples=SAMPLES, fields=columns, parts=parts, groups=defaultdict(list))
    for r in summary:
        obj["groups"][r["样本"] + "|" + r["维度"]].append([r[k] for k in columns])
    return (
        Path(__file__)
        .with_name("lxj_stop.html")
        .read_text()
        .replace(
            "__DATA__",
            json.dumps(
                obj, ensure_ascii=False, default=str, separators=(",", ":")
            ).replace("<", r"\u003c"),
        )
    )


def entry_context(data):
    # Retain every entry, including those that never produced an initial stop.
    stop_keys = {key(r) for r in data}
    counts = defaultdict(Counter)
    for r in load(HOME / "loss/report/逐轮归因.csv"):
        direction = 1 if r["方向"] == "多" else -1
        stop = D(r["初始止损"])
        at_open = direction * (D(r["首笔参考开盘"]) - stop)
        risk = direction * (D(r["信号价"]) - stop) / D(r["最小变动"])
        hit = r["最终原因"] == "STOP"
        check(hit == (key(r) in stop_keys) and risk > 0, "ENTRY_LINK")
        for k, v in (
            ("全部", "全部"),
            ("入场参考开盘", "已到止损或更差" if at_open <= 0 else "未到止损"),
            ("初始风险与往返滑点", "不超过2跳" if risk <= 2 else "大于2跳"),
            ("入场后盈亏比", r["入场后盈亏比"]),
            ("周期", r["周期"]),
            ("策略", NAMES[int(r["策略"]) - 1]),
        ):
            a = counts[k, v]
            a["全部入场"] += 1
            a["初始止损"] += hit
            a["止损净亏轮"] += hit and D(r["净额"]) < 0
            a["止损亏损额"] += -min(D(0), D(r["净额"])) if hit else D(0)
            for n in (5, 15, 30):
                if r[f"方向{n}跳"]:
                    delta = D(r[f"方向{n}跳"])
                    a[f"{n}分钟可观察"] += 1
                    a[f"{n}分钟顺向"] += delta > 0
                    a[f"{n}分钟逆向"] += delta < 0
                    a[f"{n}分钟总跳"] += delta
    check(
        counts["全部", "全部"]["全部入场"] == 66964
        and counts["全部", "全部"]["初始止损"] == len(data),
        "CONTEXT",
    )
    rows = []
    for (k, v), a in counts.items():
        row = dict(
            维度=k,
            分组=v,
            全部入场=a["全部入场"],
            初始止损=a["初始止损"],
            止损占比=ratio(a["初始止损"], a["全部入场"], 100),
            止损净亏轮=a["止损净亏轮"],
            止损亏损额=a["止损亏损额"],
        )
        for n in (5, 15, 30):
            base = a[f"{n}分钟可观察"]
            row[f"{n}分钟可观察"] = base
            for label in ("顺向", "逆向"):
                row[f"{n}分钟{label}率"] = ratio(a[f"{n}分钟{label}"], base, 100)
            row[f"{n}分钟平均跳"] = ratio(a[f"{n}分钟总跳"], base)
        rows.append(row)
    return rows


def main():
    data = collect()
    print("Verified", len(data), sum(r["可判别"] for r in data))
    summary = summarize(data)
    parts = breakdown(data)
    REPORT.mkdir(exist_ok=True, parents=True)
    name = "雷行健初始止损后走势"
    files = {
        "逐轮止损路径": data,
        "五窗口对照": summary,
        "场末路径分解": parts,
        "全体入场对照": entry_context(data),
    }
    for title, values in files.items():
        write(REPORT / (title + ".csv"), values)
    (REPORT / (name + ".html")).write_text(render(summary, parts), encoding="utf-8")
    with ZipFile(OUT / (name + ".zip"), "w", ZIP_DEFLATED) as z:
        for file in [name + ".html", *[title + ".csv" for title in files]]:
            z.write(REPORT / file, file)
    print("Ready", len(summary), len(parts))


if __name__ == "__main__":
    main()
