from dataclasses import replace
from datetime import timedelta
from decimal import Decimal

import pytest

from guiyi_quant.lms405 import Bar
from guiyi_quant.lms405.portfolio_tasks import Book
import lms405_research_decision_checkpoints as checkpoints
from lms405_plan_driven_replay import PlanRevision
from lms405_portfolio_replay import input_sources
from lms405_research_decision_checkpoints import is_current, paired_band, public_gate, query, source_at, visible_series
from lms405_research_protection_wait import contact_status
from lms405_right_side_study import ONE, US, at


def test_exact_availability_excludes_current_bar_and_future_mutations():
    instant = at("2026-10-23T10:38")
    bar = Bar("JM2701", instant, *(Decimal(1428),) * 4, start=instant - ONE)
    assert visible_series({1: [bar]}, instant + US) == {1: []}
    assert visible_series({1: [bar]}, instant + 2 * US) == {1: [bar]}
    future = replace(bar, start=instant, end=instant + ONE)
    assert visible_series({1: [bar, future]}, instant + 2 * US) == {1: [bar]}
    event = {"available_at": instant + US}
    assert not is_current(event, instant + US)
    assert is_current(event, instant + 2 * US)
    assert not is_current(event, instant + US + ONE)


def test_current_revision_only_and_unsigned_recovery_preserves_original_and_protection():
    instant = at("2026-10-27T14:08")
    seed = Book("SH2701", "noon", "SHORT", instant - timedelta(hours=2), Decimal(20), Decimal(20), attempt=1)
    old = PlanRevision(seed.contract, "old", seed.known_at - ONE, seed.known_at - ONE,
                       "fixture:old", frozenset({"RECOVER_ORIGINAL"}))
    new = replace(old, id="new", published_at=instant, known_at=instant, operations=frozenset())
    delayed = public_gate(seed, [old, new], old.id, "RECOVER_ORIGINAL", Decimal(20), instant,
                          expires_at=instant + ONE)
    assert delayed["status"] == "INDETERMINATE"
    assert delayed["before"] == delayed["after"] == seed
    assert "SCOPED_APPROVAL" in delayed["unknown"]
    replaced = public_gate(seed, [old, new], old.id, "RECOVER_ORIGINAL", Decimal(20), instant + US,
                           expires_at=instant + ONE)
    assert replaced["status"] == "PLAN_SUPERSEDED"
    assert replaced["before"] == replaced["after"] == seed
    stale = public_gate(seed, [old], old.id, "RECOVER_ORIGINAL", Decimal(20), instant + ONE,
                        expires_at=instant + ONE)
    assert stale["status"] == "EXPIRED" and stale["before"] == stale["after"] == seed


def test_future_archive_body_is_unneeded_until_published_minute_has_ended():
    published = at("2026-10-23T10:13")
    index = {"future": {"published_at": published.isoformat()}}
    assert source_at(index, "future", before=published + ONE) is None


def test_query_with_later_sh_plan_does_not_reuse_old_recovery_observations():
    cutoff = at("2026-10-27T17:39") + US
    result = query("SH2701", {1: [], 5: [], 15: []}, cutoff, input_sources(),
                   session_start=at("2026-10-26T21:00"))
    assert result["current_plan"]["id"] == "A5358686695981271"
    assert result["candidate_operation"] is result["first_historical_observation"] is result["gate"] is None
    assert result["decision"] == "WAIT"


def test_holdout_handles_row_coverage_gap_but_preserves_integrity_failures(monkeypatch):
    start = at("2026-10-21T21:00")
    kwargs = dict(contract="LH2701", trading_day=start.date(), start=start, band=(Decimal(100), Decimal(110)))

    def fail(message):
        def read_window(*args):
            raise ValueError(message)
        return read_window

    monkeypatch.setattr(checkpoints, "read_window", fail("SESSION_OR_BAR_COVERAGE_MISMATCH"))
    result = checkpoints.transfer_window(None, None, **kwargs)
    assert result["market_status"] == "SESSION_OR_BAR_COVERAGE_MISMATCH"
    assert "geometry" not in result
    monkeypatch.setattr(checkpoints, "read_window", fail("MINUTE_AGGREGATE_DIVERGED"))
    with pytest.raises(ValueError, match="MINUTE_AGGREGATE_DIVERGED"):
        checkpoints.transfer_window(None, None, **kwargs)


def test_band_only_changes_contact_without_granting_protection():
    instant = at("2026-10-23T21:00")
    prices = (90, 94, 100, 106)
    bars = [Bar("JM2701", instant + (i + 1) * ONE, *(Decimal(price),) * 4,
                start=instant + i * ONE) for i, price in enumerate(prices)]
    market = {1: bars, 5: []}
    cut = instant + 5 * ONE
    author = paired_band(market, start=instant, cutoff=cut, band=(Decimal(100), Decimal(102)))
    generated = paired_band(market, start=instant, cutoff=cut, band=(Decimal(106), Decimal(110)))
    assert author["first_touch_known_at"] == bars[2].end + US
    assert generated["first_touch_known_at"] == bars[3].end + US
    assert author["first_regular_protection"] is generated["first_regular_protection"] is None


def test_wait_proof_does_not_assume_same_bar_invalidation_preceded_contact():
    contact = at("2026-10-27T21:29") + US
    assert contact_status(contact, None, None) == "SURVIVES_TO_FIRST_TOUCH"
    assert contact_status(contact, contact + ONE, None) == "SURVIVES_TO_FIRST_TOUCH"
    assert contact_status(contact, contact, None) == "CONTACT_AND_INVALIDATION_SAME_BAR"
    assert contact_status(contact, contact, contact - ONE) == "INVALIDATED_BEFORE_CONTACT"
