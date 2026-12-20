"""Seal and plot a cutoff-only JM2605 30m holding question from the old calibration archive."""

from argparse import ArgumentParser
from dataclasses import asdict
from datetime import UTC, datetime
from decimal import Decimal
import json
from pathlib import Path

from guiyi_quant import subing_original_jm_research
from guiyi_quant import subing_original_entry_v4
from guiyi_quant.subing_original.decision import DecisionFrame, DecisionState
from guiyi_quant.subing_original.exits import ExitState, JM_15M_LONG_EXIT_V2
from guiyi_quant.subing_original.holding import HoldingPeriod, JM_LONG_15M_HANDOVER
from scripts.research import subing_original_full_blind_holding as blind
from scripts.research import subing_original_jm_calibration as archive
from scripts.research.subing_original_batch6 import digest, encoded, publish


START = "2026-01-05"
THROUGH = "2026-02-05"
CONTEXT_BARS = 34
ASSUMED_POSITION = (
    "假设 15 分钟开多后已经交给 30 分钟管理，余仓 4 手，此前有效前低退出次数为 0，无待成交退出。"
)


def select_question():
    rows, rank1, hashes = archive.load_source()
    tape = rows["30m"]
    if any(archive.local(left) >= archive.local(right) for left, right in zip(tape, tape[1:])):
        raise ValueError("JM_PREVIOUS_LOW_ARCHIVE_ORDER")
    for index, (previous, current) in enumerate(zip(tape, tape[1:]), start=1):
        if not START <= current["trading_day"] <= THROUGH:
            continue
        context = tape[index - CONTEXT_BARS + 1:index + 1]
        if len(context) != CONTEXT_BARS or any(
            not rank1["selected_since"] <= row["trading_day"] <= rank1["selected_through"]
            or any(row[key] is None for key in ("ema", "dif", "dea", "hist"))
            for row in context
        ):
            raise ValueError("JM_PREVIOUS_LOW_CONTEXT_UNPROVEN")
        close, ema, low = Decimal(current["close"]), Decimal(str(current["ema"])), Decimal(previous["low"])
        if ema < close < low:
            return {
                "contract": archive.CONTRACT,
                "frequency": "30m",
                "selection": {
                    "first_matching_chronological_completed_bar": True,
                    "trading_day_from": START,
                    "trading_day_through": THROUGH,
                    "predicate": "EMA21 < completed_close < previous_completed_low",
                },
                "source_sha256": {"30m": hashes["30m.json"], "indicators": hashes["indicator_rows.json"],
                                  "rank1": archive.MAPPING_SHA},
                "cutoff": archive.local(current).isoformat(),
                "trading_day": current["trading_day"],
                "price_facts": {"close": str(close), "ema21": str(ema), "previous_low": str(low)},
                "position_premise": ASSUMED_POSITION,
                "context": context,
            }
    raise ValueError("JM_PREVIOUS_LOW_CALIBRATION_SAMPLE_MISSING")


def model_lock(question):
    blind.verify_core()
    previous, current = question["context"][-2:]
    prior_at = datetime.fromisoformat(previous["bar_end"])
    cutoff = datetime.fromisoformat(current["bar_end"])
    handed_at = prior_at + blind.TIME_TICK
    position = HoldingPeriod("15m", "30m", handed_at, JM_LONG_15M_HANDOVER)
    technical = ExitState(
        "question-hypothesis-jm2605", "jm", archive.CONTRACT, "LONG", "30m", handed_at,
        rule_version=JM_15M_LONG_EXIT_V2,
    )
    state = DecisionState("jm", archive.CONTRACT, handed_at, quantity=4, period=position, exit_state=technical)
    fact = blind.technical_observation(
        [{**row, "ema21": row["ema"]} for row in (previous, current)],
        "30m", cutoff + blind.TIME_TICK,
    )
    frame = DecisionFrame(fact.confirmed_at, exit=fact)
    result = subing_original_jm_research.advance_jm_research(state, frame).decision
    return blind._wire({
        "question": question,
        "position_mode": "ASSUMED_POSITION_ONLY",
        "assumed_prior_effective_previous_low_exits": 0,
        "model_source": {
            "frozen_model_commit": blind.MODEL,
            "research_decision_sha256": digest(Path(subing_original_jm_research.__file__).read_bytes()),
            "research_entry_sha256": digest(Path(subing_original_entry_v4.__file__).read_bytes()),
            "question_source_sha256": digest(Path(__file__).read_bytes()),
        },
        "model_input": {"state": {**asdict(state), "fill_ids": sorted(state.fill_ids)}, "frame": asdict(frame)},
        "model_decision": blind.decision_view(result),
    })


def render(question, target):
    import matplotlib

    matplotlib.use("Agg")
    from matplotlib import font_manager, pyplot as plt
    from matplotlib.patches import Rectangle

    font = font_manager.FontProperties(fname="/System/Library/Fonts/Hiragino Sans GB.ttc")
    blue, orange = "#4452a4", "#955617"
    rows, facts = question["context"], question["price_facts"]
    end = len(rows) - 1
    fig, (price, macd, volume) = plt.subplots(
        3, 1, figsize=(12.7, 8.4), sharex=True, facecolor="white",
        gridspec_kw={"height_ratios": (2.4, 1.3, 1)}, layout="constrained",
    )
    cutoff = datetime.fromisoformat(question["cutoff"])
    price.set_title(f"焦煤 {question['contract']} · 30 分钟持仓题\n"
                    f"北京时间 {cutoff:%Y-%m-%d %H:%M}   交易日 {question['trading_day']}",
                    loc="left", fontproperties=font, fontsize=16, pad=10)
    price.set_title(f"收盘 {float(facts['close']):.1f}   前根低点 {float(facts['previous_low']):.1f}\n"
                    f"EMA21 {float(facts['ema21']):.2f}", loc="right", fontproperties=font, fontsize=11, pad=10)
    for index, row in enumerate(rows):
        opening, high, low, close, lots = (float(row[key]) for key in ("open", "high", "low", "close", "volume"))
        color = "#ad2845" if close >= opening else "#117965"
        price.vlines(index, low, high, color=color, linewidth=1)
        price.add_patch(Rectangle((index - .30, min(opening, close)), .60, max(abs(close - opening), .05), color=color))
        volume.bar(index, lots / 1000, color=color, width=.62)
    price.plot([row["ema"] for row in rows], color=blue, linewidth=1.3, label="EMA21")
    price.hlines(float(facts["previous_low"]), end - 1.5, end + .48, color=orange, linestyle="--", label="前根低点")
    price.scatter(end, float(facts["close"]), edgecolor="#222b36", facecolor="white", s=28, zorder=5)
    macd.bar(range(len(rows)), [row["hist"] for row in rows], color="#9bb8bb", width=.62, label="MACD 柱")
    macd.plot([row["dif"] for row in rows], color="#075984", linewidth=1.25, label="DIF")
    macd.plot([row["dea"] for row in rows], color=orange, linewidth=1.25, label="DEA")
    macd.axhline(0, color="#626d78", linewidth=.8, linestyle="--")
    for panel in (price, macd):
        panel.legend(loc="upper left", frameon=False, ncols=3, prop=font)
    for panel, label in zip((price, macd, volume), ("价格", "MACD", "成交量（千手）"), strict=True):
        panel.set_ylabel(label, fontproperties=font, fontsize=11)
        panel.axvspan(end - .48, end + .48, facecolor="#efaf37", alpha=.15, linewidth=0)
        panel.set_xlim(-.5, end + .5)
        panel.set_axisbelow(True)
        panel.grid(axis="y", color="#dfe4e8", linewidth=.65)
        panel.spines[["top", "right"]].set_visible(False)
    ticks = (0, 5, 10, 15, 20, 25, 29, end)
    volume.set_xticks(ticks, [archive.local(rows[i]).strftime("%m-%d\n%H:%M") for i in ticks])
    fig.supxlabel(f"{ASSUMED_POSITION}归档仅提供行情。", fontproperties=font, fontsize=10)
    with target.open("xb") as stream:
        fig.savefig(stream, format="png", dpi=150, facecolor="white")
    plt.close(fig)


def capture(output):
    sealed = model_lock(select_question())
    output.mkdir(parents=True, exist_ok=True)
    lock, chart = output / "question-lock.json", output / "question.png"
    if lock.exists():
        existing = json.loads(lock.read_bytes())
        existing.pop("locked_at")
        if existing != sealed:
            raise ValueError("JM_PREVIOUS_LOW_EXISTING_LOCK_CONFLICT")
    else:
        publish(lock, encoded({"locked_at": datetime.now(UTC).isoformat(), **sealed}))
    render(json.loads(lock.read_bytes())["question"], chart)
    publish(output / "chart-sha256.json", encoded({
        "lock_sha256": digest(lock.read_bytes()), "image_sha256": digest(chart.read_bytes()),
    }))
    return chart


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    print(capture(args.output))


if __name__ == "__main__":
    main()
