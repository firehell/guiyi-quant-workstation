"""Render two cutoff-only JM2605 entry calibration charts from the audited physical archive."""

import argparse
from decimal import Decimal
from itertools import pairwise
import json
from pathlib import Path

from guiyi_quant.indicators.subing_macd import cross_point
from scripts.research.subing_original_jm_calibration import (
    CONTRACT, GROUPS, MAPPING_SHA, ROOT, digest, load_source, local,
)


CUTOFF_DAY = "2026-02-05"
REFERENCE_HEIGHT = Decimal("12.835508")
CONTEXT = 28
DEFAULT_OUTPUT = ROOT / "output/subing-original-batch6/entry"
MAC_FONT = Path("/System/Library/Fonts/Hiragino Sans GB.ttc")


def select_cases(rows, rank1):
    prior_examples = {
        at for group in GROUPS.values() for _, frequency, at in group if frequency == "15m"
    } | {"2025-12-29 22:45"}
    since = rank1["selected_since"]
    through = min(CUTOFF_DAY, rank1["selected_through"])
    bars = rows["15m"]
    eligible = []
    for index, (previous, current) in enumerate(pairwise(bars), start=1):
        day = current["trading_day"]
        if not since <= day <= through or index < CONTEXT - 1:
            continue
        at = local(current)
        if at.strftime("%Y-%m-%d %H:%M") in prior_examples:
            continue
        context = bars[index - CONTEXT + 1:index + 1]
        if context[0]["trading_day"] < since or any(
            row[field] is None for row in context for field in ("ema", "dif", "dea")
        ):
            continue
        point = cross_point((previous["dif"], previous["dea"]), current["dif"], current["dea"])
        prior_volume = Decimal(previous["volume"])
        if point.cross != "GOLDEN" or prior_volume <= 0:
            continue
        daily = next(
            (row for row in reversed(rows["1d"]) if since <= row["trading_day"] < day and local(row) < at),
            None,
        )
        if daily is None or daily["ema"] is None:
            continue
        eligible.append({
            "cutoff": at.isoformat(),
            "trading_day": day,
            "cross_height": point.height,
            "cross_distance_from_zero": abs(point.height),
            "cross_fraction": point.fraction,
            "volume_ratio": Decimal(current["volume"]) / prior_volume,
            "prior_daily": {key: daily[key] for key in ("bar_end", "trading_day", "close", "ema")},
            "context": [{key: row[key] for key in (
                "bar_end", "trading_day", "open", "high", "low", "close", "volume", "ema", "dif", "dea",
            )} for row in context],
        })
    positive_beyond_reference = [
        case for case in eligible if Decimal(str(case["cross_height"])) > REFERENCE_HEIGHT
    ]
    outside_reference = [
        case for case in eligible if Decimal(str(case["cross_distance_from_zero"])) > REFERENCE_HEIGHT
    ]
    far = max(positive_beyond_reference or outside_reference, key=lambda case: case["cross_distance_from_zero"])
    middle = [
        case for case in eligible
        if Decimal("0.5") < case["volume_ratio"] < 1
        and Decimal(case["context"][-1]["close"]) > Decimal(str(case["context"][-1]["ema"]))
        and Decimal(case["prior_daily"]["close"]) > Decimal(str(case["prior_daily"]["ema"]))
    ]
    weak = min(middle, key=lambda case: (
        abs(case["volume_ratio"] - Decimal("0.75")), case["cross_distance_from_zero"], case["cutoff"],
    ))
    far.update(id="S6-A1", image="entry-a1.png", question="这个金叉交点算零轴附近吗？")
    weak.update(
        id="S6-A2", image="entry-a2.png",
        question="这个金叉交点算零轴附近吗？实际量下你会不会开多？只把当根量改为前根等量，其他条件保持原样，你会不会开多？",
        equal_volume_counterfactual={
            "changed_field": "current_volume", "current_volume": weak["context"][-2]["volume"],
        },
    )
    return (far, weak), {
        "eligible_new_golden_crosses": len(eligible),
        "excluded_previous_15m_examples": sorted(prior_examples),
        "positive_crosses_beyond_reference": len(positive_beyond_reference),
        "absolute_crosses_beyond_reference": len(outside_reference),
        "middle_volume_with_both_closes_above_ema21": len(middle),
        "reference_height": str(REFERENCE_HEIGHT),
        "A1": "Prefer a positive crossing beyond the reviewed positive reference. Otherwise choose "
              "the new crossing with the largest absolute distance beyond that reference.",
        "A2": "Require 0.5 < current / previous volume < 1 and both closes above their own EMA21. "
              "Choose the ratio nearest 0.75, then the smaller zero distance, then the earlier cutoff.",
    }


def render(case, target, font_path):
    import matplotlib
    matplotlib.use("Agg")
    from matplotlib import font_manager, pyplot as plt
    from matplotlib.patches import Rectangle

    font = font_manager.FontProperties(fname=font_path)
    red, green, ema, dif, dea = "#ad2845", "#117965", "#4452a4", "#075984", "#a55013"
    fig, (price, macd, volume) = plt.subplots(
        3, 1, figsize=(11.6, 7.6), sharex=True, layout="constrained",
        gridspec_kw={"height_ratios": (2.2, 1.35, 1.0)},
    )
    rows = case["context"]
    current, previous = rows[-1], rows[-2]
    daily = case["prior_daily"]
    at = local({"bar_end": case["cutoff"]})
    price.set_title(
        f"{case['id']}   焦煤 {CONTRACT} · 15 分钟\n北京时间 {at:%Y-%m-%d %H:%M}   截至本根完成 K 线",
        loc="left", fontproperties=font, fontsize=16, pad=10,
    )
    price.set_title(
        f"上一已完成日线 {daily['trading_day']}\n收盘 {Decimal(daily['close']):.1f}   EMA21 {daily['ema']:.2f}",
        loc="right", fontproperties=font, fontsize=11, pad=10,
    )
    for index, row in enumerate(rows):
        opening, high, low, close, lots = (float(row[key]) for key in ("open", "high", "low", "close", "volume"))
        color = red if close >= opening else green
        price.vlines(index, low, high, color=color, linewidth=1)
        price.add_patch(Rectangle((index - .31, min(opening, close)), .62, max(abs(close - opening), .05), color=color))
        volume.bar(index, lots / 1000, color=color, width=.62)
    price.plot([row["ema"] for row in rows], color=ema, label="EMA21", linewidth=1.3)
    macd.plot([row["dif"] for row in rows], color=dif, label="DIF", linewidth=1.4)
    macd.plot([row["dea"] for row in rows], color=dea, label="DEA", linewidth=1.4)
    macd.axhline(0, color="#647081", linewidth=.8, linestyle="--", label="零轴")
    macd.scatter(len(rows) - 2 + case["cross_fraction"], case["cross_height"],
                 s=42, facecolor="white", edgecolor="#202a35", linewidth=1.4, zorder=5)
    macd.set_title(
        f"金叉交点 {case['cross_height']:+.4f}   距零轴 {case['cross_distance_from_zero']:.4f}"
        f"   当根 DIF {current['dif']:+.4f}   DEA {current['dea']:+.4f}",
        loc="right", fontproperties=font, fontsize=10,
    )
    volume.set_title(
        f"本根 {Decimal(current['volume']):,.0f} 手   前根 {Decimal(previous['volume']):,.0f} 手"
        f"   量比 {case['volume_ratio']:.3f}",
        loc="right", fontproperties=font, fontsize=10,
    )
    ticks = (0, 5, 10, 15, 20, 24, 27)
    volume.set_xticks(ticks, [local(rows[index]).strftime("%m-%d\n%H:%M") for index in ticks])
    for ax in (price, macd):
        ax.legend(loc="upper left", frameon=False, ncols=3, prop=font)
    for ax, label in zip((price, macd, volume), ("价格", "MACD", "成交量（千手）"), strict=True):
        ax.set_ylabel(label, fontproperties=font)
        ax.axvspan(len(rows) - 1.5, len(rows) - .49, color="#f0b748", alpha=.17, linewidth=0)
        ax.set_xlim(-.55, len(rows) - .42)
        ax.grid(axis="y", color="#dfe4e8", linewidth=.65)
        ax.spines[["top", "right"]].set_visible(False)
    with target.open("xb") as stream:
        fig.savefig(stream, format="png", dpi=150, facecolor="white")
    plt.close(fig)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--font", type=Path, default=MAC_FONT, help="Chinese TrueType font")
    args = parser.parse_args()
    rows, rank1, source = load_source()
    cases, selection = select_cases(rows, rank1)
    args.output.mkdir(parents=True, exist_ok=False)
    for case in cases:
        target = args.output / case["image"]
        render(case, target, args.font)
        case["image_sha256"] = digest(target)
    report = {
        "contract": CONTRACT, "frequency": "15m", "last_eligible_trading_day": CUTOFF_DAY,
        "time_basis": "historical_completed_bar_endpoint_not_observed_first_availability",
        "source_sha256": {**source, "rank1_mapping": MAPPING_SHA},
        "rank1_window": [rank1["selected_since"], rank1["selected_through"]],
        "selection": selection, "cases": cases,
    }
    with (args.output / "facts.json").open("x", encoding="utf-8") as stream:
        json.dump(report, stream, ensure_ascii=False, indent=2, allow_nan=False, default=str)
        stream.write("\n")
    print(args.output)


if __name__ == "__main__":
    main()
