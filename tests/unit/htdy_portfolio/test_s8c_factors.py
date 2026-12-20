"""Causality and attribution boundaries for batch 8 factor experiments."""

from datetime import datetime, timedelta
from decimal import Decimal as D

import numpy as np
import pytest

from scripts.research import s8c_bench as bench, s8c_report as report


def test_terminal_indicator_prefix_invariance_and_boundary():
    i = np.arange(140, dtype=float)
    close = 150 + i + np.sin(i)
    source = np.column_stack((close + 1, close - 1, close, 500 + i))
    source[122:, :3] *= 3
    values = bench.indicators(source)
    assert bench.observation(source, values, 90) == {}
    for end in (91, 120, 121):
        head = source[: end + 1]
        prefix = bench.indicators(head)
        for name in prefix:
            np.testing.assert_array_equal(prefix[name], values[name][: end + 1])
        expected = bench.observation(head, prefix, end)
        assert expected == bench.observation(source, values, end)
        assert expected["volume"] and expected["efficiency"]
        assert expected["channel20"] == 1


def test_invalid_windows_do_not_become_failures_or_replace_missing_data():
    source = np.full((92, 4), 23.0)
    source[:, 3] = 0
    obs = bench.observation(source, bench.indicators(source), 91)
    assert obs == dict(width=False, stddev=False, atr=False)
    assert bench.accept(obs, "volume", -1)
    assert bench.accept(obs, "base", 1)
    assert not bench.accept(obs, "atr", -1)
    with pytest.raises(ValueError, match="BAD_GATE"):
        bench.accept(obs, "unregistered", 1)
    with pytest.raises(ValueError, match="BAR_INVALID"):
        bench.indicators(source[:91])
    source[1, 3] = np.nan
    with pytest.raises(ValueError, match="BAR_INVALID"):
        bench.indicators(source)


@pytest.mark.parametrize("side", [-1, 1])
def test_channel_does_not_block_countertrend_or_reverse_close(side):
    at = datetime.fromisoformat("2025-04-17T10:00:00+08:00")
    known = at + timedelta(seconds=2)
    end = at.isoformat()
    feature = {bench.key("I2505", end): {"channel20": side}}

    class Leg:
        contract = "I2505"

        def advance_signals(self, clock, active):
            self.exit = dict(role="REVERSE_CLOSE", side=-side)
            self.pending = self.event = dict(
                role="SIGNAL_OPEN",
                side=side,
                signal_bar_end=end,
                signal_available_at=known.isoformat(),
                intent_created_at=clock.isoformat(),
                orders=[],
            )

    leg = bench.guarded(Leg, feature, "channel20")()
    with pytest.raises(ValueError, match="EARLY"):
        leg.advance_signals(known, True)
    leg.advance_signals(known + timedelta(seconds=58), True)
    assert leg.pending is None and leg.exit == dict(role="REVERSE_CLOSE", side=-side)
    assert leg.event["reason"] == "FACTOR_SKIP"
    result = {"attempts": [leg.event]}
    assert len(report.check_gate("I", "channel20", result, feature)) == 1
    assert bench.accept({"channel20": side}, "channel20", -side)
    assert bench.accept({"channel20": 0}, "channel20", side)
    leg.event["orders"] = [{"side": side}]
    with pytest.raises(ValueError, match="GATE_DRIFT"):
        report.check_gate("I", "channel20", result, feature)


def test_partial_exit_and_open_mark_share_entry_and_fees():
    at = "2023-01-18T13:45:02+08:00"
    base = dict(contract="JM2305", direction="LONG")
    opened = dict(
        **base,
        position_effect="OPEN",
        quantity=4,
        signal_available_at=at,
        native_trade_id="e",
    )
    reduced = dict(
        **base, native_entry_id="e", quantity=1, status="CLOSED", net_pnl="-35.4"
    )
    remaining = dict(
        **base,
        native_entry_id="e",
        quantity=3,
        status="OPEN",
        unrealized_pnl="100",
        fees="3.2",
    )
    result = dict(report={"native_fills": [opened]}, trades=[reduced, remaining])
    key = "JM2305", "LONG", at
    assert report.entries(result) == ({key: D("61.4")}, {key})
    remaining["quantity"] = 4
    with pytest.raises(ValueError, match="ENTRY_COLLISION"):
        report.entries(result)


def test_compare_closed_open_missing_and_replaced_entries():
    a, b, c, d = [(f"AL250{j}", "LONG", "time") for j in range(1, 5)]
    before = dict(
        pnl={a: -4, b: 9, c: 3},
        open=set(),
        equity=[0] * 726 + [8],
        net=8,
        dd=3,
        run_id="base",
    )
    after = dict(
        pnl={c: 6, d: 8},
        open={d},
        equity=[0] * 726 + [14],
        net=14,
        dd=2,
        run_id="trial",
        blocked={a},
    )
    details = []
    summary = report.compare("A", "atr", 1, before, after, details)
    assert summary["avoided"] == 4 and summary["missed"] == 9
    assert summary["kept_delta"] == 3 and summary["new_net"] == 8
    assert summary["delta"] == 6 and summary["dd_delta_pp"] == -1
    assert summary["improved_folds"] == 1 and summary["fold4"] == 6
    assert [(r["kind"], r["source"]) for r in details] == [
        ("avoided", "gate"),
        ("missed", "path"),
        ("kept", "common"),
        ("new", "path"),
    ]
    assert details[-1]["new_open"]
    assert report.partition([0] * 784, list(range(784)))["tail57"] == 57
    with pytest.raises(ValueError, match="CALENDAR"):
        report.partition([0] * 726, [0] * 726)


def test_scan_separates_eligibility_significance_and_strict_replication():
    good = {
        k: "1"
        for k in (
            "ic1",
            "ic2",
            "ic3",
            "diff1",
            "diff2",
            "diff3",
            "half1",
            "half2",
            "adjusted",
        )
    }
    good.update(p="0.001", q="0.05", bonf="True", q_adj="0.04", offsets="5.0")
    assert report.classification(good) == "严格复验"
    assert report.classification(dict(good, offsets="4.0")) == "通过主检"
    assert report.classification(dict(good, q="0.1")) == "同向线索"
    assert report.classification(dict(good, ic1="-1")) == "未通过"
    assert report.classification(dict(good, p="")) == "样本不足"


def test_prior_factor_identity_and_preheat():
    feature = {"a": {"atr": True, "width": False, "volume": True}, "b": {}}
    archived = {"a": ["regime", True, False, True], "b": ["unknown", None, None, None]}
    report.feature_parity(feature, archived)
    with pytest.raises(ValueError, match="FEATURE_COUNT"):
        report.feature_parity({"a": feature["a"]}, archived)
    with pytest.raises(ValueError, match="FEATURE_DRIFT"):
        report.feature_parity({"a": dict(feature["a"], atr=False), "b": {}}, archived)


def test_coverage_distinguishes_small_sides_weeks_and_undefined():
    row = {k: "30" for k in ("H1", "L1", "H2", "L2", "H3", "L3")}
    row.update(weeksH="20.0", weeksL="20.0", p="0.1")
    assert report.sample(row) == "eligible"
    assert report.sample(dict(row, H1="", p="")) == "counts"
    assert report.sample(dict(row, L2="29.0", weeksH="12", p="")) == "counts"
    assert report.sample(dict(row, weeksH="19", p="")) == "weeks"
    assert report.sample(dict(row, p="")) == "undefined"
