"""Offline buyer research. Select existing paths, rescore the OEB8 matrix and check OEB9 shocks."""

import argparse
from collections import defaultdict
import csv
from decimal import Decimal as D, localcontext
import io
from itertools import product
import json
from pathlib import Path

from app.backtest_center.plus_reconcile import MONEY_CONTEXT
from scripts.research.oeb_plus import clock, local_file, publish, require

AXES = [
    ["-", "禁开", "节平"],
    ["-", "4h", "8h", "24h", "不过夜"],
    ["-", "窄差", "厚度", "新报", "活跃", "流动"],
    ["-", "顺势", "震荡", "扩波", "缩波"],
    ["-", "损20", "损30", "损40"],
    ["-", "降3", "降5"],
]
PERIODS = ("早期", "复核", "开发", "近期")


def grid():
    """Keep the original sparse sweep, including the declared higher-order combinations."""
    for spec in product(*AXES):
        holiday, holding, liquidity, regime, stop, cut = spec
        if (
            sum(x != "-" for x in spec) <= 2
            or (liquidity == regime == "-" and (holiday != "-" or cut == "-"))
            or (
                holding in ("-", "8h")
                and liquidity in ("-", "流动")
                and regime in ("-", "顺势", "缩波")
                and stop in ("-", "损30")
                and cut in ("-", "降3")
            )
        ):
            yield spec


def title(spec):
    return "+".join(x for x in spec if x != "-") or "原版"


def read_csv(path):
    with local_file(path).open(encoding="utf-8-sig", newline="") as src:
        reader = csv.DictReader(src)
        require(
            reader.fieldnames and len(reader.fieldnames) == len(set(reader.fieldnames)),
            "OPTION_HEADER",
        )
        for row in reader:
            require(None not in row and None not in row.values(), "OPTION_ROW")
            yield row


def number(row, key):
    value = D(row[key])
    require(value.is_finite(), "OPTION_NUMBER")
    return value


def eligibility(f):
    # The archived duration was serialized as a float. Apply limits to the clocks.
    order = clock(f["下单"])
    age = D(str((order - clock(f["前盘口"])).total_seconds()))
    require(
        clock(f["信号"]) < order
        and abs(age - number(f, "报价秒")) <= D("1e-12")
        and 0 < age <= 60,
        "OPTION_QUOTE_CLOCK",
    )
    require(
        f["节前"] in ("0", "1")
        and number(f, "价差百分比") >= 0
        and int(f["双边深度"]) >= 0
        and int(f["五分钟量"]) >= 0,
        "OPTION_FEATURE",
    )
    spread = number(f, "价差百分比") <= 3
    fresh = age <= 5
    active = int(f["五分钟量"]) > 0
    er = number(f, "方向效率")
    high = number(f, "短长波幅比") >= 1
    return {
        k
        for k, v in {
            "-": True,
            "节平": True,
            "禁开": f["节前"] == "0",
            "窄差": spread,
            "厚度": int(f["双边深度"]) >= 3,
            "新报": fresh,
            "活跃": active,
            "流动": spread and fresh and active,
            "顺势": er >= D(".30"),
            "震荡": abs(er) < D(".30"),
            "扩波": high,
            "缩波": not high,
        }.items()
        if v
    }


def candidates(features, paths):
    """Bind the order's prior features to alternatives for that same physical option only."""
    by_id = {}
    for f in features:
        key = f["编号"]
        require(key and key not in by_id and f["样本"] in PERIODS, "OPTION_FEATURE_ID")
        by_id[key] = (f, eligibility(f), {})
    seen = set()
    require(by_id, "OPTION_FEATURE_EMPTY")
    for row in paths:
        require(row["编号"] in by_id and row["路径"], "OPTION_PATH_BINDING")
        f, _, choices = by_id[row["编号"]]
        rule = row["规则"]
        require(
            row["候选"] == f["候选"]
            and row["合约"] == f["合约"]
            and rule not in choices
            and rule in {"原退", "节平", *AXES[1][1:], *AXES[4][1:]}
            and row["路径"] not in seen,
            "OPTION_PATH_BINDING",
        )
        seen.add(row["路径"])
        opening = clock(row["开仓"])
        exit_at = clock(row["退出指令"])
        require(
            clock(f["下单"]) < opening < exit_at < clock(row["首卖"]),
            "OPTION_EXIT_CLOCK",
        )
        choices[rule] = (exit_at, row["路径"], opening)
    for _, _, choices in by_id.values():
        require(
            "原退" in choices and len({v[2] for v in choices.values()}) == 1,
            "OPTION_ENTRY_CHANGED",
        )
    return by_id


def select_paths(pool, spec, period, *, silver=False):
    """Preserve exit tie order. Budget reductions remain a portfolio-level decision."""
    require(
        len(spec) == len(AXES)
        and all(x in axis for x, axis in zip(spec, AXES))
        and period in PERIODS,
        "OPTION_FILTER",
    )
    holiday, holding, liq, environment, stop, _ = spec
    selected = []
    for f, eligible, options in pool.values():
        if f["样本"] != period or (f["候选"] == "AG") != silver:
            continue
        if not {holiday, liq, environment} <= eligible:
            continue
        exits = [options[k] for k in ("原退", holiday, holding, stop) if k in options]
        selected.append(min(exits, key=lambda row: row[0])[1])
    return sorted(selected)


def score(spec, account, tick, samples, baseline, retention):
    early, review, dev, recent = samples
    first, _, base, _ = baseline
    require(base["净收益"] > 0, "OPTION_NONPOSITIVE_BASELINE")
    retained = 100 * dev["净收益"] / base["净收益"]
    improved = (
        early["年2022"] > first["年2022"]
        and early["撤2022"] < first["撤2022"]
        and early["盘中回撤"] < first["盘中回撤"]
        and retained >= retention
    )
    passed = improved and dev["盘中回撤"] < base["盘中回撤"]
    return dict(
        方案=title(spec),
        项目数=sum(x != "-" for x in spec),
        组合=account,
        跳=tick,
        年22=early["年2022"],
        改善=early["年2022"] - first["年2022"],
        撤22=early["撤2022"],
        早期=early["净收益"],
        早撤=early["盘中回撤"],
        复核=review["净收益"],
        复撤=review["盘中回撤"],
        开发=dev["净收益"],
        保留=round(retained, 2),
        开撤=dev["盘中回撤"],
        开发组=dev["信号"],
        开发去最佳=dev["净收益"] - dev["最佳"],
        近期=recent["净收益"],
        近撤=recent["盘中回撤"],
        改善且保留=int(improved),
        同时达标=int(passed),
        年22不亏且达标=int(passed and early["年2022"] >= 0),
        开发24=dev["年2024"],
        开发25=dev["年2025"],
        开发26=dev["年2026"],
    )


def screen(matrix, accounts, retention):
    specs = {title(s): s for s in grid()}
    require(accounts and 0 <= retention <= 100, "OPTION_SCREEN_CONFIG")
    table = {}
    for row in matrix:
        key = (row["方案"], row["组合"], int(row["滑点"]), row["样本"])
        name, account, tick, period = key
        require(
            key not in table
            and name in specs
            and account in accounts
            and tick in (1, 2)
            and period in PERIODS,
            "OPTION_MATRIX_KEY",
        )
        table[key] = {
            k: number(row, k)
            for k in (
                "净收益",
                "盘中回撤",
                "年2022",
                "撤2022",
                "信号",
                "最佳",
                "年2024",
                "年2025",
                "年2026",
            )
        }
    require(
        len(table) == len(specs) * len(accounts) * 2 * len(PERIODS),
        "OPTION_MATRIX_INCOMPLETE",
    )
    for name, account, tick in product(specs, accounts, (1, 2)):
        current = [table[name, account, tick, p] for p in PERIODS]
        base = [table["原版", account, tick, p] for p in PERIODS]
        yield score(specs[name], account, tick, current, base, retention)


def shocks(gap, age, *, silver=False):
    """OEB9 delay and displayed size shocks, varying each side separately and together."""
    out = {"冻结": [gap, age, 0, 0, 100, 100]}
    if not silver:
        for v in (0, 48, 72, 96, 120, 168, 240):
            out[f"长假{v}"] = [v, age, 0, 0, 100, 100]
        for v in (1, 2, 3, 5, 8, 10, 15, 30, 60):
            out[f"新鲜{v}"] = [gap, v, 0, 0, 100, 100]
    for sec in (1, 3, 5, 10, 30):
        for side, i, j in (("入", sec, 0), ("出", 0, sec), ("双", sec, sec)):
            out[f"{side}延{sec}"] = [gap, age, i, j, 100, 100]
    for size in (75, 50, 25, 10):
        for side, i, j in (("入", size, 100), ("出", 100, size), ("双", size, size)):
            out[f"{side}量{size}"] = [gap, age, 0, 0, i, j]
    for sec, size in ((1, 75), (3, 50), (5, 50), (10, 25), (30, 10)):
        out[f"双延{sec}量{size}"] = [gap, age, sec, sec, size, size]
    return out


def check_stability(plan, rows):
    require(
        plan["version"] == "oeb9-v1"
        and plan["research_only"] is True
        and plan["auto_order"] is False
        and set(plan["portfolios"]) == {"A", "B", "C", "AG"}
        and plan["ticks"] == [1, 2]
        and set(plan["samples"]) == set(PERIODS),
        "OPTION_PLAN",
    )
    tests = {
        a: shocks(g, q, silver=a == "AG") for a, (_, g, q) in plan["portfolios"].items()
    }
    require(tests and tests == plan["tests"], "OPTION_SHOCKS")
    index = {}
    for r in rows:
        key = r["账户"], r["样本"], int(r["单边跳"]), r["测试"]
        a, p, t, name = key
        axes = [
            int(r[k])
            for k in (
                "连续休市小时",
                "报价上限秒",
                "入延秒",
                "出延秒",
                "卖量百分比",
                "买量百分比",
            )
        ]
        require(
            key not in index
            and p in PERIODS
            and t in (1, 2)
            and tests.get(a, {}).get(name) == axes,
            "OPTION_SCENARIO_KEY",
        )
        index[key] = r
    require(
        len(index) == sum(map(len, tests.values())) * len(PERIODS) * 2,
        "OPTION_SCENARIO_INCOMPLETE",
    )
    for (a, p, t, _), row in index.items():
        base = index[a, p, t, "冻结"]
        for key, diff in (("净收益", "净增"), ("盘中回撤", "回撤差")):
            require(
                number(row, key) - number(base, key) == number(row, diff),
                "OPTION_SCENARIO_DELTA",
            )
    return len(index)


def compare_scores(scores, reference):
    by_key = {(row["方案"], row["组合"], row["跳"]): row for row in scores}
    for ref in reference:
        key = (ref["方案"], ref["组合"], int(ref["跳"]))
        require(key in by_key, "OPTION_SCORE_KEY")
        actual = by_key.pop(key)
        require(
            actual.keys() == ref.keys()
            and all(
                val == number(ref, k)
                for k, val in actual.items()
                if k not in ("组合", "方案")
            ),
            "OPTION_SCORE_CHANGED",
        )
    require(not by_key, "OPTION_SCORE_INCOMPLETE")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("screen", "paths", "stability"))
    parser.add_argument("root", type=Path)
    parser.add_argument("--retention", type=D)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    root = args.root
    if args.action == "stability":
        if args.output or args.retention is not None:
            parser.error("stability checks the frozen table only")
        plan = json.loads(local_file(root / "冻结.json").read_bytes())
        print(
            "stability rows", check_stability(plan, read_csv(root / "稳定性全表.csv"))
        )
        return
    plan = json.loads(local_file(root / "预设.json").read_bytes())
    require(
        plan["axes"] == AXES
        and set(plan["accounts"]) == {"均衡", "稳健", "最低回撤", "白银单列"}
        and plan["grid"] == list(map(title, grid()))
        and plan["ticks"] == [1, 2]
        and set(plan["periods"]) == set(PERIODS),
        "OPTION_MATRIX_PLAN",
    )
    if args.action == "paths":
        if args.retention is not None:
            parser.error("retention applies to screen only")
        require(
            (
                plan["spreadPct"],
                plan["depth"],
                plan["quoteAge"],
                plan["minuteWindow"],
                plan["efficiency"],
            )
            == (3, 3, 5, 5, "0.30"),
            "OPTION_FEATURE_POLICY",
        )
        features = list(read_csv(root / "决策前特征.csv"))
        for row in features:
            start, end = plan["periods"][row["样本"]]
            require(start <= row["交易日"] <= end, "OPTION_PERIOD")
        pool = candidates(features, read_csv(root / "候选路径.csv"))
        out = []
        for spec, p, ag in product(grid(), PERIODS, (False, True)):
            ids = select_paths(pool, spec, p, silver=ag)
            out.append(
                dict(
                    方案=title(spec),
                    样本=p,
                    白银单列=int(ag),
                    路径数=len(ids),
                    路径=json.dumps(ids),
                )
            )
        print("candidates", len(pool), "groups", len(out))
    else:
        keep = number(plan, "retention") if args.retention is None else args.retention
        out = list(screen(read_csv(root / "全矩阵.csv"), plan["accounts"], keep))
        if args.retention is None:
            compare_scores(out, read_csv(root / "筛选对照.csv"))
        hits = defaultdict(list)
        for r in out:
            hits[r["组合"], r["方案"]].append(r["同时达标"])
        print(
            "scores",
            len(out),
            "both ticks",
            sum(all(pair) for pair in hits.values()),
            "retention",
            keep,
        )
    if args.output:
        buf = io.StringIO()
        writer = csv.DictWriter(buf, fieldnames=list(out[0]))
        writer.writeheader()
        writer.writerows(out)
        publish(args.output, buf.getvalue().encode("utf-8-sig"))


if __name__ == "__main__":
    try:
        with localcontext(MONEY_CONTEXT):
            main()
    except Exception as exc:
        reason = (
            str(exc)
            if isinstance(exc, ValueError) and str(exc).startswith("OPTION_")
            else type(exc).__name__
        )
        raise SystemExit("OPTION_RESEARCH_FAILED " + reason) from None
