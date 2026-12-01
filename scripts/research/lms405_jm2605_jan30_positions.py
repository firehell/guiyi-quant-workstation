"""Replay the three published JM2605 position tables as a known-case regression."""

import csv
from dataclasses import dataclass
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


DAY, MIDDLE, NIGHT = PHOTOS = (
    Photo("QpvMyb2fY", "2026-01-30T15:06:55+08:00", "2026-01-30", JAN / "QpvMyb2fY-figure-2.jpg",
          "3abe2c23a0b78bc129327bd5d299bd5c25fc574984f1b0b6de9b9dc0ceba615c", 22, 576),
    Photo("Qpyw3iaqr", "2026-01-30T22:04:32+08:00", "2026-02-02", JAN / "Qpyw3iaqr-figure-1.jpg",
          "84c53488c12ca59d584609ac60ccd4d14baf884282935946d76defcb754b16dc", 16, 418),
    Photo("QpyWipHXM", "2026-01-30T23:09:10+08:00", "2026-02-02", FEB / "QpyWipHXM-figure-2.jpg",
          "865cbaf7bb8824e8c4a8c933cfa5c63043046f6f80cdc889b6384bf3ff25f430", 22, 576),
)
ROWS_SHA = "c48b316f88ab2275c39b2c41a8bdf0418ab777ea1e41ec4f257167a53606d12a"
CLOCK_SHA = "7be00dda304c6660cf6fa020588f1ee525664aad5672177b7aae77d74a51607d"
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
    after_close = continuity(tables[DAY.post][JM, "long"], tables[MIDDLE.post][JM, "long"],
                             same_day=False, at_prior_session_close=True)
    return {
        "day_to_middle_old_short_remaining": old_short["bounds"],
        "day_to_middle_min_buy_close": old_short["minimum_removed_earlier_lots"],
        "middle_to_night_min_sell_open": compare(MIDDLE, NIGHT, "short")["minimum_new_lots"],
        "day_to_middle_original_longs_age_bounds": compare(DAY, MIDDLE, "long")["bounds"],
        "if_day_inventory_was_post_close_original_longs_remaining": after_close["bounds"],
        "middle_to_night_original_longs_remaining": compare(MIDDLE, NIGHT, "long")["bounds"],
    }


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
    for action in ("buy_close", "sell_open"):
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
        "excluded_fill_image": other_system,
        "directly_verified_405_fills": verified_fills([other_system]),
        "actual_fills": {"buy_close_lots": None, "sell_open_lots": None, "times_prices_and_order": None},
    }


if __name__ == "__main__":
    print(json.dumps(study(), indent=2))
