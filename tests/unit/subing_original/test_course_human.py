"""The scored unit is an already answered, exact physical chart, never a fill."""
import pytest

from app.backtest_center.codec import digest
from scripts.research import subing_course_human as h


def label(case="V01", actual="OPEN_SHORT"):
    return dict(case=case, product="jm", contract="JM2305", frequency="30m", trading_day="2023-01-10",
                at="2023-01-09T14:00:00+00:00", side="SHORT", source="sealed",
                human_near="NEAR", original=actual, corrected=actual, historical_rank59=False)


def cross(**changes):
    base = {k: label()[k] for k in ("contract", "frequency", "trading_day", "at", "side", "source")}
    base.update(near="NEAR", kind="CROSS", cross_at=base["at"], reason="PASS")
    return dict(base, **changes)


def archive(filters, selected=()):
    snap = dict(window="development", product="jm", ticks=1, variant="course", study="subing_course_v1",
                filters=digest(filters), selected=digest(selected))
    result = dict(report=dict(filters=filters, applications=[dict(x, status="OCCUPIED") for x in selected]))
    return dict(snapshot=snap, run_id=digest(snap), result=result, result_sha256=digest(result))


def test_only_same_time_cross_matches_and_application_is_not_fill(monkeypatch):
    monkeypatch.setattr(h, "answers", lambda: [label()])
    c = cross()
    delayed = cross(kind="BREAK", at="2023-01-09T14:30:00+00:00")
    score = h.compare(archive([cross(reason="CHOP"), delayed], [delayed]))
    assert score["independent_score"] is None
    assert score["summary"]["all"]["missed_reasons"] == {"CHOP": 1}
    assert score["summary"]["all"]["original"]["selected"]["missed"] == 1
    decision = h.compare(archive([c]))["rows"][0]
    assert decision["passed"] and not decision["selected"]
    chosen = h.compare(archive([c], [c]))["rows"][0]
    assert chosen["selected"] and chosen["status"] == "OCCUPIED"


def test_other_product_or_period_stays_missing():
    for row in [cross(frequency="60m"), cross(contract="SA2305"), cross(side="LONG")]:
        item = h._match(label(), *h._index(archive([row]), "development", "jm"))
        assert item["near"] is item["passed"] is item["selected"] is None
        assert h._scores([item])["original"]["passed"]["missing"] == 1


def test_only_real_volume_replies_and_earlier_answer_kept_separate():
    a = dict(label("U01"), corrected="DO_NOT_OPEN")
    b = label("only-geometry", None)
    index = h._index(archive([cross(near="UNPROVEN", reason="UNPROVEN")]), "development", "jm")
    scores = h._scores([h._match(x, *index) for x in (a, b)])
    assert scores["unproven"] == 2 and scores["near_correct"] == 0
    assert scores["original"]["passed"]["missed"] == scores["corrected"]["passed"]["agree"] == 1
    assert scores["corrected"]["passed"]["answers"] == 1


@pytest.mark.parametrize("mutation", ["source", "trading_day", "cross_at", "ticks", "variant", "pin", "duplicate"])
def test_identity_drift_rejected(mutation):
    event = cross()
    if mutation in ("source", "trading_day", "cross_at"):
        event[mutation] = "2023-01-09T13:45:00+00:00"
    run = archive([event] * (2 if mutation == "duplicate" else 1))
    if mutation in ("ticks", "variant"):
        run["snapshot"][mutation] = "wrong"
        run["run_id"] = digest(run["snapshot"])
    if mutation == "pin":
        run["result_sha256"] = "changed"
    with pytest.raises(ValueError, match="COURSE_HUMAN_"):
        h._match(label(), *h._index(run, "development", "jm"))


def test_cli_never_accepts_a_path_or_another_window():
    with pytest.raises(ValueError, match="RUN_ID"):
        h._read("development", "jm", "../any")
    with pytest.raises(ValueError, match="RUN"):
        h._index(archive([]), "universe", "sa")


def test_selected_larger_period_is_not_a_match(monkeypatch):
    monkeypatch.setattr(h, "answers", lambda: [label()])
    other = cross(frequency="60m")
    row, = h.compare(archive([cross(), other], [other]))["rows"]
    assert row["passed"] and not row["selected"]
    assert row["other_frequency"] == "60m" and row["other_side"] == "SHORT"
