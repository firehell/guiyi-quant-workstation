from datetime import datetime
from decimal import Decimal as D

import pytest

from guiyi_quant import subing_original_risk28 as rules
from scripts.research import subing_original_daily28 as daily
from scripts.research import subing_original_intraday28 as intraday
from scripts.research import subing_original_risk28 as study


def test_duration_uses_only_current_open_lots_and_distinguishes_even():
    assert rules.duration_reason("60m", completed=5, remaining_gross=D("-1080")) is None
    assert rules.duration_reason("60m", completed=6, remaining_gross=D("0")) is None
    assert rules.duration_reason("60m", completed=6, remaining_gross=D("-0.01")) == rules.SIXTY_REASON
    assert rules.duration_reason("60m", completed=7, remaining_gross=D("-1")) == rules.SIXTY_REASON
    assert rules.duration_reason("60m", completed=6, remaining_gross=D("-1080"), handed_over=True) is None
    assert rules.duration_reason("1d", completed=2, remaining_gross=D("-1")) is None
    assert rules.duration_reason("1d", completed=3, remaining_gross=D("0")) == rules.DAILY_REASON
    assert rules.duration_reason("1d", completed=3, remaining_gross=D("0.01")) is None
    with pytest.raises(ValueError, match="RISK28_REMAINING_GROSS_MARK"):
        rules.duration_reason("1d", completed=3, remaining_gross=D("NaN"))


def test_tail_requires_selected_time_and_proven_final_session():
    start = datetime.fromisoformat("2026-01-22T13:30:00+08:00")
    at = datetime.fromisoformat("2026-01-22T14:55:00+08:00")
    close = datetime.fromisoformat("2026-01-22T15:00:00+08:00")
    frame = dict(observed_at=at, final_session_open=start, day_close=close)
    assert rules.tail_reason("15m", **frame, check_at=None, remaining_gross=D("-1")) is None
    assert rules.tail_reason("30m", **frame, check_at=at, remaining_gross=D("-1")) == rules.TAIL_REASON
    assert rules.tail_reason("30m", **frame, check_at=at, remaining_gross=D("0")) is None
    assert rules.tail_reason("60m", **frame, check_at=at, remaining_gross=D("-1")) is None
    with pytest.raises(ValueError, match="RISK28_TAIL_CLOCK"):
        rules.tail_reason("15m", **frame, check_at=close, remaining_gross=D("-1"))


def test_january22_duration_supersedes_same_bar_reduce_and_p12_keeps_time_unselected():
    report = study.replay()
    case = report["january22"]
    assert [row["completed_held_bars"] for row in case["marks"]] == [5, 5, 5, 6]
    assert [D(row["gross_remaining"]) for row in case["marks"]] == [D(0), D(0), D(-240), D(-1080)]
    assert case["earlier_exit"]["action"] == "REDUCE"
    receipt = case["receipt"]
    assert receipt["status"] == "SETTLED" and receipt["remaining"] == 0
    assert receipt["obligation"]["reasons"] == [rules.SIXTY_REASON]
    fill, = receipt["fills"]
    assert fill["action"] == "CLEAR" and fill["quantity"] == 4
    assert D(fill["price"]) == D("1130.5") and D(fill["fee"]) == D("27.132")
    assert fill["fill_at"] == "2026-01-22T13:01:00+00:00"
    assert datetime.fromisoformat(fill["fill_at"]) > datetime.fromisoformat(case["decision_at"])
    assert len(case["management_closes"]) == 6
    assert {item["status"] for item in case["management_closes"]} == {"MANAGEMENT_CLOSE_NOT_AT_PROTECTION"}
    tail = report["short_tail"]
    assert tail["check_clock"] is None and tail["sensitivity_only"]
    assert len(tail["rows"]) == 258
    assert set(tail["summary"]) == {"14:50", "14:55", "14:58"}
    assert all(row["eligible"] == row["settled"] == 1 for row in tail["summary"].values())
    checks = [check for case in tail["episodes"] for check in case["management_closes"]]
    assert len(checks) == 345 and sum(check["status"] == "CLEAR_QUEUED" for check in checks) == 2
    baseline = report["old_minute_protection"]
    old_receipt = baseline["january22"]["receipt"]
    assert old_receipt["obligation"]["intent_id"] != receipt["obligation"]["intent_id"]
    assert study.receipt_values(old_receipt) == study.receipt_values(receipt)
    assert baseline["changed_tail_marks"] == []
    assert baseline["short_tail_summary"] == tail["summary"]
    assert [(row["day"], row["frequency"]) for row in baseline["changed_episodes"]] == [
        ("2025-12-15", "15m"), ("2026-01-09", "30m"), ("2026-02-02", "15m"),
    ]


def test_daily_third_current_mark_replaces_continuous_loss_alternative():
    report = daily.replay()
    assert report["verified_daily"] == 43 and report["verified_physical_minutes"] == 14715
    assert report["outcomes"]["THREE_DAYS_AUDITABLE"] == 16
    assert report["outcomes"]["PROTECTION_SETTLED"] == 15
    assert report["settled"] == 10 and report["independent_score"] is None
    survivors = [case for case in report["cases"] if case["status"] == "THREE_DAYS_AUDITABLE"]
    assert all((D(case["marks"][2]["gross_remaining"]) <= 0) == bool(case["receipt"]) for case in survivors)
    assert sum(any(D(mark["gross_remaining"]) > 0 for mark in case["marks"][:2])
               for case in survivors if case["receipt"]) == 5
    for case in survivors:
        if case["receipt"]:
            intent = case["receipt"]["intent"]
            fill, = case["receipt"]["fills"]
            assert fill["action"] == "CLEAR" and fill["quantity"] == intent["quantity"] == 4
            assert fill["decision_id"] == intent["intent_id"]
            assert datetime.fromisoformat(fill["fill_at"]) > datetime.fromisoformat(intent["confirmed_at"])


def test_intraday_keeps_one_range_per_trading_day_and_verified_vwap_diagnostics():
    report = intraday.report()
    assert report["counts"]["days"] == 43 and report["counts"]["minutes"] == 14715
    assert report["counts"]["first_exit_timing_differs"] == 25
    assert report["anchor"] == "FIRST_VERIFIED_SESSION_OF_TRADING_DAY"
    assert report["action"] is report["average_definition"] is report["confirmed_break_predicate"] is None
    assert len(report["turnover_unavailable"]) == 2
    example = report["example"]
    assert D(example["day_turnover_average"]).quantize(D("0.01")) == D("1083.53")
    assert D(example["reset_turnover_average_reference_only"]).quantize(D("0.01")) == D("1090.45")
    assert example["day_turnover_ge_1pc"] and not example["reset_turnover_ge_1pc_reference_only"]
    day = next(row for row in report["cases"] if row["day"] == "2025-12-10")
    assert day["start"] == "2025-12-09T13:00:00+00:00"
    assert day["range_known_at"] == "2025-12-09T13:15:00+00:00"
    assert (D(day["lower"]), D(day["upper"])) == (D("1074.5"), D("1086"))
