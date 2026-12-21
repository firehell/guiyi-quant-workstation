from dataclasses import replace
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal as D

from guiyi_quant import subing_original_risk31 as rules
from scripts.research import subing_original_risk31 as study


def _opening():
    day = date(2026, 1, 6)
    start = datetime(2026, 1, 5, 21, 15, tzinfo=timezone(timedelta(hours=8)))
    ends = tuple(start + timedelta(minutes=15 * number) for number in range(1, 18))
    return rules.OpeningRange("jm", "JM2605", day, D(100), D(110), start, "range-proof", ends)


def _bar(day, at, price="107"):
    return rules.RangeClose("JM2605", day, "15m", at, at + timedelta(microseconds=1), D(price), "bar-proof")


def _review(opening, bars, at, anchors=(), **kwargs):
    return rules.review_opening_range(opening, bars, anchors, side="LONG", signal_frequency="15m",
                                     as_of=at, calibration_at=kwargs.pop("calibration_at", at), **kwargs)


def test_p17_accepts_only_completed_15m_and_does_not_relock_after_reentry():
    opening = _opening()
    first, second = opening.expected_15m[:2]
    assert _review(opening, (), opening.known_at).reason == "P17_WAIT_FIRST_CLOSE_AFTER_OPENING_RANGE"
    out = _bar(opening.trading_day, first, "99")
    assert _review(opening, (), first).reason == "P17_WAIT_FIRST_CLOSE_AFTER_OPENING_RANGE"
    assert _review(opening, (replace(out, frequency="1m"),), out.known_at).reason == (
        "P17_COMPLETED_15M_PREFIX_UNPROVEN")
    assert _review(opening, (replace(out, known_at=out.known_at + timedelta(seconds=1)),), out.known_at).reason == (
        "P17_COMPLETED_15M_PREFIX_UNPROVEN")
    equal = replace(out, close=D(100))
    assert _review(opening, (equal,), equal.known_at).reason == "P18_UNPROVEN"
    reenter = _bar(opening.trading_day, second, "105")
    result = _review(opening, (out, reenter), reenter.known_at)
    assert result.reason == "P17_RANGE_EXIT_CONFIRMED" and result.first_exit_at == first
    assert rules.qualify_entry("OPEN_LONG", result) == "OPEN_LONG"
    assert rules.qualify_entry("DO_NOT_OPEN", result) == "DO_NOT_OPEN"


def test_p18_duration_bounds_and_human_answer_timestamp():
    opening = _opening()
    review = datetime(2026, 5, 1, tzinfo=timezone.utc)
    samples = tuple(rules.RangeAnchor(
        f"figure-{n}", "jm", "JM2605", "LONG", "15m", opening.trading_day - timedelta(days=n),
        opening.known_at - timedelta(days=n), review, count, allow, "owner-proof",
    ) for n, count, allow in ((1, 11, True), (2, 16, False)))
    bars = tuple(_bar(opening.trading_day, at) for at in opening.expected_15m)
    for count, expected in ((11, "P18_RESEARCH_ALLOW"), (13, "P18_UNPROVEN"), (16, "P18_RESEARCH_WAIT")):
        past = _review(opening, bars[:count], bars[count-1].known_at, samples)
        current = _review(opening, bars[:count], bars[count-1].known_at, samples, calibration_at=review)
        assert past.reason == "P18_UNPROVEN" and current.reason == expected
        assert current.completed_inside == count
        assert rules.qualify_entry("OPEN_LONG", current) == ("OPEN_LONG" if count <= 11 else "WAIT_OPENING_RANGE")


def test_43_day_replay_separates_original_ledger_current_review_and_in_sample():
    result = study.replay()
    assert result["audited_days"] == 43 and len(result["observations"]) == 135
    assert result["counts"]["current:P17_RANGE_EXIT_CONFIRMED"] == 109
    assert result["counts"]["current:P18_RESEARCH_ALLOW"] == 1
    assert "historical:P18_RESEARCH_ALLOW" not in result["counts"]
    assert [row["anchor"]["completed_inside"] for row in result["examples"]] == [11, 16]
    assert [row["fitted_only"]["reason"] for row in result["examples"]] == ["P18_RESEARCH_ALLOW", "P18_RESEARCH_WAIT"]
    assert all(row["current_holdout"]["reason"] == "P18_UNPROVEN" for row in result["examples"])
    ledger = result["historical_ledger_contrast"]
    assert (ledger["original_accepted"], ledger["original_fills"], ledger["original_closed_rounds"]) == (9, 20, 8)
    differences = [row for row in ledger["candidates"] if row["current_review_action"] == "WAIT_OPENING_RANGE"]
    assert len(differences) == 1 and differences[0]["trading_day"] == "2026-02-04"
    assert (len(ledger["pauses"]), ledger["original_recovery_checks"], len(ledger["original_recoveries"])) == (2, 2, 2)
    assert not ledger["account_daily_risk"]
    assert [(row["previous_pause_day"], row["day"]) for row in ledger["original_recovery_receipts"]] == [
        ("2026-01-09", "2026-01-12"), ("2026-01-19", "2026-01-26"),
    ]
    probe = result["course_opening_probe"]
    assert probe["forced_entry_or_exit"] is None and probe["vwap_nonrising_is_diagnostic"]
    assert probe["diagnostics"]["first15"] == dict(minutes=645, verified_vwap=645,
                                                  at_least_1pct_above=12, also_nonrising_vwap_comparison=0)
    assert probe["diagnostics"]["after15_through20"] == dict(minutes=215, verified_vwap=215,
                                                            at_least_1pct_above=6, also_nonrising_vwap_comparison=0)
    assert all(1 <= item["minute"] <= 20 for item in probe["qualifying_price_examples"])
