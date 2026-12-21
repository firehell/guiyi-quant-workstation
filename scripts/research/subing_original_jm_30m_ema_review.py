"""Review the post-case JM long EMA21 clarification against frozen Original rules."""

from argparse import ArgumentParser
from dataclasses import replace
from datetime import datetime
from decimal import Decimal
from pathlib import Path
import re

from guiyi_quant.subing_original.decision import DecisionFrame, DecisionState, advance
from guiyi_quant.subing_original.exits import JM_15M_LONG_EXIT_V2, ExitObservation, ExitState, change_basis
from guiyi_quant.subing_original.holding import HoldingPeriod
from scripts.research import subing_original_full_blind_holding as blind


CASE = "2026-03-02"
EVIDENCE_ID = "OWNER_ORIGINAL_20261212_JM_LONG_HANDED_30M_EMA21_V1"
MODE = "AFTER_CASE_OWNER_CLARIFICATION"
HOLDING_DIR = blind.case_directory(blind.OUTPUT, CASE)


def with_review_evidence(
    state: DecisionState, observation: ExitObservation, *, handover_identity: str,
) -> ExitObservation:
    """Attach the clarification only on its established completed-bar holding premise."""
    period, exit_state = state.period, state.exit_state
    if (
        re.fullmatch(r"OWNER_HANDOVER_SHA256:[0-9a-f]{64}", handover_identity) is None
        or period is None or exit_state is None or state.quantity <= 0
        or (state.product, state.contract, exit_state.side) != (blind.PRODUCT, blind.CONTRACT, "LONG")
        or (period.entry_frequency, period.active_frequency, exit_state.basis_frequency) != ("15m", "30m", "30m")
        or exit_state.rule_version != JM_15M_LONG_EXIT_V2
        or period.handover_evidence_id != handover_identity
        or (observation.product, observation.contract, observation.frequency) != (
            state.product, state.contract, period.active_frequency,
        )
        or observation.bar_end <= period.active_since or observation.ema_close_evidence_id is not None
        or observation.confirmed_at != observation.bar_end + blind.TIME_TICK
        or state.as_of is None or state.as_of >= observation.confirmed_at
        or (exit_state.last_bar_end is not None and exit_state.last_bar_end != observation.previous_bar_end)
    ):
        raise ValueError("JM_30M_EMA_REVIEW_SCOPE_OR_CLOCK_UNPROVEN")
    return replace(observation, ema_close_evidence_id=EVIDENCE_ID)


def read_question(directory):
    public, public_sha = blind.read_json(directory / "public.json")
    model, model_sha = blind.read_json(directory / "model-lock.json")
    clock, clock_sha = blind.read_json(directory / "intermediate-clock-lock.json")
    if (
        public["frequency"] != "30m" or public["contract"] != blind.CONTRACT
        or public["model_lock_sha256"] != model_sha or public["intermediate_15m_lock_sha256"] != clock_sha
        or model["intermediate_15m_lock_sha256"] != clock_sha or model["model_commit"] != blind.MODEL
        or model["public_input_sha256"] != blind.payload_hash({
            key: value for key, value in public.items() if key != "model_lock_sha256"
        })
        or public["cutoff"] != public["context"][-1]["bar_end"]
        or clock["cutoff"] != public["intermediate_15m_cutoff"]
        or clock["observed_new_completed_30m"] is not False
        or public["intermediate_15m_new_completed_30m"] is not False
        or datetime.fromisoformat(clock["locked_at"]) >= datetime.fromisoformat(model["locked_at"])
    ):
        raise ValueError("JM_30M_EMA_REVIEW_QUESTION_IDENTITY")
    return public, model, clock, public_sha, model_sha


def examine(state, observation, *, handover_identity, expected_clear):
    reviewed = with_review_evidence(state, observation, handover_identity=handover_identity)
    step = advance(state, DecisionFrame(reviewed.confirmed_at, exit=reviewed))
    if expected_clear:
        if (
            step.status != "EXIT_INTENT" or step.exit.action != "CLEAR" or step.exit.quantity != state.quantity
            or step.exit.reasons != ("ACTIVE_BASIS_EMA21",) or EVIDENCE_ID not in step.exit.evidence_ids
            or step.state.quantity != state.quantity
        ):
            raise ValueError("JM_30M_EMA_REVIEW_CLEAR_NOT_REPRODUCED")
    elif step.exit is not None:
        raise ValueError("JM_30M_EMA_REVIEW_BOUNDARY_TRIGGERED")
    return {
        "bar_end": reviewed.bar_end, "historical_decision_at": reviewed.confirmed_at, "close": reviewed.close,
        "ema21": reviewed.ema21,
        "previous_low": reviewed.previous_low, "quantity_before": state.quantity,
        "decision": blind.decision_view(step),
    }


def review(holding_dir):
    blind.verify_core()
    review_dir = holding_dir / "chart-review-through-1500"
    directory = review_dir / "next-30m-0003"
    public, model, clock, public_sha, model_sha = read_question(directory)
    rule, rule_sha = blind.read_json(directory / "postcase-owner-ema21.json")
    answer, answer_sha = blind.read_json(directory / "owner-answer.json")
    handover, handover_sha = blind.read_json(review_dir / "owner-handover.json")
    annotation, annotation_sha = blind.read_json(review_dir / "owner-annotation.json")
    opening, opening_sha = blind.read_json(holding_dir / "open.json")
    previous, _, _, previous_public_sha, previous_model_sha = read_question(review_dir / "next-30m-0002")
    previous_answer, previous_answer_sha = blind.read_json(review_dir / "next-30m-0002/owner-answer.json")
    if (
        rule["mode"] != MODE or rule["contract"] != blind.CONTRACT or rule["case_cutoff"] != public["cutoff"]
        or rule["parent_owner_answer_sha256"] != answer_sha or rule["original_model_sha256"] != model_sha
        or rule["response"] != "是的，均线都破了趋势不在"
        or (rule["entry_frequency"], rule["active_management_frequency"], rule["side"]) != ("15m", "30m", "LONG")
        or rule["requires_confirmed_handover"] is not True or rule["previous_low_break_required"] is not False
        or rule["trigger"] != "completed_30m_close < active_30m_ema21" or rule["action"] != "CLEAR_REMAINING"
        or answer["action"] != "CLEAR" or answer["public_sha256"] != public_sha or answer["model_lock_sha256"] != model_sha
        or handover["action"] != "HANDOVER" or handover["owner_annotation_sha256"] != annotation_sha
        or (handover["contract"], handover["from_frequency"], handover["to_frequency"]) != (
            blind.CONTRACT, "15m", "30m",
        )
        or handover_sha != public["handover_sha256"] or handover_sha != model["handover_sha256"]
        or handover["effective_at"] != public["handover_at"] or opening["status"] != "OPEN_FILLED"
        or opening_sha != model["opening_sha256"] or opening_sha != clock["opening_sha256"]
        or previous_public_sha != model["parent_public_sha256"] or previous_answer_sha != public["owner_answer_sha256"]
        or previous_answer["public_sha256"] != previous_public_sha
        or previous_answer["model_lock_sha256"] != previous_model_sha
        or previous_answer["action"] != "HOLD" or previous["context"][-1] != public["context"][-2]
    ):
        raise ValueError("JM_30M_EMA_REVIEW_ARCHIVE_BINDING")

    fills = opening["projection"][f"{CASE}-holding-owner"]["fills"]
    position = model["forecast"]["owner_position"]
    quantity = position["quantity"]
    if (
        len(fills) != 1 or fills[0]["action"] != "OPEN" or fills[0]["side"] != "LONG"
        or fills[0]["contract"] != blind.CONTRACT
        or not quantity == fills[0]["quantity"] == handover["remaining_quantity"] == previous_answer["remaining_quantity"]
        or position["pending"] is not None or clock["owner_position"] != position
        or position["basis"] != "30m" or quantity != answer["position_before"]
    ):
        raise ValueError("JM_30M_EMA_REVIEW_POSITION_UNPROVEN")
    entered = datetime.fromisoformat(fills[0]["fill_at"])
    handed_over = datetime.fromisoformat(handover["effective_at"]) + blind.TIME_TICK
    latest_30m = datetime.fromisoformat(previous["cutoff"])
    checkpoint = datetime.fromisoformat(clock["cutoff"]) + blind.TIME_TICK
    cutoff = datetime.fromisoformat(public["cutoff"])
    if not entered < handed_over < latest_30m < checkpoint < cutoff:
        raise ValueError("JM_30M_EMA_REVIEW_HANDOVER_CLOCK")
    exit_state = change_basis(ExitState(
        fills[0]["decision_id"], blind.PRODUCT, blind.CONTRACT, "LONG", "15m", entered,
        rule_version=JM_15M_LONG_EXIT_V2,
    ), "30m", handed_over)
    handover_identity = f"OWNER_HANDOVER_SHA256:{handover_sha}"
    period = HoldingPeriod("15m", "30m", handed_over, handover_identity)
    first_exit_state = exit_state
    exit_state = replace(exit_state, last_bar_end=latest_30m, last_confirmed_at=latest_30m + blind.TIME_TICK)
    state = DecisionState(blind.PRODUCT, blind.CONTRACT, checkpoint, quantity=quantity, period=period, exit_state=exit_state)

    actual = blind.technical_observation(public["context"], "30m", cutoff + blind.TIME_TICK)
    original = blind.decision_view(advance(state, DecisionFrame(actual.confirmed_at, exit=actual)))
    if original != model["forecast"]["given_owner_position"]:
        raise ValueError("JM_30M_EMA_REVIEW_FROZEN_RESULT_MISMATCH")
    tick = blind.recorded_minute(opening["anchor"]).execution.facts.tick_size
    ema_only = replace(actual, previous_low=actual.close - tick)
    equal = replace(ema_only, ema21=ema_only.close)
    low_only = replace(actual, ema21=actual.close - tick)

    first, _, first_clock, _, _ = read_question(review_dir / "next-30m")
    first_bar = datetime.fromisoformat(first["cutoff"])
    recovered = blind.technical_observation(first["context"], "30m", first_bar + blind.TIME_TICK)
    if not Decimal(first["context"][-1]["low"]) < recovered.ema21 < recovered.close:
        raise ValueError("JM_30M_EMA_REVIEW_INTRABAR_RECOVERY_UNPROVEN")
    first_state = replace(state, as_of=datetime.fromisoformat(first_clock["cutoff"]) + blind.TIME_TICK,
                          exit_state=first_exit_state)

    def run(scenario_state, observation, expected):
        return examine(scenario_state, observation, handover_identity=handover_identity, expected_clear=expected)

    return blind._wire({
        "mode": MODE, "evidence_id": EVIDENCE_ID, "frozen_model_commit": blind.MODEL,
        "source_sha256": {"rule": rule_sha, "owner_answer": answer_sha, "handover": handover_sha,
                          "opening": opening_sha, "original_model": model_sha, "public_30m": public_sha},
        "trigger": rule["trigger"], "requires_confirmed_15m_to_30m_handover": True,
        "previous_low_break_required": False, "original_frozen_decision": original,
        "actual_22_30": run(state, actual, True),
        "counterfactual_ema_only": run(state, ema_only, True),
        "counterfactual_equal_ema": run(state, equal, False),
        "counterfactual_previous_low_only": run(state, low_only, False),
        "counterfactual_ema_only_remaining_2": run(replace(state, quantity=2), ema_only, True),
        "actual_21_30_recovered_above_ema": run(first_state, recovered, False),
        "historical_user_clarification_available_at_signal": False, "simulated_execution_performed": False,
        "counterfactual_changes": {
            "ema_only": {"previous_low": ema_only.previous_low},
            "equal_ema_after_ema_only": {"ema21": equal.ema21},
            "previous_low_only": {"ema21": low_only.ema21},
            "ema_only_remaining_2": {"quantity_before": 2},
        },
    })


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--holding-dir", type=Path, default=HOLDING_DIR)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    result = blind.encoded(review(args.holding_dir))
    if args.output:
        blind.publish(args.output, result)
        print(args.output)
    else:
        print(result.decode(), end="")


if __name__ == "__main__":
    main()
