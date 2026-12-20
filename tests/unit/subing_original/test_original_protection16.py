from dataclasses import replace
from datetime import datetime, timedelta
from decimal import Decimal as D

import pytest

from guiyi_quant import subing_original_protection16 as protection
from guiyi_quant.subing_original.exits import ExitObservation
from guiyi_quant.subing_original_short15 import ShortHoldingFrame, TICK
from scripts.research import subing_original_protection16 as study


def test_completed_sma_uses_distinct_windows_and_rejects_future_or_foreign_evidence():
    at = datetime.fromisoformat("2025-12-09T22:15:00+08:00")
    minute = timedelta(minutes=15)
    prior = at - minute
    points = tuple((at - step * minute, D(100)) for step in range(21, 0, -1)) + ((at, D(101)),)
    frame = ShortHoldingFrame(ExitObservation("jm", "JM2605", "15m", at, at + TICK, D(101), prior,
                              D(97), D(102), D(103)), at.date(), True, prior + TICK)
    warm = protection.Sma21Window("JM2605", "15m", "a" * 64, at + TICK, points)
    assert protection.sma21_pair(warm, frame) == (D(100), D(2101) / 21)
    for bad in (replace(warm, known_at=at + 2 * TICK), replace(warm, contract="JM2701"),
                replace(warm, closes=points[1:]), replace(warm, closes=(*points[:-1], (prior, D(101))))):
        with pytest.raises(ValueError, match="PROTECTION16_SMA21_PREFIX"):
            protection.sma21_pair(bad, frame)


def test_real_classroom_sma_rule_stays_conditional_and_waits_for_actual_quote():
    minutes, pairs, calendar, warm, hashes = study._archive()
    args = (pairs, calendar, warm, hashes["15m.json"])
    baseline, raw_trace = study._drive(minutes, *args, classroom=False)
    branch, trace = study._drive(minutes, *args, classroom=True)
    assert baseline.state.quantity == 4 and raw_trace[-1]["status"] == "WAIT_EVIDENCE"
    assert trace[-1]["reasons"] == (protection.REASON,)
    assert trace[-1]["previous_and_current_sma21"][1] < trace[-1]["close"] < trace[-1]["ema21"]
    assert branch.account.order_events[-2].reason == "SLIPPAGE_OUTSIDE_BAR"
    bar_161 = study.PROTECT + timedelta(minutes=1)
    prefix, past = study._drive(tuple(m for m in minutes if m.execution.bar.bar_end <= bar_161), *args, classroom=True)
    assert past == trace and prefix.state.quantity == prefix.state.exit_state.pending.remaining == 4
    assert prefix.account.tape == branch.account.tape[:len(prefix.account.tape)]
    assert branch.account.fills[-1].fill_at == bar_161 + timedelta(minutes=1)
    assert branch.state.quantity == 0
