from datetime import datetime, timedelta
from decimal import Decimal as D

import pytest

from scripts.research import subing_course_report as report
from tests.unit.subing_original.test_course_audit import fixture


def group():
    result, specs, rank = fixture(1, partial=True)
    r = result["report"]
    for a in r["applications"]:
        a.update(kind="CROSS", cross_at=a["at"])
    r.update(filters=[], management=[])
    stats = report.audit.audit(result, specs, rank, 1)
    return r, stats["rounds"]


def test_report_preserves_partial_receipts_and_open_end():
    r, rounds = group()
    closed, opened = report.trace(r, rounds)
    assert closed["closed"] and opened["open_qty"] == 1
    assert sum(len(e["steps"]) for e in (closed, opened)) == len(r["native_fills"])
    assert all(s["requested"] > s["filled"] > 0 for s in report.partials(r))
    assert report.partials(r)


def test_reject_handover_based_on_future_bar():
    r, rounds = group()
    first = rounds[0]
    at = datetime.fromisoformat(first["entry_at"]) + timedelta(minutes=1, seconds=15)
    r["management"].append(dict(contract=first["contract"], side=first["side"], at=at.isoformat(),
                                status="HANDOVER", handover=dict(upper_end=at.isoformat())))
    with pytest.raises(ValueError, match="HANDOVER"):
        report.trace(r, rounds)


def test_quarters_include_open_mark_and_do_not_reset():
    rows = [dict(trading_day=d, equity=v) for d, v in (
        ("2024-03-27", "999998.2"), ("2024-03-28", "1000003.45"), ("2024-04-01", "999999.2"))]
    changes = report.quarter_changes(rows, "-0.8")
    assert list(map(D, changes.values())) == [D("3.45"), D("-4.25")]
    with pytest.raises(ValueError, match="TOTAL"):
        report.quarter_changes(rows, "10")
    with pytest.raises(ValueError, match="DAY"):
        report.quarter_changes(rows[::-1], "-0.8")


def test_no_script_injection_from_report_values():
    assert "</script><script>alert" not in report.render(dict(label="</script><script>alert"))


def test_paired_comparison_uses_all_four_trials_and_independent_samples():
    subset = ["jm", "sa"]
    accounts = {}
    for w in report.WINDOWS[2:]:
        for v in ("course", "attention"):
            for t in (1, 2):
                for p in subset:
                    loss = (p, w, t) == ("sa", "forward", 2)
                    accounts[w, p, v, t] = dict(
                        product=p, net="-1" if loss else "1", closed=2, wins=1, by_frequency={})
    results = report.compare_products(accounts, subset)
    assert all(r["stable"] == ["jm"] and r["closed"] == 4 and r["wins"] == 2 for r in results)
    assert results[-1]["profitable"] == 1 and D(results[-1]["median"]) == 0


def test_historical_rate_must_describe_whole_winning_rounds(monkeypatch):
    snap = {"variant": "V5"}
    uid = report.digest(snap)
    item = dict(run_id=uid, closed=35)
    monkeypatch.setattr(report, "read_account", lambda *args: item)

    def archive(rate):
        result = {"summary": {"metrics": {"win_rate": {"value": rate}}}}
        return dict(snapshot=snap, run_id=uid, result=result, result_sha256=report.digest(result))

    monkeypatch.setattr(report, "read", lambda path: archive("0.37142857142857142857142857142857"))
    old = report.baseline("development", 1)
    assert old["wins"] == 13 and old["path"].endswith(uid + ".json")
    monkeypatch.setattr(report, "read", lambda path: archive("0.37"))
    with pytest.raises(ValueError, match="BASELINE_RATE"):
        report.baseline("development", 1)


def test_chart_links_use_origin_and_keep_period_changes_separate():
    stamp = "2023-01-09T14:00:00+00:00"
    row = dict(product="jm", contract="JM2305", at=stamp, side="SHORT", frequency="15m", case="chart",
               selected=False, status=None, corrected="OPEN_SHORT", other_frequency="30m", other_side="SHORT")
    position = dict(contract="JM2305", side="SHORT", frequency="30m", signal_at="2023-01-09T22:00:00+08:00")
    archive = {"jm": {"rounds": [position]}}
    assert not report.chart_entries([dict(row, at="2023-01-09T14:01:00+00:00")], archive)
    assert not report.chart_entries([dict(row, contract="JM2309")], archive)
    shifted, = report.chart_entries([row], archive)
    assert not shifted["same"]
    with pytest.raises(ValueError, match="CHART_QUEUE"):
        report.chart_entries([dict(row, frequency="30m")], archive)
    linked, = report.chart_entries([dict(row, frequency="30m", selected=True, status="QUEUED")], archive)
    assert linked["same"]
