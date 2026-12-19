"""第九批单因子对照。两个既有检验族分别汇报，不重算行情或产生交易。"""

from collections import Counter, defaultdict
import csv
from decimal import Decimal as D
from itertools import product
from pathlib import Path
from tempfile import TemporaryDirectory

from scripts.research.s9a_fit import ROOT, OUT, TARGET, check, read, unique

SCAN = OUT / "factor-scan-20261218"
THREE = OUT / "three-factor-20261219"
PERIODS = ("5m", "15m", "30m", "60m")
REGIMES = ("全部", "往返低波", "往返高波", "趋势低波", "趋势高波")
TYPES = {
    "TTM挤压": "幅度",
    "TTM解除": "幅度",
    "TTM解除动量": "方向",
    "DMI方向": "方向",
    "Aroon方向": "方向",
    "DMI强度": "顺向强弱",
}


def classify(r):
    eligible = all(
        r[k] and D(r[k]) >= 30 for k in ("H1", "H2", "H3", "L1", "L2", "L3")
    ) and all(D(r[k]) >= 20 for k in ("weeksH", "weeksL"))
    diff = D(r["diff3"]) if r["diff3"] else D(0)
    stable = eligible and all(
        r[k] and D(r[k]) * diff > 0
        for k in ("diff1", "diff2", "ic1", "ic2", "ic3", "first", "second", "adj")
    )
    passed = stable and bool(r["q"]) and D(r["q"]) <= D(".05")
    strict = (
        passed
        and bool(r["qadj"])
        and D(r["qadj"]) <= D(".05")
        and D(r["bonf"]) <= D(".05")
        and D(r["offsets"]) == 5
    )
    check(
        [r[k] for k in ("eligible", "stable", "passed", "strong")]
        == list(map(str, (eligible, stable, passed, strict))),
        "三指标标志不符",
    )
    if not eligible or not r["q"]:
        return "不足"
    if strict:
        return "严格"
    if passed:
        return "主检"
    return "未过"


def summarize(data):
    status = {k: classify(r) for k, r in data.items()}
    passed = status["base"] in ("主检", "严格")
    both = passed and all(
        status[k] in ("主检", "严格")
        and D(data[k]["diff3"]) * D(data["base"]["diff3"]) > 0
        for k in ("short", "long")
    )
    return dict(
        insufficient=int(status["base"] == "不足"),
        main=int(passed),
        strict=int(status["base"] == "严格"),
        sensitive_check=int(both),
    )


def build():
    products = sorted(
        (ROOT / "data/universe/active_products.txt").read_text().upper().split()
    )
    check(len(products) == len(set(products)) == 43, "品种清单")
    indexes = [
        unique(read(home / "输入核对.csv"), "product", "frequency")
        for home in (SCAN, THREE)
    ]
    check(indexes[0] == indexes[1] and len(indexes[0]) == 172, "原始行情身份冲突")
    previous = unique(
        read(OUT / "sprint8/factors/coverage.csv"),
        "product",
        "frequency",
        "regime",
        "target",
    )
    views = {
        k: unique(read(THREE / f"{k}.csv"), "product", "freq", "factor", "env")
        for k in ("base", "short", "long")
    }
    check(
        len(previous) == 1720 and all(len(v) == 5160 for v in views.values()),
        "因子矩阵缺项",
    )
    rows = []
    for p, f, regime in product(products, PERIODS, REGIMES):
        meta = indexes[0][p.lower(), f]
        common = dict(
            product=p,
            period=f,
            regime=regime,
            start=meta["first"],
            end=meta["last"],
            days=meta["days"],
            sha256=meta["sha256"],
        )
        for target in ("方向", "幅度"):
            prev = previous[p, f, regime, target]
            check(
                prev["input_sha"] == meta["sha256"]
                and (prev["first"], prev["last"], prev["days"])
                == (meta["first"], meta["last"], meta["days"]),
                "八批分组输入漂移",
            )
            total = int(prev["total"])
            check(
                total
                == sum(int(prev[c]) for c in ("insufficient", "failed", "weak", "main"))
                and int(prev["strict"]) <= int(prev["main"]),
                "八批分组数不符",
            )
            rows.append(
                dict(
                    **common,
                    study="原扫描",
                    target=target,
                    total=total,
                    insufficient=int(prev["insufficient"]),
                    main=int(prev["main"]),
                    strict=int(prev["strict"]),
                    sensitive_check="",
                    passed=prev["passed"],
                )
            )
        groups = defaultdict(Counter)
        tags = defaultdict(list)
        for indicator, target in TYPES.items():
            data = {k: v[p, f, indicator, regime] for k, v in views.items()}
            item = summarize(data)
            groups[target].update(item)
            groups[target]["total"] += 1
            if item["main"]:
                sign = "+" if D(data["base"]["diff3"]) > 0 else "-"
                tags[target].append(
                    indicator
                    + sign
                    + ("*" if item["strict"] else "")
                    + ("双辅" if item["sensitive_check"] else "")
                )
        for target, counts in groups.items():
            rows.append(
                dict(
                    **common,
                    study="三指标",
                    target=target,
                    **counts,
                    passed=" ".join(tags[target]),
                )
            )
    return rows


def save(rows):
    totals = defaultdict(Counter)
    for r in rows:
        totals[r["study"], r["target"]].update(
            {
                k: r[k] or 0
                for k in ("total", "insufficient", "main", "strict", "sensitive_check")
            }
        )
    lines = [
        "# 独立单因子检验对照",
        "",
        "[完整对照](factors.csv) 覆盖 43 品种、5/15/30/60 分钟、总体及四类行情。两份输入索引逐项一致，共 172 份。PS 自 2025-01-08 起，缺第一年。其余从 2023-12-04 起，均截至 2026-12-02。",
        "",
        "|研究|标签|总项|不足|主检含严格|严格|短长参数均过主检且同向|",
        "|---|---|---:|---:|---:|---:|---:|",
    ]
    for (study, target), s in totals.items():
        aux = s["sensitive_check"] if study == "三指标" else "未测"
        lines.append(
            f"|{study}|{target}|{s['total']}|{s['insufficient']}|{s['main']}|{s['strict']}|{aux}|"
        )
    lines.extend(
        [
            "",
            "主检含严格，正负号为高组减低组或前组减后组，星号表示严格复验。“双辅”为基准主检通过且短长参数各自通过主检、同向，仅供参数敏感性复查。幅度不代表方向，DMI 强度以 DI 差符号乘后续变化，单列顺向强弱。",
            "",
            "两个研究分别校正多重检验，不能合成同一检验族。标签为完成线后跳过一根，从下一根开盘观察五根，重叠时点不等于独立交易。这里未计费用、滑点或成交可行性，结果不进入策略过滤或账户排序。",
            "",
            "复用[原扫描](../../factor-scan-20261218/口径.md)和[第八批复核](../../sprint8/factors/结论.md)。按[三指标研究](../../three-factor-20261219/口径.md)的原 q 值、跨年同号、复验分半、调整后差和错位检查复核基准及短长参数标记，未重新下载或拟合。",
            "",
        ]
    )
    TARGET.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=TARGET) as temp:
        path = Path(temp) / "factors.csv"
        with path.open("w", encoding="utf-8-sig", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=rows[0])
            writer.writeheader()
            writer.writerows(rows)
        check(len(read(path)) == 4300, "因子输出不完整")
        note = Path(temp) / "因子对照.md"
        note.write_text("\n".join(lines), encoding="utf-8")
        for f in (path, note):
            f.replace(TARGET / f.name)
    print("\n".join(lines[6:11]))


if __name__ == "__main__":
    save(build())
