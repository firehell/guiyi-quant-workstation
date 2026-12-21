"""Recompute the accepted P3–P5 scenarios and prior published holding example."""

from dataclasses import asdict, replace
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

from app.market_data.research_inputs import _wire
from guiyi_quant import subing_original_position_v3 as rules
from guiyi_quant.subing_original.decision import DecisionFrame, DecisionState
from guiyi_quant.subing_original.exits import ExitState, JM_15M_LONG_EXIT_V2
from guiyi_quant.subing_original.holding import HoldingPeriod
from guiyi_quant.subing_original_feature_review_v2 import ChartScope, CrossChartFacts
from guiyi_quant.subing_original_priority_v2 import Funding, HigherDirection, Opportunity
from scripts.research import subing_original_batch6_holding as batch6
from scripts.research import subing_original_full_blind_holding as blind
from scripts.research import subing_original_jm_calibration as archive
from scripts.research import subing_original_review02_portfolio as previous
from scripts.research.subing_original_review03_answers import ANSWERS_SHA256, read_answers


EVIDENCE = archive.ROOT / "output/subing-original-owner-review/02/c-final/evidence.json"


def h2_holding(*, open_quantity, source=None):
    """Use the true H2 price trigger, while all quantities remain scenario inputs."""
    rows, rank, sources = archive.load_source() if source is None else source
    case = next(item for item in batch6.CASES if item.code == "H2")
    history, _ = batch6.select_case(case, rows["15m"], rank)
    tape = rows["15m"]
    index = next(i for i, row in enumerate(tape) if row == history[-1])
    basis_at = archive.local(tape[index - 1]) + blind.TIME_TICK
    period = HoldingPeriod("15m", "15m", basis_at)
    held = ExitState(
        f"review03-H2-given-{open_quantity}", "jm", archive.CONTRACT, "LONG", "15m", basis_at,
        episode_evidence_id="BATCH6:H2:GIVEN_HOLDING", rule_version=JM_15M_LONG_EXIT_V2,
    )
    state = DecisionState("jm", archive.CONTRACT, basis_at, quantity=open_quantity, period=period, exit_state=held)
    trace = []
    for i in range(index, index + 3):
        context = [{**row, "ema21": row["ema"]} for row in tape[i - 1:i + 1]]
        signal = blind.technical_observation(context, "15m", archive.local(context[-1]) + blind.TIME_TICK)
        result = rules.advance_jm_research(state, DecisionFrame(signal.confirmed_at, exit=signal)).decision
        state = result.state
        trace.append({
            "bar_end": signal.bar_end, "close": signal.close, "previous_low": signal.previous_low, "ema21": signal.ema21,
            "status": result.status, "reasons": result.reasons, "quantity": state.quantity,
            "first_reduction_observation": asdict(state.first_reduction_observation) if state.first_reduction_observation else None,
            "intent": asdict(result.exit) if result.exit else None,
            "reduction_filled": state.exit_state.reduced_once,
        })
    if (not trace[-1]["intent"] or trace[-1]["intent"]["action"] != "CLEAR"
            or trace[-1]["intent"]["quantity"] != open_quantity
            or any(item["quantity"] != open_quantity or item["reduction_filled"] for item in trace)):
        raise ValueError("REVIEW03_P3_H2_EXIT_DISAGREEMENT")
    return {"input_source_sha256": sources["15m.json"], "mode": "H2_REAL_BARS_GIVEN_POSITION_NO_FILLS", "trace": trace}


def _opportunity(given):
    frame = given["frame"]
    return Opportunity(
        given["opportunity_id"], CrossChartFacts(**{**frame, "scope": ChartScope(**frame["scope"])}),
        HigherDirection(**given["higher"]), Funding(**given["required"]),
    )


def _allocation_wire(results):
    return [{**asdict(item), "rejected_plan_ids": sorted(item.rejected_plan_ids)} for item in results]


def _selected(results):
    return [item.opportunity_id for item in results if item.status == "FUNDS_AVAILABLE"]


def price_priority(given):
    candidates = tuple(_opportunity(item) for item in given["candidates"])
    at = candidates[0].frame.confirmed_at
    plans = tuple(rules.SizedOpportunity(item, f"P4-original:{item.opportunity_id}", at, True,
                                       "P4-ASSUMED-ENTRY-GATES", at) for item in candidates)
    scale = rules.ComparableIntersectionScale(tuple(plan.sizing_plan_id for plan in plans), at, "P4-GIVEN-COMPARABILITY")
    p4 = Funding(**given["conflict_capacity"])
    p5 = Funding(**given["unaffordable_first_capacity"])
    unknown = rules.evaluate_funding(plans, p4, as_of=at)
    winner = rules.evaluate_funding(plans, p4, as_of=at, scale=scale)
    fallback = rules.evaluate_funding(plans, p5, as_of=at, scale=scale)
    later = at + timedelta(seconds=1)
    check_original_again = rules.evaluate_funding(plans[:1], p4, as_of=later, previous=fallback)
    fresh_a = replace(plans[0], sizing_plan_id="P5-fresh-sizing:甲", sizing_confirmed_at=later)
    check_new = rules.evaluate_funding((fresh_a,), p4, as_of=later, previous=fallback)
    if (_selected(unknown) or _selected(winner) != ["甲"] or _selected(fallback) != ["乙"]
            or _selected(check_original_again) or _selected(check_new) != ["甲"]):
        raise ValueError("REVIEW03_P4_P5_FUNDING_OUTCOME")
    return {
        "P4": {"mode": "GIVEN_FUNDING_PLANS", "known_comparability": _allocation_wire(winner),
               "without_comparability": _allocation_wire(unknown)},
        "P5": {"mode": "GIVEN_FUNDING_PLANS", "fixed_plan_fallback": _allocation_wire(fallback),
               "old_plan_recheck": _allocation_wire(check_original_again),
               "with_reconfirmed_plan_and_restored_funding": _allocation_wire(check_new)},
    }


def replay() -> dict:
    sealed, digest = blind.read_json(EVIDENCE)
    old_position, old_priority = previous.position_examples(), previous.priority_examples()
    if _wire(old_position) != sealed["position"] or _wire(old_priority) != sealed["priority"]:
        raise ValueError("REVIEW03_P3_P5_OPENED_HYPOTHESES_CHANGED")
    h2_source = archive.load_source()
    stop = Decimal(old_position["stop_distance_points"])
    multiplier = Decimal(old_position["hypothetical_multiplier"])
    sized = []
    for given in old_position["numbers"]:
        old = given["risk_sizing"]
        sizing = rules.size_from_stop_risk(risk_budget=old["risk_budget"], stop_distance=stop, multiplier=multiplier)
        proposed = rules.first_reduction_quantity(sizing.quantity)
        measured = h2_holding(open_quantity=sizing.quantity, source=h2_source)
        first = measured["trace"][0]
        observed = first["first_reduction_observation"]
        if (sizing.quantity != old["quantity"] or (sizing.quantity % 4 and (
                observed is None or observed["proposed_quantity"] != proposed))
                or (first["intent"]["quantity"] if first["intent"] else 0) != proposed):
            raise ValueError("REVIEW03_P3_SIZE_DISAGREEMENT")
        sized.append({"risk_sizing": asdict(sizing), "old_exact_quarter": given["current_exact_quarter"],
                      "new_floor": proposed, "h2": measured})
    cases = {"P3": {"mode": "GIVEN_POSITION_SIZES", "sizes": sized,
                    "old_four_lot_h2": h2_holding(open_quantity=4, source=h2_source)},
             **price_priority(old_priority)}
    answers = read_answers()["answers"]
    for key, item in cases.items():
        if answers[key]["status"] != "APPROVED":
            raise ValueError(f"REVIEW03_POSITION_ANSWER_SCOPE:{key}")
        item["owner_comparison"] = answers[key]["response"]
    return _wire({
        "mode": "POST_ANSWER_POSITION_REGRESSION", "policy": rules.POLICY,
        "original_blind_scoring": False, "answers_used_as_decision_input": False, "simulated_execution_performed": False,
        "source_sha256": {"open_review02_examples": digest, "review03_answers": ANSWERS_SHA256},
        "code_sha256": {Path(path).name: archive.digest(Path(path)) for path in (rules.__file__, __file__)},
        "cases": cases,
    })
