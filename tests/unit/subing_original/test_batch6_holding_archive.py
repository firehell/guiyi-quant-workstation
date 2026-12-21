"""Replay the H1–H3 picture cutoffs and keep hypothetical follow-ups separate."""

from dataclasses import replace
from datetime import datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest

from guiyi_quant.subing_original.decision import DecisionFrame, DecisionState, advance, apply_fill
from guiyi_quant.subing_original.exits import JM_15M_LONG_EXIT_V2, ExitState
from guiyi_quant.subing_original.holding import ContinuationProgress, HoldingPeriod
from scripts.research.subing_original_batch6_holding import CASES, select_case
from scripts.research.subing_original_jm_calibration import ARCHIVE, MAPPING, load_source
from scripts.research.subing_original_jm_replay import _at, _exit


D = Decimal
MINUTE = timedelta(minutes=1)
INTERVAL = 15 * MINUTE


@pytest.fixture(scope="module")
def holding_cases():
    if not (ARCHIVE / "phase-a-closeout-20261022/facts-audit.json").is_file() or not MAPPING.is_file():
        pytest.skip("locally audited JM2605 research archive is unavailable")
    rows, rank1, _ = load_source()
    cases = {}
    for case in CASES:
        bars, refs = select_case(case, rows["15m"], rank1)
        previous, current = bars[-2:]
        cases[case.code] = (_exit(previous, current, "15m"), [bars[i] for i in refs])
    return cases


def assumed_long(observed, case, *, quantity, reduced_once=False):
    previous = observed.previous_bar_end
    since = previous - INTERVAL
    return DecisionState(
        "jm", "JM2605", as_of=previous, quantity=quantity,
        period=HoldingPeriod("15m", "15m", since),
        exit_state=ExitState(
            f"batch6-{case}-assumed-long", "jm", "JM2605", "LONG", "15m", since,
            episode_evidence_id=f"batch6-{case}-assumed-complete-prior-history",
            last_bar_end=previous, last_confirmed_at=previous,
            rule_version=JM_15M_LONG_EXIT_V2, reduced_once=reduced_once,
        ),
        continuation=ContinuationProgress(last_bar_end=previous),
    )


def advance_bar(state, observed):
    return advance(state, DecisionFrame(observed.confirmed_at, exit=observed))


def assert_exit_intent(step, state, action, quantity):
    assert step.status == "EXIT_INTENT"
    assert step.state.quantity == state.quantity
    assert step.state.period == state.period
    assert step.exit is step.state.exit_state.pending
    assert step.exit.action == action
    assert step.exit.position_id == state.exit_state.position_id
    assert step.exit.contract == state.contract
    assert step.exit.confirmed_at == step.state.as_of
    assert step.exit.quantity == step.exit.remaining == quantity


def hypothetical_next(observed, *, close, previous_low, ema21):
    at = observed.bar_end + INTERVAL
    return replace(observed, bar_end=at, confirmed_at=at, previous_bar_end=observed.bar_end,
                   close=D(close), previous_low=D(previous_low), previous_high=None, ema21=D(ema21))


def acknowledged_first_reduction(step):
    at = step.exit.confirmed_at + MINUTE
    return apply_fill(step.state, SimpleNamespace(
        fill_id="hypothetical-completed-reduction", decision_id=step.exit.intent_id,
        contract=step.exit.contract, side="LONG", action="REDUCE", quantity=1, bar_end=at, fill_at=at,
    ))


def test_h1_actual_joint_break_creates_one_clear_and_keeps_its_obligation(holding_cases):
    observed, _ = holding_cases["H1"]
    assert observed.bar_end == datetime.fromisoformat("2026-01-21T22:15:00+08:00")
    assert (observed.close, observed.previous_low, observed.ema21) == (D("1121.5"), D("1125"), D("1124.400491"))
    state = assumed_long(observed, "H1", quantity=4)
    with pytest.raises(ValueError, match="ORIGINAL_DECISION_FACT_IDENTITY"):
        advance_bar(state, replace(observed, contract="JM2609"))
    step = advance_bar(state, observed)
    assert_exit_intent(step, state, "CLEAR", 4)
    assert any("EMA21" in reason for reason in step.exit.reasons)
    assert any("PREVIOUS_LOW" in reason for reason in step.exit.reasons)
    with pytest.raises(ValueError, match="ORIGINAL_DECISION_CLOCK_REGRESSION"):
        advance_bar(step.state, observed)
    delayed_copy = replace(observed, confirmed_at=observed.confirmed_at + MINUTE)
    duplicate = advance_bar(step.state, delayed_copy)
    assert duplicate.status == "EXIT_PENDING" and duplicate.exit == step.exit
    assert duplicate.state.quantity == 4


def test_h2_actual_first_previous_low_break_reduces_and_hypothetical_later_ema_clears(holding_cases):
    observed, _ = holding_cases["H2"]
    assert observed.bar_end == datetime.fromisoformat("2026-01-30T09:15:00+08:00")
    assert observed.previous_bar_end == datetime.fromisoformat("2026-01-29T23:00:00+08:00")
    assert (observed.close, observed.previous_low, observed.ema21) == (D("1174.5"), D("1189"), D("1170.121394"))
    state = assumed_long(observed, "H2", quantity=4)
    step = advance_bar(state, observed)
    assert_exit_intent(step, state, "REDUCE", 1)
    assert step.state.exit_state.first_break_at == observed.bar_end

    # These two observations and the acknowledgement are conditional probes.
    # Neither is read from the archive after the chart cutoff.
    regroup = hypothetical_next(observed, close="1175", previous_low="1173.5", ema21="1170.56")
    ema_only = hypothetical_next(regroup, close="1170", previous_low="1169.5", ema21="1170.51")
    pending = advance_bar(step.state, regroup)
    assert pending.status == "EXIT_PENDING" and pending.exit == step.exit
    pending_ema = advance_bar(pending.state, ema_only)
    assert pending_ema.status == "EXIT_PENDING" and pending_ema.exit == step.exit
    assert pending_ema.state.quantity == 4

    reduced = acknowledged_first_reduction(step)
    assert reduced.quantity == 3 and reduced.exit_state.pending is None
    assert reduced.exit_state.reduced_once and reduced.exit_state.first_break_at == observed.bar_end
    held = advance_bar(reduced, regroup)
    assert held.status == "HOLD" and held.state.quantity == 3
    inactive = advance_bar(held.state, replace(ema_only, frequency="30m"))
    assert inactive.status == "HOLD" and inactive.exit is None
    assert inactive.state.exit_state == held.state.exit_state
    checked = advance_bar(held.state, ema_only)
    assert_exit_intent(checked, held.state, "CLEAR", 3)


def test_h3_actual_unconfirmed_structure_holds_and_hypotheses_use_confirmed_residual(holding_cases):
    observed, (reference_one, reference_two) = holding_cases["H3"]
    assert observed.bar_end == datetime.fromisoformat("2026-01-26T09:30:00+08:00")
    assert (_at(reference_one) < _at(reference_two) == observed.previous_bar_end < observed.bar_end)
    assert D(reference_one["high"]) == D("1152.5") < D(reference_two["high"]) == D("1154.5")
    assert D(str(reference_one["dif"])) == D("5.069941") > D(str(reference_two["dif"])) == D("3.174684")
    assert (observed.close, observed.previous_low, observed.ema21) == (D("1149"), D("1146"), D("1145.911479"))
    assert observed.range_broken is None and observed.divergence is None
    state = assumed_long(observed, "H3", quantity=3, reduced_once=True)
    step = advance_bar(state, observed)
    assert step.status == "HOLD" and step.exit is None
    assert step.state.quantity == 3 and step.state.period == state.period
    assert step.state.exit_state.first_break_at is None

    # These alternative paths are hypothetical, never an extension of the archive.
    unchanged = hypothetical_next(observed, close="1149", previous_low="1147.5", ema21="1146.19")
    held = advance_bar(step.state, unchanged)
    assert held.status == "HOLD" and held.state.exit_state.first_break_at is None
    without_low_break = hypothetical_next(unchanged, close="1145", previous_low="1143.5", ema21="1146.08")
    checked = advance_bar(held.state, without_low_break)
    assert_exit_intent(checked, held.state, "CLEAR", 3)

    previous_low_only = hypothetical_next(observed, close="1147", previous_low="1147.5", ema21="1146.01")
    lower = advance_bar(step.state, previous_low_only)
    assert_exit_intent(lower, step.state, "REDUCE", 1)
    reduced = acknowledged_first_reduction(lower)
    assert reduced.quantity == 2 and reduced.exit_state.reduced_again_on_previous_low
    ema_only = hypothetical_next(previous_low_only, close="1145", previous_low="1143.5", ema21="1145.92")
    checked = advance_bar(reduced, ema_only)
    assert_exit_intent(checked, reduced, "CLEAR", 2)
    unproven = replace(reduced, exit_state=replace(reduced.exit_state, reduced_again_on_previous_low=False))
    abstained = advance_bar(unproven, ema_only)
    assert abstained.status == "WAIT_EVIDENCE" and abstained.exit is None
