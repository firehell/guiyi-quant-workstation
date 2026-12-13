from datetime import datetime
from decimal import Decimal

import pytest

from guiyi_quant.subing_original_risk32 import OpeningDecision
from scripts.research import subing_original_risk34 as study


@pytest.fixture(scope="module")
def report():
    return study.replay()


def test_opening_discipline_releases_only_its_own_restriction():
    in_range = OpeningDecision("STILL_IN_RANGE_WITHOUT_STRENGTH", price_delta=Decimal("1"), vwap_delta=Decimal("-1"))
    assert study.opening_checks(in_range) == dict(
        p17_only=False, rising_close=True, rising_close_and_vwap=False,
    )
    assert not any(study.opening_checks(OpeningDecision("WAIT_VERIFIED_VWAP")).values())
    assert all(study.opening_checks(OpeningDecision("P17_RANGE_EXIT_CONFIRMED")).values())
    for action in ("REJECT", "WAIT_EVIDENCE", "OBSERVE"):
        assert study.qualify(action, True) == study.qualify(action, False) == action
    assert study.qualify("OPEN_LONG", False) == "WAIT_OPENING_RANGE"


def test_alternative_p18_rules_fit_both_answers_but_find_no_unlocked_admission(report):
    assert report["signal_count"] == 71
    assert report["opening_close_diagnostics"]["different"] == 30
    assert report["independent_score"] is None and report["r5_status"] == "PARTIAL"
    passed, waited = report["p18_given_charts"]
    assert passed["observed"]["allowed"] == dict(
        p17_only=False, rising_close=True, rising_close_and_vwap=True,
    )
    assert not any(waited["observed"]["allowed"].values())
    assert report["changed_actions"] == []
    accounts = report["research_accounts"]
    assert len(accounts["pre_opening_long_receipts"]) == 8
    assert all(len(set(by_policy.values())) == 1 for by_policy in accounts["vectors"].values())
    for item in accounts["pre_opening_long_receipts"]:
        clock = datetime.fromisoformat(item["at"])
        for alternatives in item["model"].values():
            for receipt in alternatives.values():
                assert all(datetime.fromisoformat(fill["fill_at"]) > clock for fill in receipt["open_fills"])


def test_range_filter_precedes_p7_and_preserves_reviewed_hold_clocks(report):
    legacy = report["legacy_conditional"]
    before = legacy["baseline"]
    assert (before["queued"], len(before["fills"]), before["rounds"]) == (9, 20, 8)
    for after in legacy["policies"].values():
        assert all(not review["review_placed_order"] for review in after["recovery"])
        assert len(after["pauses"]) == len(after["recovery"]) == 2
        assert after["queued"] == 8
        assert after["changed_candidates"] == [{
            "at": "2026-02-03T13:15:00+00:00",
            "original": "RESEARCH_OPEN_QUEUED",
            "updated": "WAIT_OPENING_RANGE",
        }]
    clocks = report["reviewed_holding_clocks"]
    assert clocks["b19_at_first_t6_hour"]["t6"] is None
    assert clocks["daily_p11"]["settled"] == 10
    for key in ("p11", "p14"):
        receipt = clocks[key]["receipt"]
        assert receipt["status"] == "SETTLED" and not receipt["remaining"]
