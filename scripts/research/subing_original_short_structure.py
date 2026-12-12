"""Recompute short structural hypotheses on the already opened JM2605 training tape."""

import argparse
from collections import Counter
from dataclasses import asdict, replace
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

from app.market_data.research_inputs import _wire, payload_hash
from guiyi_quant import subing_original_short_structure as short
from guiyi_quant.subing_original.holding import HoldingObservation
from scripts.research import subing_original_clock_check as source
from scripts.research import subing_original_jm_calibration as archive
from scripts.research import subing_original_review02_holding as chart
from scripts.research import subing_original_short_study as holding


OUTPUT = archive.ROOT / "output/subing-original-short-09/structure/report-v2.json"
FREQUENCIES = ("15m", "30m", "60m")
EVENTS = ("bottom", "later_golden_cross", "box_break", "box_reentry")


def _input_bars(rows, frequency):
    previous = None
    for row in rows:
        at = chart.end(row)
        yield short.chart.ReviewBar(
            "jm", archive.CONTRACT, frequency, chart.SEGMENT, at, at + chart.TICK, previous,
            *(chart.dec(row, field) for field in ("high", "low", "close", "dif", "dea")),
        )
        previous = at


def _scan(frequency, inputs, start=None):
    state = short.initial_state("jm", archive.CONTRACT, frequency, chart.SEGMENT) if start is None else start
    points = []
    for bar in inputs:
        state, point = short.step(state, bar)
        points.append(point)
    return state, points


def _verify_prefix(frequency, inputs, complete, final, index):
    length = index + 1
    prefix_state, prefix = _scan(frequency, inputs[:length])
    resumed_state, suffix = _scan(frequency, inputs[length:], prefix_state)
    if prefix != complete[:length] or suffix != complete[length:] or resumed_state != final:
        raise ValueError("SHORT_STRUCTURE_RESTART_OR_PREFIX_MISMATCH")
    return {"through": inputs[index].bar_end, "state_sha256": payload_hash(asdict(prefix_state)),
            "prefix_events_sha256": payload_hash([asdict(point) for point in prefix])}


def _real_inputs():
    _, rows, since, through, hashes, records, days = source.data("training")
    tape = [source.c.blind.recorded_minute(record) for record in records]
    source.frames(rows, since, records, days)
    events, _, _ = source.c._decision_rows(rows, since, hashes)
    sessions = {
        date.fromisoformat(day["day"]): tuple(
            source.c.SessionWindow(datetime.fromisoformat(window["start"]), datetime.fromisoformat(window["end"]))
            for window in day["sessions"]
        )
        for day in days
    }
    coverage = source.c._validate_overlapping_bars(events, tape, sessions)
    multipliers = {minute.execution.bar.trading_day: minute.execution.facts.multiplier for minute in tape}
    return rows, since, through, hashes, Counter(freq for freq, _ in coverage), multipliers


def _higher_context(rows, frequency, frame, opened_at, opened_price, multiplier):
    if frequency == "60m":
        return frame
    higher = FREQUENCIES[FREQUENCIES.index(frequency) + 1]
    cutoff = frame.bar.bar_end
    earlier = next((row for row in reversed(rows[higher]) if opened_at < chart.end(row) < cutoff), None)
    if earlier is None:
        return frame
    at = chart.end(earlier)
    observation = HoldingObservation("jm", archive.CONTRACT, higher, at, at + chart.TICK,
                                     Decimal(earlier["close"]) < Decimal(str(earlier["ema"])))
    observed_gross = (opened_price - frame.bar.close) * Decimal(4) * multiplier
    return replace(frame, higher=observation, gross_floating=observed_gross, mark_at=cutoff)


def _holding_case(rows, frequency, points, trigger, opening_bar_end, multipliers):
    tape = rows[frequency]
    endpoints = {chart.end(row): index for index, row in enumerate(tape)}
    opening_index = endpoints[opening_bar_end]
    opening = tape[opening_index]
    opened_at = opening_bar_end + 2 * chart.TICK
    opened_price = Decimal(opening["close"])
    position = holding._position("jm", archive.CONTRACT, frequency, opened_at, date.fromisoformat(opening["trading_day"]),
                                 identity=f"given-short:{frequency}:{opening_bar_end.isoformat()}")
    trace = []
    for index in range(opening_index + 1, trigger + 1):
        previous, row = tape[index - 1:index + 1]
        frame = holding._markets(previous, row, frequency, archive.CONTRACT)
        frame = _higher_context(rows, frequency, frame, opened_at, opened_price, multipliers[frame.trading_day])
        observed = short.review_holding(position, frame, points[index])
        actual = observed.existing_policy
        conditional = observed.if_hypothesis_independently_confirmed
        if actual.exit is not None or conditional is not None and conditional.exit is not None:
            raise ValueError("SHORT_STRUCTURE_CANDIDATE_CANNOT_ORDER")
        position = actual.position
        trace.append({
            "bar_end": frame.bar.bar_end, "known_at": frame.bar.confirmed_at, "close": frame.bar.close,
            "previous_high": frame.bar.previous_high, "ema21": frame.bar.ema21,
            "existing_observations": actual.observations, "existing_status": actual.status,
            "if_independently_confirmed": conditional.observations if conditional is not None else None,
            "higher": asdict(frame.higher) if frame.higher is not None else None,
            "conditional_gross_floating": frame.gross_floating,
            "quantity": position.decision.quantity, "active": position.decision.period.active_frequency,
        })
    if not trace or trace[-1]["if_independently_confirmed"] is None:
        raise ValueError("SHORT_STRUCTURE_EXPECTED_GEOMETRY_NOT_WITNESSED")
    return {"given_opened_at": opened_at, "given_quantity": 4, "given_price_reference": opened_price,
            "trace": trace, "simulated_fills": 0}


def replay():
    rows, since, through, hashes, coverage, multipliers = _real_inputs()
    result = {}
    for frequency in FREQUENCIES:
        inputs = tuple(_input_bars(rows[frequency], frequency))
        final, points = _scan(frequency, inputs)
        reviewed = [i for i, row in enumerate(rows[frequency]) if since.isoformat() <= row["trading_day"] <= through.isoformat()]
        events = {kind: [i for i in reviewed if getattr(points[i], kind) is not None] for kind in EVENTS}
        cases = {}
        for kind in ("bottom", "box_reentry"):
            for i in events[kind]:
                event = getattr(points[i], kind)
                opening = event.recent.bar_end if kind == "bottom" else event.bar_end
                if date.fromisoformat(next(row["trading_day"] for row in rows[frequency]
                                           if chart.end(row) == opening)) < since:
                    continue
                cases[kind] = _holding_case(rows, frequency, points, i, opening, multipliers)
                cases[kind]["event"] = asdict(event)
                break
        checkpoints = sorted({indices[0] for indices in events.values() if indices})
        result[frequency] = {
            "verified_market_bars": coverage[frequency],
            "box_factor_available": frequency != "15m",
            "counts": {kind: len(indices) for kind, indices in events.items()},
            "all_event_points": [asdict(points[i]) for i in sorted({i for indices in events.values() for i in indices})],
            "cases": cases,
            "prefix_and_resume": [_verify_prefix(frequency, inputs, points, final, i) for i in checkpoints],
        }
    bar_rows, rank, raw_hashes = archive.load_source()
    code_paths = (short.__file__, short.holding.__file__, short.chart.__file__, __file__)
    return _wire({
        "policy": short.POLICY, "scope": "ALREADY_OPEN_TRAINING_ONLY", "since": since, "through": through,
        "model_or_account_scoring": False, "simulated_fills": 0,
        "clock": "HISTORICAL_COMPLETED_ENDPOINT_PLUS_ONE_MICROSECOND_PROXY",
        "training_index": source.inputs.old.INDEX, "market_sha256": hashes,
        "code_sha256": {str(Path(path).relative_to(archive.ROOT)): archive.digest(Path(path)) for path in code_paths},
        "course_evidence": {
            "box": ("c004_r03",), "bottom": ("c011_r02", "c012_r05"),
            "other_protection": ("c004_r01", "c003_r03", "c009_r03", "c017_r05"),
            "handover": ("c005_r05", "c013_r01", "c017_r03"),
        },
        "geometry_status": "ENGINEERING_HYPOTHESES_ONLY",
        "geometry": {
            "bottom": "TWO_LEFT_AND_TWO_RIGHT_COMPLETED_BARS; LOWER_STRICT_LOW_AND_RISING_NEGATIVE_DIF",
            "later_golden_cross": "SEPARATE_OBSERVATION_AFTER_CONFIRMATION_BEFORE_NEW_PIVOT",
            "box": "ONE_TRACKED_PREBREAK_BOX_PER_PERIOD; STRICT_CLOSE_INSIDE_THE_FROZEN_REVISION",
        },
        "known_gaps": ("ORIGINAL_LOW_PIVOT_CLOCK_AND_MACD_COMPONENT", "ORIGINAL_GOLDEN_CROSS_REQUIREMENT",
                       "ORIGINAL_BOX_FORMATION_BREAK_DURATION_AND_BOUNDARY_ACTION",
                       "ORIGINAL_SHORT_EXIT_SIZE_AND_PRIORITY", "ORIGINAL_SHORT_HANDOVER_CLOCK"),
        "periods": result,
        "existing_fixed_high_case": holding.anchor_case(bar_rows, rank, raw_hashes), "course_handover": holding.course_handover(),
    })


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=OUTPUT)
    args = parser.parse_args()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    holding.blind.publish(args.output, holding.blind.encoded(replay()))
    print(args.output)
