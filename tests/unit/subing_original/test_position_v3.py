from dataclasses import replace
from datetime import timedelta
from decimal import Decimal as D

import pytest

from guiyi_quant import subing_original_position_v3 as position
from guiyi_quant.subing_original.decision import DecisionFrame
from guiyi_quant.subing_original_priority_v2 import Funding
from guiyi_quant.subing_original_structure_review import ReviewPoint
from scripts.research import subing_original_review03_position as review
from scripts.research.subing_original_review02_portfolio import priority_examples
from tests.unit.subing_original.test_jm_research import fill, observation, revised_opened
from tests.unit.subing_original.test_jm_research_v4 import at, bar, held, top


def step(state, fact):
    return position.advance_jm_research(state, DecisionFrame(fact.confirmed_at, exit=fact)).decision


@pytest.mark.parametrize("qty, expected", [(1, 0), (2, 0), (3, 0), (4, 1), (5, 1), (6, 1), (7, 1), (8, 2)])
def test_floor_first_reduction_and_later_clear(qty, expected):
    assert position.first_reduction_quantity(qty) == expected
    first = observation(15, 0, close="103", low="105", ema="102")
    result = step(revised_opened(qty), first)
    assert result.state.quantity == qty and not result.state.exit_state.reduced_once
    if qty < 4:
        assert result.status == "HOLD" and result.exit is None and result.state.exit_state.pending is None
        proof = result.state.first_reduction_observation
        assert proof.proposed_quantity == 0 and proof.quantity_before == qty
        assert "JM_15M_FIRST_PREVIOUS_LOW" in proof.reasons
        assert result.state.exit_state.first_break_at is None
        repeat = step(result.state, replace(first, confirmed_at=first.confirmed_at + timedelta(microseconds=1)))
        assert repeat.exit is None and repeat.state.first_reduction_observation == proof
        later = step(repeat.state, observation(30, 15, close="103", low="105", ema="102"))
        assert later.exit is None and later.state.first_reduction_observation == proof
        time = 45
    else:
        assert result.exit.quantity == expected and result.exit.action == "REDUCE"
        if qty % 4 == 0:
            assert result.state.first_reduction_observation is None
        else:
            assert result.state.first_reduction_observation.proposed_quantity == expected
            assert position.FIRST_REDUCTION_EVIDENCE in result.exit.evidence_ids
        later, time = result, 30
    independent = observation(time, time - 15, close="103", low="102", ema="104")
    clear = step(later.state, independent)
    assert (clear.exit.action, clear.exit.quantity, clear.state.quantity) == ("CLEAR", qty, qty)
    flat = position.apply_jm_research_fill(
        clear.state, fill(clear.exit.intent_id, independent.bar_end + timedelta(minutes=1), "CLEAR", qty),
    )
    assert flat.quantity == 0 and flat.first_reduction_observation is None


def test_rounded_reduction_receipt_updates_quantity_and_second_low_can_clear():
    first = observation(15, 0, close="103", low="105", ema="102")
    result = step(revised_opened(5), first)
    filled = position.apply_jm_research_fill(
        result.state, fill(result.exit.intent_id, first.bar_end + timedelta(minutes=1), "REDUCE", 1),
    )
    assert filled.quantity == 4 and filled.exit_state.reduced_once and filled.exit_state.pending is None
    second = step(filled, observation(30, 15, close="103", low="105", ema="101"))
    assert (second.exit.action, second.exit.quantity) == ("CLEAR", 4)


def test_existing_four_lot_b11_handoff_keeps_the_recorded_first_fill():
    first = step(held(), bar(30, low="106"))
    fill_at = at(31)
    after = position.apply_jm_research_fill(first.state, fill(first.exit.intent_id, fill_at, "REDUCE", 1))
    current = step(after, bar(60))
    fact = bar(90, death=True)
    result = position.advance_jm_research(
        current.state, DecisionFrame(fact.confirmed_at, exit=fact),
        structure_point=ReviewPoint(at(90), later_death_top=top(), cross="DEATH"),
    ).decision
    assert result.exit.action == "REDUCE" and result.exit.quantity == 1 and result.state.quantity == 3
    assert result.state.first_reduction_observation is None
    assert result.state.first_previous_low_reduction.fill_id in result.state.fill_ids


def plans():
    given = priority_examples()
    fixed = tuple(review._opportunity(row) for row in given["candidates"])
    at = fixed[0].frame.confirmed_at
    candidates = tuple(position.SizedOpportunity(
        candidate, f"plan:{candidate.opportunity_id}", at, True, "test-qualified", at,
    ) for candidate in fixed)
    scale = position.ComparableIntersectionScale(tuple(candidate.sizing_plan_id for candidate in candidates), at, "comparison")
    return candidates, scale, Funding(**given["conflict_capacity"]), Funding(**given["unaffordable_first_capacity"]), at


def test_p4_prefers_nearer_intersection_despite_worse_relative_volume_and_cost():
    candidates, scale, available, _, at = plans()
    chosen = position.evaluate_funding(tuple(reversed(candidates)), available, as_of=at, scale=scale)
    assert [(row.opportunity_id, row.status) for row in chosen] == [("甲", "FUNDS_AVAILABLE"), ("乙", "SKIP_INSUFFICIENT_FUNDS")]
    assert chosen[0].required_capital == D(70000) and chosen[0].required_risk == D(4000)
    assert chosen[0].comparison_evidence_id == "comparison"


@pytest.mark.parametrize("variant", ["missing-scale", "future", "equal", "opposite", "missing-volume", "missing-entry", "naive"])
def test_unknown_or_not_comparable_peers_do_not_use_p4_rank(variant):
    (a, b), scale, available, _, at = plans()
    if variant == "missing-scale":
        scale = None
    elif variant == "future":
        scale = replace(scale, known_at=at + timedelta(seconds=1))
    elif variant == "equal":
        b = replace(b, opportunity=replace(b.opportunity, frame=replace(
            b.opportunity.frame, height_over_close=a.opportunity.frame.height_over_close,
            height_points=a.opportunity.frame.height_points,
        )))
    elif variant == "opposite":
        b = replace(b, opportunity=replace(b.opportunity, higher=replace(b.opportunity.higher, direction="UP"),
                                           frame=replace(b.opportunity.frame, scope=replace(b.opportunity.frame.scope, side="LONG"))))
    elif variant == "missing-volume":
        b = replace(b, opportunity=replace(b.opportunity, frame=replace(b.opportunity.frame, volume_ratio=None)))
    elif variant == "missing-entry":
        b = replace(b, entry_evidence_id="")
    else:
        b = replace(b, opportunity=replace(b.opportunity, required=replace(b.opportunity.required, known_at=at.replace(tzinfo=None))))
    assert {row.status for row in position.evaluate_funding((a, b), available, as_of=at, scale=scale)} == {"WAIT_EVIDENCE"}


def test_p5_preserves_original_size_and_rejected_plan_through_reconfirmation():
    (a, b), scale, larger, smaller, at = plans()
    skipped, fallback = position.evaluate_funding((a, b), smaller, as_of=at, scale=scale)
    assert (skipped.opportunity_id, skipped.status, skipped.required_capital) == ("甲", "SKIP_INSUFFICIENT_FUNDS", D(70000))
    assert (fallback.opportunity_id, fallback.status, fallback.required_capital) == ("乙", "FUNDS_AVAILABLE", D(50000))
    later, future = at + timedelta(seconds=1), at + timedelta(seconds=2)
    proposed = replace(a, sizing_plan_id="plan:A2", sizing_confirmed_at=future)
    wrong = [
        replace(a, sizing_confirmed_at=later),
        replace(proposed, sizing_confirmed_at=at),
        replace(proposed, sizing_confirmed_at=later, entry_evidence_id=""),
        proposed,
    ]
    history = (skipped,)
    for invalid in wrong:
        deferred, = position.evaluate_funding((invalid,), larger, as_of=later, previous=history)
        assert deferred.status == "WAIT_EVIDENCE" and deferred.replan_after == at
        assert deferred.rejected_plan_ids == {a.sizing_plan_id}
        history = (deferred,)
    retry, = position.evaluate_funding((proposed,), larger, as_of=future, previous=history)
    assert retry.status == "FUNDS_AVAILABLE" and retry.sizing_plan_id == "plan:A2" and retry.replan_after == at
    for stale in (replace(a, sizing_confirmed_at=future), replace(a, sizing_plan_id="other-old-plan", sizing_confirmed_at=at)):
        late_original, = position.evaluate_funding((stale,), larger, as_of=future, previous=(retry,))
        assert late_original.status == "WAIT_EVIDENCE" and late_original.rejected_plan_ids == {a.sizing_plan_id}


@pytest.mark.skipif(not review.EVIDENCE.exists(), reason="Local sealed calibration evidence unavailable")
def test_review03_replay_uses_real_h2_and_matches_approved_hypothetical_quantities():
    report = review.replay()
    cases = report["cases"]
    assert [(row["risk_sizing"]["quantity"], row["new_floor"]) for row in cases["P3"]["sizes"]] == [
        (1, 0), (2, 0), (3, 0), (5, 1), (6, 1), (8, 2),
    ]
    assert cases["P3"]["old_four_lot_h2"]["trace"][0]["intent"]["quantity"] == 1
    assert report["answers_used_as_decision_input"] is False and report["simulated_execution_performed"] is False
