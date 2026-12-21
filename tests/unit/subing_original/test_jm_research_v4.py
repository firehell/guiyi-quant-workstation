from dataclasses import replace
from datetime import datetime, timedelta
from decimal import Decimal as D
from types import SimpleNamespace

import pytest

from guiyi_quant import subing_original_jm_research_v4 as v4
from guiyi_quant.subing_original.decision import DecisionFrame, DecisionState
from guiyi_quant.subing_original.exits import ExitObservation, ExitState, JM_15M_LONG_EXIT_V2
from guiyi_quant.subing_original.holding import HoldingPeriod, JM_LONG_15M_HANDOVER
from guiyi_quant.subing_original_jm_research import RecordedOpening
from guiyi_quant.subing_original_jm_research_v3 import ConfirmedRangeLower, ConfirmedTopDivergence
from guiyi_quant.subing_original_structure_review import RangeCandidate, ReviewPoint
from tests.unit.subing_original.test_entry_v4 import inputs


START = datetime.fromisoformat("2025-12-22T22:00+08:00")
TICK = timedelta(microseconds=1)
CONTRACT = "JM2605"


def at(minutes):
    return START + timedelta(minutes=minutes)


def held(quantity=4):
    period = HoldingPeriod("15m", "30m", START, JM_LONG_15M_HANDOVER)
    technical = ExitState("review02-held", "jm", CONTRACT, "LONG", "30m", START, rule_version=JM_15M_LONG_EXIT_V2)
    return DecisionState("jm", CONTRACT, START, quantity=quantity, period=period, exit_state=technical)


def bar(minute, *, close="105", low="103", ema="104", death=False):
    return ExitObservation("jm", CONTRACT, "30m", at(minute), at(minute) + TICK, D(close), at(minute - 30), D(low),
                           ema21=D(ema), raw_macd_cross=death)


def step(state, fact, **kwargs):
    return v4.advance_jm_research(state, DecisionFrame(fact.confirmed_at, exit=fact), **kwargs).decision


def fill(decision, *, id_suffix="", quantity=None, delay=1):
    intent = decision.exit
    time = intent.confirmed_at - TICK + timedelta(minutes=delay)
    return v4.apply_jm_research_fill(decision.state, SimpleNamespace(
        fill_id=f"{intent.intent_id}:fill{id_suffix}", decision_id=intent.intent_id, contract=CONTRACT,
        action=intent.action, side="LONG", quantity=intent.quantity if quantity is None else quantity,
        bar_end=time, fill_at=time,
    ))


def top(*, id="new-confirmed-top", confirmation=60):
    return ConfirmedTopDivergence(
        "jm", CONTRACT, "30m", id, at(confirmation), at(confirmation) + TICK,
        at(-60), at(-30), D(112), D(114), D(7), D(6),
    )


def follow(state, *, proof=None, minute=90):
    proof = proof or top()
    fact = bar(minute, death=True)
    return step(state, fact, structure_point=ReviewPoint(fact.bar_end, later_death_top=proof, cross="DEATH"))


@pytest.mark.parametrize("second_break", ["previous_low", "ema"])
def test_b11_books_first_fill_then_one_independent_divergence_and_clears_actual_two(second_break):
    first = step(held(), bar(30, close="105", low="106"))
    assert first.exit.quantity == 1 and first.state.quantity == 4 and first.state.first_previous_low_reduction is None
    first_filled = fill(first)
    assert first_filled.quantity == 3
    assert first_filled.first_previous_low_reduction.fill_id in first_filled.fill_ids
    confirmed = step(first_filled, bar(60),
                     structure_point=ReviewPoint(at(60), newly_confirmed_top=top(), cross="NONE"))
    assert confirmed.exit is None
    reduction = follow(confirmed.state)
    assert (reduction.exit.action, reduction.exit.quantity, reduction.state.quantity) == ("REDUCE", 1, 3)
    assert v4.B11_EVIDENCE in reduction.exit.evidence_ids
    duplicate = replace(bar(90, death=True), confirmed_at=bar(90).confirmed_at + TICK)
    pending = step(reduction.state, duplicate, structure_point=ReviewPoint(at(90), later_death_top=top(), cross="DEATH"))
    assert pending.exit == reduction.exit and pending.status == "EXIT_PENDING"
    later_pending = follow(pending.state, proof=top(id="another-proof", confirmation=90), minute=120)
    assert later_pending.exit == reduction.exit and later_pending.status == "EXIT_PENDING"
    after = fill(pending)
    assert after.quantity == 2
    repeated = follow(after, minute=120)
    assert repeated.exit is None and repeated.state.quantity == 2
    fact = bar(150, low="106") if second_break == "previous_low" else bar(150, ema="106")
    clear = step(repeated.state, fact)
    assert (clear.exit.action, clear.exit.quantity, clear.state.quantity) == ("CLEAR", 2, 2)
    assert fill(clear).quantity == 0


def test_b11_no_only_cached_divergence_no_unfilled_no_wrong_reduction_sequence():
    first = step(held(), bar(30, low="106"))
    observed_pending = step(first.state, bar(60))
    assert follow(observed_pending.state).exit == first.exit
    filled = fill(first)
    observed = step(filled, bar(60), top_divergence=top())
    cached_only = step(observed.state, bar(90, death=True))
    assert cached_only.exit is None and cached_only.reasons == ("SUBSEQUENT_REDUCTION_UNCONFIRMED",)
    died = step(observed.state, bar(90, death=True), structure_point=ReviewPoint(at(90), cross="DEATH"))
    assert died.exit is None
    no_stamp = replace(observed.state, first_previous_low_reduction=None)
    assert follow(no_stamp).exit is None

    larger_first = step(held(8), bar(30, low="106"))
    assert larger_first.exit.quantity == 2
    bigger_fill = fill(larger_first)
    clipped = replace(bigger_fill, quantity=3)  # Other supplied reductions are not B11 evidence.
    bigger_held = step(clipped, bar(60))
    assert bigger_held.state.first_previous_low_reduction is None
    assert follow(bigger_held.state).exit is None


def test_b11_does_not_use_preexisting_or_simultaneous_high_confirmation():
    first = step(held(), bar(30, low="106"))
    active = fill(first)
    observed = step(active, bar(60))
    assert follow(observed.state, proof=top(confirmation=30)).exit is None
    same = step(observed.state, bar(90, death=True),
                structure_point=ReviewPoint(at(90), newly_confirmed_top=top(confirmation=90), cross="DEATH"))
    assert same.exit is None


def test_b9_uses_current_structure_without_a_previous_low_reduction():
    first = step(held(), bar(30))
    observed = step(first.state, bar(60), structure_point=ReviewPoint(at(60), newly_confirmed_top=top()))
    result = follow(observed.state)
    assert (result.exit.action, result.exit.quantity, result.state.quantity) == ("REDUCE", 1, 4)
    assert result.exit.reasons == ("ACTIVE_BASIS_TOP_DIVERGENCE_DEATH_CROSS",)
    with pytest.raises(ValueError, match="STRUCTURE_EVIDENCE_CONFLICT"):
        step(observed.state, bar(90, death=True), top_divergence=top(id="conflicting"),
             structure_point=ReviewPoint(at(90), later_death_top=top(), cross="DEATH"))


def test_range_point_only_adopts_proof_when_first_close_below_is_present():
    proof = ConfirmedRangeLower("jm", CONTRACT, "30m", "box-lower", START, START, D(106))
    candidate = RangeCandidate(proof, D(110), "box", 0)
    only_known = ReviewPoint(at(30), known_range=candidate)
    no_break = step(held(), bar(30), previous_close=D(107), structure_point=only_known)
    assert no_break.exit is None
    with pytest.raises(ValueError, match="STRUCTURE_EVIDENCE_CONFLICT"):
        step(held(), bar(30), previous_close=D(107), range_lower=proof, structure_point=only_known)
    first_break = replace(only_known, first_close_below_range=True)
    assert step(held(), bar(30, ema="106"), previous_close=D(107), structure_point=first_break).exit.action == "CLEAR"
    valid = step(held(), bar(30), previous_close=D(107), structure_point=first_break)
    assert valid.exit.reasons == ("ACTIVE_BASIS_CONFIRMED_RANGE_LOWER",)


@pytest.mark.parametrize("prefix", ["NINETY_FIVE", "NINETY_NINE"])
def test_top_level_v6_research_volume_scenarios_cannot_create_real_or_recorded_entry(prefix):
    options = inputs(D(0))
    observation = options.pop("observation")
    frame = DecisionFrame(observation.confirmed_at, entry=observation)
    state = DecisionState("jm", CONTRACT)
    scenario = f"{prefix}_PERCENT_PREVIOUS"
    result = v4.advance_jm_research(state, frame, volume_scenario=scenario, **options)
    assert result.entry.evidence.volume_scenario == scenario and result.entry.intent is None
    assert result.decision.state.pending_entry is None
    recorded = RecordedOpening("not-an-actual-case", observation.source_identity, "a" * 64, observation.confirmed_at)
    with pytest.raises(ValueError, match="RECORDED_OPENING_SCOPE"):
        v4.advance_jm_research(state, frame, volume_scenario=scenario, recorded_opening=recorded, **options)
