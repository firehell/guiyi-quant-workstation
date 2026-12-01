"""Replay five published JM2605 position tables from Jan 30 to Feb 2 as a known case."""

import csv
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path

from lms405_position_continuity import continuity
from lms405_protection_lot_timing import displayed_tick_totals, earlier_lot_counts


EVIDENCE = Path(__file__).resolve().parents[2] / "docs/research/lms405/evidence/decision-research"
JAN = Path("jm2605-jan30-sources")
FEB = Path("jm2605-feb02-sources")
JM = "JM2605"


@dataclass(frozen=True)
class Photo:
    post: str
    published_at: str
    trading_day: str
    image: Path
    digest: str
    row_count: int
    total_lots: int


DAY, MIDDLE, NIGHT, MORNING, AFTERNOON = PHOTOS = (
    Photo("QpvMyb2fY", "2026-01-30T15:06:55+08:00", "2026-01-30", JAN / "QpvMyb2fY-figure-2.jpg",
          "3abe2c23a0b78bc129327bd5d299bd5c25fc574984f1b0b6de9b9dc0ceba615c", 22, 576),
    Photo("Qpyw3iaqr", "2026-01-30T22:04:32+08:00", "2026-02-02", JAN / "Qpyw3iaqr-figure-1.jpg",
          "84c53488c12ca59d584609ac60ccd4d14baf884282935946d76defcb754b16dc", 16, 418),
    Photo("QpyWipHXM", "2026-01-30T23:09:10+08:00", "2026-02-02", FEB / "QpyWipHXM-figure-2.jpg",
          "865cbaf7bb8824e8c4a8c933cfa5c63043046f6f80cdc889b6384bf3ff25f430", 22, 576),
    Photo("QpW4xEQZi", "2026-02-02T10:02:41+08:00", "2026-02-02", FEB / "QpW4xEQZi-figure-1.jpg",
          "7d410b68f9da3049406803fc534d01cd2d34c6ad17769bc680b415a83fc4d011", 21, 546),
    Photo("QpXzc0RzM", "2026-02-02T13:50:56+08:00", "2026-02-02", FEB / "QpXzc0RzM-figure-1.jpg",
          "c5643b08d969a55fe188257fc8c7244ce28a474cf71d432b494a02fde0c2541f", 13, 308),
)
ROWS_SHA = "e708819c67dfaaae23c3b125ef909e2a197018c1386e79dda48a5356c2db0bdf"
CLOCK_SHA = "7be00dda304c6660cf6fa020588f1ee525664aad5672177b7aae77d74a51607d"
TURNOVER_BARS = FEB / "partial-turnover-bars.csv"
TURNOVER_BARS_SHA = "866508b4a69700a88d36185e8acdbc576800e35e167a52467922dff19001afea"
OTHER_SYSTEM_REPORT = JAN / "Qpyg5tHtm-figure-2.jpg"
OTHER_SYSTEM_SHA = "cef222cde7db58017998c5ffc5dc18b30a991237a5ceee131eb85c51f5c6b1bc"


def verified(path, expected):
    data = path.read_bytes()
    if sha256(data).hexdigest() != expected:
        raise ValueError(f"JM2605_SOURCE_CHANGED: {path.name}")
    return data


def reconcile_rows(rows):
    """Check every visible row against the totals printed on its own photograph."""
    tables = {photo.post: {} for photo in PHOTOS}
    for row in rows:
        table = tables[row["post"]]
        key = (row["contract"], row["side"])
        quantity, today = int(row["quantity"]), int(row["today_quantity"])
        if key in table or key[1] not in ("long", "short") or quantity <= 0 or not 0 <= today <= quantity:
            raise ValueError("JM2605_POSITION_ROW_INVALID")
        table[key] = dict(quantity=quantity, today_quantity=today, opening_average=row["opening_average"],
                          holding_average=row["holding_average"])
    for photo in PHOTOS:
        table = tables[photo.post]
        if len(table) != photo.row_count or sum(leg["quantity"] for leg in table.values()) != photo.total_lots:
            raise ValueError("JM2605_VISIBLE_TABLE_INCOMPLETE")
    return tables


def infer_positions(tables, *, same_account_complete_scope):
    if not same_account_complete_scope:
        return None

    def compare(earlier, later, side):
        # Only a fully reconciled, unfiltered table permits a missing row to mean zero.
        zero = dict(quantity=0, today_quantity=0)
        a = tables[earlier.post].get((JM, side), zero)
        b = tables[later.post].get((JM, side), zero)
        result = continuity(a, b, same_day=earlier.trading_day == later.trading_day)
        if result["inconsistent_same_scope"]:
            raise ValueError("JM2605_INCONSISTENT_LOT_AGE_OR_COST")
        return result

    old_short = compare(DAY, MIDDLE, "short")
    monday_long = compare(MORNING, AFTERNOON, "long")
    after_close = continuity(tables[DAY.post][JM, "long"], tables[MIDDLE.post][JM, "long"],
                             same_day=False, at_prior_session_close=True)
    return {
        "day_to_middle_old_short_remaining": old_short["bounds"],
        "day_to_middle_min_buy_close": old_short["minimum_removed_earlier_lots"],
        "middle_to_night_min_sell_open": compare(MIDDLE, NIGHT, "short")["minimum_new_lots"],
        "day_to_middle_original_longs_age_bounds": compare(DAY, MIDDLE, "long")["bounds"],
        "if_day_inventory_was_post_close_original_longs_remaining": after_close["bounds"],
        "middle_to_night_original_longs_remaining": compare(MIDDLE, NIGHT, "long")["bounds"],
        "night_to_morning_original_longs_remaining": compare(NIGHT, MORNING, "long")["bounds"],
        "night_to_morning_short_rows_only_retained_bounds": compare(NIGHT, MORNING, "short")["bounds"],
        "morning_to_afternoon_original_longs_remaining": monday_long["bounds"],
        "morning_to_afternoon_min_sell_close": monday_long["minimum_removed_earlier_lots"],
        "morning_to_afternoon_short_rows_only_retained_bounds": compare(MORNING, AFTERNOON, "short")["bounds"],
    }


def partial_turnover_example(bars, tables):
    """Check one FIFO path against the tables and minute OHLC, without attributing a fill."""
    first, peak, replacement_one, replacement_two = bars
    previous_end = None
    for bar, lots, earlier, later in ((first, 15, MIDDLE, NIGHT), (peak, 29, MIDDLE, NIGHT),
                                      (replacement_one, 9, MORNING, AFTERNOON), (replacement_two, 6, MORNING, AFTERNOON)):
        end = datetime.fromisoformat(bar["bar_end_shanghai"])
        start = end - timedelta(minutes=1)
        if not (bar["contract"] == JM and bar["period_min"] == "1" and bar["trading_day"] == later.trading_day
                and (previous_end is None or previous_end <= start)
                and datetime.fromisoformat(earlier.published_at) < start < end < datetime.fromisoformat(later.published_at)):
            raise ValueError("JM2605_TURNOVER_MINUTE_OUT_OF_SCOPE")
        if Decimal(bar["volume"]) < lots:
            return None
        previous_end = end
    # The first 15 lots leave first under FIFO. Alternative lots can carry the same total opening cost.
    removed_cost = 7 * Decimal(first["low"]) + 8 * Decimal(first["high"])
    retained_cost = 29 * Decimal(peak["high"])
    replacement_cost = 9 * Decimal(replacement_one["high"]) + 6 * Decimal(replacement_two["high"])
    for photo, cost in ((NIGHT, removed_cost), (MORNING, removed_cost), (AFTERNOON, replacement_cost)):
        short = tables[photo.post].get((JM, "short"))
        if (short is None or short["today_quantity"] != 44 or short["quantity"] != 44
                or cost + retained_cost != 44 * Decimal(short["opening_average"])):
            return None
    return {"example_retained_lots": 29, "example_replaced_lots": 15,
            "removed_opening_price_sum": format(removed_cost.normalize(), "f"),
            "replacement_opening_price_sum": format(replacement_cost.normalize(), "f"),
            "per_price_capacity_and_fills_verified": False, "actual_replaced_lots": None}


def post_split(short, clock):
    """The minute straddling 22:59:17 may put its price range on either side of the post."""
    tick = Decimal("0.5")
    lots = short["quantity"]
    totals = displayed_tick_totals(Decimal(short["opening_average"]), lots, tick)
    low, high = (Decimal(clock[field]) / tick for field in ("night_2300_low", "night_2300_high"))
    if low > high or any(value != int(value) for value in (low, high)):
        raise ValueError("JM2605_LAST_MINUTE_PRICE_INVALID")
    bounds = (int(low), int(high))
    counts = earlier_lot_counts(bounds, bounds, lots, totals)
    # These are possible allocations using this minute alone, without per-price/second volume.
    return {
        "post_at": "2026-01-30T22:59:17+08:00",
        "final_lots": lots,
        "compatible_before_counts_using_straddling_minute": counts,
        "actual_before_lots": None,
        "actual_after_lots": None,
    }


def verified_fills(reports):
    """Count only visible filled returns attributable to the target account and study window."""
    result = {}
    for action in ("buy_close", "sell_open", "sell_close"):
        matching = [r["lots"] for r in reports if r["system"] == "4.0.5" and r["contract"] == JM
                    and r["matches_case_scope"] and r["action"] == action]
        result[action] = {"records": len(matching), "lots": None if None in matching else sum(matching)}
    return result


def study(root=EVIDENCE):
    for photo in PHOTOS:
        verified(root / photo.image, photo.digest)
    verified(root / OTHER_SYSTEM_REPORT, OTHER_SYSTEM_SHA)
    rows = verified(root / JAN / "position-rows.csv", ROWS_SHA)
    tables = reconcile_rows(csv.DictReader(StringIO(rows.decode())))
    clocks = verified(root / JAN / "portfolio-clock.csv", CLOCK_SHA)
    clock = next(row for row in csv.DictReader(StringIO(clocks.decode())) if row["contract"] == JM)
    turnover_bars = verified(root / TURNOVER_BARS, TURNOVER_BARS_SHA)
    snapshots = [
        dict(post=p.post, published_at=p.published_at, trading_day=p.trading_day,
             visible_rows=p.row_count, visible_lots=p.total_lots, long=tables[p.post].get((JM, "long")),
             short=tables[p.post].get((JM, "short")))
        for p in PHOTOS
    ]
    other_system = {"source": str(OTHER_SYSTEM_REPORT), "system": "5.0", "matches_case_scope": False,
                    "contract": JM, "time": "21:03:08", "action": "buy_open", "price": None, "lots": None}
    return {
        "case": "JM2605_JAN30_KNOWN_CASE", "holdout": False,
        "snapshots": snapshots, "same_broker_account_verified": False,
        "under_same_account_complete_tables_and_ordinary_fills": infer_positions(
            tables, same_account_complete_scope=True
        ),
        "under_same_scope_and_surviving_lot_weighted_average": post_split(tables[NIGHT.post][JM, "short"], clock),
        "under_same_scope_fifo_surviving_cost_and_ordered_snapshots": partial_turnover_example(
            csv.DictReader(StringIO(turnover_bars.decode())), tables
        ),
        "excluded_fill_image": other_system,
        "directly_verified_405_fills": verified_fills([other_system]),
        "actual_fills": {"buy_close_lots": None, "sell_open_lots": None, "sell_close_lots": None,
                         "times_prices_and_order": None},
    }


if __name__ == "__main__":
    print(json.dumps(study(), indent=2))
