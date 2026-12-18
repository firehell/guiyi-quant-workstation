"""Attribution on the original annual accounts only. Never generate new positions."""

from collections import Counter, defaultdict
import csv
from decimal import Decimal as D
from hashlib import sha256
from itertools import product
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED
import json
from lxj_loss_fills import LOSS, rows, main_sample
from lxj_period_report import PERIODS, PRODUCTS
from lxj_report import require, write, ratio, NAMES

OUT = LOSS / "report"
TOTAL = "三年"
BOTH = "全部"
PERIODS_ALL = (BOTH, *PERIODS)
YEARS = ("2024", "2025", "2026", TOTAL)
DIMS = (
    "方向",
    "形态",
    "最终原因",
    "环境",
    "时段",
    "代码",
    "首触",
    "入场后盈亏比",
    "持仓阶段",
    "亏损分解",
    "持有时长",
)
CASH = (
    "参考开盘毛额",
    "滑点折额",
    "毛额",
    "手续费",
    "净额",
    "信号至入场偏移成本",
    "止损至执行偏移成本",
    "首目标至执行偏移成本",
)


def read_csv(file):
    with file.open(encoding="utf-8-sig") as f:
        yield from csv.DictReader(f)


def identity(r):
    return r["账户ID"], r["合约"], r["初始信号"]


def loss_bucket(base, gross, net):
    if net >= 0:
        return "盈利或持平"
    if base < 0:
        return "参考价差已亏"
    if gross < 0:
        return "扣滑点转亏"
    return "扣手续费转亏"


def enrich(r, fill, context):
    require(
        all(r[k] == fill[k] for k in ("入场时刻", "终结时刻", "最终原因"))
        and D(r["净额"]) == D(fill["净额"])
        and D(r["手续费"]) == D(fill["手续费"])
        and D(fill["信号价"]) == D(context["信号收盘"]),
        "ROUND_JOIN",
    )
    v = r | fill | context
    for k in CASH:
        v[k] = D(v[k])
    require(
        v["参考开盘毛额"] - v["滑点折额"] == v["毛额"] == v["净额"] + v["手续费"],
        "NET_BRIDGE",
    )
    v["亏损分解"] = loss_bucket(v["参考开盘毛额"], v["毛额"], v["净额"])
    v["持仓阶段"] = (
        "有加仓"
        if v["首次加仓"] == "1"
        else "二次减仓未加仓"
        if v["二次减仓"] == "1"
        else "一次减仓未加仓"
        if v["首次减仓"] == "1"
        else "未分批"
    )
    n = int(v["持有分钟"])
    v["持有时长"] = (
        "1至5分钟"
        if n <= 5
        else "6至15分钟"
        if n <= 15
        else "16至30分钟"
        if n <= 30
        else "超过30分钟"
    )
    side = 1 if v["方向"] == "多" else -1
    t = D(v["最小变动"])
    good, bad = ("最高", "最低") if side == 1 else ("最低", "最高")
    price = D(v["入场价"])
    v["最大有利跳"] = max(D(0), (D(v[good]) - price) * side / t)
    v["最大不利跳"] = max(D(0), (price - D(v[bad])) * side / t)
    for h in (5, 15, 30):
        k = f"方向{h}跳"
        v[k] = D(v[k]) if v[k] else None
    return v


def scenario_key(r):
    return r["年度"], r["代码"], r["策略"], r["周期"], r["组别"], r["每边跳数"]


def collect():
    a = list(rows("年度账户核对"))
    valid = {r["账户ID"]: r for r in a if r["净额"]}
    require(len(a) == 22140 and len(valid) == 19342, "INPUT_COUNT")
    common = Counter((r["代码"], r["策略"]) for r in valid.values())
    matched = {k for k, c in common.items() if c == 60}
    require(len(matched) == 263, "COMMON_COUNT")
    fill = {identity(r): r for r in read_csv(LOSS / "原生成交拆分.csv")}
    ctx = {}
    paths = sorted(
        {
            LOSS / "context" / (r["年度"] + "-" + r["代码"].lower() + ".csv")
            for r in valid.values()
            if main_sample(r) and int(r["轮数"])
        }
    )
    inputs = paths + [LOSS / "原生成交拆分.csv", LOSS / "入场核对.csv"]
    pin = sha256(b"".join(sha256(f.read_bytes()).digest() for f in inputs)).hexdigest()
    require(
        len(paths) == 108
        and pin == "6b0475828f9ef4c912f98e219c117f6fd774bee13456b48fbb24347abe74a054",
        "DERIVED_INPUT_DRIFT",
    )
    for path in paths:
        for r in read_csv(path):
            require(identity(r) not in ctx, "DUPLICATE_CONTEXT")
            ctx[identity(r)] = r
    require(len(ctx) == len(fill) == 66964, "SAMPLE_COUNT")
    primary = []
    comparisons = defaultdict(dict)
    pnl = Counter()
    count = Counter()
    for r in rows("完整账户交易轮次"):
        uid = r["账户ID"]
        require(scenario_key(r) == scenario_key(valid[uid]), "SCENARIO")
        count[uid] += 1
        pnl[uid] += D(r["净额"])
        if main_sample(r):
            primary.append(enrich(r, fill.pop(identity(r)), ctx.pop(identity(r))))
        if (r["代码"], r["策略"]) in matched:
            g = comparisons[r["年度"], r["周期"], r["策略"], r["组别"], r["每边跳数"]]
            key = tuple(
                r[k]
                for k in ("代码", "合约", "初始信号", "方向", "入场时刻", "起始手数")
            )
            require(key not in g, "DUPLICATE_PAIR")
            g[key] = D(r["入场价"]), D(r["净额"])
    require(
        not ctx
        and not fill
        and sum(count.values()) == 218366
        and all(
            count[k] == int(r["轮数"]) and pnl[k] == D(r["净额"])
            for k, r in valid.items()
        ),
        "STATEMENT",
    )
    checks = list(read_csv(LOSS / "入场核对.csv"))
    require(
        len(checks) == 4800
        and {r["账户ID"] for r in checks}
        == {k for k, r in valid.items() if main_sample(r)},
        "FUNNEL",
    )
    return primary, comparisons, checks


def paired(left, right, match_price):
    def keymap(data):
        return {(*k, px if match_price else None): net for k, (px, net) in data.items()}

    a, b = keymap(left), keymap(right)
    both = a.keys() & b.keys()
    delta = sum((b[k] - a[k] for k in both), D(0))
    only_left = sum((a[k] for k in a.keys() - both), D(0))
    only_right = sum((b[k] for k in b.keys() - both), D(0))
    require(
        delta + only_right - only_left == sum(b.values()) - sum(a.values()), "MATCH"
    )
    return dict(
        匹配轮数=len(both),
        匹配净额差=delta,
        前组未匹配轮数=len(a) - len(both),
        前组未匹配净额=only_left,
        后组未匹配轮数=len(b) - len(both),
        后组未匹配净额=only_right,
        未匹配净额差=only_right - only_left,
        总净额差=delta + only_right - only_left,
    )


def effects(data):
    indexes = defaultdict(Counter)
    for y, f, i in product(YEARS[:-1], PERIODS, range(1, 10)):
        for title, m, t, n, u in [
            ("分批 1→2 跳", "managed", "1", "managed", "2"),
            ("一次 1→2 跳", "control", "1", "control", "2"),
            ("1 跳 一次→分批", "control", "1", "managed", "1"),
            ("2 跳 一次→分批", "control", "2", "managed", "2"),
        ]:
            stat = paired(data[y, f, str(i), m, t], data[y, f, str(i), n, u], t == u)
            for a, b, c in product([y, TOTAL], [f, BOTH], [str(i), "0"]):
                indexes[a, b, c, title].update(stat)
    for r in rows("滑点与退出差额"):
        v = indexes[r["年度"].replace("三年合计", TOTAL), r["周期"], "0", r["对照"]]
        require(all(D(r[k]) == x for k, x in v.items()), "OLD_ATTRIBUTION")
    return [
        dict(年度=y, 周期=f, 策略=i, 名称=label(i), 对照=title, **v)
        for (y, f, i, title), v in indexes.items()
    ]


def label(i):
    return NAMES[int(i) - 1] if int(i) else BOTH


def stats(data):
    n = len(data)
    wins = [r["净额"] for r in data if r["净额"] > 0]
    losses = [-r["净额"] for r in data if r["净额"] < 0]
    pos, neg = sum(wins, D(0)), sum(losses, D(0))
    out = dict(
        轮数=n,
        盈利轮数=len(wins),
        亏损轮数=len(losses),
        盈利合计=pos,
        亏损绝对额=neg,
        胜率=ratio(len(wins), n, 100),
        利润因子=ratio(pos, neg),
        平均盈利=ratio(pos, len(wins)),
        平均亏损=ratio(neg, len(losses)),
        每轮净额=ratio(pos - neg, n),
    )
    for key in CASH:
        out[key] = sum((v[key] for v in data), D(0))
    require(out["净额"] == pos - neg, "NET")
    out.update(
        止损轮数=sum(v["最终原因"] == "STOP" for v in data),
        首次减仓轮数=sum(v["首次减仓"] == "1" for v in data),
        加仓轮数=sum(v["首次加仓"] == "1" for v in data),
        仍满足两倍轮数=sum(v["入场后盈亏比"] == "仍满足2倍" for v in data),
    )
    for h in (5, 15, 30):
        k = f"方向{h}跳"
        vals = [r[k] for r in data if r[k] is not None]
        out[f"{h}分钟可观察"] = len(vals)
        out[f"{h}分钟同向率"] = ratio(sum(v > 0 for v in vals), len(vals), 100)
        out[f"{h}分钟反向率"] = ratio(sum(v < 0 for v in vals), len(vals), 100)
        out[f"{h}分钟均值跳"] = ratio(sum(vals), len(vals))
    initial_stops = [r for r in data if r["最终原因"] == "STOP"]
    out["止损且亏损轮数"] = sum(r["净额"] < 0 for r in initial_stops)
    out["止损内亏损绝对额"] = sum(
        (-r["净额"] for r in initial_stops if r["净额"] < 0), D(0)
    )
    out["五分钟内止损轮数"] = sum(int(r["持有分钟"]) <= 5 for r in initial_stops)
    out["五分钟内止损净额"] = sum(
        (r["净额"] for r in initial_stops if int(r["持有分钟"]) <= 5), D(0)
    )
    out["平均最大有利跳"] = ratio(sum(r["最大有利跳"] for r in data), n)
    out["平均最大不利跳"] = ratio(sum(r["最大不利跳"] for r in data), n)
    return out


def summarize(primary, checks):
    base = defaultdict(list)
    flow = defaultdict(Counter)
    for r in primary:
        base[r["年度"], r["周期"], r["策略"]].append(r)
    for r in checks:
        flow[r["年度"], r["周期"], r["策略"]].update(
            {k: int(r[k]) for k in ("计划数", "开仓意图", "有委托意图", "轮数")}
        )
    summary = []
    detail = []
    for y, f, i in product(YEARS, PERIODS_ALL, map(str, range(10))):
        keys = list(
            product(
                YEARS[:-1] if y == TOTAL else [y],
                PERIODS if f == BOTH else [f],
                map(str, range(1, 10)) if i == "0" else [i],
            )
        )
        data = [r for key in keys for r in base[key]]
        counts = Counter()
        for key in keys:
            counts.update(flow[key])
        tag = dict(年度=y, 周期=f, 策略=i, 名称=label(i))
        require(counts["轮数"] == len(data), "ROUND_COUNT")
        summary.append(dict(tag, **(dict(counts) | stats(data))))
        for field in DIMS:
            groups = defaultdict(list)
            for r in data:
                groups[r[field]].append(r)
            net = D(0)
            for value, group in sorted(groups.items()):
                v = stats(group)
                net += v["净额"]
                detail.append(dict(tag, 维度=field, 分组=value, **v))
            require(net == summary[-1]["净额"], "GROUP_TOTAL")
    lookup = {(r["年度"], r["周期"], r["策略"]): r for r in summary}
    for r in rows("策略年度对照"):
        if (
            r["样本"] == "三年五周期"
            and r["组别"] == "managed"
            and r["每边跳数"] == "1"
        ):
            a = lookup[r["年度"].replace("三年合计", TOTAL), r["周期"], r["策略"]]
            require(
                all(
                    a[k] == D(r[k])
                    for k in ("净额", "手续费", "计划数", "轮数", "盈利轮数")
                ),
                "SUMMARY_TOTAL",
            )
    return summary, detail


def render(summary, detail, effect):
    fields = [
        "轮数",
        "胜率",
        "参考开盘毛额",
        "滑点折额",
        "毛额",
        "手续费",
        "净额",
        "每轮净额",
        "止损轮数",
        "仍满足两倍轮数",
        "15分钟同向率",
        "15分钟反向率",
        "15分钟可观察",
        "计划数",
        "开仓意图",
        "有委托意图",
        "盈利合计",
        "亏损绝对额",
        "利润因子",
        "平均盈利",
        "平均亏损",
    ]
    grouped = defaultdict(dict)

    def key(r):
        return "|".join([r["年度"], r["周期"], r["策略"]])

    for r in detail:
        name = r["分组"]
        if r["维度"] == "代码":
            name += " " + PRODUCTS[name.lower()]
        grouped[key(r)].setdefault(r["维度"], []).append(
            [name, *[r[k] for k in fields[:13]]]
        )
    for r in effect:
        grouped[key(r)].setdefault("情景", []).append(
            [
                r["对照"],
                *[
                    r[k]
                    for k in (
                        "匹配轮数",
                        "匹配净额差",
                        "前组未匹配轮数",
                        "后组未匹配轮数",
                        "未匹配净额差",
                        "总净额差",
                    )
                ],
            ]
        )
    data = dict(
        names=[BOTH, *NAMES],
        dims=DIMS,
        summary={key(r): [r[k] for k in fields] for r in summary},
        groups=grouped,
    )
    return (
        Path(__file__)
        .with_name("lxj_loss.html")
        .read_text()
        .replace(
            "__DATA__",
            json.dumps(
                data, ensure_ascii=False, default=str, separators=(",", ":")
            ).replace("<", r"\u003c"),
        )
    )


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    primary, comparisons, checks = collect()
    print("Inputs verified", len(primary), len(checks))
    effect = effects(comparisons)
    del comparisons
    summary, detail = summarize(primary, checks)
    require(len(summary) == 240 and len(effect) == 960, "MATRIX")
    files = {
        "策略成本与方向": summary,
        "亏损分项": detail,
        "同入场情景差额": effect,
        "逐轮归因": primary,
        "入场核对": checks,
    }
    print("Reconciled", len(detail))
    for name, values in files.items():
        write(OUT / (name + ".csv"), values)
    name = "雷行健九策略亏损归因"
    page = OUT / (name + ".html")
    page.write_text(render(summary, detail, effect), encoding="utf-8")
    with ZipFile(LOSS / (name + ".zip"), "w", ZIP_DEFLATED) as z:
        for f in [page, *[OUT / (k + ".csv") for k in files]]:
            z.write(f, f.name)
    print("Report ready", page.name)


if __name__ == "__main__":
    main()
