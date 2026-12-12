from dataclasses import replace
from datetime import datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest

from guiyi_quant.subing_original.decision import DecisionFrame, DecisionState, advance
from guiyi_quant.subing_original.entry import EntryIntent, EntryObservation
from guiyi_quant.subing_original.exits import ExitObservation, JM_15M_LONG_EXIT_V2
from guiyi_quant.subing_original.holding import HoldingObservation, JM_LONG_15M_HANDOVER
from guiyi_quant.subing_original_jm_research import (
    JM_HANDED_30M_EMA21, JM_HANDED_30M_EXIT_V2, JM_HANDED_30M_FIRST_PREVIOUS_LOW,
    RecordedOpening, advance_jm_research, apply_jm_research_fill,
)
from guiyi_quant.subing_original_entry_v4 import NearZeroReview


START = datetime.fromisoformat("2026-03-02T13:00:00+08:00")
TICK = timedelta(microseconds=1)
CONTRACT = "JM2605"


def fill(decision_id, at, action="OPEN", quantity=4):
    return SimpleNamespace(fill_id=f"{decision_id}-{at.isoformat()}", decision_id=decision_id,
                           contract=CONTRACT, action=action, side="LONG", quantity=quantity,
                           bar_end=at, fill_at=at)


def opened():
    intent = EntryIntent("confirmed-jm-open", "jm", CONTRACT, "LONG", START, "15m", START, START.date())
    state = DecisionState("jm", CONTRACT, START, intent)
    return apply_jm_research_fill(state, fill(intent.decision_id, START + timedelta(minutes=1)))


def observation(minute, previous_minute, *, frequency="15m", close="103", low="102", ema="101", **kwargs):
    end = START + timedelta(minutes=minute)
    return ExitObservation(
        "jm", CONTRACT, frequency, end, end + TICK, Decimal(close),
        START + timedelta(minutes=previous_minute), Decimal(low) if low is not None else None,
        ema21=Decimal(ema) if ema is not None else None, **kwargs,
    )


def step(state, fact, *, holding_policy=None):
    return advance_jm_research(
        state, DecisionFrame(fact.confirmed_at, exit=fact), holding_policy=holding_policy,
    ).decision


def after_handover():
    state = opened()
    for minute in range(15, 91, 15):
        decision = step(state, observation(minute, minute - 15))
        state = decision.state
        assert decision.status == ("HOLD" if minute < 90 else "HANDOVER")
    assert state.period.handover_evidence_id == JM_LONG_15M_HANDOVER
    return state


@pytest.mark.parametrize("low", ["102", "106", None])
def test_handover_then_ema_break_clears_once_and_waits_for_fill(low):
    state = after_handover()
    first = observation(120, 90, frequency="30m", close="104", low=low, ema="105")
    frozen = advance(state, DecisionFrame(first.confirmed_at, exit=first))
    assert frozen.status == "WAIT_EVIDENCE"
    decision = step(state, first)
    assert decision.status == "EXIT_INTENT"
    assert (decision.exit.action, decision.exit.quantity) == ("CLEAR", 4)
    assert decision.exit.evidence_ids[-1] == JM_HANDED_30M_EMA21
    assert decision.state.quantity == 4
    next_state = apply_jm_research_fill(
        decision.state, fill(decision.exit.intent_id, first.bar_end + timedelta(minutes=1), "CLEAR", 1),
    )
    assert next_state.quantity == next_state.exit_state.pending.remaining == 3
    repeated = step(next_state, observation(150, 120, frequency="30m", close="103", low="102", ema="106"))
    assert repeated.status == "EXIT_PENDING"
    assert repeated.exit.intent_id == decision.exit.intent_id
    flat = apply_jm_research_fill(
        repeated.state, fill(decision.exit.intent_id, START + timedelta(minutes=151), "CLEAR", 3),
    )
    assert flat.quantity == 0 and flat.exit_state is None


def test_30m_strict_boundary_unresolved_previous_low_and_progress():
    state = after_handover()
    equal = step(state, observation(120, 90, frequency="30m", close="105", low="104", ema="105"))
    assert equal.status == "HOLD" and equal.exit is None
    gap = observation(180, 150, frequency="30m", close="104", low="102", ema="105")
    with pytest.raises(ValueError, match="30M_SEQUENCE_UNPROVEN"):
        step(equal.state, gap)
    low = step(equal.state, observation(150, 120, frequency="30m", close="105", low="106", ema="104"))
    assert low.status == "WAIT_EVIDENCE"
    assert low.reasons == ("PREVIOUS_LOW_ACTION_FOR_BASIS_UNCONFIRMED",)
    assert low.exit is None
    missing = step(low.state, observation(180, 150, frequency="30m", ema=None))
    assert missing.status == "WAIT_EVIDENCE"
    assert missing.reasons == ("ACTIVE_30M_EMA21_MISSING",)


def test_first_30m_cannot_skip_an_unseen_30m_bar_or_use_pre_handover_bar():
    state = after_handover()
    gap = observation(150, 120, frequency="30m", close="103", low="102", ema="110")
    with pytest.raises(ValueError, match="30M_SEQUENCE_UNPROVEN"):
        step(state, gap)
    at_handover = observation(90, 60, frequency="30m", close="103", low="102", ema="110")
    delayed_frame = replace(at_handover, confirmed_at=state.as_of + TICK)
    still_held = step(state, delayed_frame)
    assert still_held.status == "HOLD" and still_held.exit is None
    assert still_held.state.exit_state.last_bar_end is None


def test_30m_ema_rule_requires_verified_holding_basis_and_rejects_injected_evidence():
    state = after_handover()
    bar = observation(120, 90, frequency="30m", close="104", low="102", ema="110")
    with pytest.raises(ValueError, match="DECISION_SCOPE"):
        step(replace(state, period=replace(state.period, handover_evidence_id="pretended")), bar)
    with pytest.raises(ValueError, match="EXTERNAL_EXIT_EVIDENCE"):
        step(state, replace(bar, ema_close_evidence_id=JM_HANDED_30M_EMA21))
    assert step(opened(), bar).exit is None


def test_15m_v2_reduces_first_previous_low_and_clears_remainder_only_on_fill():
    state = opened()
    assert state.exit_state.rule_version == JM_15M_LONG_EXIT_V2
    reduced = step(state, observation(15, 0, close="102", low="103", ema="101"))
    assert (reduced.exit.action, reduced.exit.quantity, reduced.state.quantity) == ("REDUCE", 1, 4)
    after_fill = apply_jm_research_fill(
        reduced.state, fill(reduced.exit.intent_id, START + timedelta(minutes=16), "REDUCE", 1),
    )
    result = step(after_fill, observation(30, 15, close="102", low="101", ema="103"))
    assert (result.exit.action, result.exit.quantity, result.state.quantity) == ("CLEAR", 3, 3)
    assert result.state.period.active_frequency == "15m"


def test_unconfirmed_range_divergence_and_30m_basis_changes():
    state = after_handover()
    fact = observation(120, 90, frequency="30m", range_broken=True, divergence=True)
    decision = step(state, fact)
    assert decision.status == "WAIT_EVIDENCE"
    assert decision.reasons == ("RANGE_OR_MACD_ACTION_UNCONFIRMED",)
    for frequency, expected_reason in (("60m", "FORMAL_HANDOVER_RULE_UNCONFIRMED"),
                                       ("15m", "DOWNGRADE_RULE_UNCONFIRMED")):
        upper = HoldingObservation("jm", CONTRACT, frequency, fact.bar_end, fact.confirmed_at, True)
        attempt = advance_jm_research(
            decision.state,
            DecisionFrame(fact.confirmed_at + TICK, upper=upper, gross_floating=Decimal("1"),
                          mark_at=fact.confirmed_at),
        ).decision
        assert attempt.handover.reasons == (expected_reason,)
        assert attempt.state.period.active_frequency == "30m"


def test_recorded_opening_requires_matched_actual_volume_and_completed_cross_evidence():
    previous = START - timedelta(minutes=15)
    at = START + timedelta(days=1)
    evidence = "a" * 64
    opening = EntryObservation(
        "jm", CONTRACT, "15m", START.date(), START, START, "completed-case", cross="GOLDEN",
        dif=Decimal("1"), dea=Decimal("0"), volume=Decimal("100"), previous_volume=Decimal("70"),
        previous_bar_end=previous, previous_confirmed_at=previous, previous_source_identity="previous-completed-case",
        previous_dif=Decimal("-1"), previous_dea=Decimal("0"),
    )
    approval = RecordedOpening("conditioned-owner-open", opening.source_identity, evidence, at)
    review = NearZeroReview(CONTRACT, START, at, evidence, Decimal(0), "NEAR", "POST_HOC")
    initial = DecisionState("jm", CONTRACT)
    frame = DecisionFrame(START, entry=opening)
    result = advance_jm_research(initial, frame, recorded_opening=approval, near_zero=review)
    assert result.decision.status == "OPEN"
    assert result.entry.intent is None
    assert result.decision.state.quantity == 0 and result.opening_answer_sha256 == evidence
    for changed in (
        replace(opening, previous_dif=None), replace(opening, previous_source_identity=None),
        replace(opening, volume=None), replace(opening, volume=Decimal(0)), replace(opening, completed=False),
    ):
        with pytest.raises(ValueError, match="RECORDED_OPENING_IDENTITY"):
            advance_jm_research(initial, replace(frame, entry=changed), recorded_opening=approval, near_zero=review)
    with pytest.raises(ValueError, match="RECORDED_OPENING_IDENTITY"):
        advance_jm_research(initial, frame, recorded_opening=approval, near_zero=replace(review, source_identity="other"))
    with pytest.raises(ValueError, match="RECORDED_OPENING_SCOPE"):
        advance_jm_research(initial, frame, recorded_opening=approval, near_zero=review, volume_scenario="EQUAL_PREVIOUS")


def test_30m_v2_first_previous_low_reduces_once_and_ema_clears_filled_remainder():
    state = after_handover()
    first = observation(120, 90, frequency="30m", close="105", low="106", ema="104")
    old = step(state, first)
    assert old.status == "WAIT_EVIDENCE" and old.reasons == ("PREVIOUS_LOW_ACTION_FOR_BASIS_UNCONFIRMED",)
    reduced = step(state, first, holding_policy=JM_HANDED_30M_EXIT_V2)
    assert reduced.status == "EXIT_INTENT"
    assert (reduced.exit.action, reduced.exit.quantity, reduced.state.quantity) == ("REDUCE", 1, 4)
    assert JM_HANDED_30M_FIRST_PREVIOUS_LOW in reduced.exit.evidence_ids
    assert reduced.state.exit_state.pending == reduced.exit
    same_bar = replace(first, confirmed_at=first.confirmed_at + TICK)
    repeated = step(reduced.state, same_bar, holding_policy=JM_HANDED_30M_EXIT_V2)
    assert repeated.status == "EXIT_PENDING" and repeated.exit == reduced.exit and repeated.state.quantity == 4
    after_fill = apply_jm_research_fill(
        repeated.state, fill(reduced.exit.intent_id, first.bar_end + timedelta(minutes=1), "REDUCE", 1),
    )
    assert after_fill.quantity == 3 and after_fill.exit_state.pending is None and after_fill.exit_state.reduced_once
    second = observation(150, 120, frequency="30m", close="105", low="106", ema="104")
    following = step(after_fill, second, holding_policy=JM_HANDED_30M_EXIT_V2)
    assert following.status == "WAIT_EVIDENCE" and following.exit is None
    assert following.reasons == ("JM_HANDED_30M_SUBSEQUENT_PREVIOUS_LOW_UNCONFIRMED",)
    ema_only = observation(180, 150, frequency="30m", close="104", low="103", ema="105")
    clear = step(following.state, ema_only, holding_policy=JM_HANDED_30M_EXIT_V2)
    assert (clear.exit.action, clear.exit.quantity, clear.state.quantity) == ("CLEAR", 3, 3)
    assert JM_HANDED_30M_EMA21 in clear.exit.evidence_ids
    assert JM_HANDED_30M_EXIT_V2 in clear.exit.evidence_ids
    flat = apply_jm_research_fill(
        clear.state, fill(clear.exit.intent_id, ema_only.bar_end + timedelta(minutes=1), "CLEAR", 3),
    )
    assert flat.quantity == 0 and flat.exit_state is None


@pytest.mark.parametrize(
    "first",
    [
        observation(120, 90, frequency="30m", close="105", low="106", ema="105"),
        observation(120, 90, frequency="30m", close="105", low="106", ema=None),
        observation(120, 90, frequency="30m", close="105", low=None, ema="104"),
        observation(120, 90, frequency="30m", close="105", low="106", ema="104", raw_macd_cross=True),
        observation(120, 90, frequency="30m", close="105", low="106", ema="104", divergence=True),
        observation(120, 90, frequency="30m", close="105", low="106", ema="104", range_broken=True),
    ],
)
def test_30m_v2_cannot_restart_first_break_after_uncertain_prior_evidence(first):
    prior = step(after_handover(), first, holding_policy=JM_HANDED_30M_EXIT_V2)
    assert prior.status == "WAIT_EVIDENCE" and prior.exit is None
    later = observation(150, 120, frequency="30m", close="105", low="106", ema="104")
    subsequent = step(prior.state, later, holding_policy=JM_HANDED_30M_EXIT_V2)
    assert subsequent.status == "WAIT_EVIDENCE" and subsequent.exit is None
    assert subsequent.reasons == ("JM_HANDED_30M_FIRST_PREVIOUS_LOW_UNPROVEN",)


def test_30m_v2_holds_exact_previous_low_and_prior_clean_bars_keep_eligibility():
    first = observation(120, 90, frequency="30m", close="106", low="106", ema="104")
    prior = step(after_handover(), first, holding_policy=JM_HANDED_30M_EXIT_V2)
    assert prior.status == "HOLD" and prior.exit is None
    later = observation(150, 120, frequency="30m", close="105", low="106", ema="104")
    with pytest.raises(ValueError, match="DECISION_SCOPE"):
        step(prior.state, later)
    reduced = step(prior.state, later, holding_policy=JM_HANDED_30M_EXIT_V2)
    assert (reduced.exit.action, reduced.exit.quantity) == ("REDUCE", 1)


def test_30m_v2_does_not_assume_first_after_untracked_history_or_a_prior_reduction():
    state = after_handover()
    first = observation(120, 90, frequency="30m", close="105", low="106", ema="104")
    old = step(state, first)
    later = observation(150, 120, frequency="30m", close="105", low="106", ema="104")
    new = step(old.state, later, holding_policy=JM_HANDED_30M_EXIT_V2)
    assert new.status == "WAIT_EVIDENCE" and new.exit is None
    for unavailable in (replace(state, quantity=3), replace(state, exit_state=replace(state.exit_state, reduced_once=True))):
        result = step(unavailable, first, holding_policy=JM_HANDED_30M_EXIT_V2)
        assert result.status == "WAIT_EVIDENCE" and result.exit is None


def test_30m_v2_ema_and_previous_low_same_bar_create_one_clear():
    state = after_handover()
    first = observation(120, 90, frequency="30m", close="104", low="107", ema="106")
    result = step(state, first, holding_policy=JM_HANDED_30M_EXIT_V2)
    assert (result.exit.action, result.exit.quantity, result.state.quantity) == ("CLEAR", 4, 4)
    assert JM_HANDED_30M_FIRST_PREVIOUS_LOW not in result.exit.evidence_ids
    assert result.state.exit_state.first_break_at is None
