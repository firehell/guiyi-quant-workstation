from dataclasses import replace
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal as D
import json

import pytest

from guiyi_quant import subing_original_risk23 as p7
from guiyi_quant import subing_original_risk31 as range_rules
from guiyi_quant import subing_original_risk32 as rules
from scripts.research import subing_original_risk32 as study


def _day():
    day = date(2026, 1, 5)
    first = datetime(2026, 1, 4, 21, 15, tzinfo=timezone(timedelta(hours=8)))
    ends = tuple(first + delta * rules.MINUTES_15 for delta in range(1, 5))
    opening = range_rules.OpeningRange("jm", "JM2605", day, D("100"), D("110"), first, "opening-source", ends)
    bars = tuple(range_rules.RangeClose("JM2605", day, "15m", at, at, D(close), "bar-source")
                 for at, close in zip(ends, ["103", "106", "104", "112"], strict=True))
    quotes = tuple(rules.VWAPClose("JM2605", day, at, at, D(vwap), "turnover-source", rules.MINUTES_15)
                   for at, vwap in zip(ends, ["101", "102", "103", "104"], strict=True))
    return opening, bars, quotes


def _review(opening, bars, quotes, *, signal=None, as_of=None):
    endpoint = bars[-1].ended_at
    return rules.review_opening_discipline(
        opening, bars, quotes, side="LONG", signal_frequency="15m", signal_end=signal or endpoint,
        as_of=as_of or endpoint + timedelta(microseconds=1),
    )


def test_inside_strength_is_retaken_then_invalidates_and_preserves_existing_gates():
    opening, bars, quotes = _day()
    assert _review(opening, bars[:1], quotes[:1]).reason == "WAIT_TWO_FULL_15M_CLOSES_AT_SIGNAL"
    recheck = _review(opening, bars[:2], quotes[:2])
    assert recheck.reason == "VWAP_STRENGTH_RECHECK"
    assert rules.qualify_entry("OPEN_LONG", recheck) == "OPEN_LONG"
    assert rules.qualify_entry("WAIT_EVIDENCE", recheck) == "WAIT_EVIDENCE"
    assert rules.qualify_entry(p7.STREAK, recheck) == p7.STREAK
    weak = _review(opening, bars[:3], quotes[:3])
    assert weak.reason == "STILL_IN_RANGE_WITHOUT_STRENGTH" and weak.price_delta == D("-2")
    assert rules.qualify_entry("OPEN_LONG", weak) == "WAIT_OPENING_RANGE"
    assert _review(opening, bars, ()).reason == "P17_RANGE_EXIT_CONFIRMED"


def test_delayed_replay_cannot_use_later_break_or_missing_quote_on_old_signal():
    opening, bars, quotes = _day()
    old = bars[2].ended_at
    observed_later = bars[-1].ended_at + timedelta(seconds=1)
    result = _review(opening, bars, quotes, signal=old, as_of=observed_later)
    assert result.reason == "WAIT_SIGNAL_PREFIX_CONTAINS_LATER_CLOSE" and result.first_exit_at is None
    assert rules.qualify_entry("OPEN_LONG", result) == "WAIT_OPENING_RANGE"
    missing = quotes[:1] + (replace(quotes[1], value=None),)
    assert _review(opening, bars[:2], missing).reason == "WAIT_VERIFIED_VWAP"
    shortened = (replace(quotes[0], width=timedelta(minutes=5)), quotes[1])
    assert _review(opening, bars[:2], shortened).reason == "WAIT_TWO_FULL_15M_CLOSES_AT_SIGNAL"


def test_turnover_digest_and_contract_binding_use_actual_archived_payload():
    work = study.prior.OpeningRangeReplay()
    day, opening = next(iter(work.openings.items()))
    original, *_ = json.loads(study.intraday.prior.DEST.read_bytes())
    rows = work.by_day[day]
    assert len(study._verified_turnover(opening, rows, original)) == len(rows)
    with pytest.raises(ValueError, match="RISK32_TURNOVER_QUERY_IDENTITY"):
        study._verified_turnover(replace(opening, contract="JM2609"), rows, original)
    altered = dict(original, amounts=list(original["amounts"]))
    altered["amounts"][0] = str(D(altered["amounts"][0]) + 1)
    with pytest.raises(ValueError, match="RISK32_TURNOVER_PHYSICAL_DIGEST"):
        study._verified_turnover(opening, rows, altered)


def test_43_day_prefixes_and_p18_after_the_rule_is_applied():
    result = study.replay()
    assert result["audited_days"] == 43 and len(result["observations"]) == 135
    assert result["counts"]["P17_RANGE_EXIT_CONFIRMED"] == 109
    assert result["counts"]["VWAP_STRENGTH_RECHECK"] == 1
    assert result["counts"]["STILL_IN_RANGE_WITHOUT_STRENGTH"] == 2
    assert not result["p18_label_used_in_rule"] and result["intents"] == []
    assert [row["research"]["reason"] for row in result["p18_examples"]] == [
        "VWAP_STRENGTH_RECHECK", "STILL_IN_RANGE_WITHOUT_STRENGTH",
    ]
    assert len(result["observed_invalidations"]) == 7
    assert result["old_ledger"]["original_fills"] == 20
    assert result["old_ledger"]["original_closed_rounds"] == 8
    assert result["old_ledger"]["original_recovery_checks"] == 2
