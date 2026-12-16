"""Fixed-window diagnostics on registered native accounts. Never blends different books."""

import csv
import json
import os
from tempfile import NamedTemporaryFile
from collections import defaultdict
from datetime import date, datetime
from decimal import Decimal as D
from itertools import groupby
from statistics import median

from app.backtest_center.codec import digest
from app.research_center.htdy_portfolios import (
    ARCHIVE,
    BASELINES,
    OUTPUT,
    STAGE,
    read_result_file,
    reports,
    require,
    safe_result_root,
    source_bytes,
    unpack,
)


def write(directory, name, header, rows):
    path = safe_result_root(directory) / (name + ".csv")
    require(not path.is_symlink())
    with NamedTemporaryFile(
        mode="w", dir=directory, encoding="utf-8-sig", newline="", delete=False
    ) as f:
        try:
            writer = csv.writer(f)
            writer.writerow(header.split())
            writer.writerows(rows)
            f.flush()
            os.replace(f.name, path)
        finally:
            if os.path.exists(f.name):
                os.unlink(f.name)


def period(rows):
    initial = D(rows[0]["equity"]) - D(rows[0]["pnl"])
    peak, decline, depth = initial, D(0), D(0)
    for row in rows:
        value = D(row["equity"])
        peak = max(peak, value)
        decline = max(decline, (peak - value) / peak)
        depth = max(depth, peak - value)
    return D(rows[-1]["equity"]) - initial, decline, depth


def folds(data):
    calendar = [d["day"] for d in data["A1"]["days"]]
    require(
        len(calendar) == 726
        and all([d["day"] for d in x["days"]] == calendar for x in data.values())
    )
    for i in range(242, 726, 121):
        scores = {}
        for group in "ABCD":
            samples = [period(data[group + t]["days"][i - 242 : i]) for t in "12"]
            if all(x[2] for x in samples):
                scores[group] = min(n / d for n, _, d in samples)
        choice = max(scores, key=scores.get) if len(scores) == 4 else "未选"
        for key in sorted(data):
            rows = data[key]["days"][i : i + 121]
            pnl, dd, _ = period(rows)
            yield [
                i // 121 - 1,
                calendar[i - 242],
                calendar[i - 1],
                choice,
                key,
                scores.get(key[0]),
                rows[0]["day"],
                rows[-1]["day"],
                pnl,
                dd,
                data[key]["run_id"],
            ]


def contexts(bars):
    values = [D(x[4]) for x in bars]
    require(all(x > 0 for x in values))
    changes = [b - a for a, b in zip(values, values[1:])]
    vol = []
    for i in range(20, len(values)):
        path = sum(abs(x) for x in changes[i - 20 : i])
        move = abs(values[i] - values[i - 20])
        trend = "方向明显" if path and move >= path * D("0.4") else "往返"
        width = sum(abs(changes[j]) / values[j] for j in range(i - 20, i)) / 20
        level = (
            "暖机不足"
            if len(vol) < 60
            else ("高波动" if width >= median(vol[-60:]) else "低波动")
        )
        yield datetime.fromisoformat(bars[i][0]), (trend, level)
        vol.append(width)


def environments(output, v):
    raw, _ = source_bytes(output, v["label"], v["run_id"], v["origin"])
    src = json.loads(unpack(raw))
    r = src["result"]
    require(digest(r) == src["sha"] and digest(src["snapshot"]) == v["run_id"])
    attempts = {q["signal_id"]: q for q in r["attempts"]}
    fills = {q["native_trade_id"]: q for q in r["fills"]}
    groups = defaultdict(list)
    for p, f in v["config"]["frequencies"].items():
        directory = safe_result_root((output / ARCHIVE).parent / f)
        inputs = json.loads(read_result_file(directory / (p + ".json")))["payload"]
        require(digest(inputs) == src["snapshot"]["inputs"][p])
        grid = {
            seg["contract"]: dict(contexts(seg["signal_bars"]))
            for seg in inputs["segments"]
        }
        for tr in v["trades"]:
            if tr["product"] != p or not tr["exit_at"]:
                continue
            fill = fills[tr["entry_id"]]
            end = attempts[fill["signal_id"]]["signal_bar_end"]
            require(
                datetime.fromisoformat(end) < datetime.fromisoformat(tr["entry_at"])
            )
            trend, level = grid[tr["contract"]][datetime.fromisoformat(end)]
            groups[p, trend, level].append(D(tr["net"]))
    require(sum(map(len, groups.values())) == v["closed"])
    for k, samples in sorted(groups.items()):
        yield [
            v["label"],
            *k,
            len(samples),
            sum(samples),
            sum(x > 0 for x in samples),
            v["run_id"],
        ]


def review(v):
    for kind, group in [
        ("日", lambda d: d["day"]),
        ("周", lambda d: date.fromisoformat(d["day"]).strftime("%G-W%V")),
        ("月", lambda d: d["day"][:7]),
    ]:
        for window, items in groupby(v["days"], key=group):
            rows = list(items)
            pnl, dd, _ = period(rows)
            changes = [
                sum(D(y["changes"][p]) for y in rows) for p in sorted(v["contribution"])
            ]
            require(pnl == sum(changes))
            yield [
                v["label"],
                kind,
                window,
                len(rows),
                rows[-1]["equity"],
                pnl,
                dd,
                max(D(d["peak_usage"]) for d in rows),
                *changes,
                v["run_id"],
            ]


def main():
    folder = safe_result_root(OUTPUT / STAGE / "study")
    folder.mkdir(exist_ok=True)
    items, missing = reports(OUTPUT)
    require(not missing)
    summary = []
    originals = {}
    for item in items:
        x = item["config"]
        key = item["label"]
        modes = x["modes"]
        if (key in BASELINES and BASELINES[key][0] == item["run_id"]) or (
            item["run_id"]
            == {
                "D1": "b4eb0f4031a05608f36e0b281e6166f6dee7595bc9bf2486673a9e0b277aad46",
                "D2": "48bacfdda30747e93a9cbecd4d3d295be5a649aa1b157ae10d1838286c8ab634",
            }.get(key)
            and modes["zn"] == "both"
            and x["capital"] == 200000
            and modes
            == dict(
                al="long_only",
                oi="long_only",
                ur="short_only",
                pk="short_only",
                ta="both",
                zn="both",
            )
            and x["frequencies"] == {k: ("5m" if k == "zn" else "60m") for k in modes}
            and (
                x["commission"],
                x["delay"],
                x["max_lots"],
                x["max_positions"],
                x["risk_policy"],
                x["max_margin"],
            )
            == ("1", 2, 100, 6, "none", "1")
        ):
            require(key not in originals)
            originals[key] = reports(OUTPUT, item["run_id"])[0][0]
        summary.append(
            [
                key,
                x["capital"],
                x["slip"],
                x["commission"],
                x["delay"],
                x["max_positions"],
                x["max_lots"],
                x["max_margin"],
                x["risk_policy"],
                modes["zn"],
                item["net"],
                item["return_rate"],
                item["drawdown"],
                item["minute_drawdown"],
                item["avg_margin"],
                item["peak_usage"],
                item["min_cash"],
                item["closed"],
                item["win_rate"],
                " ".join(
                    f"{p.upper()}/{x['frequencies'][p]}/{modes[p]}"
                    for p in sorted(modes)
                ),
                item["run_id"],
            ]
        )
    require(len(originals) == 8)
    write(
        folder,
        "研究对照",
        "组别 本金 每边跳 费率倍数 确认延迟秒 并仓上限 手数上限 预估保证金占上次标记权益上限(1仅原生) 风控 沪锌方向 净利润 收益率 日结回撤 分钟回撤 平均保证金 最高保证金占权益 最低可用 已平笔数 胜率 组合明细 RunID",
        summary,
    )
    write(
        folder,
        "四折滚动",
        "折 训练首日 训练末日 选择 账户 训练保守收益回撤比 检验首日 检验末日 检验净损益 检验回撤 RunID",
        folds(originals),
    )
    write(
        folder,
        "日周月复盘",
        "组别 周期 日期 交易日数 期末权益 净损益 回撤 最高占用率 AL OI PK TA UR ZN RunID",
        (row for v in originals.values() for row in review(v)),
    )
    write(
        folder,
        "B环境归因",
        "组别 品种 结构 波动 已平数 净损益 盈利笔数 RunID",
        (row for k in ("B1", "B2") for row in environments(OUTPUT, originals[k])),
    )
    print("reports", len(items), "fixed", len(originals))


if __name__ == "__main__":
    main()
