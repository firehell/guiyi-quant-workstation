"""Recompute evidence-scoped short protection on already opened SuBing sources."""

import argparse
from dataclasses import asdict
from datetime import date, datetime
from decimal import Decimal
from itertools import groupby
from pathlib import Path

from app.market_data.research_inputs import _wire, payload_hash
from guiyi_quant import subing_original_short_holding as policy
from guiyi_quant.subing_original.decision import DecisionState
from guiyi_quant.subing_original.exits import ExitObservation, ExitState
from guiyi_quant.subing_original.holding import HoldingObservation, HoldingPeriod
from scripts.research import subing_original_full_blind_holding as blind
from scripts.research import subing_original_jm_calibration as archive
from scripts.research import subing_original_review03_profiles as review03
from scripts.research.subing_original_feature_profiles import read_events, read_training


ROOT = archive.ROOT
OUTPUT = ROOT / "output/subing-original-owner-review/short-discipline-study-v2.json"
TRAINING = ROOT / "output/subing-phase2-s03-fold01-training"
OPEN_HANDOVER = ROOT / "output/subing-original-handover/sa2405-course-05.json"
OPEN_HANDOVER_SHA = "903e16d26da1e3ef19d03bdbe1acbd415979f4b142aba44ea177282f1699ec36"
COURSE_FRAMES = ROOT.parent / "subing-knowledge-foundation-data/third-camp-v2/refined/closure/frames"
CALIBRATION_WINDOW = ("2026-01-05", "2026-02-05")


def _position(product, contract, frequency, opened_at, day, *, identity, quantity=4, high=None):
    period = HoldingPeriod(frequency, frequency, opened_at)
    held = ExitState(identity, product, contract, "SHORT", frequency, opened_at)
    state = DecisionState(product, contract, opened_at, quantity=quantity, period=period, exit_state=held)
    return policy.ShortPosition(state, opened_at, day, high)


def _markets(previous, row, frequency, con):
    at = datetime.fromisoformat(row["bar_end"])
    prior_at = datetime.fromisoformat(previous["bar_end"])
    ema = row.get("ema21", row.get("ema"))
    fact = ExitObservation(
        "jm" if con.startswith("JM") else "sa", con, frequency, at, at + blind.TIME_TICK,
        Decimal(row["close"]), prior_at, Decimal(previous["low"]), Decimal(previous["high"]),
        Decimal(str(ema)) if ema is not None else None,
    )
    return policy.ShortHoldingFrame(fact, date.fromisoformat(row["trading_day"]), True, prior_at + blind.TIME_TICK)


def anchor_case(rows, rank, hashes):
    """First case with a confirmed close above a fixed high from four opening bars."""
    for day, grouped in groupby(rows["15m"], key=lambda row: row["trading_day"]):
        if not CALIBRATION_WINDOW[0] <= day <= CALIBRATION_WINDOW[1] or not (
            rank["selected_since"] <= day <= rank["selected_through"]
        ):
            continue
        tape = list(grouped)
        prior = tape[:4]
        if len(prior) != 4 or [archive.local(row).strftime("%H:%M") for row in prior] != ["21:15", "21:30", "21:45", "22:00"]:
            continue
        anchor = max(Decimal(row["high"]) for row in prior)
        if Decimal(prior[-1]["close"]) >= Decimal(str(prior[-1]["ema"])):
            continue
        last = next((index for index, row in enumerate(tape[4:], start=4) if Decimal(row["close"]) > anchor), None)
        if last is None:
            continue
        frozen_at = datetime.fromisoformat(prior[-1]["bar_end"])
        high_confirmed_at = frozen_at + blind.TIME_TICK
        opened = high_confirmed_at + blind.TIME_TICK
        identity = f"given-short:{archive.CONTRACT}:{day}:after-first-four"
        source_id = f"JM15_AUDITED_SESSION_PREFIX:{hashes['15m.json']}:{day}:{payload_hash(prior)}"
        day_high = policy.OpeningDayHigh(
            "jm", archive.CONTRACT, identity, date.fromisoformat(day), frozen_at, high_confirmed_at, anchor, source_id, True,
        )
        position = _position("jm", archive.CONTRACT, "15m", opened, date.fromisoformat(day),
                             identity=identity, high=day_high)
        steps = []
        for index in range(4, last + 1):
            frame = _markets(tape[index - 1], tape[index], "15m", archive.CONTRACT)
            step = policy.advance_short_holding(position, frame)
            steps.append({
                "bar_end": frame.bar.bar_end, "confirmed_at": frame.bar.confirmed_at,
                "previous_confirmed_at": frame.previous_confirmed_at, "close": frame.bar.close,
                "previous_high": frame.bar.previous_high,
                "ema21": frame.bar.ema21, "status": step.status, "observations": step.observations,
                "quantity_before_fills": step.position.decision.quantity,
                "obligation": asdict(step.exit) if step.exit else None,
            })
            position = step.position
        if steps[-1]["status"] != "EXIT_INTENT" or any(item["obligation"] is not None for item in steps[:-1]):
            raise ValueError("ORIGINAL_SHORT_DAY_HIGH_REPLAY_OUTCOME")
        return {
            "scope": "ACTUAL_PRICE_PATH_GIVEN_OPEN_SHORT_NO_SIMULATED_FILL",
            "selection": "FIRST_CALIBRATION_DAY_WITH_FOUR_COMPLETE_NIGHT_BARS_AND_A_LATER_CONFIRMED_CLOSE_ABOVE_THEIR_HIGH",
            "search_trading_days": CALIBRATION_WINDOW,
            "opening_day_high": asdict(day_high), "opening_is_given": True, "given_opened_at": opened,
            "pre_entry_bars": prior, "trace": steps,
        }
    raise ValueError("ORIGINAL_SHORT_DAY_HIGH_EXAMPLE_MISSING")


def archived_training_cases():
    reference = ROOT / "output/subing-original-owner-review/02/c-final/evidence.json"
    source, digest = blind.read_json(reference)
    training, _ = read_training(TRAINING)
    if training["training_hash"] != source["training_hash"] or digest != review03.EVIDENCE_SHA256:
        raise ValueError("ORIGINAL_SHORT_TRAINING_SCOPE")
    events = {
        product: {event["event_id"]: event for event in read_events(
            TRAINING, product, training["event_hashes"][product], training["training_source"][product],
        )} for product in ("jm", "sa")
    }
    checks = {}
    for chart_id, group in source["charts"].items():
        checks[chart_id] = []
        for panel in group["chart_a_b"]:
            fact = panel["facts"]
            product, frequency = fact["scope"]["product"], fact["scope"]["frequency"]
            event = events[product][fact["signal_source"]]
            previous, current = panel["context"][-2:]
            event_frame = event["factor_frame"]
            if (
                event["contract"] != fact["contract"] or event["side"] != "SHORT"
                or event_frame["previous_high"] != previous["high"] or event_frame["previous_low"] != previous["low"]
                or any(event_frame[key] != current[key] for key in ("bar_end", "trading_day", "close", "high", "low", "ema21"))
            ):
                raise ValueError("ORIGINAL_SHORT_TRAINING_CUTOFF_DISAGREEMENT")
            frame = _markets(previous, current, frequency, fact["contract"])
            bounded = _position(product, fact["contract"], frequency, frame.previous_confirmed_at + blind.TIME_TICK,
                                frame.trading_day, identity=f"given-existing-short:{fact['signal_source']}")
            step = policy.advance_short_holding(bounded, frame)
            if step.exit is not None:
                raise ValueError("ORIGINAL_SHORT_TRAINING_CASE_FABRICATED_EXIT")
            checks[chart_id].append({
                "event": fact["signal_source"], "period": frequency, "contract": fact["contract"],
                "previous_high_broken": "C004_R01_CLOSE_ABOVE_PREVIOUS_HIGH" in step.observations,
                "above_managing_ema": "MANAGING_EMA_ABOVE_SHORT_CONTEXT_C003_R03_C009_R03" in step.observations,
                "observation": step.observations, "status": step.status,
            })
    return {"training_hash": training["training_hash"], "opened_charts_sha256": digest,
            "scope": "GIVEN_POSITION_AT_ARCHIVED_ENTRY_CHART_CUTOFF_NO_ORIGINAL_HOLDING_ANSWER", "charts": checks}


def course_handover():
    source, source_sha = blind.read_json(OPEN_HANDOVER)
    if source_sha != OPEN_HANDOVER_SHA or source["contract"] != "SA2405" or source["use"] != "TEACHING_CONTEXT_NO_ACCOUNT_HANDOVER":
        raise ValueError("ORIGINAL_SHORT_COURSE_HANDOVER_IDENTITY")
    if any(archive.digest(COURSE_FRAMES / name) != digest for name, digest in source["frame_sha256"].items()):
        raise ValueError("ORIGINAL_SHORT_COURSE_IMAGE_IDENTITY")
    first, _, thirty, _ = source["checkpoints"]
    opened = datetime.fromisoformat(first["at"])
    sample = thirty["by_frequency"]["30m"]
    upper_at = datetime.fromisoformat(sample["bar_end"])
    target = HoldingObservation("sa", "SA2405", "30m", upper_at, upper_at,
                                Decimal(sample["close"]) < Decimal(sample["ema21"]))
    assumed = _position("sa", "SA2405", "15m", opened, date(2024, 1, 4), identity="course05:generation-assumption")
    cutoff = datetime.fromisoformat(thirty["at"]) + blind.TIME_TICK
    unknown = policy.observe_short_handover(assumed, higher=target, gross_floating=None, mark_at=None, as_of=cutoff)
    hypothetical = policy.observe_short_handover(
        assumed, higher=target, gross_floating=Decimal(1), mark_at=upper_at, as_of=cutoff,
    )
    if unknown != ("HANDOVER_INPUT_UNPROVEN",) or "HANDOVER_CLOCK_UNKNOWN" not in hypothetical[0]:
        raise ValueError("ORIGINAL_SHORT_COURSE_HANDOVER_OUTCOME")
    return {
        "source_sha256": source_sha, "scope": source["use"], "course_images": source["frame_sha256"],
        "actual_upper_facts": asdict(target), "original_account_floating": None, "actual_facts_outcome": unknown,
        "conditional_if_already_profitable": hypothetical, "active_basis_after": assumed.decision.period.active_frequency,
    }


def replay() -> dict:
    rows, rank, hashes = archive.load_source()
    return _wire({
        "mode": "ALREADY_OPEN_CALIBRATION_AND_2023_TRAINING_ONLY",
        "policy": policy.POLICY,
        "clock": "HISTORICAL_COMPLETED_ENDPOINT_PLUS_ONE_MICROSECOND_PROXY",
        "source_code_sha256": {Path(path).name: archive.digest(Path(path)) for path in (policy.__file__, __file__)},
        "executed_fills": 0, "original_blind_scoring": False,
        "pre_entry_day_high": anchor_case(rows, rank, hashes),
        "c3_c4_c5": archived_training_cases(),
        "course05": course_handover(),
        "known_gaps": [
            "SHORT_PREVIOUS_HIGH_REDUCTION_COUNT_AND_SIZE", "SHORT_EMA_GENERAL_EXIT_POLICY",
            "SHORT_BOX_AND_BOTTOM_DIVERGENCE_ACTION_AND_CLOCK", "SHORT_AUTONOMOUS_HANDOVER",
            "ORIGINAL_UNIVERSAL_STOP_DISTANCE_OR_DAILY_BUDGET", "ORIGINAL_STREAK_THRESHOLD_AND_ACCOUNT_RECOVERY",
        ],
    })


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=OUTPUT)
    args = parser.parse_args()
    blind.publish(args.output, blind.encoded(replay()))
    print(args.output)


if __name__ == "__main__":
    main()
