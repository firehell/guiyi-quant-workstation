"""Recovery candidate clocks and leg attribution for the normal short-recovery entry point."""

from dataclasses import replace
from decimal import Decimal
from pathlib import Path

import pytest

from guiyi_quant.lms405 import Bar
from guiyi_quant.lms405.handoff import HandoffConfirmation
from guiyi_quant.lms405.portfolio_tasks import REQUIRED, Intent
from guiyi_quant.lms405.public_conditions import Condition
from lms405_plan_driven_replay import MARKET_FACT_PREFIX
from lms405_right_side_study import ONE, US
from lms405_short_recovery import OPERATION, assess_candidate, load_input, replay_window
from lms_near405_replay import sha

INPUT = Path("docs/research/lms405/evidence/decision-research/short-recovery-cu2612.json")


@pytest.fixture
def request_data():
    request = load_input(INPUT, expected_sha=sha(INPUT.read_bytes()))
    (plan,) = request.plans
    return replace(request, plans=(replace(plan, edge=Decimal(100)),))


def bars(request, start, rows):
    return [Bar(request.contract, start + (index + 1) * ONE, *map(Decimal, values), start=start + index * ONE)
            for index, values in enumerate(rows)]


@pytest.fixture
def quote_prefix(request_data):
    return {1: bars(request_data, request_data.start, [
        (102, 104, 101, 102), (102, 103, 96, 99), (99, 100, 97, 98), (98, 99, 94, 95), (95, 101, 94, 100),
        (100, 101, 92, 95), (95, 100, 93, 96), (96, 98, 90, 91),
    ]), 5: []}


def replay(request, series, *, cutoff=None, session_start=None, session_end=None):
    return replay_window(request, series, cutoff=cutoff, session_start=session_start or request.start,
                         session_end=session_end or (request.start + 90 * ONE))


def test_first_later_and_wall_clock_expiry(request_data, quote_prefix):
    report = replay(request_data, quote_prefix)
    first, later = report["candidates"]
    for row, offset in ((first, 4), (later, 8)):
        end = request_data.start + offset * ONE
        assert row["confirmed_at"] == end
        assert row["available_at"] == end + US
        assert row["expires_at"] == end + ONE + US
        active, = [step for step in report["timeline"] if step["as_of_exclusive"] == end + 2 * US]
        expired, = [step for step in report["timeline"] if step["as_of_exclusive"] == end + ONE + US]
        assert active["decision"] == "CONTINUE_LOCK"
        assert active["permission"] == "UNKNOWN"
        assert active["active"][0]["id"] == row["id"]
        assert expired["active"] == []
        assert expired["ended"] == [{"id": row["id"], "reason": "MINUTE_EXPIRED"}]
    assert report["position_before"]["book"] == report["position_after"]


def test_strict_availability_and_prefix_invariance(request_data, quote_prefix):
    full = replay(request_data, quote_prefix)
    for row in quote_prefix[1]:
        for delta in (US, 2 * US):
            now = row.end + delta
            sliced = {1: [bar for bar in quote_prefix[1] if bar.end + US < now], 5: []}
            result = replay(request_data, sliced, cutoff=now)
            assert replay(request_data, quote_prefix, cutoff=now) == result
            assert result["candidates"] == [e for e in full["candidates"] if e["available_at"] < now]
            assert result["timeline"][:-1] == [step for step in full["timeline"] if step["as_of_exclusive"] < now]


def test_plan_replacement_uses_strict_known_clock_and_kills_prior_candidate(request_data, quote_prefix):
    (old,) = request_data.plans
    known_at = request_data.start + 4 * ONE + 3 * US
    new = replace(old, revision=replace(old.revision, id="new-same-price", published_at=known_at, known_at=known_at))
    request = replace(request_data, plans=(old, new))
    result = replay(request, quote_prefix)
    first = result["candidates"][0]
    exact = replay(request, quote_prefix, cutoff=known_at)["timeline"][-1]
    after = next(step for step in result["timeline"] if step["as_of_exclusive"] == known_at + US)
    assert exact["active"][0]["id"] == first["id"]
    assert after["active"] == []
    assert after["ended"] == [{"id": first["id"], "reason": "PLAN_SUPERSEDED"}]
    assert all(row["shape_start"] > known_at for row in result["candidates"] if row["plan_id"] == new.revision.id)


def test_same_plan_carry_requires_same_lock_and_reopen_beyond(request_data):
    start = request_data.start
    (plan,) = request_data.plans
    request = replace(request_data, plans=(replace(plan, price_policy="WITNESSED_SAME_PLAN"),))
    earlier = start - 123 * ONE
    previous = bars(request, earlier, [(101, 102, 100, 101), (101, 102, 96, 99), (99, 101, 95, 98)])
    new = bars(request, start, [(99, 102, 96, 98), (98, 100, 97, 98), (98, 99, 92, 94)])
    series = {1: previous + new, 5: []}
    candidate, = replay(request, series)["candidates"]
    assert candidate["price_evidence"]["from_prior_segment"]
    assert candidate["price_evidence"]["witness_at"] == earlier + 2 * ONE + US
    relocked = replace(request, book=replace(request.book, known_at=start - ONE))
    assert replay(relocked, series)["candidates"] == []
    new_plan_stamp = start - ONE
    new_plan = replace(request.plans[0], revision=replace(
        request.plans[0].revision, id="new-plan", published_at=new_plan_stamp, known_at=new_plan_stamp,
    ))
    assert replay(replace(request, plans=(request.plans[0], new_plan)), series)["candidates"] == []
    reopened_at_edge = {1: previous + [replace(new[0], open=Decimal(100)), *new[1:]], 5: []}
    assert replay(request, reopened_at_edge)["candidates"] == []
    assert replay(request_data, series)["candidates"] == []


def test_fresh_crossing_before_query_can_be_used_inside_same_continuous_segment(request_data):
    start = request_data.start
    segment_start = start - 3 * ONE
    series = {1: bars(request_data, segment_start, [
        (102, 103, 101, 102), (102, 103, 98, 99), (99, 100, 97, 98),
        (99, 102, 96, 98), (98, 100, 97, 98), (98, 99, 92, 94),
    ]), 5: []}
    candidate, = replay(request_data, series, session_start=segment_start)["candidates"]
    assert candidate["price_evidence"]["witness_at"] == start - ONE + US
    assert candidate["shape_start"] >= start
    assert replay(request_data, series)["candidates"] == []


def test_only_protection_can_be_removed_by_separate_exact_fixture(request_data, quote_prefix):
    request = request_data
    row = replay(request, quote_prefix)["candidates"][0]
    book = request.book
    revisions = tuple(plan.revision for plan in request.plans)
    intent = Intent(book, OPERATION, book.protection, row["plan_id"], row["expires_at"])
    source = f'{MARKET_FACT_PREFIX}{row["plan_sha256"]}:{row["id"]}'
    facts = tuple(Condition(name, intent.scope, book.contract, True, row["confirmed_at"], row["available_at"],
                            source, "EVENT_TIME") for name in REQUIRED[OPERATION])
    approved = row["available_at"] + US
    permit = HandoffConfirmation(intent.confirmation_scope(facts), "fixture-only", True, approved, approved,
                                 "TEST_FIXTURE")
    waiting, _ = assess_candidate(book, row, revisions, approved, facts=facts, approval=permit,
                                  allow_test_fixture=True)
    assert waiting == book
    projected, gate = assess_candidate(book, row, revisions, approved + US, facts=facts, approval=permit,
                                       allow_test_fixture=True)
    assert gate["status"] == "CONDITIONAL_ACTION"
    assert projected == replace(book, protection=Decimal(0), known_at=approved + US)
    expired, gate = assess_candidate(book, row, revisions, row["expires_at"], facts=facts, approval=permit,
                                     allow_test_fixture=True)
    assert expired == book and gate["status"] == "EXPIRED"
    with pytest.raises(ValueError, match="CANDIDATE_SCOPE_MISMATCH"):
        assess_candidate(replace(book, known_at=book.known_at + US), row, revisions, approved + US,
                         facts=facts, approval=permit, allow_test_fixture=True)
    with pytest.raises(ValueError, match="FIXTURE_CONFIRMATION_DISABLED"):
        assess_candidate(book, row, revisions, approved + US, facts=facts, approval=permit)
    for early in (row["available_at"] - US, row["available_at"]):
        with pytest.raises(ValueError, match="APPROVAL_PRECEDES_CANDIDATE"):
            assess_candidate(book, row, revisions, approved + US, facts=facts,
                             approval=replace(permit, known_at=early, decided_at=early), allow_test_fixture=True)
    early_signal = tuple(replace(fact, observed_at=row["shape_start"], known_at=row["shape_end"])
                         if fact.name == "ORIGINAL_DIRECTION_SIGNAL" else fact for fact in facts)
    with pytest.raises(ValueError, match="SIGNAL_CLOCK_MISMATCH"):
        assess_candidate(book, row, revisions, approved + US, facts=early_signal,
                         approval=replace(permit, scope=intent.confirmation_scope(early_signal)),
                         allow_test_fixture=True)


def test_market_geometry_is_not_a_plan_permission_or_a_lock(request_data, quote_prefix):
    request = request_data
    (plan,) = request.plans
    denied = replace(request, plans=(replace(plan, revision=replace(plan.revision, operations=frozenset())),))
    report = replay(denied, quote_prefix)
    assert report["observations"] and report["candidates"] == []
    assert any(step["status"] == "PLAN_DOES_NOT_ALLOW_ACTION" for step in report["timeline"])
    assert not any(step["active"] for step in report["timeline"])
    one_side = replace(request, book=replace(request.book, protection=Decimal(0)))
    report = replay(one_side, quote_prefix)
    assert report["observations"] and report["candidates"] == []
    assert {step["decision"] for step in report["timeline"]} == {"NO_RECOVERY_APPLICABLE"}


def test_boundary_minute_observed_but_cannot_cross_session(request_data, quote_prefix):
    end = request_data.start + 4 * ONE
    report = replay(request_data, quote_prefix, session_end=end, cutoff=end + 2 * US)
    row, = report["observations"]
    assert row["confirmed_at"] == end
    assert report["candidates"] == []
    assert report["timeline"][-1]["ended"] == [{"id": row["id"], "reason": "SESSION_ENDED"}]
    assert not any(step["active"] for step in report["timeline"])


@pytest.mark.parametrize("kind", ["plan", "request"])
def test_confirmation_after_expiry_is_geometry_only(request_data, quote_prefix, kind):
    expires = request_data.start + 3 * ONE
    (plan,) = request_data.plans
    if kind == "plan":
        request = replace(request_data, plans=(replace(plan, revision=replace(plan.revision, expires_at=expires)),))
    else:
        request = replace(request_data, request_expires_at=expires)
    report = replay(request, quote_prefix)
    assert report["observations"] and report["candidates"] == []
    assert not any(step["active"] for step in report["timeline"])
    reasons = {item["reason"] for step in report["timeline"] for item in step["ended"]}
    assert reasons == {kind.upper() + "_EXPIRED"}


def test_unfinished_and_wrong_contract_bars_have_no_authority(request_data, quote_prefix):
    first = quote_prefix[1][0]
    with pytest.raises(ValueError, match="COMPLETED_PHYSICAL_OHLC_REQUIRED"):
        replace(first, completed=False)
    wrong = {1: [replace(first, contract="CU2701")], 5: []}
    assert replay(request_data, wrong, cutoff=first.end + US)["candidates"] == []
    with pytest.raises(ValueError, match="BAR_SCOPE_INVALID"):
        replay(request_data, wrong, cutoff=first.end + 2 * US)


def test_hash_is_required():
    with pytest.raises(ValueError, match="INPUT_SHA_MISMATCH"):
        load_input(INPUT, expected_sha="0" * 64)
