from decimal import Decimal as D

from scripts.research import subing_original_risk30 as study


def test_opened_range_comparison_and_p18_submission_clocks():
    report = study.replay()
    assert report["unanswered"] == ["P17", "P18", "A32", "B19"]
    review = report["range_review"]
    assert review["approved_close_frequency"] is review["approved_inside_duration"] is review["decision"] is None
    assert len(review["cases"]) == 43 and review["autonomous_entries"] == 0
    counts = review["stats"]
    assert [counts[freq]["days_with_break"] for freq in ("1m", "15m", "30m", "60m")] == [42, 42, 41, 41]
    assert [counts[freq]["different_first_vs_1m"] for freq in ("15m", "30m", "60m")] == [39, 41, 42]
    assert [counts[freq]["one_minute_already_out_signal_clock_waits"] for freq in ("15m", "30m", "60m")] == [2, 5, 5]
    witnesses = review["p17_example"]["first_close"]
    assert (D(witnesses["1m"]["close"]), witnesses["1m"]["side"]) == (D("1125"), "BELOW")
    assert (D(witnesses["15m"]["close"]), witnesses["15m"]["side"]) == (D("1138.5"), "ABOVE")
    assert witnesses["60m"]["at"] == "2026-01-23T02:00:00+00:00"
    examples = review["p18_examples"]
    assert [item["completed_trading_minutes"] for item in examples] == [165, 240]
    assert [item["completed_signal_bars"] for item in examples] == [11, 16]
    assert [item["elapsed_clock_minutes"] for item in examples] == [765, 3735]
    assert all(item["cross"] == "GOLDEN" and not item["first_1m_break_known"] for item in examples)


def test_p14_t6_regressions_and_existing_ema_exit_on_real_losing_first_hour():
    report = study.replay()
    p14, t6, loss = (report[key] for key in ("p14", "t6", "t6_loss_example"))
    assert (p14["given_entries"], p14["settled"]) == (86, 1)
    assert p14["january22"]["receipt"]["fills"][0]["fill_at"] == "2026-01-22T06:51:00+00:00"
    assert (t6["given_origins"], t6["transfers"], t6["reached_six"], t6["settled"]) == (88, 10, 6, 0)
    assert not loss["t6_decision"] and loss["given"]
    assert loss["transfer_at"] == "2026-01-14T02:15:00+00:00"
    assert loss["first_complete"]["count"] == 1 and D(loss["first_complete"]["remaining_gross"]) == D("-1320")
    assert loss["existing_obligation"]["reasons"] == ["S1_MANAGEMENT_CLOSE_ABOVE_EMA21"]
    fill = loss["natural_managing_exit"]
    assert fill["decision_id"] == loss["existing_obligation"]["intent_id"]
    assert fill["fill_at"] == "2026-01-14T05:32:00+00:00"
    assert fill["quantity"] == 4 and D(fill["price"]) == D("1198.5")
