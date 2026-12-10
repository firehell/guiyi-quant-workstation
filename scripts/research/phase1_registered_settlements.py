"""Reconcile one frozen, filled Newow TRIAL per P1-01 registered combination."""

import csv
import json
import sqlite3
from collections import Counter, defaultdict
from contextlib import ExitStack, closing
from datetime import date
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
INDEX = ROOT / "docs/research/phase1-strategy-run-index.tsv"
STORES = {
    "~/.local/state/guiyi/backtest-center/research.sqlite3":
        Path.home() / ".local/state/guiyi/backtest-center/research.sqlite3",
    ".run/backtest-preview/runs.sqlite3": ROOT / ".run/backtest-preview/runs.sqlite3",
}
CENT = Decimal("0.01")


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def samples():
    groups = defaultdict(list)
    with INDEX.open(encoding="utf-8", newline="") as source:
        for row in csv.DictReader(source, delimiter="\t"):
            if row["scope"] not in {"REGISTERED_ACTIVE", "REGISTERED_RETIRED"}:
                continue
            if (row["status"] == "SUCCEEDED" and row["settlement_dates"] == "EXACT"
                    and row["qualification"] == "TRIAL" and int(row["native_open_fills"]) > 0
                    and int(row["native_close_fills"]) > 0):
                groups[row["product"], row["strategy_id"], row["frequency"]].append(row)
    require(len(groups) == 318, "FROZEN_MATRIX_INCOMPLETE")
    selected = [
        min(rows, key=lambda r: (-int(r["evaluation_days"]), r["submitted_at"], r["run_id"]))
        for _, rows in sorted(groups.items())
    ]
    require(Counter(r["scope"] for r in selected) == {"REGISTERED_ACTIVE": 234, "REGISTERED_RETIRED": 84},
            "REGISTERED_SCOPE_MISMATCH")
    return selected


def reporting_charge(day, fills):
    """Verify recorded CFFEX submission charges on the actual message counts."""
    if "order_reporting_by_contract" not in day:
        return Decimal(0)
    total = Decimal(0)
    for contract, entry in day["order_reporting_by_contract"].items():
        orders, cancels, filled = (
            entry[key] for key in ("submission_ids", "cancellation_ids", "filled_order_ids")
        )
        require(all(len(ids) == len(set(ids)) for ids in (orders, cancels, filled)), "DUPLICATE_MESSAGE")
        require(set(cancels) <= set(orders) and set(filled) <= set(orders), "ORDER_ID_MISMATCH")
        native_ids = {str(f["native_order_id"]) for f in fills if f["contract"] == contract}
        require(native_ids == set(map(str, filled)), "FILLED_ORDER_ID_MISMATCH")
        count = len(orders) + len(cancels)
        if date.fromisoformat(day["trading_day"]) < date(2026, 6, 1):
            fee = Decimal(count)
        else:
            # Only the zero-fee tier is observed after this date in the fixed sample.
            require(count <= 2000, "UNVERIFIED_MESSAGE_TIER")
            fee = Decimal(0)
        require(fee == Decimal(entry["fee"]), "CONTRACT_REPORTING_FEE_MISMATCH")
        total += fee
    require(total == Decimal(day["order_reporting_fees"]), "DAILY_REPORTING_FEE_MISMATCH")
    return total


def reconcile(db, row):
    key = (row["run_id"],)
    record = db.execute("SELECT report,snapshot,result_digest FROM bt_runs WHERE run_id=?", key).fetchone()
    require(record and record[2] == row["result_digest"], "RESULT_IDENTITY_MISMATCH")
    report, snapshot = map(json.loads, record[:2])
    multiplier = Decimal(snapshot["contract_multiplier"])
    cash = Decimal(report["evaluation_initial_equity"])
    require(report["evaluation_initial_position"] == "FLAT", "OPENING_POSITION_UNKNOWN")

    fills_by_day = defaultdict(list)
    ids = set()
    for fill in report["native_fills"]:
        ident = fill["contract"], fill["native_trade_id"]
        require(ident not in ids, "DUPLICATE_NATIVE_FILL")
        ids.add(ident)
        fills_by_day[fill["trading_day"]].append(fill)
    require(len(ids) == int(row["native_fills"]), "NATIVE_FILL_COUNT_MISMATCH")

    equity = {}
    for raw, in db.execute("SELECT payload FROM bt_rows WHERE run_id=? AND kind='equity'", key):
        item = json.loads(raw)
        require(item["trading_day"] not in equity, "DUPLICATE_EQUITY_DAY")
        equity[item["trading_day"]] = Decimal(item["equity"])
    settlements = report["native_settlements"]
    days = [s["trading_day"] for s in settlements]
    require(days == sorted(set(days)) and set(days) == set(equity) == set(report["evaluation_trading_days"]),
            "SETTLEMENT_CALENDAR_MISMATCH")
    require(set(fills_by_day) <= set(days), "UNSETTLED_FILL")

    positions = Counter()
    prior_marks = {}
    for settlement in settlements:
        day = settlement["trading_day"]
        marks = {m["contract"]: Decimal(m["settlement"]) for m in settlement["marks"]}
        held = {contract: qty for contract, qty in positions.items() if qty}
        require(held.keys() <= marks.keys() and held.keys() <= prior_marks.keys(), "MISSING_POSITION_MARK")
        movement = sum((qty * (marks[c] - prior_marks[c]) * multiplier for c, qty in held.items()), Decimal(0))
        fills = fills_by_day[day]
        fees = reporting_charge(settlement, fills)
        for fill in fills:
            c, qty, side = fill["contract"], fill["quantity"], fill["side"]
            require(type(qty) is int and qty > 0 and c in marks, "INVALID_FILL_UNIT_OR_MARK")
            require((side, fill["position_effect"]) in {("BUY", "OPEN"), ("SELL", "CLOSE"), ("SELL", "CLOSE_TODAY")},
                    "UNEXPECTED_LONG_ONLY_FILL_EFFECT")
            signed = qty if side == "BUY" else -qty
            positions[c] += signed
            require(positions[c] >= 0, "NEGATIVE_POSITION")
            movement += signed * (marks[c] - Decimal(fill["price"])) * multiplier
            fees += Decimal(fill["fee"])
        require(dict(+positions) == settlement["positions"], "END_POSITION_MISMATCH")
        require(fees == Decimal(settlement["fees"]), "DAILY_FEES_MISMATCH")
        cash += movement - fees
        require(cash.quantize(CENT) == Decimal(settlement["equity"]).quantize(CENT) == equity[day].quantize(CENT),
                "DAILY_EQUITY_MISMATCH")
        prior_marks.update(marks)
    return len(ids), len(days)


def main():
    totals = Counter()
    with ExitStack() as stack:
        readers = {}
        for row in samples():
            key = row["stores"].split(" | ")[0]
            require(key in STORES, "UNRECOGNIZED_SAMPLE_STORE")
            if key not in readers:
                db = stack.enter_context(closing(sqlite3.connect(STORES[key].as_uri() + "?mode=ro", uri=True)))
                db.execute("BEGIN")
                readers[key] = db
            try:
                fills, days = reconcile(readers[key], row)
            except (ValueError, KeyError, sqlite3.Error) as exc:
                raise RuntimeError(f"{row['run_id']}: {exc}") from exc
            totals.update({row["scope"]: 1, "fills": fills, "run_days": days})
    print(dict(totals))


if __name__ == "__main__":
    main()
