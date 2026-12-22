"""Synthetic, causal breadth decisions and management receipts. No native engine runs."""
from dataclasses import replace
from datetime import timedelta
from decimal import Decimal as D
from types import SimpleNamespace

import pytest

from app.backtest_center.codec import digest
from app.backtest_center.plus_inputs import NativeConfig
from guiyi_quant import subing_original_holding31 as b19, subing_original_risk27 as p9
from guiyi_quant.subing_original.account import Lot, OrderEvent
from guiyi_quant.subing_original.entry import EntryIntent
from scripts.research import subing_breadth_replay as study
from tests.unit.subing_original.test_course_holding import DAY, KEY, MINUTE, START, Study
from tests.unit.subing_original.test_course_signals import bar, signal
from tests.unit.subing_original.test_dynamic_management import current
from tests.unit.subing_original.test_dynamic_signals import point


def event(freq="15m", side="LONG", **changes):
    label = dict(known_at=bar(-2)["bar_end"], active=True, side="LONG", efficiency="0.5")
    row = dict(signal(freq, side), action="OPEN", attention=label, structure={"trend": side},
               source="s0", trading_day=bar(0)["trading_day"], impulse=False)
    return dict(row, **changes)


def physical(rows, product="jm"):
    return SimpleNamespace(contract=product.upper() + "2505", product=product, data={"15m": rows},
                           ends={"15m": [study.AT(r["bar_end"]) for r in rows]})


def test_range_consumes_previous_close_gaps_and_excludes_current_and_future_prices():
    rows = [bar(i) for i in range(-15, 2)]
    rows[0].update(high="5000", close="113")  # the anchor supplies only the prior close
    rows[1].update(high="105", low="98", close="101")
    part = physical(rows)
    band = study.width(part, event())
    assert D(band["mean_tr"]) == D(15 + 3 + 12 * 2) / 14
    assert band["past"] == digest([r["source"] for r in rows[:15]]) and band["count"] == 15
    rows[-2]["high"] = rows[-1]["high"] = "999999"
    assert study.width(part, event()) == study.width(physical(rows[:-1]), event()) == band


@pytest.mark.parametrize("invalid", [dict(source=""), dict(completed=False), dict(quality="PREVIEW"),
                                     dict(confirmed_at=bar(0)["bar_end"]), dict(bar_end=bar(-4)["bar_end"]),
                                     dict(low="101"), dict(close="97")])
def test_bad_history_fails_closed(invalid):
    rows = [bar(i) for i in range(-15, 1)]
    rows[-4].update(invalid)
    with pytest.raises(ValueError, match="RANGE_"):
        study.width(physical(rows), event())


@pytest.mark.parametrize("change", [dict(contract="JM2601"), dict(at=bar(1)["bar_end"]),
                                    dict(trading_day="2025-01-03"), dict(source="wrong")])
def test_target_must_match_its_physical_source(change):
    with pytest.raises(ValueError, match="RANGE_SOURCE"):
        study.width(physical([bar(i) for i in range(-15, 1)]), event(**change))


@pytest.mark.parametrize("missing", ["anchor", "same_epoch", "current_epoch", "zero_range"])
def test_unknown_width_skips_only_the_filtered_arms(missing):
    rows = [bar(i) for i in range(-15, 1)]
    if missing == "anchor":
        rows.pop(0)
    elif missing == "same_epoch":
        rows[0]["epoch"] = 2
    elif missing == "current_epoch":
        rows[-1]["epoch"] = 2
    else:
        for r in rows[:-1]:
            r.update(high="99", low="99")
    band = study.width(physical(rows), event())
    assert band["mean_tr"] is None
    for arm in study.ARMS:
        row = study.assess(event(), band, arm)
        assert not row["band"]["take"]
        assert (row["reason"], row["action"]) == (
            ("UNKNOWN_WIDTH", "SKIP") if arm in ("width", "adaptive") else ("PASS", "OPEN"))


@pytest.mark.parametrize("product,day,tick,passes", [
    ("jm", "2025-01-02", "0.5", True), ("sa", "2025-01-02", "1", True),
    ("cf", "2025-01-02", "5", False), ("p", "2026-04-09", "2", False), ("p", "2026-04-10", "1", True)])
def test_eight_ticks_use_product_and_exchange_day_not_price_points_or_multiplier(product, day, tick, passes):
    rows = [bar(i, high="106", low="98", trading_day=day) for i in range(-15, 1)]
    part = physical(rows, product)
    target = event(contract=part.contract, trading_day=day)
    band = study.width(part, target)
    assert D(band["tick"]) == D(tick) and D(band["mean_tr"]) == 8
    for arm in ("adaptive", "width"):
        assert study.assess(target, band, arm)["reason"] == ("PASS" if passes else "LOW_WIDTH")


@pytest.mark.parametrize("side,efficiency,adaptive_take", [
    ("LONG", "0.5000", False), ("LONG", "0.49999", True), ("SHORT", "1", True)])
def test_preopen_direction_and_exact_efficiency_boundary_select_exit_only(side, efficiency, adaptive_take):
    e = event()
    e["attention"].update(side=side, efficiency=efficiency)
    band = dict(tick="0.5", mean_tr="4")
    decisions = {arm: study.assess(e, band, arm) for arm in study.ARMS}
    assert all(x["reason"] == "PASS" for x in decisions.values())
    assert {k: v["band"]["take"] for k, v in decisions.items()} == dict(
        cash=True, stand=False, width=False, adaptive=adaptive_take)
    assert "band" not in e and "take" not in band
    narrow = dict(band, mean_tr="3.9999999999999")
    assert study.assess(e, narrow, "cash")["band"]["take"]
    skipped = study.assess(e, narrow, "adaptive")
    assert (skipped["reason"], skipped["action"], skipped["band"]["take"]) == ("LOW_WIDTH", "SKIP", False)


@pytest.mark.parametrize("change", [dict(active=None), dict(efficiency="1.1"), dict(side=None),
                                    dict(known_at=bar(0)["bar_end"]), dict(known_at=bar(1)["bar_end"])])
def test_bad_or_late_labels_cannot_flip_exit(change):
    e = event()
    e["attention"].update(change)
    with pytest.raises(ValueError, match="FOCUS"):
        study.assess(e, dict(tick="1", mean_tr="10"), "adaptive")


def test_width_precedes_collision_resolution_and_does_not_create_another_watch():
    fast, slow = event(), event("30m", "SHORT")
    part = physical([bar(i) for i in range(-15, 1)])
    part.data["30m"] = [bar(i, high="105") for i in range(-15, 1)]
    part.ends["30m"] = list(part.ends["15m"])
    streams = study.transform({part.contract: part}, [fast, slow], [fast, slow])
    schedules = {a: study.signals.schedule(rows, "focus") for a, rows in streams.items()}
    assert not schedules["cash"] and not schedules["stand"]
    assert schedules["width"] == schedules["adaptive"]
    selected, = schedules["width"].values()
    assert selected["frequency"] == "30m" and selected["side"] == "SHORT"
    assert streams["width"][0]["action"] == "SKIP" and len(streams["width"]) == 2
    assert "band" not in fast and "band" not in slow


def platform(n=25, *, impulse=True, failed=False):
    """An eligible B0 with a known box. B3 alone may have the required follow-up impulse."""
    rows = [bar(i, phase="WARMUP" if i < 18 else "OWNED", dif="11" if i % 2 or i >= 21 else "9", dea="10")
            for i in range(n)]
    for i in range(19, n):
        rows[i].update(close=str(82+i), high=str(82+i), ema=str(80+i),
                       volume="30" if i == 24 and impulse else "10")
    higher = [bar(i, ema=str(60+i)) for i in (14, 18)]
    cross = dict(rows[21], direction="LONG", frequency="15m", physical_contract="JM2505", height="10")
    item = dict(product="jm", physical_contract="JM2505",
                frequencies={f: {"bars": rows if f == "15m" else higher} for f in ("15m", "30m", "60m")},
                crossings={"15m": [cross], "30m": [], "60m": []})
    tape = study.signals.base.Tape(item)
    tape.item = item
    points = {f: {study.AT(r["bar_end"]): point(r) for r in values} for f, values in tape.rows.items()}
    for i in range(21, n):
        p = points["15m"][study.AT(rows[i]["bar_end"])]
        p.update(break_status="OUTSIDE" if i < 24 else "CONFIRMED", box_high="102", break_side="LONG")
        if failed and i == 22:
            p.update(false_break=True, break_status="RETURNED", in_box=True)
    return ({tape.contract: tape}, [dict(contract=tape.contract, trading_day=rows[0]["trading_day"])],
            {tape.contract: points}, {rows[0]["trading_day"]: event()["attention"]}, "focus")


def test_stand_preserves_real_structure_and_requires_a_live_followup():
    inputs = platform()
    base, = study.signals.observations(*inputs)
    assert base["action"] == "OPEN" and base["age"] == 0
    waiting = study.stand(*inputs)
    assert [r["reason"] for r in waiting] == ["AWAIT_PLATFORM"] * 3 + ["PASS"]
    assert [(r["action"], r["age"]) for r in waiting] == [("OBSERVE", i) for i in range(3)] + [("OPEN", 3)]
    assert all(not r["structure"]["in_box"] and r["structure"]["box_high"] == "102" for r in waiting)
    assert study.signals.observations(*inputs) == [base]
    for n in range(22, 25):
        assert study.stand(*platform(n)) == waiting[:n-21]
    assert study.stand(*platform(impulse=False))[-1]["action"] == "SKIP"
    touch = platform()
    touch[0]["JM2505"].rows["15m"][23]["high"] = "106"
    assert study.stand(*touch)[-1]["reason"] == "NOT_CONFIRMED"
    failed = study.stand(*platform(failed=True))
    assert len(failed) == 2 and failed[-1]["reason"] == "FAILED_BREAK"


def manager(side="LONG", threshold="4"):
    held = current(side)
    m = study.Manager(held.physical[KEY], held.book, held.managed, "focus", held.m.points)
    m.state = held.m.state
    m.threshold = D(threshold) if threshold else None
    held.m = held.managers[KEY] = m
    return held


@pytest.mark.parametrize("side,sign", [("LONG", 1), ("SHORT", -1)])
def test_take_uses_weighted_remaining_receipts_and_never_assumes_fill(side, sign):
    held = manager(side)
    held.step(15, close=str(100 + 2*sign))
    first, = held.book.round_legs[KEY]
    at = START + 21*MINUTE
    add = replace(first, fill_id="more", decision_id="add", fill_at=at, bar_end=at,
                  quantity=1, price=D(100 + 3*sign))
    held.book.positions[KEY].lots.append(Lot(1, add.price, DAY))
    held.m.queued_add = add.decision_id
    held.m.receive(add)
    held.step(30, close=str(100 + 4*sign))
    assert held.m.pending is None
    held.step(45, close=str(100 + 5*sign))
    assert held.m.pending.reasons == (study.CASH,)
    assert held.m.pending.quantity == held.m.state.quantity == 3
    assert held.book.positions[KEY].quantity == 3


def test_existing_protections_win_and_transfer_disables_cash():
    held = manager()
    held.step(15, close="85", low="84")
    assert held.m.pending.reasons == (p9.REASON,)
    held = manager()
    held.step(15, close="104", ema="105")
    assert held.m.pending.reasons == (b19.B19,)
    held = manager()
    held.m.box = D(105)
    held.step(15)
    assert held.m.pending.reasons == ("OPENING_PLATFORM_RETURN",)
    held = manager(threshold="5")
    for n in range(15, 91, 15):
        held.step(n)
    assert held.m.state.period.active_frequency == "30m"
    held.step(120, close="106")
    assert held.m.pending is None
    held = manager(threshold=None)
    held.step(15, close="106")
    assert held.m.pending is None


def test_threshold_is_locked_on_signal_and_replaced_after_cancellation():
    empty = Study(open_position=False)
    m = study.Manager(empty.physical[KEY], empty.book, [], "focus", {})
    first = EntryIntent("one", "rb", KEY, "LONG", START+p9.TICK, "15m", START, DAY)
    m.targets = {START: D("4"), START+15*MINUTE: None}
    m.queue(first)
    m.targets[START] = D("9")
    assert m.threshold == 4 and m.state.quantity == 0
    m.cancel(OrderEvent("one", KEY, START+MINUTE, "CANCELLED", "LIMIT"))
    m.queue(replace(first, decision_id="two", bar_end=START+15*MINUTE, confirmed_at=START+15*MINUTE+p9.TICK))
    assert m.threshold is None


def test_snapshot_binds_arm_and_slippage_but_not_signal_to_cost_scenario():
    events = [study.assess(event(), dict(tick="0.5", mean_tr="4"), "width")]
    frozen = dict(arm="width", filters=digest(events), study_protocol=study.protocol())
    frozen["input_sha256"] = digest(frozen)
    first, one = study.snapshot(frozen, events, "width", 1, "focus")
    second, two = study.snapshot(frozen, events, "width", 2, "focus")
    assert one == two and first["selected"] == second["selected"] and digest(first) != digest(second)
    assert first["position_policy"] == "same_day_probe_v1"
    for invalid in (dict(frozen, arm="stand"), dict(frozen, filters="drift"), dict(frozen, study_protocol="drift")):
        with pytest.raises(ValueError, match="BREADTH_INPUT"):
            study.snapshot(invalid, events, "width", 1, "focus")


@pytest.mark.parametrize("arm,variant,threshold", [
    ("cash", "portfolio", D("12")), ("stand", "focus", None), ("width", "portfolio", None),
    ("adaptive", "focus", D("12"))])
def test_manager_uses_the_selected_clock_and_frequency_only(arm, variant, threshold):
    # Construct the decision policy without starting a Plus runtime.
    events = [study.assess(event(freq, "SHORT"), dict(tick="0.5", mean_tr=tr), arm)
              for freq, tr in (("15m", "6"), ("30m", "12"))]
    frozen = dict(arm=arm, filters=digest(events), study_protocol=study.protocol())
    frozen["input_sha256"] = digest(frozen)
    part = physical([bar(i) for i in range(-15, 1)])
    cfg = NativeConfig(part.contract, DAY-timedelta(days=1), DAY, DAY, D(1_000_000), D(1), 1, "fixture")
    inputs = ([(cfg, SimpleNamespace(sessions=[]), None)], [], [], {}, {part.contract: part})
    result = study.build(inputs, {part.contract: {}}, frozen, events, arm, 1, variant,
                         run_type=lambda *args: SimpleNamespace())
    at = study.AT(events[0]["at"])
    assert result.schedule[at]["frequency"] == "30m"
    assert result.policy.managers[part.contract].targets == {at: threshold}
    assert result.policy.staged is (variant == "focus")
