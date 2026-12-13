from datetime import datetime
from decimal import Decimal as D

import pytest
from scripts.research import subing_original_timing38 as study


@pytest.fixture(scope="module")
def report():
    return study.probes()


def test_long_tail_uses_current_remaining_gross_and_waits_for_a_later_fill(report):
    observed = report["p14_long_loss"]
    checked, receipt = observed["check"], observed["receipt"]
    assert observed["given"] and observed["previous_terminal_quantity"] == 4
    assert checked["side"] == "LONG" and checked["manager"] == "15m"
    assert checked["reason"] == study.timing.TAIL_REASON
    assert (D(checked["remaining_gross"]), checked["quantity"]) == (D("-120"), 4)
    fill, = receipt["fills"]
    assert fill["quantity"] == 4 and receipt["remaining"] == 0
    assert fill["fill_at"] == "2026-01-23T06:51:00+00:00"
    assert datetime.fromisoformat(fill["fill_at"]) > datetime.fromisoformat(receipt["obligation"]["confirmed_at"])
    assert report["p14_long_flat"]["receipt"] is None
    assert D(report["p14_long_flat"]["check"]["remaining_gross"]) == 0


def test_sixty_bar_count_and_p9_b19_priority(report):
    direct = report["direct_sixty"]
    assert [row["counted"] for row in direct["checks"]] == [1, 2, 3, 4, 5, 6]
    bound = direct["checks"][-1]
    assert D(bound["remaining_gross"]) == D("-1080")
    assert bound["reason"] == study.duration.SIXTY_REASON and bound["prior_exit"]["action"] == "REDUCE"
    assert direct["receipt"]["remaining"] == 0
    handed = report["handed_sixty"]["checks"]
    assert handed[0]["at"] == "2025-12-09T14:00:00+00:00"
    assert handed[-1]["counted"] == 6 and D(handed[-1]["remaining_gross"]) == D("1560")
    assert handed[-1]["obligation"] is None
    early = report["previous"]["b19_at_first_t6_hour"]
    assert early["t6"] is None and early["completed_hours"] == 1
    assert early["fill"]["action"] == "CLEAR"
    assert report["previous"]["daily_p11"]["settled"] == 10
