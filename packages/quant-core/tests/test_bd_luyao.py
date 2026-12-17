"""Synthetic deterministic prefixes. Only the native center can establish actual execution."""
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal as D
from random import Random

import pytest

from guiyi_quant.bd_luyao import Costs, FusionStrategy, structure_stop
from guiyi_quant.bd_strategy import BDAccount, BDDecision, BDStrategy
from guiyi_quant.compute import CompletedBar, SeriesIdentity
from guiyi_quant.compute.patterns import PatternState

SOURCE = SeriesIdentity("JM", "JM2601", "leg", "30m", "test")
START = datetime(2025, 1, 1, tzinfo=UTC)
STEP = timedelta(minutes=1)
EQUITY = D(1_000_000)
FLAT = BDAccount(EQUITY, EQUITY, 0, 0, 0, D(0), D(0), None, D(10_000), D(10_000))
COSTS = Costs(D(2), D(4), 1)


def bars():
    rng = Random(81)
    price = 1000
    for i in range(400):
        close = price + rng.randint(-15, 15)
        t = START + 30 * i * STEP
        known = t + timedelta(seconds=2)
        yield CompletedBar("JM2601", "leg", t.date(), "day", t, known, known, price,
                           max(price, close)+rng.randint(1, 6), min(price, close)-rng.randint(1, 6),
                           close, 1000, "VALID")
        price = close


BARS = tuple(bars())


def replay(n, stage="F", direction="BOTH", account=FLAT):
    s = FusionStrategy(SOURCE, D(1), 10, stage, direction)
    outputs = []
    for i, bar in enumerate(BARS[:n]):
        result = s.on_bar(bar, account if i >= 120 else None, COSTS)
        outputs.append((result, s.trace.copy()))
    return s, outputs


def filled(stage="F", side=-1):
    n = 331 if side == -1 else 346
    s, out = replay(n, stage)
    decision, trace = out[-1]
    t = BARS[n-1].bar_end
    entry = D(BARS[n-1].close) + side
    assert s.on_minute(t+STEP, entry + 1, entry - 1, FLAT) is None
    assert s.recheck(decision, FLAT, entry, COSTS) is None
    s.on_fill("core", side, entry, decision.core_target, D(2)*decision.core_target)
    a = replace(FLAT, side=side, core_qty=decision.core_target, core_net_profit=D(3000),
                trade_net_profit=D(3000), trade_start_equity=EQUITY)
    return s, a, t + 2*STEP, entry, D(trace["initial_stop"])


def test_truncated_restarts_and_a_baseline_match_and_obstacle_is_informational():
    _, full = replay(400)
    for stop in (120, 330, 331, 346, 398):
        assert replay(stop)[1] == full[:stop]
    base = BDStrategy()
    expected = [base.on_bar(b.bar_end, *map(D, (b.open, b.high, b.low, b.close)), FLAT if i >= 120 else None)
                for i, b in enumerate(BARS)]
    assert [decision for decision, _ in replay(400, "A")[1]] == expected
    assert any(t.get("reason") == "NO_VALID_ANCHOR" for _, t in full)
    decision, trace = full[330]
    assert decision == BDDecision(-1, 13, 0, "RANGE_BREAK")
    assert trace["trigger"] == "BREAKOUT" and trace["pattern_kind"] == "head_shoulders"
    assert trace["reference_obstacle"] == "966" and trace["initial_stop"] == "972"
    assert trace["anchor_available_at"] == BARS[330].available_at.isoformat()
    assert trace["remaining_capacity"] == 20 and D(trace["risk_per_lot"]) == 66
    assert replay(331, "C")[1][-1][0].core_target == 10
    assert replay(331, direction="LONG")[1][-1][1]["reason"] == "DIRECTION_EXCLUDED"
    assert replay(346, direction="SHORT")[1][-1][1]["reason"] == "DIRECTION_EXCLUDED"


@pytest.mark.parametrize("side", [1, -1])
def test_shift_only_effective_on_next_minute_and_stop_latches(side):
    s, a, t, entry, stop = filled(side=side)
    one = 2*entry-stop
    assert D(s.protection["one_r"]) == one
    # One bar touches both entry and the trigger. This is not a retroactive stop.
    assert s.on_minute(t, max(entry, one), min(entry, one), a) is None
    assert s.trace["reason"] == "MOVE_TO_BREAKEVEN"
    assert D(s.protection["stop"]) == entry
    close = s.on_minute(t+STEP, entry+1, entry-1, a)
    assert close == BDDecision(0, 0, 0, "BREAKEVEN_STOP")
    assert s.on_minute(t+2*STEP, one+1, one-1, a) == close
    assert s.on_minute(t+3*STEP, one+1, one-1, FLAT) is None
    assert not s.protection


@pytest.mark.parametrize("side", [1, -1])
def test_stop_wins_ambiguous_high_low_and_2r_never_flattens_core(side):
    s, a, t, entry, stop = filled(side=side)
    two = 3*entry-2*stop
    assert s.on_minute(t, max(stop, two), min(stop, two), a).reason == "STRUCTURE_STOP"
    assert not s.protection["target_reached"]
    s, a, t, entry, stop = filled(side=side)
    s.on_fill("tactical", side, entry+side, 2, D(4))
    both = replace(a, tactical_qty=2)
    trim = s.on_minute(t, max(entry, two), min(entry, two), both)
    assert trim == BDDecision(side, a.core_qty, 0, "TWO_R_TRIM")
    assert s.on_minute(t+STEP, two+1, two-1, both) == trim
    assert s.on_minute(t+2*STEP, two+1, two-1, a) is None
    assert s.protection["target_reached"]
    order = BDDecision(side, a.core_qty, 1, "REFILL")
    assert s.recheck(order, a, entry+side, COSTS) == "INVALID_PROTECTION_AT_OPEN"


def test_two_r_without_tactical_prevents_future_adds_and_d_e_are_independent():
    for stage in ("D", "E", "F"):
        s, a, t, entry, stop = filled(stage)
        assert s.on_minute(t, entry, 3*entry-2*stop, a) is None
        assert s.protection["breakeven"] == (stage in ("E", "F"))
        assert s.protection["target_reached"] == (stage == "F")
        assert s.protection["entry_price"] == str(entry)


def test_risk_and_margin_checked_twice_no_extra_size_from_marked_gains():
    assert structure_stop(D("101.25"), D("0.5"), 1) == D("100.5")
    assert structure_stop(D("101.25"), D("0.5"), -1) == D("102")
    s, out = replay(331)
    order = out[-1][0]
    assert s.recheck(order, FLAT, D(973), COSTS) == "INVALID_PROTECTION_AT_OPEN"
    assert s.recheck(order, FLAT, D(800), COSTS) == "RISK_LIMIT_AT_OPEN"
    assert s.recheck(order, replace(FLAT, short_margin_per_lot=D(20_000)), D(967), COSTS) == "MARGIN_LIMIT_AT_OPEN"
    assert replay(331, account=replace(FLAT, short_margin_per_lot=D(200_000)))[1][-1][0].core_target == 1
    assert replay(331, account=replace(FLAT, short_margin_per_lot=D(200_001)))[1][-1][0] is None
    s, a, _, entry, _ = filled("D")
    add = BDDecision(-1, a.core_qty, 6, "BD_FLIP")
    assert s.recheck(add, replace(a, core_net_profit=D(0)), entry, COSTS) == "BD_ADD_PROFIT_LOST_AT_OPEN"
    assert s.recheck(add, a, entry-1, COSTS) is None
    marked = replace(a, equity=EQUITY+D(26000), core_net_profit=D(26000), trade_net_profit=D(26000))
    assert s.recheck(add, marked, entry-200, COSTS) == "RISK_LIMIT_AT_OPEN"


def test_active_anchors_order_expiry_and_trendline_breakout_reset():
    s, _ = replay(331)
    book = s.anchors
    event, _ = book.select("SHORT", D(968))
    def make(key, price, at):
        start = replace(event.boundary.start, price=price)
        return replace(event, pattern_id=key, available_at=at, boundary=replace(event.boundary, start=start, slope=0))
    now = event.available_at
    items = [make("early", 969, now-STEP), make("z", 970, now), make("a", 970, now), make("far", 980, now)]
    book.active = {e.pattern_id: ("SHORT", e) for e in items}
    assert book.select("SHORT", D(968))[0].pattern_id == "a"
    assert book.select("LONG", D(968)) is None
    s, _ = replay(400)
    assert event.pattern_id not in s.anchors.active
    assert all(e.state != PatternState.INVALID for _, e in s.anchors.active.values())


def test_bad_prefix_warmup_invalid_terms_and_unmatched_holdings_fail():
    s = FusionStrategy(SOURCE, D(1), 10)
    with pytest.raises(ValueError, match="WARMUP"):
        s.on_bar(BARS[0], FLAT, COSTS)
    with pytest.raises(ValueError, match="SOURCE_CHANGED"):
        s.on_bar(replace(BARS[0], physical_contract="JM2605"), None)
    with pytest.raises(ValueError):
        s.on_bar(replace(BARS[0], quality_status="INVALID"), None)
    with pytest.raises(ValueError, match="COST_INVALID"):
        Costs(D(-1), D(0), 1)
    s, _ = replay(120)
    with pytest.raises(ValueError, match="COST_MISSING"):
        s.on_bar(BARS[120], FLAT)
    with pytest.raises(ValueError, match="MISMATCH"):
        s.on_minute(START, D(1000), D(900), replace(FLAT, side=-1, core_qty=1, trade_start_equity=EQUITY))
    with pytest.raises(ValueError, match="MINUTE_CLOCK"):
        s.on_minute(START, D(1000), D(900), FLAT)


def test_tactical_in_flight_uses_prior_protection_then_exits_after_2r():
    strategy, account, t, entry, stop = filled()
    submitted = strategy.submission_snapshot()
    order = BDDecision(-1, account.core_qty, 1, "BD_FLIP")
    target = 3 * entry - 2 * stop
    assert strategy.on_minute(t, entry, target, account) is None
    assert submitted.recheck(order, account, entry - 1, COSTS) is None
    submitted.on_fill("tactical", -1, entry - 1, 1, D(2))
    assert strategy.recheck(order, account, entry - 1, COSTS) == "INVALID_PROTECTION_AT_OPEN"
    after = replace(account, tactical_qty=1)
    assert strategy.on_minute(t + STEP, entry - 1, target, after).reason == "TWO_R_TRIM"
