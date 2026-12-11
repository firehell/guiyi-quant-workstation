"""Replay the four disclosed calibration charts when the audited archive is present."""

from datetime import datetime
from decimal import Decimal

import pytest

from guiyi_quant.subing_original.decision import DecisionFrame, DecisionState, advance
from guiyi_quant.subing_original.entry import O5_JM_15M_LONG, evaluate_entry
from guiyi_quant.subing_original.exits import ExitState
from guiyi_quant.subing_original.holding import ContinuationProgress, HoldingPeriod
from scripts.research.subing_original_jm_calibration import ARCHIVE, MAPPING, calibrated_entry_observations, load_source
from scripts.research.subing_original_jm_replay import _at, _cross, _exit


@pytest.fixture(scope="module")
def archive():
    if not (ARCHIVE / "phase-a-closeout-20261022/facts-audit.json").is_file() or not MAPPING.is_file():
        pytest.skip("locally audited JM2605 research archive is unavailable")
    return load_source()


def test_ab_intersections_are_observable_without_promoting_owner_labels_to_entry_facts(archive):
    observations = dict(calibrated_entry_observations())
    for case, height in (("JM15-02", "9.677331"), ("JM15-03", "12.835508")):
        observation = observations[case]
        original = evaluate_entry(observation)
        comparison = evaluate_entry(observation, O5_JM_15M_LONG)
        assert round(original.evidence.original_golden_cross_height, 6) == Decimal(height)
        assert round(original.evidence.original_golden_cross_distance, 6) == Decimal(height)
        assert original.status == "WAIT_CONFIRMATION" and original.intent is None
        assert comparison.evidence.o5_both_lines_near_zero is False


@pytest.mark.parametrize(("signal", "sixth", "breach", "frequency"), [
    ("2025-12-29T22:45:00+08:00", "2025-12-30T10:15:00+08:00", None, "30m"),
    ("2026-02-03T21:15:00+08:00", "2026-02-03T22:45:00+08:00", "2026-02-03T21:45:00+08:00", "15m"),
])
def test_cd_completed_prefix_from_assumed_long(archive, signal, sixth, breach, frequency):
    rows, rank1, _ = archive
    at = datetime.fromisoformat(signal)
    bars = rows["15m"]
    index = next(index for index, row in enumerate(bars) if _at(row) == at)
    assert _cross(bars[index - 1], bars[index]) == "GOLDEN"
    period = HoldingPeriod("15m", "15m", at)
    position = ExitState("conditional-long", "jm", "JM2605", "LONG", "15m", at)
    state = DecisionState("jm", "JM2605", as_of=at, quantity=1, period=period, exit_state=position,
                          continuation=ContinuationProgress(last_bar_end=at))
    for offset in range(1, 7):
        previous, row = bars[index + offset - 1:index + offset + 1]
        assert rank1["selected_since"] <= row["trading_day"] <= rank1["selected_through"]
        observed = _exit(previous, row, "15m")
        step = advance(state, DecisionFrame(observed.confirmed_at, exit=observed))
        assert step.exit is None and step.state.quantity == state.quantity
        if offset < 6:
            assert step.state.period.active_frequency == "15m"
        state = step.state
    assert state.as_of == datetime.fromisoformat(sixth) and state.period.active_frequency == frequency
    if breach is None:
        assert Decimal(row["low"]) < observed.previous_low < observed.close
        assert state.continuation.qualified_run == 6 and state.continuation.momentum_run == 0
        assert step.handover.status == "HANDOVER"
        assert state.period.active_since == state.as_of
    else:
        assert state.continuation.protection_failed_at == datetime.fromisoformat(breach)
        assert step.handover.status == "NOT_ELIGIBLE"
