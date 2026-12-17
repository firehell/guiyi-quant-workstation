"""Parity against the original core on completed prefixes, using its deterministic test series."""
from decimal import Decimal as D
import runpy

import pytest

from app.backtest_center.bd_luyao_native import FilteredFusion
from scripts.research.bd_luyao_study import ROOT

sample = runpy.run_path(str(ROOT / "packages/quant-core/tests/test_bd_luyao.py"))
bars = sample["BARS"]


@pytest.mark.parametrize("stage", ["G", "H", "I"])
def test_selected_anchor_is_vetoed_without_replacement_or_current_range(stage):
    _, reference = sample["replay"](len(bars))
    s = FilteredFusion(sample["SOURCE"], D(1), 10, stage, "BOTH")
    accepted = rejected = 0
    for i, (bar, (expected, trace)) in enumerate(zip(bars, reference, strict=True)):
        action = s.on_bar(bar, sample["FLAT"] if i >= 120 else None, sample["COSTS"])
        if not expected:
            assert action is None and s.trace == trace
            continue
        tr = sum(D(max(bars[j].high, bars[j-1].close) - min(bars[j].low, bars[j-1].close))
                 for j in range(i-20, i)) / 20
        assert tr == D(s.trace["prior_tr20"])
        assert s.trace["pattern_id"] == trace["pattern_id"]
        assert s.trace["initial_stop"] == trace["initial_stop"]
        veto = ((stage != "H" and trace["trigger"] == "BREAKOUT")
                or (stage != "G" and abs(D(bar.close) - D(trace["initial_stop"])) < tr))
        if veto:
            rejected += 1
            assert not action and not s.protection and s.trace["reason"] == "ENTRY_FILTERED"
        else:
            accepted += 1
            assert action == expected and s.stage == "F"
    assert rejected and accepted


def test_tr20_equality_keeps_the_selected_trade():
    s = FilteredFusion(sample["SOURCE"], D(1), 10, "H", "BOTH")
    for i, bar in enumerate(bars[:330]):
        s.on_bar(bar, sample["FLAT"] if i >= 120 else None, sample["COSTS"])
    expected, trace = sample["replay"](331)[1][-1]
    distance = abs(D(bars[330].close) - D(trace["initial_stop"]))
    s.ranges.clear()
    s.ranges.extend([distance] * 20)
    assert s.on_bar(bars[330], sample["FLAT"], sample["COSTS"]) == expected
    assert not s.trace["narrow"]


def test_trade_attribution_includes_new_positions_and_changed_sizes():
    from scripts.research.bd_luyao_four_audit import compare

    result = compare({"a": D(20), "b": D(-100), "c": D(3)}, {"a": D(30), "d": D(-6)})
    assert result["shared_pnl_change"] == 10
    assert result["removed_losses"] == result["removed_wins"] == result["added"] == 1
    assert result["removed_net"] == -97 and result["added_net"] == -6
