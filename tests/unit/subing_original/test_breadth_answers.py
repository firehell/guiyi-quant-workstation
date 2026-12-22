"""Original decisions stay fixed when direction screening and feedback are added."""
from hashlib import sha256
import json

import pytest

from app.backtest_center.codec import digest
from scripts.research import subing_breadth_answers as report
from scripts.research import subing_dynamic_behavior as entry
from scripts.research.subing_direction import direction, entry_view


@pytest.mark.parametrize("side,close,line,expected", [
    ("LONG", "797.5", "801.423495", "OPPOSITE"),
    ("SHORT", "9708", "9687.711059", "OPPOSITE"),
    ("LONG", "2985", "2984.848832", "ALIGNED"),
    ("SHORT", "2424", "2427.014703", "ALIGNED"),
    ("LONG", "12", "12", "ON_LINE"), ("SHORT", "12", "12.0", "ON_LINE")
])
def test_completed_close_only(side, close, line, expected):
    assert direction(side, close, line) == expected


@pytest.mark.parametrize("side,value", [("SELL", "3"), ("SHORT", float("inf")), ("LONG", True),
                                        ("LONG", None), ("LONG", "NaN"), ("LONG", "-1"), ("LONG", "bad")])
def test_unknown_is_not_a_direction(side, value):
    with pytest.raises(ValueError):
        direction(side, value, "2")


def card(case, side, close, line="10", prior="9"):
    return dict(case=case, side=side, candles=[dict(close="8", ema=prior), dict(close=close, ema=line)])


def test_just_crossed_and_slope_are_distinct_from_entry():
    d07 = entry_view(card("D07", "LONG", "2985", "2984.848832", "2984.834"))
    assert d07["eligible"] and "刚收" in d07["reason"] and "开仓" not in d07["reason"]
    assert not entry_view(card("S", "SHORT", "8", "10", "10"))["eligible"]
    assert not entry_view(card("S", "SHORT", "8", "10", "9"))["eligible"]
    assert not entry_view(card("D", "LONG", "10"))["eligible"]


def test_future_questions_do_not_use_labels_or_swap_an_excluded_slot(tmp_path, monkeypatch):
    cards = [card("D01", "LONG", "8"), card("D02", "SHORT", "8", prior="11")]
    forecasts = [dict(case="D01", action="OBSERVE"), dict(case="D02", action="SKIP")]
    monkeypatch.setattr(entry, "collect_cards", lambda _: (cards, forecasts, ["D03"]))
    monkeypatch.setattr(entry, "ROOT", tmp_path)
    monkeypatch.setattr(entry, "BLIND", tmp_path / "blind")
    monkeypatch.setattr(entry, "_page", lambda pending, pin: pending[0]["case"])
    result = entry.prepare_blind({})
    assert result["unanswered"] == 1 and result["missing_slots"] == ["D03"]
    assert (tmp_path / result["page"]).read_text() == "D02"
    folder = entry.BLIND / "screened" / result["commitment"]
    sealed = json.loads((folder / "sealed/predictions.json").read_bytes())
    assert not (entry.BLIND / "sealed").exists()
    assert digest(sealed) == result["commitment"] and sealed["predictions"] == [forecasts[1]]
    assert sealed["excluded"][0]["prediction"] == forecasts[0]
    assert sealed["excluded"][0]["direction"]["position"] == "OPPOSITE"
    assert sealed["protocol"]["screening"] == "LOCAL_EMA21_CLOSE_SLOPE_V1"
    monkeypatch.setattr(entry, "collect_cards", lambda _: (cards[:1], forecasts[:1], []))
    assert entry.prepare_blind({})["questions"] == 0


def test_grade_actual_forecasts_and_do_not_relabel_d09():
    entries = []
    for i in range(1, 13):
        name = f"D{i:02}"
        original = dict(case=name, near="NEAR" if i == 2 else "FAR", selected=False,
                        action="OBSERVE" if i == 2 else "SKIP")
        owner = dict(case=name, geometry="NEAR" if i in (2, 4, 5, 6, 7, 8) else "FAR",
                     action="OPEN" if i in (2, 6, 8, 9) else "SKIP")
        c = card(name, "LONG", "8" if i in (1, 3, 4, 5, 10, 11, 12) else "11")
        entries.extend(report.join([c], [dict(original, card_sha256=digest(c))], [owner]))
    summary = report.score(entries, [dict(model=dict(action=a), owner=dict(action=b))
                                     for a, b in [("CLEAR", "HOLD"), ("ADD", "HANDOVER")]])
    assert summary == dict(entries=12, positions=2, geometry=7, action=8, holding=0, opened=0,
                           requested=4, found=0, selected=0, missed=["D02", "D06", "D08", "D09"],
                           opposite=["D01", "D03", "D04", "D05", "D10", "D11", "D12"])
    with pytest.raises(ValueError, match="JOIN"):
        report.join([c], [dict(original, card_sha256="wrong")], [owner])


def test_export_digest_receipts_and_cases_are_required(monkeypatch):
    proofs = {g: {k: g + k for k in report.form.FIELDS} for g in report.form.CASES}
    sheet = dict(format="subing-breadth-review-v1", summary="")
    for g, names in report.form.CASES.items():
        values = dict(action="SKIP", geometry="FAR") if g == "blind" else dict(action="HOLD")
        sheet[g] = dict(proofs[g], answers=[dict(case=n, seen=False, note="", **values) for n in names])

    def validate():
        raw = json.dumps(sheet).encode()
        monkeypatch.setattr(report, "ANSWER_PIN", sha256(raw).hexdigest())
        return report.validate(raw, proofs)

    assert validate() == sheet
    with pytest.raises(ValueError, match="DIGEST"):
        report.validate(b"{}", proofs)
    sheet["holding"]["answers"][0]["seen"] = True
    with pytest.raises(ValueError, match="SEEN"):
        validate()
    sheet["holding"]["answers"][0]["seen"] = False
    sheet["blind"]["answers"][1]["case"] = "D01"
    with pytest.raises(ValueError, match="CASE_ORDER"):
        validate()
    sheet["blind"]["protocol"] = "drift"
    with pytest.raises(ValueError, match="RECEIPT_ID"):
        validate()


def test_no_original_writes_or_overwrites(monkeypatch, tmp_path):
    root = tmp_path / "reviewed"
    target = root / "index.html"
    monkeypatch.setattr(report, "OUTPUT", root)
    monkeypatch.setattr(report, "REPORT", target)
    with pytest.raises(ValueError, match="NEW_OUTPUT"):
        report.save_new(tmp_path / "review.html", b"old", verify=False)
    with pytest.raises(ValueError, match="READBACK"):
        report.save_new(target, b"page", verify=True)
    assert not root.exists()
    report.save_new(target, b"page", verify=False)
    report.save_new(target, b"page", verify=True)
    with pytest.raises(ValueError, match="READBACK"):
        report.save_new(target, b"changed", verify=False)
    assert target.read_bytes() == b"page"
