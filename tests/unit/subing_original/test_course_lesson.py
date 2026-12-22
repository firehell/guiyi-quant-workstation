from decimal import Decimal as D

import pytest

from scripts.research import subing_course_lesson as lesson


@pytest.fixture(scope="module")
def evidence():
    if not lesson.archive.MARKET.exists() or not lesson.archive.REPORT.exists():
        pytest.skip("local lesson 024 archive unavailable")
    return lesson.review()


def test_first_break_was_early_and_same_macd_into_second_break(evidence):
    assert len(evidence["bars"]) == 11 and all(r["macd_still_short"] for r in evidence["bars"])
    assert not evidence["first_matches"] and evidence["first"] == "2023-11-21 10:55"
    assert evidence["raw_hits"] == [evidence["first"], lesson.TARGET]
    first, early, touch, target = (evidence["bars"][i] for i in (0, 4, 5, 10))
    assert first["cross"] == "DEATH" and first["ema_conditions"] and not first["tripled"]
    assert evidence["scale"]["verdict"] == "NEAR" and evidence["scale"]["count"] == 1098
    assert (early["vol"], early["prev_vol"], early["low4"], early["close"]) == (2053, 625, 2061, D("2058.5"))
    assert early["prior_at"].endswith("10:45") and not early["upper_short_ema"] and not early["upper_short_sma"]
    assert touch["low4"] == touch["close"] and not touch["broke"]
    assert (target["vol"], target["prev_vol"], target["low4"], target["close"]) == (10519, 798, 2051, 2027)
    assert target["prior_at"].endswith("11:15") and target["upper_short_ema"] and target["upper_short_sma"]
    assert target["cross"] == "NONE" and target["ema_conditions"] and not target["first"]
    assert not evidence["exact_order_proven"] and evidence["independent_score"] is None


def test_early_decision_does_not_use_later_break_or_upper_candle(evidence):
    five, higher, _ = lesson.read()
    cutoff = evidence["first"]
    earlier = [b for b in lesson.frames(five) if b["stamp"] <= cutoff]
    prior = [b for b in lesson.frames(higher) if b["stamp"] < cutoff]
    limited = lesson.trace(earlier, prior)
    assert limited["bars"] == evidence["bars"][:5] and limited["first"] == cutoff
    assert limited["scale"] == evidence["scale"]
    with pytest.raises(ValueError, match="LESSON_GAP"):
        lesson.trace(earlier[:-2] + earlier[-1:], prior)


def test_repeated_sma_recheck_is_one_opportunity_and_was_inspired_by_this_chart(evidence):
    assert evidence["signal_time"] == lesson.TARGET and evidence["signal_matches"]
    assert "非独立盲验" in evidence["qualification"]
    rows = evidence["bars"]
    assert (rows[0]["state"], rows[0]["first_failed"]) == ("OBSERVE", "CROSS_ONLY")
    assert (rows[4]["state"], rows[4]["first_failed"]) == ("RECHECK_FAILED", "UPPER_SMA21")
    assert all(r["signal_time"] is None for r in rows[:-1])
    assert rows[-1]["state"] == "SHORT_OPPORTUNITY" and rows[-1]["first_failed"] is None
    assert rows[-1]["close"] < rows[-1]["sma21"] < rows[-1]["prev_sma21"]
    assert lesson.recheck(rows[-1], seed=False, done=True)["state"] == "DONE"
    assert lesson.recheck(dict(rows[-1], macd_still_short=False), seed=False, done=False)["state"] == "EXPIRED"
    assert lesson.recheck(dict(rows[-1], opening="WAIT"), seed=False, done=False)["first_failed"] == "P17"


def test_each_bar_reproduces_on_its_prefix_without_reading_the_expected_time(evidence, monkeypatch):
    five, higher, _ = lesson.read()
    bars = list(lesson.frames(five))
    upper = list(lesson.frames(higher))
    monkeypatch.setattr(lesson, "TARGET", "unused")
    for n, expected in enumerate(evidence["bars"], 1):
        stamp = expected["at"]
        prefix = [b for b in bars if b["stamp"] <= stamp]
        prior = [b for b in upper if b["stamp"] < stamp]
        limited = lesson.trace(prefix, prior)
        assert limited["bars"] == evidence["bars"][:n]
        assert limited["signal_time"] == expected["signal_time"]
