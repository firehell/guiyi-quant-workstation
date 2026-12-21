"""Render cutoff-only, independent JM2605 holding questions from the audited archive."""

from __future__ import annotations

import argparse
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path

from scripts.research.subing_original_jm_calibration import CONTRACT, MAPPING_SHA, ROOT, digest, load_source, local


@dataclass(frozen=True)
class Case:
    code: str
    cutoff: str
    expected: tuple[bool, bool]
    position: str
    questions: tuple[str, ...]
    references: tuple[str, ...] = ()


FIRST_FOUR = "原持 4 手多仓，尚未减仓，确认的前低退出计数为 0，当前无待成交退出。"
COMMON = "当根会继续持有、减仓还是全清？如退出，减几手、剩几手？"
CASES = (
    Case("H1", "2026-01-21 22:15", (True, True), FIRST_FOUR, (
        "前低和 EMA21 同一根收盘满足时，你分别确认了什么？你会按哪项先处理，同根只记一次还是分别记录？",
        COMMON,
        "如果还需确认其他事实，具体等哪一根或哪种条件？",
    )),
    Case("H2", "2026-01-30 09:15", (True, False), FIRST_FOUR, (
        "收盘已低于紧邻前根低点，仍在 EMA21 上。此时前低是否已经是一次有效退出？",
        COMMON,
        "假如后来才收破 EMA21，届时它会独立触发、把未完成减仓升级为全清，还是仍需别的确认？只说明规则，不假定后续行情。",
    )),
    Case("H3", "2026-01-26 09:30", (False, False),
         "原持 4 手多仓，此前因本题以外的保护已减 1 手，现余 3 手。确认的前低退出计数为 0，无待成交退出。", (
        "在这一截点，你能确认区间或背离中的哪一项？若画区间，请指出上沿和下沿、何时成立、失守看盘中还是收盘。",
        "若认定背离，请指出比较哪两个已完成时点，用 DIF、DEA 还是柱值，以及哪一根才确认。标记的两点只是原始行情参照。",
        COMMON,
    ), ("2026-01-23 22:15", "2026-01-26 09:15")),
)
CONTEXT = 34
FINAL_TRADING_DAY = "2026-02-05"


def select_case(case, tape, rank1):
    index = next(i for i, bar in enumerate(tape) if local(bar).strftime("%Y-%m-%d %H:%M") == case.cutoff)
    history = tape[index - CONTEXT + 1:index + 1]
    if (len(history) != CONTEXT
            or any(not rank1["selected_since"] <= bar["trading_day"] <= FINAL_TRADING_DAY for bar in history)
            or any(bar["trading_day"] > rank1["selected_through"] for bar in history)
            or any(local(b) <= local(a) for a, b in zip(history, history[1:]))):
        raise ValueError("HOLDING_CASE_ARCHIVE_WINDOW")
    previous, current = history[-2:]
    close = Decimal(current["close"])
    facts = close < Decimal(previous["low"]), close < Decimal(str(current["ema"]))
    if facts != case.expected or any(row[key] is None for row in history for key in ("ema", "dif", "dea", "hist")):
        raise ValueError("HOLDING_CASE_FACT_MISMATCH")
    references = tuple(next(i for i, bar in enumerate(history) if local(bar).strftime("%Y-%m-%d %H:%M") == stamp)
                       for stamp in case.references)
    if any(i >= len(history) - 1 for i in references):
        raise ValueError("HOLDING_CASE_REFERENCE_NOT_PRIOR")
    return history, references


def draw(case, bars, references, target):
    import matplotlib

    matplotlib.use("Agg")
    from matplotlib import font_manager, pyplot as plt
    from matplotlib.patches import Rectangle

    font = font_manager.FontProperties(fname="/System/Library/Fonts/Hiragino Sans GB.ttc")
    up, down, ema_color, dif_color, dea_color = "#ad2845", "#117965", "#4452a4", "#075984", "#a55013"
    previous, current = bars[-2:]
    fig, (price, macd, volume) = plt.subplots(
        3, 1, figsize=(12.7, 8.4), sharex=True, facecolor="white",
        gridspec_kw={"height_ratios": (2.35, 1.45, 1)}, layout="constrained",
    )
    price.set_title(f"持仓题 {case.code}   焦煤 {CONTRACT} · 15 分钟\n"
                    f"北京时间 {case.cutoff}   截至当根完成", loc="left", fontproperties=font, fontsize=16, pad=13)
    price.set_title(f"交易日 {current['trading_day']}\n"
                    f"收盘 {Decimal(current['close']):.1f}   前根低点 {Decimal(previous['low']):.1f}   "
                    f"EMA21 {current['ema']:.2f}", loc="right", fontproperties=font, fontsize=10, pad=13)

    for index, row in enumerate(bars):
        opening, high, low, close, lots = (float(row[k]) for k in ("open", "high", "low", "close", "volume"))
        color = up if close >= opening else down
        price.vlines(index, low, high, color=color, linewidth=1)
        price.add_patch(Rectangle((index - .30, min(opening, close)), .60, max(abs(close - opening), .05), color=color))
        volume.bar(index, lots / 1000, color=color, width=.61)
    price.plot([row["ema"] for row in bars], color=ema_color, label="EMA21", linewidth=1.25)
    price.hlines(float(previous["low"]), CONTEXT - 2.5, CONTEXT - .48, color="#754b23", linestyle="--",
                 linewidth=1.1, label="前根低点")
    macd.bar(range(CONTEXT), [row["hist"] for row in bars], width=.62,
             color=["#c56279" if row["hist"] >= 0 else "#519580" for row in bars], alpha=.55, label="MACD 柱")
    macd.plot([row["dif"] for row in bars], color=dif_color, label="DIF", linewidth=1.4)
    macd.plot([row["dea"] for row in bars], color=dea_color, label="DEA", linewidth=1.4)
    macd.axhline(0, color="#626d78", linewidth=.8, linestyle="--", label="零轴")
    volume.set_title(f"本根 {Decimal(current['volume']):,.0f} 手   前根 {Decimal(previous['volume']):,.0f} 手",
                     loc="right", fontproperties=font, fontsize=10)
    for number, index in enumerate(references, start=1):
        row = bars[index]
        top = float(row["high"])
        price.scatter([index], [top], s=32, facecolor="white", edgecolor="#222b36", zorder=6)
        price.annotate(f"参照 {number}", (index, top), xytext=(0, 10), textcoords="offset points",
                       ha="center", fontsize=9, fontproperties=font)
        macd.scatter([index], [row["dif"]], s=32, facecolor="white", edgecolor=dif_color, zorder=6)
    for panel in (price, macd):
        panel.legend(loc="upper left", frameon=False, ncols=4, prop=font)
    for panel, label in zip((price, macd, volume), ("价格", "MACD", "成交量（千手）"), strict=True):
        panel.set_ylabel(label, fontproperties=font, fontsize=11)
        panel.axvspan(CONTEXT - 1.47, CONTEXT - .53, facecolor="#efaf37", alpha=.14, linewidth=0)
        panel.set_xlim(-.5, CONTEXT - .47)
        panel.set_axisbelow(True)
        panel.grid(axis="y", color="#dfe4e8", linewidth=.65)
        panel.spines[["top", "right"]].set_visible(False)
    price.margins(y=.15)
    ticks = (0, 5, 10, 15, 20, 25, 29, CONTEXT - 1)
    volume.set_xticks(ticks, [local(bars[i]).strftime("%m-%d\n%H:%M") for i in ticks])
    with target.open("xb") as stream:
        fig.savefig(stream, format="png", dpi=150, facecolor="white")
    plt.close(fig)


def question_record(materials, source):
    lines = [
        "# 苏冰 Original 第六批 · 持仓与退出图题",
        "",
        "三个情境独立。都假设先前已完成开仓，仍由焦煤 JM2605 的 15 分钟管理。每题单独展示图和仓位前提，原样保存回答、时刻及图哈希。",
        "截点为北京时间完成 K 线端点。每图 34 根、只到当根，按实际完成顺序排列，休市期间没有额外 K 线。图中手数情境为研究假设，行情归档没有提供订单或成交。",
        "",
    ]
    for case, bars, references, target in materials:
        previous, current = bars[-2:]
        lines.extend([
            f"## {case.code} · {case.cutoff}", "", f"[当根截点图]({target.name})", "", case.position, "",
            f"交易日 {current['trading_day']}。当根收盘 {Decimal(current['close']):.1f}，"
            f"紧邻前根 {local(previous):%m-%d %H:%M} 最低 {Decimal(previous['low']):.1f}，"
            f"当根 EMA21 {current['ema']:.6f}。",
            "",
        ])
        if references:
            lines.extend(["| 原始参照 | 时间 | 最高价 | DIF | DEA | MACD 柱 |", "| --- | --- | ---: | ---: | ---: | ---: |"])
            for number, index in enumerate(references, start=1):
                row = bars[index]
                lines.append(f"| {number} | {local(row):%m-%d %H:%M} | {Decimal(row['high']):.1f} | "
                             f"{row['dif']:.6f} | {row['dea']:.6f} | {row['hist']:.6f} |")
            lines.append("")
        lines.extend(f"{number}. {question}" for number, question in enumerate(case.questions, start=1))
        lines.extend(["", f"图 SHA-256 `{digest(target)}`。", ""])
    lines.extend([
        "## 归档身份", "",
        f"实月 15m 源 SHA-256 `{source['15m.json']}`，原归档指标 SHA-256 `{source['indicator_rows.json']}`，"
        f"rank1 索引 SHA-256 `{MAPPING_SHA}`。复用已审归档，超出 2026-02-05 的行情未纳入。",
    ])
    return "\n".join(lines) + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / "output/subing-original-batch6/holding")
    args = parser.parse_args()
    rows, rank1, source = load_source()
    material = [(case, *select_case(case, rows["15m"], rank1), args.output / f"{case.code}.png") for case in CASES]
    histories = [set(local(bar) for bar in bars) for _, bars, _, _ in material]
    if any(left & right for index, left in enumerate(histories) for right in histories[index + 1:]):
        raise ValueError("HOLDING_CASE_WINDOWS_OVERLAP")
    questions = args.output / "questions.md"
    if questions.exists() or any(target.exists() for _, _, _, target in material):
        parser.error("HOLDING_CASE_OUTPUT_EXISTS")
    args.output.mkdir(parents=True, exist_ok=True)
    for case, bars, references, target in material:
        draw(case, bars, references, target)
    with questions.open("x", encoding="utf-8") as stream:
        stream.write(question_record(material, source))


if __name__ == "__main__":
    main()
