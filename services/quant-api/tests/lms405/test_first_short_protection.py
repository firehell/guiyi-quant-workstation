import json
from dataclasses import replace
from datetime import date
from decimal import Decimal

import pytest

from guiyi_quant.lms405 import Bar
from lms405_first_short_protection import RULE, load_input, replay_window, select_session
from lms405_right_side_study import ONE, US, at


START = at("2026-04-07T10:30")


def case_input(tmp_path, *, contract="AA2605", original="1", protection="0",
               known_at="2026-04-07T10:04:00+08:00", cutoff=START + 6 * ONE + 2 * US,
               operations=("PROTECT_EARLY", "PROTECT_REGULAR")):
    record = {
        "version": "lms405-first-short-protection-input-v1",
        "rule": RULE,
        "contract": contract,
        "trading_day": "2026-04-07",
        "session": "DAY",
        "start": START.isoformat(),
        "cutoff_exclusive": cutoff.isoformat(),
        "plan": {
            "revision": dict(contract=contract, id="plan", source="fixture:plan",
                             published_at="2026-04-07T10:03:00+08:00", known_at=known_at,
                             operations=list(operations),
                             expires_at="2026-04-07T15:00:00+08:00"),
            "purpose": "PROTECT_ORIGINAL_SHORT",
            "band": ["100", "104"],
            "evidence": "Purpose fixture",
        },
        "preimage": {
            "kind": "RESEARCH_ASSUMPTION",
            "evidence": "Position fixture",
            "book": dict(contract=contract, episode="window", direction="SHORT", known_at=known_at,
                         original=original, protection=protection, counter_m="0", attempt=1),
        },
    }
    path = tmp_path / "input.json"
    path.write_text(json.dumps(record), encoding="utf-8")
    return load_input(path)


def market(contract, rows, *, start=START):
    return {1: [Bar(contract, start + i * ONE, *map(Decimal, row),
                    start=start + (i - 1) * ONE)
                for i, row in enumerate(rows, 1)], 5: []}


def tape(*, confirmation=(92, 95, 91, 94), touch=(97, 102, 96, 100)):
    return [(90, 95, 88, 90), (92, 93, 90, 92), confirmation,
            (94, 98, 94, 97), touch, (100, 103, 99, 102)]


@pytest.mark.parametrize("contract", ["AA2605", "BB2612"])
def test_input_switch_same_candidate_survives_but_expired_and_book_unchanged(tmp_path, contract):
    request = case_input(tmp_path, contract=contract)
    report = replay_window(request, market(contract, tape()))
    candidate, = [row for row in report["candidates"] if row["kind"] == "PRE_TOUCH"]
    assert candidate["available_at"] == START + 3 * ONE + US
    assert candidate["expires_at"] == START + 4 * ONE + US
    assert candidate["wait_at_first_touch"] == "SURVIVES_TO_FIRST_TOUCH"
    assert report["first_touch"]["known_at"] == START + 5 * ONE + US
    assert report["timeline"][-1]["decision"] == "WAIT"
    assert report["timeline"][-1]["fresh_early"] == []
    assert report["position_before"] == report["position_after"]
    assert report["author_action"] is None and report["executable"] is False
    assert any(row["decision_gate"] == "INDETERMINATE" and "SCOPED_APPROVAL" in row["missing"]
               for row in report["timeline"])


@pytest.mark.parametrize(("confirmation", "touch", "expected"), [
    ((92, 101, 91, 94), (97, 102, 96, 100), "TOUCH_AND_CONFIRMATION_SAME_BAR"),
    ((92, 95, 91, 94), (97, 102, 92, 93), "CONTACT_AND_INVALIDATION_SAME_BAR"),
    ((92, 95, 91, 94), (97, 99, 92, 93), "INVALIDATED_BEFORE_CONTACT"),
])
def test_same_bar_order_unknown_and_invalidated_candidate_stays_invalid(tmp_path, confirmation, touch, expected):
    request = case_input(tmp_path)
    report = replay_window(request, market("AA2605", tape(confirmation=confirmation, touch=touch)))
    candidate = report["candidates"][0]
    assert candidate["wait_at_first_touch"] == expected
    assert report["timeline"][-1]["decision"] == "WAIT"


def test_strict_prefix_and_neither_missing_touch_nor_candidate_creates_action(tmp_path):
    request = case_input(tmp_path)
    series = market("AA2605", tape())
    before_confirmation = START + 3 * ONE + US
    after_confirmation = before_confirmation + US
    before_touch = START + 5 * ONE + US
    report = replay_window(request, series)
    opening = replay_window(request, series, cutoff=before_confirmation)
    assert opening["candidates"] == [] and opening["first_touch"] is None
    assert opening["timeline"][-1]["market_state"] == "WAIT_NO_CANDIDATE"
    candidate = replay_window(request, series, cutoff=after_confirmation)
    assert candidate["first_touch"] is None
    assert candidate["candidates"][0]["wait_at_first_touch"] == "NO_CONTACT"
    assert report["timeline"][3] == candidate["timeline"][-1]
    pending = replay_window(request, series, cutoff=before_touch)
    assert pending["first_touch"] is None
    assert pending["candidates"][0]["wait_at_first_touch"] == "NO_CONTACT"
    clipped = {1: series[1][:4], 5: []}
    assert pending == replay_window(request, clipped, cutoff=before_touch)


def test_regular_close_at_endpoint_with_contact_and_no_early_candidate(tmp_path):
    request = case_input(tmp_path)
    values = tape(confirmation=(92, 100, 91, 100))
    report = replay_window(request, market("AA2605", values))
    assert report["first_touch"]["end"] == START + 3 * ONE
    assert report["candidates"][0]["kind"] == "IN_BAND"
    assert report["candidates"][0]["wait_at_first_touch"] == "TOUCH_AND_CONFIRMATION_SAME_BAR"
    assert report["timeline"][3]["market_state"] == "IN_BAND_CANDIDATE"


@pytest.mark.parametrize(("operation", "confirmed", "eligible_kind", "blocked_kind"), [
    ("PROTECT_REGULAR", (92, 100, 91, 100), "IN_BAND", "PRE_TOUCH"),
    ("PROTECT_EARLY", (92, 95, 91, 94), "PRE_TOUCH", "IN_BAND"),
])
def test_plan_operation_subset_keeps_geometry_but_limits_eligibility(
    tmp_path, operation, confirmed, eligible_kind, blocked_kind,
):
    alternate = (92, 95, 91, 94) if operation == "PROTECT_REGULAR" else (92, 100, 91, 100)
    request = case_input(tmp_path, operations=(operation,))
    eligible = replay_window(request, market("AA2605", tape(confirmation=confirmed)))
    blocked = replay_window(request, market("AA2605", tape(confirmation=alternate)))
    assert eligible["candidates"][0]["kind"] == eligible_kind
    assert eligible["timeline"][3]["market_state"] == f"{eligible_kind}_CANDIDATE"
    assert eligible["timeline"][3]["decision_gate"] == "INDETERMINATE"
    observed = blocked["candidates"][0]
    assert observed["kind"] == blocked_kind
    checkpoint = blocked["timeline"][3]
    assert checkpoint["market_state"] == "WAIT_PLAN_RESTRICTS_CANDIDATE"
    assert checkpoint["blocked_by_plan"] == [observed["id"]]
    assert checkpoint["fresh_early"] == checkpoint["fresh_regular"] == []
    assert blocked["position_before"] == blocked["position_after"]


@pytest.mark.parametrize("operations", [(), ("PROTECT_TOPUP",)])
def test_plan_requires_at_least_one_first_protection_operation(tmp_path, operations):
    with pytest.raises(ValueError, match="LMS_FIRST_PROTECTION_PLAN_INVALID"):
        case_input(tmp_path, operations=operations)


@pytest.mark.parametrize("raw", ["null", "\"unscoped\"", '{"version":"lms405-first-short-protection-input-v1",'
                                    '"rule":"lms405-first-short-protection-v1","plan":null,"preimage":null}'])
def test_non_object_input_fails_before_market_read(tmp_path, raw):
    source = tmp_path / "input.json"
    source.write_text(raw, encoding="utf-8")
    with pytest.raises(ValueError, match="LMS_FIRST_PROTECTION_INPUT_OBJECT_REQUIRED"):
        load_input(source)


def test_does_not_use_mother_before_window_and_fails_closed_on_missing_minute(tmp_path):
    request = case_input(tmp_path)
    values = tape()
    series = market("AA2605", values, start=START - ONE)
    report = replay_window(request, series, cutoff=START + 5 * ONE + 2 * US)
    assert all(row["kind"] != "PRE_TOUCH" for row in report["candidates"])
    series[1].pop(3)
    with pytest.raises(ValueError, match="LMS_FIRST_PROTECTION_WINDOW_COVERAGE_MISMATCH"):
        replay_window(request, series, cutoff=START + 5 * ONE + 2 * US)


def test_input_requires_scope_and_preopen_knowledge(tmp_path):
    with pytest.raises(ValueError, match="LMS_FIRST_PROTECTION_PREIMAGE_INVALID"):
        case_input(tmp_path, protection="1")
    with pytest.raises(ValueError, match="LMS_FIRST_PROTECTION_PLAN_TIME_INVALID"):
        case_input(tmp_path, known_at=START.isoformat())


def test_window_can_end_on_segment_close_but_cannot_bridge_break(tmp_path):
    from app.market_data.aggregation import SessionWindow
    from app.market_data.session_clock import ResolvedSessionWindow

    request = case_input(tmp_path)
    end = START + 6 * ONE
    session = ResolvedSessionWindow("morning", SessionWindow(START, end), False)
    assert select_session(request, (session,)) == session
    with pytest.raises(ValueError, match="LMS_FIRST_PROTECTION_WINDOW_OUTSIDE_SESSION"):
        select_session(replace(request, cutoff=end + ONE), (session,))
    with pytest.raises(ValueError, match="LMS_FIRST_PROTECTION_WINDOW_OUTSIDE_SESSION"):
        select_session(replace(request, trading_day=date(2026, 4, 8)), (session,))
    with pytest.raises(ValueError, match="LMS_FIRST_PROTECTION_WINDOW_OUTSIDE_SESSION"):
        select_session(replace(request, session="NIGHT"), (session,))
