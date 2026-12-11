from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import pytest

from guiyi_quant.subing_original.decision import (
    DecisionFrame, DecisionState, advance, apply_account_protection, apply_entry_cancellation, apply_fill,
)
from guiyi_quant.subing_original.entry import O5_JM_15M_LONG, DailyBackground, EntryObservation
from guiyi_quant.subing_original.exits import ExitObligation, ExitObservation
from guiyi_quant.subing_original.holding import ContinuationBar, HoldingObservation


D = Decimal
AT = datetime(2026, 2, 3, 13, 15, tzinfo=UTC)
STEP = timedelta(minutes=15)
DAY = date(2026, 2, 4)
SOURCE = "d" * 64


@dataclass(frozen=True)
class FillFixture:
    fill_id: str
    decision_id: str
    contract: str
    side: str
    action: str
    quantity: int
    bar_end: datetime
    fill_at: datetime


@dataclass(frozen=True)
class TerminalOrderFixture:
    decision_id: str
    contract: str
    at: datetime
    status: str


def entry_observation():
    prior = datetime(2026, 2, 3, 7, tzinfo=UTC)
    dd = date(2026, 2, 3)
    return EntryObservation(
        "jm", "JM2605", "15m", DAY, AT, AT, SOURCE,
        cross="GOLDEN", dif=D(-1), dea=D(-2), volume=D(159873), previous_volume=D(40473),
        previous_bar_end=prior, previous_confirmed_at=prior, previous_source_identity=SOURCE,
        prior_trading_day=dd, daily=DailyBackground("JM2605", dd, prior, prior, D("1167.5"), D("1150.37"), SOURCE),
        close=D("1184.5"), ema21=D("1165.08603"),
    )


def fill(intent, *, at, action="OPEN", quantity=4, fill_id="fill-1", side="LONG"):
    return FillFixture(fill_id, intent, "JM2605", side, action, quantity, at, at)


def enter():
    return advance(DecisionState("jm", "JM2605"), DecisionFrame(
        AT, entry=entry_observation(), entry_policy=O5_JM_15M_LONG,
    ))


def opened(*, episode=None):
    decision = enter()
    return apply_fill(decision.state, fill(decision.entry.intent.decision_id, at=AT+timedelta(minutes=1)),
                      episode_evidence_id=episode)


def observe(state, index, *, direction=True, effective=False, close="1200", previous_low="1190",
            ema="1180", reduce_evidence=None, prior_index=None):
    now = AT+STEP*index
    prev = AT+STEP*(index-1 if prior_index is None else prior_index)
    candle = ExitObservation("jm", "JM2605", "15m", now, now, D(close), prev, D(previous_low),
                             ema21=D(ema), case_reduce_evidence_id=reduce_evidence)
    continuation = ContinuationBar(now, prev, direction, effective)
    return advance(state, DecisionFrame(now, exit=candle, continuation=continuation))


def test_original_waits_comparator_only_creates_intent():
    state = DecisionState("jm", "JM2605")
    original = advance(state, DecisionFrame(AT, entry=entry_observation()))
    assert original.status == "WAIT_CONFIRMATION"
    assert original.state.pending_entry is None
    comparator = enter()
    assert comparator.status == "OPEN"
    assert comparator.state.quantity == 0
    assert comparator.state.period is None
    assert advance(comparator.state, DecisionFrame(AT+STEP)).status == "ENTRY_PENDING"


def test_open_ack_must_match_physically_and_be_strictly_later():
    decision = enter()
    intent = decision.entry.intent
    same_time = fill(intent.decision_id, at=AT)
    with pytest.raises(ValueError, match="ENTRY_FILL"):
        apply_fill(decision.state, same_time)
    later = fill(intent.decision_id, at=AT+timedelta(minutes=1))
    with pytest.raises(ValueError, match="FILL_IDENTITY"):
        apply_fill(decision.state, replace(later, contract="JM2609"))
    state = apply_fill(decision.state, later)
    assert state.quantity == 4
    assert state.period.active_frequency == "15m"
    with pytest.raises(ValueError, match="FILL_IDENTITY"):
        apply_fill(state, later)


def test_cancelled_entry_remains_flat():
    decision = enter()
    event = TerminalOrderFixture(decision.entry.intent.decision_id, "JM2605", AT, "REJECTED")
    state = apply_entry_cancellation(decision.state, event)
    assert state.quantity == 0
    assert advance(state, DecisionFrame(AT+STEP)).status == "FLAT"


def test_six_confirmed_bars_handover_no_extra_high_period_or_pnl_gate():
    state = opened()
    for index in range(1, 6):
        step = observe(state, index)
        assert step.handover.status == "OBSERVATION"
        assert step.state.continuation.qualified_run == index
        assert step.state.period.active_frequency == "15m"
        state = step.state
    step = observe(state, 6)
    assert step.status == "HANDOVER"
    assert step.state.period.active_frequency == step.state.exit_state.basis_frequency == "30m"
    assert step.state.period.active_since == AT+6*STEP
    assert step.state.exit_state.episode_evidence_id is None
    later = observe(step.state, 7)
    assert later.status == "HOLD" and later.state.period.active_frequency == "30m"


@pytest.mark.parametrize(("direction", "effective"), [(None, False), (True, None), (False, False), (True, True)])
def test_six_run_breaks_on_unknown_opposing_or_effective_exit(direction, effective):
    state = opened()
    for index in range(1, 6):
        state = observe(state, index).state
    step = observe(state, 6, direction=direction, effective=effective)
    assert step.state.period.active_frequency == "15m"
    assert step.state.continuation.qualified_run == 0
    assert observe(step.state, 7).state.continuation.qualified_run == 1


def test_gap_cannot_extend_previous_run():
    state = opened()
    for index in range(1, 6):
        state = observe(state, index).state
    step = observe(state, 7)
    assert step.state.continuation.qualified_run == 1
    assert step.state.period.active_frequency == "15m"


def test_sixth_raw_breach_without_reviewed_action_cannot_handover():
    state = opened()
    for index in range(1, 6):
        state = observe(state, index).state
    step = observe(state, 6, close="1185", previous_low="1190")
    assert step.status == "WAIT_EVIDENCE"
    assert step.handover.status == "INPUT_INSUFFICIENT"
    assert step.state.continuation.qualified_run == 0
    assert step.state.period.active_frequency == "15m"


def test_later_received_duplicate_old_bar_does_not_extend_a_run():
    state = opened()
    for index in range(1, 6):
        state = observe(state, index).state
    now, bar_end = AT+7*STEP, AT+5*STEP
    prev = bar_end-STEP
    candle = ExitObservation("jm", "JM2605", "15m", bar_end, now, D(1200), prev, D(1190), ema21=D(1180))
    step = advance(state, DecisionFrame(now, exit=candle, continuation=ContinuationBar(bar_end, prev, True, False)))
    assert step.handover.reasons == ("EXIT_OBSERVATION_NOT_ACCEPTED",)
    assert step.state.continuation == state.continuation


def test_established_clear_keeps_identity_through_duplicated_or_new_hard_protection():
    state = opened()
    when = AT+STEP-timedelta(minutes=1)
    obligation = ExitObligation("risk", state.exit_state.position_id, "JM2605", "CLEAR", 4, 4,
                                when, ("RESEARCH_DAY_LOSS_LIMIT",), ("scenario",))
    applied = apply_account_protection(state, obligation)
    assert apply_account_protection(applied, obligation) == applied
    assert apply_account_protection(applied, replace(obligation, intent_id="later")) == applied


def test_old_basis_action_precedes_handover_and_partial_fill_preserves_obligation():
    state = opened(episode="isolated-test-episode")
    for index in range(1, 6):
        state = observe(state, index).state
    first = observe(state, 6, close="1185", previous_low="1190", reduce_evidence="isolated-case")
    assert first.status == "EXIT_INTENT"
    assert first.handover.status == "NOT_ELIGIBLE"
    assert first.state.period.active_frequency == "15m"
    assert first.exit.action == "REDUCE"
    assert first.state.quantity == 4
    second = observe(first.state, 7, close="1184", previous_low="1186")
    assert second.exit.action == "CLEAR" and second.exit.quantity == 4
    with pytest.raises(ValueError, match="EXIT_FILL_MISMATCH"):
        apply_fill(second.state, fill(first.exit.intent_id, at=AT+7*STEP+timedelta(minutes=1),
                                      action="REDUCE", quantity=1, fill_id="stale-reduce"))
    partial = apply_fill(second.state, fill(second.exit.intent_id, at=AT+7*STEP+timedelta(minutes=1),
                                           action="CLEAR", quantity=2, fill_id="fill-2"))
    assert partial.quantity == 2
    assert partial.exit_state.pending.remaining == 2
    flat = apply_fill(partial, fill(second.exit.intent_id, at=AT+7*STEP+timedelta(minutes=2),
                                   action="CLEAR", quantity=2, fill_id="fill-3"))
    assert flat.quantity == 0
    assert observe(flat, 8).status == "FLAT"


def test_account_hard_obligation_preempts_technical_observation():
    state = opened()
    when = AT+STEP-timedelta(minutes=1)
    obligation = ExitObligation("risk", state.exit_state.position_id, "JM2605", "CLEAR", 4, 4,
                                when, ("RESEARCH_DAY_LOSS_LIMIT",), ("scenario",))
    state = apply_account_protection(state, obligation)
    second = observe(state, 1)
    assert second.status == "EXIT_PENDING" and second.exit == obligation
    assert second.state.continuation.qualified_run == 0


def test_future_wrong_physical_and_late_current_facts_fail():
    state = opened()
    now = AT+STEP
    for fact in (HoldingObservation("jm", "JM2605", "30m", now, now+STEP, True),
                 HoldingObservation("jm", "JM2609", "30m", now, now, True)):
        with pytest.raises(ValueError, match="FACT_IDENTITY"):
            advance(state, DecisionFrame(now, upper=fact))
    with pytest.raises(ValueError, match="OBSERVATION_TIME"):
        advance(DecisionState("jm", "JM2605"), DecisionFrame(now, entry=entry_observation()))


def test_prefix_replay_has_exact_incremental_parity():
    def trace(length):
        state = opened()
        result = []
        for index in range(1, length+1):
            step = observe(state, index)
            result.append(step)
            state = step.state
        return result

    assert trace(5) == trace(9)[:5]
