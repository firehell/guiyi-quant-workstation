"""Export the preregistered Newow 30m/60m research from independently verified accounts."""

import argparse
import csv
import io
import json
from collections import Counter, defaultdict
from decimal import Decimal
from itertools import product
from pathlib import Path
from statistics import median

STRATEGIES = {"newow_trend": "趋势", "newow_main_rise": "主升浪"}
WINDOWS = {"year": "2025-01-02 至 2025-12-31", "scope": "2026-11-16 至 2026-12-01"}
COSTS = ("基础（1 倍费、1 tick）", "压力一（1.5 倍费、2 tick）", "压力二（2 倍费、3 tick）")
ACCOUNT_KEY = ("window", "product", "strategy", "tier", "frequency")
PAIR_KEY = ACCOUNT_KEY[:-1]
VERIFIED = "VERIFIED"
GAP_LABELS = {
    "POINT_IN_TIME_RANK1_EVIDENCE_MISSING": "缺主力映射的事前原件",
    "TRADING_SESSION_MISSING": "缺交易时段",
    "PLUS_COST_PROFILE_COVERAGE_MISSING": "成本表未覆盖完整交易日历",
    "PLUS_POINT_IN_TIME_TRADING_PARAMETERS_UNAVAILABLE": "未取得适用于该实月的事前交易参数",
    "PLUS_HISTORICAL_ORDER_RULES_UNVERIFIED": "历史费用与下单约束未同时核验",
    "DONCHIAN_DATED_QUANTITY_LIMITS_MISSING": "缺适用当日的下单手数约束",
    "NEWOW_PERIOD_DATED_LIMIT_ORDER_EXECUTION_UNSUPPORTED": "已知执行参数要求另一套限价执行规则",
    "NEWOW_PERIOD_PINNED_CFFEX_COST_INDEX_MISSING": "缺本次可验签的中金所成本原件",
    "BACKTEST_PHYSICAL_WARMUP_BEFORE_LISTING": "挂牌后可用预热不足",
    "DATASET_OR_PARTITION_MISSING": "冻结窗口所需的实月行情分区不完整",
    "PLUS_EXECUTION_MINUTE_COVERAGE_MISSING": "Plus 实月执行分钟未覆盖完整窗口",
}


def checked_index(rows, keys, expected):
    index = {tuple(r[k] for k in keys): r for r in rows}
    if len(index) != len(rows) or set(index) != expected:
        raise ValueError(f"Registration differs from the supplied {keys} rows")
    if any(r["status"] not in {VERIFIED, "EVIDENCE_INSUFFICIENT"} for r in rows):
        raise ValueError("Unfinished research cells")
    return index


def tsv(rows, fields):
    output = io.StringIO()
    writer = csv.DictWriter(output, fieldnames=fields, delimiter="\t", lineterminator="\n",
                            extrasaction="ignore")
    writer.writeheader()
    writer.writerows(rows)
    return output.getvalue()


def rate(value, scale=100, decimals=3):
    scaled = Decimal(value) * scale
    if scaled and scaled.adjusted() < -decimals:
        decimals = -scaled.adjusted()
    return f"{scaled:+.{decimals}f}"


def markdown(accounts, pairs, products):
    good = [r for r in accounts.values() if r["status"] == VERIFIED]
    pair_count = sum(r["status"] == VERIFIED for r in pairs.values())
    base_summary = []
    for strategy, title in STRATEGIES.items():
        annual = [r for r in pairs.values() if r["window"] == "year" and r["tier"] == 0
                  and r["strategy"] == strategy and r["status"] == VERIFIED]
        higher = sum(Decimal(r["cumulative_return_difference"]) > 0 for r in annual)
        positive = sum(Decimal(accounts["year", r["product"], strategy, 0, f]["net_cny"]) > 0
                       for r in annual for f in ("30m", "60m"))
        base_summary.append(f"{title}的 30m 在 {higher}/{len(annual)} 个可比品种上超过 60m，"
                            f"两个周期合计 {positive}/{2 * len(annual)} 个账户实现正净收益")
    lines = [
        "# 牛哇趋势和主升浪 · 30 分钟与 60 分钟实月回测对照",
        "",
        f"43 个品种、两个固定窗口、两套策略、两个信号周期、三档成本共登记 {len(accounts):,} 个独立账户。"
        f"{len(good):,} 个通过原生成交与逐日结算复核，{len(accounts) - len(good):,} 个缺证。"
        f"同策略同成本可比较的周期配对为 {pair_count}/{len(pairs)}。",
        "", "年度基础成本下，" + "。".join(base_summary) + "。正净收益包括期末持仓的结算估值。",
        "",
        "各账户以 100 万元空仓起步，以前一交易日结算权益的 0.5% 作为单次开仓预算，"
        "用本周期两倍 ATR20 定手数。账户净值和波动率各自变化，实际风险金额和手数可不同。"
        "30m 与 60m 各自形成信号，成交取同 Session 的合法物理分钟。"
        "新开仓的意图、提交和撮合必须依次发生，且提交和撮合必须都在信号原时段内。"
        "期末未平仓按日结计入净值。零成交账户保留，三档以各自实际成交路径结算。"
        "上一轮牛哇与 Donchian 的 60m 对照允许部分信号跨交易时段提交；本报告列出本轮独立重跑的 60m 结果。"
        "样本均已见，差值仅描述本次历史重放。"
        "[事前登记](newow-period-registration.md) · [口径与样本要求](phase1-evaluation-protocol.md)",
        "",
        f"核对的账户包含 {sum(r['fills'] for r in good):,} 条物理成交、"
        f"{sum(r['days'] for r in good):,} 条逐账户日结。年度窗口中，"
        "工业硅的 SI2506、SI2507 曾退出后重新成为主力，原件按每次生效区间区分信号、成交和清仓交接。",
        "",
        "[合格账户明细及 Run ID](newow-period-accounts.tsv) · [逐品种、逐档配对差](newow-period-comparisons.tsv)"
        " · [逐账户及配对缺证原因](newow-period-gaps.tsv) · [本机核验索引](../../output/newow-period-202612/verified-results.json)",
        "",
        "## 各品种的基础成本结果",
        "",
        "单元格为账户累计净收益（%）及完整闭合交易数。末两列为同策略 30m 减 60m 的累计净收益差（百分点）。"
        "仅在两侧通过配对核验时显示差值。空仓零收益与缺证分别标记。",
    ]
    for window, label in WINDOWS.items():
        four_accounts = sum(
            all(pairs[window, symbol, s, 0]["status"] == VERIFIED for s in STRATEGIES)
            for symbol in products
        )
        lines.extend(["", f"### {label}", "",
                      f"基础档共 {four_accounts}/{len(products)} 个品种的四个账户可作完整对照。",
                      "", "| 品种 | 趋势 30m | 趋势 60m | 主升浪 30m | 主升浪 60m | 趋势差 | 主升浪差 |",
                      "|---|---:|---:|---:|---:|---:|---:|"])
        for symbol in products:
            cells = [accounts[window, symbol, s, 0, f] for s in STRATEGIES for f in ("30m", "60m")]
            if not any(c["status"] == VERIFIED for c in cells):
                continue
            values = [rate(c["net_return"]) + f"% / {c['closed']}" if c["status"] == VERIFIED else "缺证" for c in cells]
            for strategy in STRATEGIES:
                pair = pairs[window, symbol, strategy, 0]
                values.append(rate(pair["cumulative_return_difference"]) if pair["status"] == VERIFIED else "缺证")
            lines.append("| " + " | ".join([symbol, *values]) + " |")
    lines.extend(["", "## 同品种的周期效果与成本压力", "",
                  "每行取该策略在该窗、该档双周期合格的品种。胜、负、平按每品种累计收益差计数。"
                  "两周期都亏损时，亏损较小的一侧仍可胜出。"
                  "主对照先计算各品种配对日收益差的时间均值，再在这些品种间等权平均。"
                  "符合样本数一栏要求至少 60 个配对交易日且两侧各至少 30 笔闭合。",
                  "", "| 窗口 | 策略 | 成本 | 品种数 | 30m 胜 / 负 / 平 | 等权平均日差 bp | 累计差中位数（百分点） | 符合样本数 |",
                  "|---|---|---|---:|---:|---:|---:|---:|"])
    for window, s, tier in product(WINDOWS, STRATEGIES, range(3)):
        members = [pairs[window, symbol, s, tier] for symbol in products
                   if pairs[window, symbol, s, tier]["status"] == VERIFIED]
        ds = [Decimal(r["cumulative_return_difference"]) for r in members]
        daily = [Decimal(r["mean_daily_return_difference"]) for r in members]
        n = len(ds)
        qualified = sum(r["days"] >= 60 and min(accounts[window, r["product"], s, tier, f]["closed"]
                                                for f in ("30m", "60m")) >= 30 for r in members)
        lines.append(f"| {WINDOWS[window]} | {STRATEGIES[s]} | {COSTS[tier]} | {n} | "
                     f"{sum(d > 0 for d in ds)} / {sum(d < 0 for d in ds)} / {ds.count(0)} | "
                     f"{rate(sum(daily) / n, 10000) if n else '—'} | {rate(median(ds)) if n else '—'} | {qualified} |")
    lines.extend(["", "## 证据不足的窗口", "",
                  "下列为单个账户缺证的原因。同品种出现多种原因时分别列出；完整频率、策略、成本档及配对缺口见缺证表。",
                  "", "| 窗口 | 首个缺证原因 | 涉及品种 | 账户数 |", "|---|---|---|---:|"])
    groups = defaultdict(set)
    counts = Counter()
    for row in accounts.values():
        if row["status"] != VERIFIED:
            key = row["window"], row["reason"]
            groups[key].add(row["product"])
            counts[key] += 1
    for window in WINDOWS:
        for (_, reason), symbols in sorted((k, v) for k, v in groups.items() if k[0] == window):
            label = GAP_LABELS.get(reason.split(":")[0], "")
            escaped = reason.replace("|", "／")
            lines.append(f"| {WINDOWS[window]} | {label} `{escaped}` | {', '.join(sorted(symbols))} | {counts[window, reason]} |")
    lines.extend(["", "## 原件与复算", "",
                  "合格账户表按窗口、品种、策略、成本和周期给出收益、费用、最大日结回撤、交易数及原件路径。"
                  "原件位于本机研究输出目录，按 Run ID 读取其中的 `result.report.native_fills` 和"
                  " `result.report.native_settlements`，信号与可知时刻见 `signal_trace`。"
                  "配对表保留两侧 Run ID，可分别检查两侧费用、拒绝和期末未平仓。",
                  "", "[输入准备](../../scripts/research/newow_period_inputs.py) · [原生执行](../../scripts/research/newow_period_native.py)"
                  " · [工业硅主力复入](../../scripts/research/newow_period_reentry_native.py)"
                  " · [独立核验](../../scripts/research/newow_period_verify.py) · [结果表生成器](../../scripts/research/newow_period_report.py)",
                  "", "在仓库根目录使用工作站已配置的只读行情连接和原生 Plus 环境复算。"
                  "首条命令保留既有冻结输入；执行器在同一输入与代码身份下复用成功原件。",
                  "", "```sh",
                  "export PYTHONPATH=services/quant-api:packages/quant-core:scripts/research",
                  "api_python=services/quant-api/.venv/bin/python",
                  "period_dir=output/newow-period-202612",
                  '"$api_python" scripts/research/newow_period_inputs.py',
                  '"$api_python" scripts/research/newow_period_native.py --workers 4 "$period_dir"/*-input.json',
                  '"$api_python" scripts/research/newow_period_reentry_native.py "$period_dir"/year-si-*-input.json',
                  '"$api_python" scripts/research/newow_period_verify.py --workers 4',
                  'python3 scripts/research/newow_period_report.py "$period_dir/verified-results.json"',
                  "```"])
    return "\n".join(lines) + "\n"


def export(source, coverage, destination):
    with coverage.open() as stream:
        products = sorted({r["symbol"].upper() for r in csv.DictReader(stream)})
    report = json.loads(source.read_bytes())
    keys = set(product(WINDOWS, products, STRATEGIES, range(3)))
    accounts = checked_index(report["rows"], ACCOUNT_KEY, {(*k, f) for k in keys for f in ("30m", "60m")})
    pairs = checked_index(report["pairs"], PAIR_KEY, keys)
    complete, gaps, comparisons = [], [], []
    for key, row in sorted(accounts.items()):
        if row["status"] == VERIFIED:
            complete.append(row)
        else:
            gaps.append(dict(row, unit="account"))
    for key, pair in sorted(pairs.items()):
        if pair["status"] != VERIFIED:
            gaps.append(dict(pair, unit="comparison", frequency="30m-60m"))
            continue
        first, second = (accounts[(*key, f)] for f in ("30m", "60m"))
        if any(a["status"] != VERIFIED or a["days"] != pair["days"] for a in (first, second)):
            raise ValueError(f"Unmatched account in {key}")
        delta = Decimal(first["net_return"]) - Decimal(second["net_return"])
        if abs(delta - Decimal(pair["cumulative_return_difference"])) > Decimal("1e-12"):
            raise ValueError(f"Return difference disagrees with verified accounts in {key}")
        comparisons.append(dict(pair, run_id_30m=first["run_id"], run_id_60m=second["run_id"]))
    outputs = {
        "results.md": markdown(accounts, pairs, products),
        "accounts.tsv": tsv(complete, (*ACCOUNT_KEY, "run_id", "days", "fills", "closed", "net_return",
                                       "net_cny", "fees", "max_drawdown", "artifact", "artifact_sha256")),
        "comparisons.tsv": tsv(comparisons, (*PAIR_KEY, "days", "mean_daily_return_difference",
                                             "cumulative_return_difference", "run_id_30m", "run_id_60m")),
        "gaps.tsv": tsv(gaps, ("unit", *ACCOUNT_KEY, "gap_domain", "contract", "day",
                               "affected_since", "affected_through", "run_id", "artifact", "reason")),
    }
    for suffix, content in outputs.items():
        (destination / ("newow-period-" + suffix)).write_text(content, encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("--coverage", type=Path, default=Path("docs/research/phase1-market-coverage.csv"))
    parser.add_argument("--destination", type=Path, default=Path("docs/research"))
    args = parser.parse_args()
    export(args.source, args.coverage, args.destination)
