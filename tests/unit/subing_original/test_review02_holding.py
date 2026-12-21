from dataclasses import replace
from datetime import datetime, timedelta
from decimal import Decimal

import pytest

from guiyi_quant import subing_original_structure_review as review
from scripts.research import subing_original_review02_holding as charts


AT = datetime.fromisoformat("2025-12-01T09:00:00+08:00")
CONTRACT = "JM2605"
SEGMENT = "review-02-test"
D = Decimal


def bar(index, high, low, close, *, dif="4", dea="0", frequency="15m"):
    delta = timedelta(minutes=int(frequency[:-1]))
    at = AT + delta * index
    return review.ReviewBar(
        "jm", CONTRACT, frequency, SEGMENT, at, at, at - delta if index else None, D(high), D(low), D(close),
        D(dif) if dif is not None else None, D(dea) if dea is not None else None,
    )


def replay(tape):
    state = review.initial_state("jm", CONTRACT, tape[0].frequency, SEGMENT)
    points = []
    for row in tape:
        state, point = review.step(state, row)
        points.append(point)
    return state, points


def shapes(*, newer_high=False):
    highs = (101, 102, 105, 103, 102, 106, 110, 106, 104, 110, 113, 109, 107)
    dif = (4, 4, 4, 4, 4, 4, 3, 4, 4, 4, 5, 4, -1) if newer_high else (4, 4, 4, 4, 4, 4, 3, 4, 4, -1, 4, 4, -1)
    return [bar(i, high, high-3, high-1, dif=dif[i]) for i, high in enumerate(highs)]


def test_pivot_is_known_on_second_right_confirmation_then_death_only_once():
    tape = shapes()
    _, points = replay(tape)
    assert all(point.newly_confirmed_top is None for point in points[:8])
    proof = points[8].newly_confirmed_top
    assert (proof.first_bar_end, proof.second_bar_end, proof.confirmed_bar_end) == (
        tape[2].bar_end, tape[6].bar_end, tape[8].bar_end,
    )
    assert (proof.first_high, proof.second_high, proof.first_dif, proof.second_dif) == (D(105), D(110), D(4), D(3))
    assert points[8].later_death_top is None
    assert points[9].later_death_top == proof
    assert all(point.later_death_top is None for point in points[10:])
    for length in range(1, len(tape) + 1):
        assert replay(tape[:length])[1] == points[:length]


def test_same_bar_death_cannot_use_newly_confirmed_top_or_stale_top_replaced_by_new_high():
    tape = shapes()
    tape[8] = replace(tape[8], dif=D(-1))
    tape[9] = replace(tape[9], dif=D(-2))
    _, points = replay(tape[:10])
    assert points[8].cross == "DEATH" and points[8].newly_confirmed_top is not None
    assert points[8].later_death_top is None and points[9].later_death_top is None

    _, replaced = replay(shapes(newer_high=True))
    assert replaced[8].newly_confirmed_top is not None
    assert replaced[-1].cross == "DEATH"
    assert replaced[-1].newly_confirmed_top is None and replaced[-1].later_death_top is None


@pytest.mark.parametrize("field", ["dif", "dea", "coverage_ok"])
def test_missing_dif_dea_or_coverage_does_not_bridge_pivot_or_death_evidence(field):
    tape = shapes()
    value = False if field == "coverage_ok" else None
    tape[7] = replace(tape[7], **{field: value})
    _, points = replay(tape)
    assert all(point.newly_confirmed_top is None and point.later_death_top is None for point in points)

    tape = shapes()
    tape[9] = replace(tape[9], **{field: value})
    _, points = replay(tape)
    assert points[8].newly_confirmed_top is not None
    assert all(point.later_death_top is None for point in points)


def test_input_rejects_preview_gaps_and_cross_segment():
    tape = shapes()
    state, _ = replay(tape[:2])
    for changed, error in (
        (replace(tape[2], completed=False), "STRUCTURE_CLOCK"),
        (tape[3], "STRUCTURE_GAP"),
        (replace(tape[2], segment_id="other"), "STRUCTURE_IDENTITY"),
        (replace(tape[2], confirmed_at=tape[1].bar_end), "STRUCTURE_CLOCK"),
    ):
        with pytest.raises(ValueError, match=error):
            review.step(state, changed)


def test_range_uses_prior_boundary_and_only_first_breach_even_after_revision():
    tape = []
    for i in range(28):
        close = 99 + i % 2 * 2
        tape.append(bar(i, close + 1, close - 1, close, frequency="30m"))
    tape.extend([
        bar(28, "99", "97.9", "97.9", frequency="30m"),
        bar(29, "101", "97.85", "100", frequency="30m"),
        bar(30, "99", "97.8", "97.8", frequency="30m"),
    ])
    state, points = replay(tape)
    assert all(point.known_range is None for point in points[:26])
    original = points[25].formed_range
    assert original is not None and original.lower_proof.lower == D(98) and original.upper == D(102)
    assert original.lower_proof.confirmed_bar_end == tape[25].bar_end
    assert points[28].known_range == original and points[28].first_close_below_range
    revised = points[29].formed_range
    assert revised is not None and (revised.box_id, revised.revision) == (original.box_id, 1)
    assert points[29].known_range == original and points[30].known_range == revised
    assert not points[30].first_close_below_range and state.broken_range_id == original.box_id
    for length in range(1, len(tape) + 1):
        assert replay(tape[:length])[1] == points[:length]


@pytest.mark.skipif(not charts.archive.ARCHIVE.is_dir(), reason="Local audited calibration archive unavailable")
def test_locked_real_calibration_archive_and_given_position_outcomes():
    rows, hashes = charts.read_archive()
    points = {period: charts.factor_points(rows[period], period) for period in charts.FREQUENCIES}
    cases = charts.actual_candidates(rows, points)
    observations = charts.verify_scenarios(rows, points, cases)
    assert len(hashes["60m.json"]) == 64
    assert [key for key in cases] == ["B8", "B9", "B10", "B11", "B12"]
    assert observations["B8"]["intent"]["action"] == "CLEAR"
    assert observations["B9"]["intent"]["quantity"] == 1
    assert observations["B10"]["path"][-1]["intent"]["quantity"] == 3
    assert observations["B11"]["path"][-1]["reasons"] == ("SUBSEQUENT_REDUCTION_UNCONFIRMED",)
    assert observations["B12"]["intent"]["reasons"] == ("ACTIVE_BASIS_EMA21",)
    for case, (period, *cutoffs) in cases.items():
        for i in cutoffs:
            assert charts.factor_points(rows[period][:i + 1], period)[-1] == points[period][i]
            labels = charts.figure_labels(case, charts.end(rows[period][i]), points[period][cutoffs[-1]], i == cutoffs[-1])
            assert all(at <= charts.end(rows[period][i]) for at, _ in labels.get("markers", ()))
    period, first, final = cases["B11"]
    assert charts.figure_labels("B11", charts.end(rows[period][first]), points[period][final], False)["markers"] == ()
