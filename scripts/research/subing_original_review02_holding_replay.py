"""Compare Review 02 holding decisions against the already sealed calibration cases."""

import argparse
from dataclasses import asdict, replace
from pathlib import Path

from guiyi_quant import subing_original_jm_research_v4 as v4
from guiyi_quant.subing_original.decision import DecisionFrame, DecisionState
from guiyi_quant.subing_original.exits import ExitObservation, ExitState, JM_15M_LONG_EXIT_V2
from guiyi_quant.subing_original.holding import HoldingPeriod, JM_LONG_15M_HANDOVER
from scripts.research import subing_original_batch6_holding as previous_hold
from scripts.research import subing_original_full_blind_holding as blind
from scripts.research import subing_original_review02_holding as charts
from scripts.research.subing_original_review02_answers import ANSWERS_SHA256, read_answers


ROOT = charts.archive.ROOT
REVIEW = ROOT / "output/subing-original-owner-review"
SEALED = REVIEW / "02/b"
OUTPUT = REVIEW / "holding-v4.json"
EXPECTED = {"B8": ("CLEAR", 4), "B9": ("REDUCE", 1), "B10": ("CLEAR", 3), "B11": ("REDUCE", 1), "B12": ("CLEAR", 4)}


def verify_sealed_cases(root, rows, points, scope, sources):
    artifacts, artifact_sha = blind.read_json(root / "artifact-sha256.json")
    if any(Path(name).name != name or charts.archive.digest(root / name) != digest for name, digest in artifacts.items()):
        raise ValueError("REVIEW02_HOLDING_ASSET_HASH")
    lock, lock_sha = blind.read_json(root / "input-lock.json")
    if (
        lock["sources"] != sources or lock["scope"]["data_use"] != "OPEN_CALIBRATION_ONLY"
        or lock["scope"]["simulated_fills_created"] is not False
        or set(scope) != set(lock["cases"]) or set(scope) != set(EXPECTED)
        or any(charts.archive.digest(ROOT / name) != expected for name, expected in lock["code_sha256"].items())
    ):
        raise ValueError("REVIEW02_HOLDING_LOCK_SCOPE")
    for key, (frequency, *cutoffs) in scope.items():
        item = lock["cases"][key]
        if (
            item["frequency"] != frequency or item["cutoffs"] != [charts.end(rows[frequency][i]).isoformat() for i in cutoffs]
            or item["factor_at_cutoff"] != [blind._wire(asdict(points[frequency][i])) for i in cutoffs]
        ):
            raise ValueError("REVIEW02_HOLDING_PREFIX_DISAGREEMENT")
    return {"input_lock": lock_sha, "artifact_lock": artifact_sha, "items": artifacts["items.json"]}, lock


def _snapshot(step):
    return {"status": step.status, "remaining_before_fill": step.state.quantity, "reasons": step.reasons,
            "intent": asdict(step.exit) if step.exit is not None else None,
            "target_after_full_execution": step.state.quantity - step.exit.quantity if step.exit else step.state.quantity}


def _expected(step, action, quantity):
    return (step.exit.action, step.exit.quantity) == (action, quantity) if step.exit else action is None and quantity is None


def _step(state, tape, point, index, frequency, *, accepted_structure=False):
    close, low, ema = charts.prices(tape, index)
    cutoff = charts.end(tape[index])
    bar = ExitObservation(
        "jm", charts.CONTRACT, frequency, cutoff, cutoff + charts.TICK, close, charts.end(tape[index - 1]), low,
        ema21=ema, raw_macd_cross=point.cross == "DEATH",
    )
    return v4.advance_jm_research(
        state, DecisionFrame(bar.confirmed_at, exit=bar), structure_point=point if accepted_structure else None,
    ).decision


def _given_first_reduced(first):
    state, held = first.state, first.state.exit_state
    proof = v4.FirstPreviousLowReduction(
        held.position_id, held.basis_since, held.first_break_at, state.as_of, "GIVEN_RESEARCH_POSITION",
    )
    return replace(
        state, quantity=3, exit_state=replace(held, pending=None, reduced_once=True), first_previous_low_reduction=proof,
    )


def new_cases(rows, points, scope):
    result = {}
    for key, (frequency, *cutoffs) in scope.items():
        tape, factors = rows[frequency], points[frequency]
        final = cutoffs[-1]
        frames = []
        if key in ("B10", "B11"):
            first = cutoffs[0]
            earlier = _step(charts.position(tape, first, frequency, 4), tape, factors[first], first, frequency)
            if not _expected(earlier, "REDUCE", 1):
                raise ValueError("REVIEW02_HOLDING_FIRST_REDUCTION")
            held = _given_first_reduced(earlier)
            for index in range(first + 1, final + 1):
                current = _step(held, tape, factors[index], index, frequency, accepted_structure=key == "B11")
                frames.append({"bar_end": charts.end(tape[index]), **_snapshot(current)})
                held = current.state
            position_mode = "SAME_POSITION_WITH_GIVEN_COMPLETED_FIRST_REDUCTION"
            premise = _snapshot(earlier)
        else:
            current = _step(charts.position(tape, final, frequency, 4), tape, factors[final], final, frequency,
                            accepted_structure=key in ("B8", "B9"))
            position_mode, premise = "GIVEN_POSITION_AT_FINAL_CUTOFF_ONLY", None
        if not _expected(current, *EXPECTED[key]):
            raise ValueError(f"REVIEW02_HOLDING_WRONG_CASE_OUTCOME:{key}")
        if key == "B11" and (v4.B11_EVIDENCE not in current.exit.evidence_ids or current.state.quantity != 3):
            raise ValueError("REVIEW02_HOLDING_B11_EVIDENCE")
        following = None
        if key == "B11":
            held = replace(current.state, quantity=2, exit_state=replace(current.state.exit_state, pending=None))
            next_step = _step(held, tape, factors[final + 1], final + 1, frequency)
            if not _expected(next_step, "CLEAR", 2) or "ACTIVE_BASIS_EMA21" not in next_step.exit.reasons:
                raise ValueError("REVIEW02_HOLDING_B11_EMA_FOLLOWUP")
            following = {"cutoff": charts.end(tape[final + 1]), "mode": "GIVEN_SECOND_REDUCTION_COMPLETED",
                         **_snapshot(next_step)}
        decision_evidence = factors[final]
        result[key] = {
            "market_cutoffs": [charts.end(tape[i]) for i in cutoffs], "position_mode": position_mode,
            "market_evidence": {
                "close": charts.dec(tape[final], "close"), "ema21": charts.dec(tape[final], "ema"),
                "previous_low": charts.dec(tape[final - 1], "low"),
                "range": asdict(decision_evidence.known_range) if key == "B8" else None,
                "later_death_top": asdict(decision_evidence.later_death_top) if key in ("B9", "B11") else None,
            },
            "prior_decision": premise, "following_decisions": frames, "v4": _snapshot(current),
            "post_case_ema_evidence_with_given_remainder": following,
            "orders_or_fills_created": False,
        }
    return result


def prior_cases(rows):
    results = {}
    _, rank, _ = charts.archive.load_source()
    for case in previous_hold.CASES:
        context, _ = previous_hold.select_case(case, rows["15m"], rank)
        previous, current = context[-2:]
        cutoff = charts.end(current)
        basis_at = charts.end(previous) + charts.TICK
        quantity = 3 if case.code == "H3" else 4
        period = HoldingPeriod("15m", "15m", basis_at)
        held = ExitState(
            f"review02-given-{case.code}", "jm", charts.CONTRACT, "LONG", "15m", basis_at,
            episode_evidence_id=f"BATCH6:{case.code}:GIVEN_HOLDING", rule_version=JM_15M_LONG_EXIT_V2,
            reduced_once=case.code == "H3",
        )
        state = DecisionState("jm", charts.CONTRACT, basis_at, quantity=quantity, period=period, exit_state=held)
        fact = blind.technical_observation(
            [{**row, "ema21": row["ema"]} for row in (previous, current)], "15m", cutoff + charts.TICK,
        )
        decision = v4.advance_jm_research(state, DecisionFrame(fact.confirmed_at, exit=fact)).decision
        expected = {"H1": ("CLEAR", 4), "H2": ("REDUCE", 1), "H3": (None, None)}[case.code]
        if not _expected(decision, *expected) or case.code == "H3" and decision.status != "HOLD":
            raise ValueError(f"REVIEW02_HOLDING_OLD_CASE_DISAGREEMENT:{case.code}")
        image = ROOT / f"output/subing-original-batch6/holding/{case.code}.png"
        image_sha = charts.archive.digest(image)
        if image_sha not in (image.parent / "questions.md").read_text(encoding="utf-8"):
            raise ValueError(f"REVIEW02_HOLDING_BATCH6_IMAGE_SCOPE:{case.code}")
        results[case.code] = {"cutoff": cutoff, "image_sha256": image_sha, "position_mode": "GIVEN_ARCHIVED_CASE",
                             **_snapshot(decision)}
    directory = ROOT / "output/subing-original-jm-30m-previous-low/final"
    lock, lock_sha = blind.read_json(directory / "question-lock.json")
    answer, answer_sha = blind.read_json(directory / "owner-answer.json")
    if answer["lock_sha256"] != lock_sha or charts.archive.digest(directory / "question.png") != answer["image_sha256"]:
        raise ValueError("REVIEW02_HOLDING_B1_ARCHIVE_BINDING")
    previous, current = lock["question"]["context"][-2:]
    cutoff = charts.end(current)
    basis_at = charts.end(previous) + charts.TICK
    title = lock["model_input"]["state"]
    period = HoldingPeriod("15m", "30m", basis_at, JM_LONG_15M_HANDOVER)
    held = ExitState(title["exit_state"]["position_id"], "jm", charts.CONTRACT, "LONG", "30m", basis_at,
                     rule_version=JM_15M_LONG_EXIT_V2)
    state = DecisionState("jm", charts.CONTRACT, basis_at, quantity=4, period=period, exit_state=held)
    if {**blind._wire(asdict(state)), "fill_ids": []} != title:
        raise ValueError("REVIEW02_HOLDING_B1_POSITION_DISAGREEMENT")
    fact = blind.technical_observation(
        [{**row, "ema21": row["ema"]} for row in (previous, current)], "30m", cutoff + charts.TICK,
    )
    if blind._wire(asdict(fact)) != lock["model_input"]["frame"]["exit"]:
        raise ValueError("REVIEW02_HOLDING_B1_INPUT_DISAGREEMENT")
    decision = v4.advance_jm_research(state, DecisionFrame(fact.confirmed_at, exit=fact)).decision
    if not _expected(decision, "REDUCE", 1) or (answer["action"], answer["quantity"]) != ("REDUCE", 1):
        raise ValueError("REVIEW02_HOLDING_B1_OUTCOME")
    results["B1"] = {"cutoff": cutoff, "question_lock": lock_sha, "owner_answer": answer_sha, **_snapshot(decision)}
    return results


def replay():
    rows, sources = charts.read_archive()
    points = {period: charts.factor_points(rows[period], period) for period in charts.FREQUENCIES}
    scope = charts.actual_candidates(rows, points)
    hashes, lock = verify_sealed_cases(SEALED, rows, points, scope, sources)
    computed = new_cases(rows, points, scope)
    existing = prior_cases(rows)
    answers = read_answers()
    for key, case in computed.items():
        item = answers["answers"][key]
        if item["status"] != "APPROVED":
            raise ValueError(f"REVIEW02_HOLDING_ANSWER_SCOPE:{key}")
        automatic = lock["cases"][key]["comparison_with_given_position"]
        old = automatic["path"][-1] if "path" in automatic else automatic
        case["prior_review02_draft_replay"] = old
        case["owner_after_case_comparison"] = {"status": item["status"], "response": item["response"]}
    return blind._wire({
        "mode": "POST_OWNER_REVIEW02_HOLDING_REGRESSION", "policy": v4.POLICY,
        "historical_clock": "COMPLETED_ENDPOINT_PROXY", "original_blind_scoring": False,
        "answer_used_as_decision_input": False, "execution_performed": False,
        "source_hashes": {**hashes, "owner_review_after_case": ANSWERS_SHA256},
        "code_hashes": {path.name: charts.archive.digest(path) for path in (Path(v4.__file__), Path(__file__))},
        "review02": computed, "prior_archived_cases": existing,
    })


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=OUTPUT)
    args = parser.parse_args()
    blind.publish(args.output, blind.encoded(replay()))
    print(args.output)


if __name__ == "__main__":
    main()
