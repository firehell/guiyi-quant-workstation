"""Entry attribution after the original charts. No account or outcome data."""
from copy import deepcopy
from datetime import timedelta, timezone

import pytest

from app.backtest_center.codec import digest
from scripts.research import subing_dynamic_entry_check as entry
from scripts.research import subing_dynamic_report as report
from scripts.research import subing_dynamic_signals as signals
from tests.unit.subing_original.test_course_signals import bar
from tests.unit.subing_original.test_dynamic_diagnosis import market


def source(*, opening_high="100", structure=None):
    """Use the original P17 range and upper bars. Only prior slopes may be seen."""
    args = market(same_clock=True, later={}, opening_high=opening_high, structure=structure)
    part = args[0]["JM2505"]
    for period in ("30m", "60m", "1d"):
        upper = deepcopy(part.data[period])
        upper[0]["ema"] = "81"
        upper[1].update(source="earlier-" + period, low="74")
        part.item["frequencies"][period]["bars"] = part.data[period] = upper
    for pt in args[2]["JM2505"]["15m"].values():
        pt.update(space_long="1.5", space_short="4.5")
    return args


def observed(**changes):
    physical, rank, points, labels = source(**changes)
    masked = deepcopy(points)
    for by_period in masked.values():
        for series in by_period.values():
            for row in series.values():
                row.update(in_box=False, space_long=None, space_short=None)
    return signals.observations(physical, rank, masked, labels, "daily"), points


def restored(e, points):
    return dict(e, structure=points[e["contract"]][e["frequency"]][signals.AT(e["at"])])


def test_space_only_restores_physical_points_and_retains_original_decisions():
    events, points = observed()
    before = deepcopy((events, points))
    revised = entry.revise(events, points, "space")
    assert [(e["reason"], e["action"]) for e in revised] == [("UPPER_EMA", "OBSERVE"), ("PASS", "OPEN")]
    assert revised == [restored(e, points) for e in events] == entry.observe(*source(), "space")
    assert all(e["structure"]["in_box"] and e["structure"]["space_long"] == "1.5"
               and e["structure"]["space_short"] == "4.5" for e in revised)
    assert (events, points) == before


def test_space_rebuilds_state_instead_of_relabelling_a_pass():
    args = market(later={})
    for row in args[2]["JM2505"]["15m"].values():
        row.update(space_long="1.5", space_short="4.5")
    before = deepcopy(args)
    assert signals.observations(*args, "daily")[0]["reason"] == "RANGE"
    assert entry.prior.background(*args)[0]["reason"] == "SPACE"
    event, = entry.observe(*args, "space")
    assert event["reason"] == "PASS" and event["structure"]["space_long"] == "1.5"
    assert event["structure"]["in_box"] and args == before


def test_a16_uses_prior_slopes_and_cancels_its_followup_without_read_ahead():
    events, points = observed()
    before = deepcopy((events, points))
    seed, follow = events
    assert seed["kind"] == "CROSS" and follow["kind"] == "BREAK"
    assert [(p["frequency"], p["slope"]) for p in seed["prior"]] == [("30m", "-2"), ("60m", "-2")]
    assert all(signals.AT(p["known"]) < signals.AT(seed["at"]) for p in seed["prior"])
    changed, = entry.revise(events, points, "a16")
    assert changed == dict(restored(seed, points), action="OPEN", reason="PASS", a16_same_slope=True)
    assert entry.revise([seed], points, "a16") == entry.observe(*source(), "a16") == [changed]
    assert (events, points) == before


@pytest.mark.parametrize("fields", [
    dict(near="FAR"), dict(near="UNPROVEN"), dict(side="SHORT"), dict(frequency="30m"),
    dict(contract="SA2505"), dict(aligned=False), dict(turns=3, impulse=False),
    dict(opening="P17_COMPLETED_15M_PREFIX_UNPROVEN"), dict(reason="LOCAL_EMA", initial_reason="LOCAL_EMA"),
    dict(reason="FAILED_BREAK", action="SKIP"), dict(kind="BREAK", cross_at=bar(20)["bar_end"], age=1),
])
def test_other_cases_not_promoted(fields):
    events, points = observed()
    seed = dict(events[0], **fields)
    if seed["contract"] != "JM2505" or seed["frequency"] != "15m":
        points = {seed["contract"]: {seed["frequency"]: points["JM2505"]["15m"]}}
    assert entry.revise([seed], points, "a16") == [restored(seed, points)]


@pytest.mark.parametrize("fields", [
    dict(false_break=True, break_status="RETURNED"), dict(break_status="OPPOSITE"),
    dict(stage="LATE", trend="LONG"), dict(ready=False),
])
def test_earlier_rejections_and_late_trend_hidden_by_upper_filter_survive(fields):
    events, points = observed(structure=fields)
    assert entry.revise(events, points, "a16") == [restored(e, points) for e in events]
    assert report.validate_a16(entry.observe(*source(structure=fields), "space"),
                               entry.observe(*source(structure=fields), "a16")) == 0


def test_upper_rejection_cannot_hide_opening_range_and_chop_rules():
    events, points = observed(opening_high="110")
    assert events[0]["reason"] == "UPPER_EMA" and events[0]["opening"] != "P17_RANGE_EXIT_CONFIRMED"
    assert entry.revise(events, points, "a16") == [restored(e, points) for e in events]
    events, points = observed()
    seed = dict(events[0], turns=3, impulse=True)
    assert entry.revise([seed], points, "a16")[0]["reason"] == "PASS"


@pytest.mark.parametrize("index,slope", [(0, "0"), (1, "0"), (0, "1"), (1, "1"), (0, None)])
def test_flat_missing_or_opposing_slopes_keep_the_observation_and_followup(index, slope):
    events, points = observed()
    events[0]["prior"][index]["slope"] = slope
    assert entry.revise(events, points, "a16") == [restored(e, points) for e in events]


@pytest.mark.parametrize("drift", ["missing", "one", "duplicate", "same_clock", "future", "no_source", "unknown"])
def test_missing_or_mistimed_upper_evidence_never_opens(drift):
    events, points = observed()
    seed = events[0]
    prior = seed["prior"]
    if drift == "missing":
        prior.clear()
    if drift == "one":
        prior.pop()
    if drift == "duplicate":
        prior[1]["frequency"] = "30m"
    if drift == "no_source":
        prior[0]["source"] = ""
    if drift == "unknown":
        prior[1]["known"] = None
    if drift in ("same_clock", "future"):
        prior[1]["known"] = seed["at"] if drift == "same_clock" else bar(22)["confirmed_at"]
    original = [restored(e, points) for e in events]
    assert entry.revise(events, points, "a16") == original
    assert report.validate_a16(original, original) == 0
    with pytest.raises(ValueError, match="A16"):
        report.validate_a16(original, [dict(original[0], reason="PASS", action="OPEN", a16_same_slope=True)])


def test_strict_before_compares_instants_across_time_zones():
    events, points = observed()
    for row in events[0]["prior"]:
        row["known"] = signals.AT(row["known"]).astimezone(timezone(timedelta(hours=8))).isoformat()
    changed, = entry.revise(events, points, "a16")
    assert changed["action"] == "OPEN"


@pytest.mark.parametrize("other", [dict(contract="JM2509"), dict(frequency="30m"), dict(side="SHORT"),
                                   dict(cross_at=bar(20)["bar_end"])])
def test_withdrawal_identity_excludes_unrelated_followups(other):
    events, points = observed()
    alternate = dict(events[1], **other)
    points.setdefault(alternate["contract"], {})[alternate["frequency"]] = points["JM2505"]["15m"]
    before = deepcopy((events, points, alternate))
    opened, kept = entry.revise([*events, alternate], points, "a16")
    assert opened["action"] == "OPEN"
    assert kept == restored(alternate, points)
    assert (events, points, alternate) == before
    original = entry.revise([*events, alternate], points, "space")
    assert report.validate_a16(original, [opened, kept]) == 1
    with pytest.raises(ValueError, match="A16"):
        report.validate_a16(original, [opened])


def test_mismatched_structure_clock_duplicate_cross_or_unknown_study_fail_closed():
    events, points = observed()
    seed = events[0]
    with pytest.raises(ValueError, match="ENTRY_STRUCTURE"):
        entry.revise([dict(seed, source="changed")], points, "space")
    with pytest.raises(ValueError, match="ENTRY_TIME"):
        entry.revise([dict(seed, cross_at=bar(20)["bar_end"])], points, "a16")
    with pytest.raises(ValueError, match="ENTRY_DUPLICATE"):
        entry.revise([seed, seed], points, "a16")
    with pytest.raises(ValueError, match="ENTRY_CONTROL"):
        entry.revise(events, points, "daily")


def test_readback_requires_every_eligible_watch_no_extra_event_or_stale_followup():
    args = source()
    original = entry.observe(*args, "space")
    revised = entry.observe(*args, "a16")
    assert original[0]["action"] == "OBSERVE"
    assert report.validate_a16(original, revised) == 1
    for wrong in (original, [], [*revised, original[1]], [*revised, revised[0]],
                  [dict(revised[0], scale="different")]):
        with pytest.raises(ValueError, match="A16"):
            report.validate_a16(original, wrong)


@pytest.mark.parametrize("change", [
    dict(action="SKIP"), dict(action="OPEN"), dict(opening="P17_COMPLETED_15M_PREFIX_UNPROVEN"),
    dict(aligned=False), dict(turns=3, impulse=False), dict(near="UNPROVEN"),
    dict(side="SHORT"), dict(frequency="30m"), dict(kind="BREAK"), dict(contract="SA2505"),
    dict(cross_at=bar(20)["bar_end"]),
])
def test_readback_rejects_manual_upgrade_even_when_original_reason_was_upper(change):
    original = entry.observe(*source(), "space")
    original[0].update(change)
    forged = dict(original[0], reason="PASS", action="OPEN", a16_same_slope=True)
    assert report.validate_a16(original, deepcopy(original)) == 0
    with pytest.raises(ValueError, match="A16"):
        report.validate_a16(original, [forged])


@pytest.mark.parametrize("change", [
    dict(false_break=True), dict(break_status="OPPOSITE"),
    dict(stage="LATE", trend="LONG"), dict(ready=False),
])
def test_readback_checks_real_structure_not_just_the_first_rejection(change):
    original = entry.observe(*source(), "space")
    original[0]["structure"].update(change)
    forged = dict(original[0], reason="PASS", action="OPEN", a16_same_slope=True)
    assert report.validate_a16(original, deepcopy(original)) == 0
    with pytest.raises(ValueError, match="A16"):
        report.validate_a16(original, [forged])


def test_entry_controls_recompute_prefix_keep_confirmed_holding_and_separate_run_ids():
    physical, rank, _, _ = source()
    rank[1]["first_session_open"] = "2025-01-03T01:00:00+00:00"
    points = signals.structures(physical)
    samples = [dict(contract="JM2505", through=rank[0]["trading_day"])]
    base = dict(modules={"mainline": "baseline"}, holding=entry.replay.VERSION)
    base["input_sha256"] = digest(base)
    before = deepcopy(base)
    pins = entry.sources()
    identities = set()
    for step in entry.STEPS:
        events = entry.observe(physical, rank, points, None, step)
        cuts = entry.prefixes(physical, {"JM2505": rank}, None, events, samples, step)
        report.validate_cuts(cuts, events, samples)
        for ticks in (1, 2):
            snap, selected = entry.snapshot(base, events, cuts, step, ticks, pins, entry.proposal())
            assert snap["control"] == "confirmed" and snap["entry_adjustment"] == step
            assert snap["holding"] == entry.replay.VERSION + "_owner_exits_v1"
            assert snap["filters"] == digest(events) and snap["reference_input"] == base["input_sha256"]
            assert selected == entry.prior.select(events, "confirmed")
            assert snap["money_policy"]["slippage_ticks"] == ticks
            identities.add(digest(snap))
        with pytest.raises(ValueError, match="ENTRY_PREFIX"):
            entry.prefixes(physical, {"JM2505": rank}, None, [dict(events[0], action="changed")], samples, step)
    assert base == before and len(identities) == 4
