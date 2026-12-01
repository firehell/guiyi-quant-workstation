import csv
from shutil import copyfile

import pytest

from lms405_jm2605_jan30_positions import (
    DAY, EVIDENCE, JAN, JM, MIDDLE, NIGHT, OTHER_SYSTEM_REPORT, PHOTOS,
    infer_positions, post_split, reconcile_rows, study, verified_fills,
)


@pytest.fixture
def rows():
    with (EVIDENCE / JAN / "position-rows.csv").open() as source:
        return list(csv.DictReader(source))


def test_known_case_inventory_roll_and_distinct_fill_evidence(rows):
    report = study()
    assert report["holdout"] is False
    assert report["same_broker_account_verified"] is False
    day, middle, night = report["snapshots"]
    assert [(s["visible_rows"], s["visible_lots"]) for s in (day, middle, night)] == [(22, 576), (16, 418), (22, 576)]
    assert [s["trading_day"] for s in (day, middle, night)] == ["2026-01-30", "2026-02-02", "2026-02-02"]
    assert [s["long"]["opening_average"] for s in (day, middle, night)] == ["1117.00"] * 3
    assert [s["long"]["holding_average"] for s in (day, middle, night)] == ["1140.50", "1175.50", "1175.50"]
    assert (day["short"]["today_quantity"], day["short"]["opening_average"]) == (44, "1196.50")
    assert middle["short"] is None  # The image contains no such row.
    assert (night["short"]["today_quantity"], night["short"]["opening_average"]) == (44, "1193.50")
    assert report["under_same_account_complete_tables_and_ordinary_fills"] == {
        "day_to_middle_old_short_remaining": [0, 0],
        "day_to_middle_min_buy_close": 44,
        "middle_to_night_min_sell_open": 44,
        "day_to_middle_original_longs_age_bounds": [0, 44],
        "if_day_inventory_was_post_close_original_longs_remaining": [44, 44],
        "middle_to_night_original_longs_remaining": [44, 44],
    }
    tables = reconcile_rows(rows)
    assert infer_positions(tables, same_account_complete_scope=False) is None
    assert report["excluded_fill_image"]["system"] == "5.0"
    assert report["excluded_fill_image"]["action"] == "buy_open"
    for action in ("buy_close", "sell_open"):
        assert report["directly_verified_405_fills"][action] == {"records": 0, "lots": 0}
        assert report["actual_fills"][f"{action}_lots"] is None
    assert report["actual_fills"]["times_prices_and_order"] is None


def test_visible_short_rows_and_unchanged_middle_portfolio_fingerprint(rows):
    tables = reconcile_rows(rows)
    day, middle, night = (tables[p.post] for p in PHOTOS)
    assert set(day) == set(night)
    assert {key: day[key]["quantity"] for key in day.keys() - middle.keys()} == {
        ("V2605", "short"): 40, ("FG2605", "short"): 24, ("SA2605", "short"): 14,
        (JM, "short"): 44, ("J2605", "short"): 20, ("SH2603", "short"): 16,
    }
    for key, leg in middle.items():
        assert day[key]["quantity"] == leg["quantity"] == night[key]["quantity"]
        assert day[key]["opening_average"] == leg["opening_average"] == night[key]["opening_average"]
        assert leg["today_quantity"] == night[key]["today_quantity"] == 0
    for key in day.keys() - middle.keys():
        assert day[key]["today_quantity"] == night[key]["today_quantity"] == day[key]["quantity"]
        assert day[key]["opening_average"] != night[key]["opening_average"]


def test_unreported_allocation_can_move_to_either_side_of_post():
    report = study()
    split = report["under_same_scope_and_surviving_lot_weighted_average"]
    assert split["compatible_before_counts_using_straddling_minute"] == list(range(45))
    assert split["actual_before_lots"] is None and split["actual_after_lots"] is None
    # Change the last-minute price envelope. Neither extreme can now be justified by this minute alone.
    narrow = {"night_2300_low": "1193", "night_2300_high": "1193"}
    other = post_split(report["snapshots"][-1]["short"], narrow)
    assert other["compatible_before_counts_using_straddling_minute"] == []
    assert other["actual_before_lots"] is None and other["actual_after_lots"] is None


def test_only_attributed_target_returns_count_and_unknown_volume_stays_unknown():
    target = dict(system="4.0.5", contract=JM, matches_case_scope=True, action="buy_close", lots=4)
    reports = [target | change for change in (
        {"system": "5.0"}, {"contract": "J2605"}, {"action": "buy_open"}, {"matches_case_scope": False},
    )]
    assert verified_fills(reports)["buy_close"] == {"records": 0, "lots": 0}
    assert verified_fills([*reports, target])["buy_close"] == {"records": 1, "lots": 4}
    assert verified_fills([target | {"lots": None}])["buy_close"] == {"records": 1, "lots": None}


def test_hidden_or_duplicated_row_cannot_imply_zero(rows):
    middle_rows = [row for row in rows if row["post"] == MIDDLE.post]
    with pytest.raises(ValueError, match="TABLE_INCOMPLETE"):
        reconcile_rows([row for row in rows if row is not middle_rows[0]])
    with pytest.raises(ValueError, match="ROW_INVALID"):
        reconcile_rows(rows + [middle_rows[0]])
    middle_rows[0]["quantity"] = "29"
    with pytest.raises(ValueError, match="TABLE_INCOMPLETE"):
        reconcile_rows(rows)


def test_inventory_changes_are_not_hardcoded_to_flat_or_to_a_particular_age(rows):
    # Preserve row count and total lots, but put a 16-lot old JM short into the middle photo.
    row = next(r for r in rows if r["post"] == MIDDLE.post and r["contract"] == "I2605" and r["side"] == "short")
    row.update(contract=JM, opening_average="1196.50")
    result = infer_positions(reconcile_rows(rows), same_account_complete_scope=True)
    assert result["day_to_middle_old_short_remaining"] == [0, 16]
    assert result["day_to_middle_min_buy_close"] == 28
    assert result["middle_to_night_min_sell_open"] == 44  # The final 44 are all today's.
    final = next(r for r in rows if r["post"] == NIGHT.post and r["contract"] == JM and r["side"] == "short")
    final["today_quantity"] = "0"
    with pytest.raises(ValueError, match="INCONSISTENT_LOT_AGE"):
        infer_positions(reconcile_rows(rows), same_account_complete_scope=True)


@pytest.mark.parametrize("changed", [DAY.image, MIDDLE.image, NIGHT.image, OTHER_SYSTEM_REPORT,
                                     JAN / "position-rows.csv", JAN / "portfolio-clock.csv"])
def test_changed_sources_fail_before_inference(tmp_path, changed):
    paths = [p.image for p in PHOTOS] + [OTHER_SYSTEM_REPORT, JAN / "position-rows.csv", JAN / "portfolio-clock.csv"]
    for path in paths:
        (tmp_path / path.parent).mkdir(exist_ok=True)
        copyfile(EVIDENCE / path, tmp_path / path)
    (tmp_path / changed).write_bytes(b"altered")
    with pytest.raises(ValueError, match="JM2605_SOURCE_CHANGED"):
        study(tmp_path)
