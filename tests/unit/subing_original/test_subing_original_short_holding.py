from dataclasses import replace
from datetime import date, datetime, timedelta
from decimal import Decimal as D
from types import SimpleNamespace

import pytest

from guiyi_quant import subing_original_short_holding as short
from guiyi_quant.subing_original.decision import DecisionState
from guiyi_quant.subing_original.exits import ExitObservation, ExitState
from guiyi_quant.subing_original.holding import HoldingObservation, HoldingPeriod
from scripts.research import subing_original_short_study as study


AT = datetime.fromisoformat("2026-01-05T22:00:00+08:00")
DAY = date(2026, 1, 6)
TICK = timedelta(microseconds=1)
CONTRACT = "JM2605"


def sample_position(*, anchor=True):
    active = AT + TICK
    period = HoldingPeriod("15m", "15m", active)
    held = ExitState("given-short-4", "jm", CONTRACT, "SHORT", "15m", active)
    state = DecisionState("jm", CONTRACT, active, quantity=4, period=period, exit_state=held)
    proof = short.OpeningDayHigh("jm", CONTRACT, held.position_id, DAY, AT, AT, D(110), "session-first-completed-prefix", True)
    return short.ShortPosition(state, active, DAY, proof if anchor else None)


def frame(minute=15, *, close="109", previous_high="108", ema="108"):
    end = AT + timedelta(minutes=minute)
    previous = end - timedelta(minutes=15)
    observation = ExitObservation("jm", CONTRACT, "15m", end, end + TICK, D(close), previous, D(100),
                                  D(previous_high), D(ema))
    return short.ShortHoldingFrame(observation, DAY, True, previous + TICK)


def fill(intent, quantity, *, later=1):
    at = intent.confirmed_at + timedelta(minutes=later)
    return SimpleNamespace(fill_id=f"fill-{quantity}-{later}", decision_id=intent.intent_id, contract=CONTRACT,
                           side="SHORT", action="CLEAR", fill_at=at, bar_end=at, quantity=quantity)


def test_ordinary_pre_high_and_ema_only_supply_course_evidence_without_invented_quantity():
    result = short.advance_short_holding(sample_position(anchor=False), frame())
    assert result.status == "WAIT_EVIDENCE" and result.exit is None
    assert result.observations[:2] == ("C004_R01_CLOSE_ABOVE_PREVIOUS_HIGH", "MANAGING_EMA_ABOVE_SHORT_CONTEXT_C003_R03_C009_R03")
    absent_clock = short.advance_short_holding(sample_position(), replace(frame(), previous_confirmed_at=None))
    assert "PREVIOUS_HIGH_INPUT_UNPROVEN" in absent_clock.observations
    equal = short.advance_short_holding(sample_position(), frame(close="108"))
    assert "C004_R01_CLOSE_ABOVE_PREVIOUS_HIGH" not in equal.observations


def test_fixed_pre_entry_day_high_is_strict_and_protects_until_actual_fill():
    initial = sample_position()
    equal = short.advance_short_holding(initial, frame(close="110"))
    assert equal.exit is None
    decision = short.advance_short_holding(equal.position, frame(30, close="111"))
    assert (decision.exit.action, decision.exit.quantity, decision.position.decision.quantity) == ("CLEAR", 4, 4)
    assert short.DAY_HIGH_OWNER in decision.exit.evidence_ids
    with pytest.raises(ValueError, match="EXIT_FILL_MISMATCH"):
        short.apply_short_fill(decision.position, fill(decision.exit, 1, later=0))
    partial = short.apply_short_fill(decision.position, fill(decision.exit, 1))
    assert partial.decision.quantity == 3
    waiting = short.advance_short_holding(partial, replace(frame(45, close="104"), coverage_ok=False))
    assert waiting.status == "EXIT_PENDING" and waiting.exit.remaining == 3
    final = short.apply_short_fill(waiting.position, fill(decision.exit, 3, later=31))
    assert final.decision.quantity == 0


@pytest.mark.parametrize("change", ["future", "wrong-position", "missing", "next-trading-day"])
def test_day_high_requires_previous_same_position_complete_same_day_evidence(change):
    state, tick = sample_position(), frame(close="111")
    if change in ("future", "wrong-position"):
        altered = replace(state.day_high, known_at=AT + TICK) if change == "future" else replace(
            state.day_high, position_id="different",
        )
        with pytest.raises(ValueError, match="PRE_ENTRY_HIGH_IDENTITY"):
            replace(state, day_high=altered)
        return
    if change == "missing":
        state = replace(state, day_high=replace(state.day_high, complete_session_prefix=False))
    else:
        tick = replace(tick, trading_day=DAY + timedelta(days=1))
    result = short.advance_short_holding(state, tick)
    assert result.exit is None and "PRE_ENTRY_TRADING_DAY_HIGH_UNPROVEN" in result.observations


def test_trading_day_cannot_return_to_entry_day_after_rollover():
    first_frame = frame()
    first = short.advance_short_holding(sample_position(), first_frame)
    next_frame = frame(1440, close="111")
    next_frame = replace(
        next_frame, trading_day=DAY + timedelta(days=1), previous_confirmed_at=first_frame.bar.confirmed_at,
        bar=replace(next_frame.bar, previous_bar_end=first_frame.bar.bar_end),
    )
    next_step = short.advance_short_holding(first.position, next_frame)
    assert next_step.exit is None and next_step.position.last_trading_day == DAY + timedelta(days=1)
    mislabeled = frame(1455, close="111")
    with pytest.raises(ValueError, match="ORIGINAL_SHORT_TRADING_DAY_SEQUENCE"):
        short.advance_short_holding(next_step.position, mislabeled)
    same_day = short.advance_short_holding(
        next_step.position, replace(mislabeled, trading_day=DAY + timedelta(days=1)),
    )
    assert same_day.exit is None and "PRE_ENTRY_TRADING_DAY_HIGH_UNPROVEN" in same_day.observations


def test_previous_high_confirmation_cannot_be_backdated():
    opening = sample_position()
    first, second = frame(), frame(30)
    delayed_first = replace(first, bar=replace(first.bar, confirmed_at=second.bar.bar_end + TICK))
    delayed_position = short.advance_short_holding(opening, delayed_first).position
    delayed_candidate = replace(second, bar=replace(second.bar, confirmed_at=second.bar.confirmed_at + TICK))
    for claim in (delayed_first.bar.confirmed_at, first.bar.bar_end, None):
        decision = short.advance_short_holding(delayed_position, replace(delayed_candidate, previous_confirmed_at=claim))
        assert decision.exit is None and "PREVIOUS_HIGH_INPUT_UNPROVEN" in decision.observations
        assert "C004_R01_CLOSE_ABOVE_PREVIOUS_HIGH" not in decision.observations

    timely_position = short.advance_short_holding(opening, first).position
    observed = short.advance_short_holding(timely_position, second)
    assert "C004_R01_CLOSE_ABOVE_PREVIOUS_HIGH" in observed.observations
    spoofed = short.advance_short_holding(timely_position, replace(second, previous_confirmed_at=first.bar.bar_end))
    assert "PREVIOUS_HIGH_INPUT_UNPROVEN" in spoofed.observations


def test_confirmed_range_reentry_is_different_from_full_range_upper_break_and_divergence_cannot_reverse():
    opening = sample_position()
    risk = short.RangeReentry(CONTRACT, "15m", D(104), D(109), AT - timedelta(hours=2),
                              AT - timedelta(hours=1), D(103), "original-down-breakout-range")
    current = frame(close="106")
    top = short.BottomDivergence(CONTRACT, "15m", current.bar.bar_end, current.bar.confirmed_at, "separately-reviewed-bottom")
    result = short.advance_short_holding(opening, replace(current, range_reentry=risk, bottom_divergence=top))
    assert result.exit is None
    assert "C004_R03_BELOW_BOX_BREAKOUT_REENTERED_BOX" in result.observations
    assert "C011_R02_CONFIRMED_BOTTOM_DIVERGENCE_PROTECTION_ONLY" in result.observations
    with pytest.raises(ValueError, match="RANGE_SOURCE"):
        short.advance_short_holding(opening, replace(current, range_reentry=replace(risk, breakout_close=D(105))))
    with pytest.raises(ValueError, match="DIVERGENCE_SOURCE"):
        short.advance_short_holding(opening, replace(current, bottom_divergence=replace(top, confirmed_at=top.confirmed_at + TICK)))


def test_proven_profitable_higher_context_keeps_basis_and_late_or_same_time_fails():
    opening = sample_position()
    higher = HoldingObservation("jm", CONTRACT, "30m", AT + timedelta(minutes=30), AT + timedelta(minutes=30), True)
    decision_at = higher.bar_end + TICK
    observed = short.observe_short_handover(opening, higher=higher, gross_floating=D(1),
                                           mark_at=higher.confirmed_at, as_of=decision_at)
    assert observed == ("C005_R05_PROFIT_AND_HIGHER_SUPPORT_OBSERVED_HANDOVER_CLOCK_UNKNOWN",)
    same = short.observe_short_handover(opening, higher=higher, gross_floating=D(1),
                                       mark_at=higher.confirmed_at, as_of=higher.bar_end)
    assert same == ("HANDOVER_INPUT_UNPROVEN",)
    loss = short.observe_short_handover(opening, higher=higher, gross_floating=D(-1),
                                       mark_at=higher.confirmed_at, as_of=decision_at)
    assert loss == ("C005_R05_HANDOVER_NOT_ELIGIBLE",)
    assert opening.decision.period.active_frequency == "15m"


def stop_plan(*, stop="109", confirmed_at=AT):
    return short.plan_initial_stop(
        contract=CONTRACT, frequency="15m", side="SHORT", entry_reference=D(104), stop_price=D(stop),
        risk_budget=D(1000), multiplier=D(60), confirmed_at=confirmed_at, opening_at=AT + timedelta(hours=1),
        source_identity="technical-stop-defined-before-entry",
    )


def discipline_event(*, minute=10, trading_day=DAY, **options):
    base = short.DisciplineFrame(
        "shared-given-account", "jm", AT + timedelta(minutes=minute), trading_day, "sealed-facts", D(0), D(2000), False,
        fresh_clear_trend=True, fresh_entry_qualified=True, account_flat_confirmed=True, stop_plan=stop_plan(),
        standard_regime="TREND", direction_supported=True, candidate_contract=CONTRACT, candidate_frequency="15m",
        candidate_side="SHORT",
    )
    return replace(base, **options)


def test_pretrade_nominal_sizing_and_identity_are_separate_from_account_permission():
    plan = stop_plan()
    assert (plan.nominal_size.quantity, plan.nominal_size.stop_loss_per_lot, plan.nominal_size.planned_stop_loss) == (
        3, D(300), D(900),
    )
    with pytest.raises(ValueError, match="STOP_PLAN_UNPROVEN"):
        stop_plan(stop="103")
    with pytest.raises(ValueError, match="STOP_PLAN_UNPROVEN"):
        stop_plan(confirmed_at=AT + timedelta(hours=1))
    state = short.DisciplineState("shared-given-account")
    assert short.evaluate_discipline(state, discipline_event(candidate_contract="JM2609")).status == "WAIT_PROTECTIVE_STOP_PLAN"
    assert short.evaluate_discipline(state, discipline_event(standard_regime="RANGE")).status == "STANDARD_TREND_ENTRY_BLOCKED"
    assert short.evaluate_discipline(state, discipline_event(observed_daily_loss=None)).status == "WAIT_RISK_FACTS"


def test_daily_stop_is_account_wide_and_does_not_lift_unreconciled_clear_at_rollover():
    state = short.DisciplineState("shared-given-account")
    stopped = short.evaluate_discipline(state, discipline_event(observed_daily_loss=D(2000), account_flat_confirmed=False))
    assert stopped.status == "ACCOUNT_CLEAR_PENDING" and stopped.state.account_clear_pending
    other = short.evaluate_discipline(
        stopped.state, discipline_event(minute=11, product="sa", observed_daily_loss=D(1000), account_flat_confirmed=True),
    )
    assert other.status == "DAILY_NEW_ENTRY_BLOCKED"
    unfinished = short.evaluate_discipline(
        stopped.state, discipline_event(minute=1440, trading_day=DAY + timedelta(days=1), account_flat_confirmed=None),
    )
    assert unfinished.status == "ACCOUNT_CLEAR_PENDING"
    next_day = short.evaluate_discipline(
        unfinished.state, discipline_event(minute=1441, trading_day=DAY + timedelta(days=1)),
    )
    assert next_day.status == "ENTRY_RECHECK_ALLOWED"


def test_same_day_or_unclear_next_day_never_clears_streak_gate():
    initial = short.DisciplineState("shared-given-account")
    paused = short.evaluate_discipline(initial, discipline_event(consecutive_loss_stop=True))
    reason = "PRODUCT_NEW_ENTRY_BLOCKED_AFTER_LOSS_STREAK"
    assert paused.status == reason
    assert short.evaluate_discipline(paused.state, discipline_event(minute=11)).status == reason
    tomorrow = DAY + timedelta(days=1)
    assert short.evaluate_discipline(paused.state, discipline_event(minute=1440, trading_day=tomorrow, fresh_clear_trend=False)).status == reason
    assert short.evaluate_discipline(paused.state, discipline_event(minute=1440, trading_day=tomorrow, fresh_entry_qualified=None)).status == reason
    assert short.evaluate_discipline(paused.state, discipline_event(minute=1440, trading_day=tomorrow)).status == "ENTRY_RECHECK_ALLOWED"


@pytest.mark.skipif(not study.OPEN_HANDOVER.exists(), reason="Local opened course archive unavailable")
def test_open_calibration_and_2023_fold_replay():
    result = study.replay()
    path = result["pre_entry_day_high"]
    assert D(path["opening_day_high"]["high"]) == D(1082)
    assert D(path["trace"][-1]["close"]) == D("1082.5")
    assert datetime.fromisoformat(path["opening_day_high"]["known_at"]) < datetime.fromisoformat(path["given_opened_at"])
    assert all(left["confirmed_at"] == right["previous_confirmed_at"] for left, right in zip(path["trace"], path["trace"][1:]))
    assert path["trace"][-1]["obligation"]["quantity"] == path["trace"][-1]["quantity_before_fills"] == 4
    assert any("C004_R01_CLOSE_ABOVE_PREVIOUS_HIGH" in row["observations"] for row in path["trace"][:-1])
    assert result["course05"]["active_basis_after"] == "15m"
    assert all(case["status"] == "WAIT_EVIDENCE" for pair in result["c3_c4_c5"]["charts"].values() for case in pair)
    assert result["executed_fills"] == 0
