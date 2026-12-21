from datetime import datetime
from decimal import Decimal as D

import pytest

from guiyi_quant import subing_original_holding31 as b19
from guiyi_quant import subing_original_risk28 as p11
from guiyi_quant import subing_original_risk29 as timing
from scripts.research import subing_original_discipline32 as study


@pytest.fixture(scope="module")
def replayed():
    return study.replay()


def test_new_b19_exits_feed_existing_p7_stop_and_later_flat_recovery(replayed):
    report = replayed["conditional_long"]
    assert report["unchanged_economics"] and (report["fills"], report["completed_rounds"]) == (20, 8)
    assert not replayed["account_day_loss_observed"] and replayed["independent_score"] is None
    assert len(report["b19_reviews"]) == len(report["b19_fills"]) == 8
    b19_rounds = {item["position_id"] for item in (row["obligation"] for row in report["b19_reviews"])}
    assert [row["trade_date"] for row in report["stop_events"]] == ["2026-01-09", "2026-01-19"]
    assert all(not row["held"] and row["round_id"] in b19_rounds for row in report["stop_events"])
    checks = report["recovery_reviews"]
    assert [item["at"] for item in checks] == ["2026-01-12T06:30:00+00:00", "2026-01-26T06:30:00+00:00"]
    assert all(not item["review_placed_order"] and len(item["member_rounds"]) == 3 for item in checks)


def test_manager_change_and_time_exits_have_one_causal_execution_each(replayed):
    records = replayed["timing"]
    first = records["b19_at_first_t6_hour"]
    assert first["completed_hours"] == 1 and D(first["gross_remaining"]) == D("-1320") and first["t6"] is None
    assert first["actual_manager"] == "60m" and first["transfer"]
    assert b19.B19 in first["obligation"]["reasons"] and first["fill"]["quantity"] == 4
    assert first["fill"]["fill_at"] == "2026-01-14T05:32:00+00:00"
    for item, reason in (("p11", p11.SIXTY_REASON), ("p14", timing.TAIL_REASON)):
        receipt = records[item]["receipt"]
        fill, = receipt["fills"]
        assert receipt["obligation"]["reasons"] == [reason] and receipt["remaining"] == 0
        assert fill["decision_id"] == receipt["obligation"]["intent_id"]
        assert datetime.fromisoformat(fill["fill_at"]) > datetime.fromisoformat(receipt["obligation"]["confirmed_at"])
    assert records["p11"]["earlier_exit"]["action"] == "REDUCE"
    assert records["daily_p11"]["checked_third_day"] == 16 and records["daily_p11"]["settled"] == 10
