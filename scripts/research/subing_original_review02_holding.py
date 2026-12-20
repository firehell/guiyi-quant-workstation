"""Build owner-review holding figures from the already open JM2605 archive."""

import argparse
from dataclasses import asdict, replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

from app.market_data.research_inputs import _wire
from guiyi_quant import subing_original_jm_research_v3 as holding
from guiyi_quant import subing_original_structure_review as structure
from guiyi_quant.subing_original.decision import DecisionFrame
from guiyi_quant.subing_original.exits import ExitObservation, ExitState, JM_15M_LONG_EXIT_V2
from guiyi_quant.subing_original.holding import HoldingPeriod, JM_LONG_15M_HANDOVER
from scripts.research import subing_original_jm_calibration as archive
from scripts.research.subing_original_batch6 import encoded, publish


START = "2025-12-11"
THROUGH = "2026-02-05"
TICK = timedelta(microseconds=1)
OUTPUT = archive.ROOT / "output/subing-original-owner-review/02/b"
CONTRACT = archive.CONTRACT
SEGMENT = "jm2605-open-calibration"
FREQUENCIES = ("30m", "60m")
LIMIT = 34


def read_archive():
    import json

    rows, rank1, sources = archive.load_source()
    raw = archive.ARCHIVE / "jm-chart-01/lifecycle/60m.json"
    audit = json.loads((archive.ARCHIVE / "phase-a-closeout-20261022/facts-audit.json").read_bytes())
    raw_data = json.loads(raw.read_bytes())
    mapping = next(row for row in json.loads(archive.MAPPING.read_bytes())["products"] if row["product"] == "jm")
    rank60 = next(row for row in mapping["frequencies"]["60m"] if row["contract"] == CONTRACT)
    keys = ("bar_end", "trading_day", "open", "high", "low", "close", "volume")
    if (
        archive.digest(raw) != audit["source_sha256"]["60m.json"] or raw_data["request_identity"]["contract"] != CONTRACT
        or len(rows["60m"]) != audit["validated_rows"]["60m"] or rank60["market_status"] != "VERIFIED"
        or any(any(a[k] != b[k] for k in keys) for a, b in zip(raw_data["bars"], rows["60m"], strict=True))
        or any(tape[-1]["trading_day"] != THROUGH for tape in rows.values())
        or any(not (item["selected_since"] <= START <= THROUGH <= item["selected_through"]) for item in (rank1, rank60))
    ):
        raise ValueError("REVIEW02_ARCHIVE_IDENTITY_UNPROVEN")
    return rows, {**sources, "60m.json": audit["source_sha256"]["60m.json"], "rank1": archive.MAPPING_SHA}


def dec(row, field):
    return Decimal(str(row[field])) if row[field] is not None else None


def end(row):
    return datetime.fromisoformat(row["bar_end"])


def prices(tape, at):
    return (dec(tape[at], "close"), dec(tape[at - 1], "low"), dec(tape[at], "ema"))


def factor_points(tape, frequency):
    state = structure.initial_state("jm", CONTRACT, frequency, SEGMENT)
    output = []
    for index, row in enumerate(tape):
        cutoff = end(row)
        bar = structure.ReviewBar(
            "jm", CONTRACT, frequency, SEGMENT, cutoff, cutoff + TICK, end(tape[index - 1]) if index else None,
            *(dec(row, field) for field in ("high", "low", "close", "dif", "dea")),
        )
        state, point = structure.step(state, bar)
        output.append(point)
    return output


def _protects(tape, index, *, strictly_above_ema=False):
    close, low, ema = prices(tape, index)
    return close >= low and (close > ema if strictly_above_ema else close >= ema)


def _previous_low_only(tape, index):
    close, low, ema = prices(tape, index)
    return ema < close < low


def _ema_only(tape, index):
    close, low, ema = prices(tape, index)
    return low < close < ema and dec(tape[index - 1], "close") >= dec(tape[index - 1], "ema")


def actual_candidates(tapes, points):
    tape = tapes["30m"]
    eligible = [i for i, bar in enumerate(tape) if START <= bar["trading_day"] <= THROUGH]
    box = next(i for i in eligible if points["30m"][i].first_close_below_range)
    box_known = next(i for i in eligible if points["30m"][i].bar_end == points["30m"][box].known_range.lower_proof.confirmed_bar_end)
    death = next(i for i in eligible if points["30m"][i].later_death_top
                 and _protects(tape, i, strictly_above_ema=True))
    proof = points["30m"][death].later_death_top
    top_known = next(i for i in eligible if points["30m"][i].bar_end == proof.confirmed_bar_end)
    first_lows = {i for i in eligible if _previous_low_only(tape, i)}
    first, second = next(
        (i, j) for i in sorted(first_lows) for j in range(i + 2, i + 5)
        if j in first_lows and all(_protects(tape, k) for k in range(i + 1, j))
    )
    before_death = next(
        i for i in range(death - 1, death - 9, -1)
        if i in first_lows and all(_protects(tape, j) for j in range(i + 1, death))
    )
    hourly = tapes["60m"]
    ema = next(
        i for i, row in enumerate(hourly) if START <= row["trading_day"] <= THROUGH
        and _ema_only(hourly, i)
    )
    return {"B8": ("30m", box_known, box), "B9": ("30m", top_known, death), "B10": ("30m", first, second),
            "B11": ("30m", before_death, death), "B12": ("60m", ema)}


def position(tape, index, frequency, quantity):
    before = end(tape[index - 1]) + TICK
    period = HoldingPeriod("15m", frequency, before, JM_LONG_15M_HANDOVER if frequency == "30m" else holding.HANDOVER_60M)
    technical = ExitState(f"review02-given-{frequency}-{index}", "jm", CONTRACT, "LONG", frequency, before,
                          rule_version=JM_15M_LONG_EXIT_V2)
    return holding.JmResearchState(
        "jm", CONTRACT, before, quantity=quantity, period=period, exit_state=technical,
        holding_progress=holding.HoldingProgress(last_close=dec(tape[index - 1], "close")),
    )


def decision(state, tape, points, index, frequency, *, apply_structure=False):
    close, low, ema = prices(tape, index)
    cutoff = end(tape[index])
    point = points[index]
    bar = ExitObservation(
        "jm", CONTRACT, frequency, cutoff, cutoff + TICK, close, end(tape[index - 1]), low,
        ema21=ema, raw_macd_cross=point.cross == "DEATH",
    )
    proof = point.later_death_top or point.newly_confirmed_top
    known_range = point.known_range.lower_proof if point.first_close_below_range else None
    return holding.advance_jm_research(
        state, DecisionFrame(bar.confirmed_at, exit=bar), range_lower=known_range if apply_structure else None,
        top_divergence=proof if apply_structure else None,
    ).decision


def _snapshot(step):
    return {"status": step.status, "quantity_before_simulated_execution": step.state.quantity,
            "reasons": step.reasons, "intent": asdict(step.exit) if step.exit is not None else None}


def _outcome(step):
    return (step.exit.action, step.exit.quantity) if step.exit is not None else (None, None)


def verify_scenarios(tapes, points, cases):
    results = {}
    for key, (frequency, *cutoffs) in cases.items():
        tape, tape_points = tapes[frequency], points[frequency]
        first, last = cutoffs[0], cutoffs[-1]
        if key in ("B10", "B11"):
            opening = decision(position(tape, first, frequency, 4), tape, tape_points, first, frequency)
            if _outcome(opening) != ("REDUCE", 1):
                raise ValueError("REVIEW02_FIRST_REDUCTION_CHANGED")
            # The scenario supplies the already reduced position without fabricating a fill.
            held = replace(opening.state, quantity=3, exit_state=replace(
                opening.state.exit_state, pending=None, reduced_once=True,
            ))
            projected = []
            for index in range(first + 1, last + 1):
                current = decision(held, tape, tape_points, index, frequency, apply_structure=key == "B11")
                projected.append({"bar_end": end(tape[index]), **_snapshot(current)})
                held = current.state
            expected = ("CLEAR", 3) if key == "B10" else (None, None)
            if _outcome(current) != expected or key == "B11" and "SUBSEQUENT_REDUCTION_UNCONFIRMED" not in current.reasons:
                raise ValueError("REVIEW02_SECOND_REDUCTION_CHANGED")
            results[key] = {"first_decision": _snapshot(opening), "remainder_is_given": True, "path": projected}
        else:
            current = decision(position(tape, last, frequency, 4), tape, tape_points, last, frequency,
                               apply_structure=key in ("B8", "B9"))
            if _outcome(current) != (("REDUCE", 1) if key == "B9" else ("CLEAR", 4)):
                raise ValueError("REVIEW02_GIVEN_POSITION_DECISION_CHANGED")
            results[key] = _snapshot(current)
    return results


def time_label(tape, index):
    return archive.local(tape[index]).strftime("%m-%d %H:%M")


TEXT = {
    "B8": (
        "这段30分钟震荡箱的下沿和首次收破",
        "首图只判断区间。11:30前另给定4手多仓，由30分钟管理。11:00已经在均线下，11:30仍在均线下，并首次收破候选箱体下沿。",
        "认可图中自动标出的箱体成立时点、上沿和下沿，11:30是该箱体首次收破下沿。给定当时仍有4手且已低于30分钟EMA21，一次全平。",
    ),
    "B9": (
        "独立顶背离从哪根开始可以确认",
        "首图只观察结构，第二个高点右侧两根已完成。死叉前另给定4手多仓、此前未减仓；这不代表此前一直持有。与B11共用死叉行情，仓位前提不同。",
        "认可首图标出的两个已完成高点、DIF对比和第二高点确认时点。先观察，等次图的30分钟死叉完成且EMA21和前低仍守住，首次减1手。",
    ),
    "B10": (
        "第一次前低失守与回弹后的第二次",
        "假设首图前已有30分钟管理的4手多仓，前低退出计数为零。两张图之间有2根完成线守住各自前低；先减1手已经成交、余3手是题设。",
        "认可首图与次图分别是这个持仓段的第一次和第二次有效前低收破。中间两根守住前低不重置计数，次图一次全平余3手。",
    ),
    "B11": (
        "已按前低减过一次，后来独立顶背离死叉",
        "与B9共用同一死叉行情。此题假设首图因前低收破已减1手并成交，余3手，之后到次图前没有再破前低或EMA21。",
        "这根独立顶背离死叉仍可再减1手，余2手。第一笔是前低保护，第二笔是独立背离保护，不当成第二次收破前低，也不先按3手重新取四分之一。",
    ),
    "B12": (
        "60分钟完成根只收破自身EMA21",
        "假设已完成15→30→60分钟交接、60分钟现持4手，无待退出。图中当根收破60分钟EMA21，仍高于紧邻前低。先前交接及持仓都是题设。",
        "认可此处使用60分钟本周期均线作为保护。只要这一根完成收盘已严格跌破60分钟EMA21，就一次提出全平余4手。",
    ),
}


def png(tape, index, frequency, item, labels, target):
    import matplotlib

    matplotlib.use("Agg")
    from matplotlib import font_manager, pyplot as plt
    from matplotlib.patches import Rectangle

    font = font_manager.FontProperties(fname="/System/Library/Fonts/Hiragino Sans GB.ttc")
    start = max(0, index - LIMIT + 1)
    visible = tape[start:index + 1]
    fig, (price, osc, volume) = plt.subplots(
        3, 1, figsize=(12.8, 7.9), sharex=True, facecolor="white", layout="constrained",
        gridspec_kw={"height_ratios": (2.4, 1.35, 0.95)},
    )
    close, prior_low, ema = prices(tape, index)
    price.set_title(f"{item} · 焦煤 {CONTRACT} · {frequency[:-1]} 分钟\n"
                    f"截至北京时间 {archive.local(tape[index]):%Y-%m-%d %H:%M} 完成根",
                    loc="left", fontproperties=font, fontsize=15)
    price.set_title(f"收盘 {close:.1f}   前低 {prior_low:.1f}   EMA21 {ema:.2f}", loc="right", fontproperties=font,
                    fontsize=11)
    for i, row in enumerate(visible):
        op, high, low, cl, qty = (float(row[field]) for field in ("open", "high", "low", "close", "volume"))
        color = "#af2a49" if cl >= op else "#087665"
        price.vlines(i, low, high, color=color, linewidth=1)
        price.add_patch(Rectangle((i - .29, min(op, cl)), .58, max(abs(op - cl), .04), color=color))
        volume.bar(i, qty / 1000, color=color, width=.62)
    price.plot([row["ema"] for row in visible], color="#3d55a3", linewidth=1.4, label="EMA21")
    n = len(visible)
    price.hlines(float(prior_low), n - 2.5, n - .52, color="#9e4b28", linewidth=1.1, linestyle=":", label="紧邻前低")
    for level, text, from_at in labels.get("levels", ()):
        first_x = max(0, next((i for i, row in enumerate(visible) if end(row) >= from_at), 0))
        price.hlines(float(level), first_x, n - .52, color="#805826", linewidth=1.2, linestyle="--", label=text)
    osc.plot([row["dif"] for row in visible], color="#125682", label="DIF", linewidth=1.5)
    osc.plot([row["dea"] for row in visible], color="#a24b15", label="DEA", linewidth=1.4)
    osc.bar(range(n), [row["hist"] for row in visible], color="#9ab8b9", label="MACD 柱", width=.62)
    osc.axhline(0, color="#596772", linewidth=.8, linestyle="--")
    for at, name in labels.get("markers", ()):
        for i, row in enumerate(visible):
            if end(row) == at:
                peak = float(row["high"])
                price.scatter(i, peak, facecolor="white", edgecolor="#252c39", zorder=4, s=23)
                price.annotate(name, (i, peak), xytext=(0, 10), textcoords="offset points", ha="center",
                               fontproperties=font, fontsize=8)
                osc.scatter(i, row["dif"], facecolor="white", edgecolor="#125682", zorder=4, s=23)
    for panel, name in zip((price, osc, volume), ("价格", "MACD", "成交量（千手）"), strict=True):
        panel.grid(axis="y", color="#dce3e7", linewidth=.6)
        panel.set_ylabel(name, fontproperties=font)
        panel.set_xlim(-.5, n - .49)
        panel.spines[["top", "right"]].set_visible(False)
        panel.axvspan(n - 1.47, n - .53, color="#eab347", alpha=.15, linewidth=0)
    ticks = (*range(0, n - 3, 5), n - 1)
    volume.set_xticks(ticks, [archive.local(visible[i]).strftime("%m-%d\n%H:%M") for i in ticks])
    price.legend(loc="upper left", prop=font, frameon=False, ncols=4)
    osc.legend(loc="upper left", prop=font, frameon=False, ncols=4)
    price.margins(y=.14)
    footer = labels.get("footer", "真实归档行情 · 仓位和交接是题设 · 没有成交记录")
    fig.supxlabel(footer, fontproperties=font, fontsize=10)
    with target.open("xb") as stream:
        fig.savefig(stream, dpi=138, format="png", facecolor="white")
    plt.close(fig)


def figure_labels(case, cutoff, point, offer):
    if case == "B8":
        box = point.known_range
        return {"levels": ((box.lower_proof.lower, "候选下沿", box.lower_proof.confirmed_bar_end),
                            (box.upper, "候选上沿", box.lower_proof.confirmed_bar_end)),
                "footer": "B8 只在此截点前另给定4手，此前已在EMA21下方" if offer else "B8 此图只判断区间，没有持仓假设"}
    if case in ("B9", "B11"):
        proof = point.later_death_top
        footer = ("B9 死叉前另给定4手、此前未减仓" if offer else "B9 此图仅观察结构，没有仓位前提") if case == "B9" else (
            "B11 题设减仓1手、此图不表示已成交" if not offer else "B11 题设前低减1手已成交、现余3手"
        )
        markers = () if cutoff < proof.confirmed_bar_end else (
            (proof.first_bar_end, "高点一"), (proof.second_bar_end, "高点二"), (proof.confirmed_bar_end, "确认时点"),
        )
        return {"markers": markers, "footer": footer}
    return {}


def capture(output):
    rows, sources = read_archive()
    points = {frequency: factor_points(rows[frequency], frequency) for frequency in FREQUENCIES}
    cases = actual_candidates(rows, points)
    comparisons = verify_scenarios(rows, points, cases)
    output.mkdir(parents=True, exist_ok=False)
    lock = {
        "locked_at": datetime.now(UTC), "historical_clock": "COMPLETED_ENDPOINT_PROXY",
        "scope": {"periods": {"range": ["30m", "60m"], "top_divergence": ["15m", "30m", "60m"]},
                  "trading_days": [START, THROUGH], "data_use": "OPEN_CALIBRATION_ONLY", "simulated_fills_created": False},
        "sources": sources, "factor_policy": structure.POLICY, "decision_policy": holding.POLICY,
        "code_sha256": {
            str(path.relative_to(archive.ROOT)): archive.digest(path)
            for path in map(lambda name: Path(name).resolve(), (structure.__file__, holding.__file__, __file__))
        },
        "cases": {
            key: {
                "frequency": frequency, "cutoffs": [end(rows[frequency][i]) for i in cutoffs],
                "factor_at_cutoff": [asdict(points[frequency][i]) for i in cutoffs],
                "comparison_with_given_position": comparisons[key],
            } for key, (frequency, *cutoffs) in cases.items()
        },
    }
    publish(output / "input-lock.json", encoded(_wire(lock)))
    items = []
    for key, (frequency, *cutoffs) in cases.items():
        tape = rows[frequency]
        images = []
        for sequence, index in enumerate(cutoffs, start=1):
            filename = f"{key.lower()}-{sequence}.png"
            labels = figure_labels(key, end(tape[index]), points[frequency][cutoffs[-1]], index == cutoffs[-1])
            png(tape, index, frequency, key, labels, output / filename)
            images.append(filename)
        title, scenario, draft = TEXT[key]
        source = f"RQData 实月 {CONTRACT} · {frequency} · 北京时间 " + "、".join(time_label(tape, i) for i in cutoffs)
        items.append(dict(id=key, title=title, scenario=scenario, draft=draft, images=images,
                          kind="实图假设", source=source))
    publish(output / "items.json", encoded(items))
    publish(output / "artifact-sha256.json", encoded({
        path.name: archive.digest(path) for path in sorted(output.iterdir()) if path.is_file()
    }))
    return items


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=OUTPUT)
    arguments = parser.parse_args()
    print(f"{len(capture(arguments.output))} review items · {arguments.output}")


if __name__ == "__main__":
    main()
