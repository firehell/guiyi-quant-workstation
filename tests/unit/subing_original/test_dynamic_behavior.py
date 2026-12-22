"""Behavioral comparisons have stricter identity than a hit on the same instrument."""
from datetime import datetime, timedelta
import gzip
from hashlib import sha256

import pytest

from app.backtest_center.codec import digest, encode
from scripts.research import subing_dynamic_behavior as b

STAMP = "2023-01-10T02:30:00+00:00"


def decision(**changes):
    event = dict(contract="JM2305", trading_day="2023-01-10", frequency="30m", side="SHORT",
                 at=STAMP, cross_at=STAMP, kind="CROSS", action="OPEN", source="origin", near="NEAR", reason="PASS")
    return dict(event, **changes)


def record(filters=(), applications=(), **changes):
    snap = dict(study=b.STUDY, window="development", product="jm", variant="daily", ticks=1,
                filters=digest(filters), selected=digest(applications))
    snap.update(changes)
    report = dict(filters=list(filters), applications=[dict(r, status="OCCUPIED") for r in applications])
    result = dict(report=report)
    return dict(snapshot=snap, run_id=digest(snap), result=result, result_sha256=digest(result))


def answer(case="A01", reply="OPEN_SHORT", **changes):
    label = dict(product="jm", contract="JM2305", trading_day="2023-01-10", frequency="30m", side="SHORT",
                 at=STAMP, case=case, human_near="NEAR", original=reply, corrected=reply, source="origin",
                 historical_rank59=False)
    return dict(label, **changes)


def test_corrections_ternary_action_geometry_and_selection(monkeypatch):
    monkeypatch.setattr(b.human, "answers", lambda: [
        answer("U01", corrected="DO_NOT_OPEN"), answer("A02", "OBSERVE", frequency="15m"),
        answer("A03", None, frequency="60m"), answer("A04", "DO_NOT_OPEN", contract="SA2305", product="sa")])
    opened = decision()
    observed = decision(frequency="15m", action="OBSERVE", reason="LOCAL_EMA", near="UNPROVEN")
    skipped = decision(frequency="60m", action="SKIP", reason="FAR", near="FAR")
    sa = decision(contract="SA2305")
    result = b.compare(record([opened, observed, skipped], [opened]),
                       record([sa], [sa], product="sa", window="universe"))
    group = result["summary"]["all"]
    assert result["independent_score"] is None and result["revisions"] == ["U01"]
    assert (group["charts"], group["near_correct"], group["near_wrong"], group["unproven"]) == (4, 2, 1, 1)
    assert group["original"]["action"]["agree"] == 2
    assert group["corrected"]["action"]["answers"] == 3
    assert group["corrected"]["action"]["agree"] == 1
    assert group["corrected"]["action"]["matrix"]["SKIP"]["OPEN"] == 2
    assert group["corrected"]["selected"]["extra_cases"] == ["U01", "A04"]
    assert result["rows"][0]["selected"] and result["rows"][0]["status"] == "OCCUPIED"


def test_delayed_pass_and_other_frequency_are_not_exact_selection():
    other = decision(frequency="60m")
    delayed = decision(kind="BREAK", at="2023-01-10T03:00:00+00:00")
    run = record([decision(), other, delayed], [other, delayed])
    row = b._match(answer(), b._index(run, "development", "jm"))
    assert row["other_frequency"] == "60m" and row["other_kind"] == "CROSS"
    assert not row["selected"] and row["passed"]
    assert b._scores([row])["corrected"]["selected"]["displaced_cases"] == ["A01"]
    missing = b._match(answer(), b._index(record([other, delayed], [other, delayed]), "development", "jm"))
    assert missing["action"] is missing["selected"] is None
    assert b._scores([missing])["original"]["action"]["missing"] == 1
    assert b._scores([missing])["original"]["selected"]["missed"] == 0


@pytest.mark.parametrize("changes", [dict(product="sa"), dict(window="holdout"), dict(ticks=2), dict(study="old"),
                                     dict(variant="focus"), dict(selected="drift")])
def test_unrelated_run_never_counts(changes):
    with pytest.raises(ValueError):
        b._index(record(**changes), "development", "jm")


@pytest.mark.parametrize("row", [decision(source="other"), decision(trading_day="2023-01-11"),
                                 decision(action="SKIP"), decision(cross_at="2023-01-10T02:00:00+00:00")])
def test_join_rejects_source_day_and_action_drift(row):
    with pytest.raises(ValueError):
        b._match(answer(), b._index(record([row]), "development", "jm"))


def test_result_hash_and_selected_source_are_required():
    run = record([decision()])
    run["result"]["report"]["filters"][0]["source"] = "other"
    with pytest.raises(ValueError, match="RUN"):
        b._index(run, "development", "jm")
    with pytest.raises(ValueError, match="APPLICATION"):
        b._index(record([decision()], [decision(source="other")]), "development", "jm")


def test_slot_does_not_prefer_opened_or_selected_later_cross():
    early = decision(action="SKIP", reason="FAR", near="FAR")
    later = decision(at="2023-01-10T03:30:00+00:00", cross_at="2023-01-10T03:30:00+00:00")
    crosses = b._index(record([later, early], [later]), "development", "jm")[0]
    assert b._first(crosses, "2023-01", "30m", "SHORT") == early
    assert b._first(crosses, "2023-02", "30m", "SHORT") is None
    assert len({slot[1] for slot in b.SLOTS}) == len(b.SLOTS) == 12
    assert {s[0] for s in b.SLOTS} == {"2026-05", "2026-06"}


def physical():
    at = datetime.fromisoformat(STAMP)

    def bar(i):
        end = at + timedelta(minutes=30 * i)
        return dict(bar_end=end.isoformat(), confirmed_at=(end + timedelta(microseconds=1)).isoformat(),
                    completed=True, factor_ready=True, phase="OWNED", trading_day="2023-01-10",
                    quality="VERIFIED", source="origin", epoch=1, open="1", high="3", low="1", close="2",
                    volume="10", ema="1.5", dif=-0.2, dea=-0.1)

    cross = dict(bar(0), physical_contract="JM2305", frequency="30m", direction="SHORT")
    periods = {p: dict(owned_status="VERIFIED", bars=[bar(i) for i in range(-60, 2)])
               for p in ("15m", "30m", "60m", "1d")}
    return dict(physical_contract="JM2305", frequencies=periods, crossings={"30m": [cross]})


def test_page_is_prefix_only_excludes_concurrent_upper_and_seals_first(monkeypatch, tmp_path):
    data = physical()
    card = b._card("D01", decision(), data)
    for freq, series in data["frequencies"].items():
        series["bars"][-1]["close"] = "999999"
        if freq in ("1d", "60m"):
            series["bars"][-2]["ema"] = "999999"
    assert b._card("D01", decision(reason="SECRET"), data) == card
    assert card["uppers"]["60m"][-1]["bar_end"] < STAMP
    monkeypatch.setattr(b, "ROOT", tmp_path)
    monkeypatch.setattr(b, "BLIND", tmp_path / "blind")
    answers = [dict(case="D01", reason="SECRET", selected=True)]
    result = b._publish([card], answers, [])
    assert result == b._publish([card], answers, [])
    assert result["unanswered"] == 1 and result["independent_score"] is None
    assert sha256((tmp_path / "blind/sealed/predictions.json").read_bytes()).hexdigest() == result["commitment"]
    html = (tmp_path / result["page"]).read_text()
    assert result["commitment"] in html and "SECRET" not in html and "999999" not in html
    with pytest.raises(ValueError, match="PIN_DRIFT"):
        b._publish([card], [dict(case="D01", selected=False)], [])
    assert (tmp_path / result["page"]).read_text() == html


@pytest.mark.parametrize("freq,index,change", [("30m", -2, dict(source="not-origin")),
                                              ("60m", -3, dict(confirmed_at=STAMP)),
                                              ("15m", -2, dict(completed=False)),
                                              ("1d", -3, dict(quality="UNKNOWN"))])
def test_card_rejects_unavailable_or_conflicting_facts(freq, index, change):
    data = physical()
    data["frequencies"][freq]["bars"][index].update(change)
    with pytest.raises(ValueError):
        b._card("D01", decision(), data)


def test_blind_packet_links_authenticated_physical_archive_and_run(monkeypatch, tmp_path):
    from scripts.research import subing_course_forward as forward

    # This fixture is an eligible short. The neutral chart fixture closes ABOVE a flat EMA.
    series = physical()
    previous, current = series["frequencies"]["30m"]["bars"][-3:-1]
    previous["ema"], current["ema"] = "2.4", "2.2"
    raw = encode(dict(series, product="jm")).encode()
    pin = sha256(raw).hexdigest()
    index = {"jm": dict(rank="rank", pins={"JM2305": pin})}
    monkeypatch.setattr(forward, "FACTORS_PIN", digest(index))
    monkeypatch.setattr(forward, "manifests", lambda _: index)
    monkeypatch.setattr(forward, "OUTPUT", tmp_path)
    monkeypatch.setattr(b, "ROOT", tmp_path)
    monkeypatch.setattr(b, "BLIND", tmp_path / "blind")
    monkeypatch.setattr(b, "SLOTS", (("2023-01", "jm", "30m", "SHORT"),))
    monkeypatch.setattr(b.human, "answers", lambda: [])
    segment = tmp_path / "segments" / (pin + ".gz")
    segment.parent.mkdir()
    segment.write_bytes(gzip.compress(raw))
    run = record([decision()], window="forward", start=forward.START, end=forward.END,
                 rank="rank", factors=index["jm"]["pins"])
    report = b.prepare_blind({"jm": run})
    assert report["questions"] == 1 and report["missing_slots"] == []
    page = (tmp_path / report["page"]).read_text()
    assert "MACD 死叉" in page and "均线下方" in page and "看空" not in page
    segment.write_bytes(gzip.compress(b"changed"))
    with pytest.raises(ValueError, match="PHYSICAL_PIN"):
        b.prepare_blind({"jm": run})
    monkeypatch.setattr(b.human, "answers", lambda: [answer()])
    with pytest.raises(ValueError, match="ALREADY_ANSWERED"):
        b.prepare_blind({"jm": run})
