"""Local Paper close snapshots only. A GET never opens an account or starts a job."""

from datetime import date, datetime
from decimal import Decimal as D, localcontext
import json
from pathlib import Path
import re

from app.backtest_center.codec import digest
from app.research_result_files import read_result_file, safe_result_root
from app.simulation_center.htdy_forward_store import GROUPS
from guiyi_quant.htdy_paper import CAPITAL, PRODUCTS, frequencies, product
from guiyi_quant.htdy_paper.execution import INDEPENDENT, LEGACY

VERSION = "htdy_paper_close_v1"
FILE = "sprint43/paper/review.json"
MAX_SIZE = 16 * 1024 * 1024


def check(ok):
    if not ok:
        raise ValueError("PAPER_REVIEW_INTEGRITY")


def amount(value):
    check(isinstance(value, str) and re.fullmatch(r"-?\d{1,20}(?:\.\d{1,24})?", value))
    return D(value)


def count(value):
    check(type(value) is int and value >= 0)
    return value


def counts(values):
    return sum(count(v) for v in values.values())


def account(item, group, previous):
    check(set(item["products"]) == set(PRODUCTS))
    check(re.fullmatch("[a-f0-9]{64}", item["settlement_digest"]))
    check(count(item["settlement_sequence"]) > 0)
    check(item["policy_at_settlement"] in (LEGACY, INDEPENDENT))
    legacy = item["policy_at_settlement"] == LEGACY
    check((item["execution_boundary"] is None) == legacy)
    check(isinstance(item["fee_alerts"], dict))
    opening = amount(item["opening_equity"])
    if previous:
        check(item["settlement_sequence"] > previous["settlement_sequence"])
        if previous["execution_boundary"] is not None:
            check(item["execution_boundary"] == previous["execution_boundary"])
        check(opening == amount(previous["closing_equity"]))
    else:
        check(opening == CAPITAL)
    closing = amount(item["closing_equity"])
    check(closing == opening + amount(item["daily_change"]))
    check(closing == amount(item["margin"]) + amount(item["available"]))
    rows = item["products"]
    for p, row in rows.items():
        check(product(row["contract"]) == p and row["period"] == frequencies(group)[p])
        for c, qty in row["positions"].items():
            check(product(c) == p and type(qty) is int and qty != 0)
        check(
            "WAIT" not in row["observations"] and set(row["signals"]) <= {"buy", "sell"}
        )
        check(counts(row["signals"]) <= counts(row["observations"]))
        check(counts(row["rejections"]) == row["decisions"].get("REJECT", 0))
        counts(row["decisions"])
        counts(row["no_fill"])
        count(row["expired"])
        check(amount(row["commission"]) >= 0 and amount(row["execution_cost"]) >= 0)
    check(count(item["fills"]) == sum(count(r["fills"]) for r in rows.values()))
    if legacy:
        check(amount(item["execution_cost"]) == 0)
    else:
        split = item.get("fills_by_policy")
        check(isinstance(split, dict) and set(split) <= {LEGACY, INDEPENDENT})
        check(counts(split) == item["fills"])
        check((amount(item["execution_cost"]) > 0) == (split.get(INDEPENDENT, 0) > 0))
        if previous and previous["execution_boundary"] is not None:
            check(not split.get(LEGACY))
    for total, key in (
        ("daily_change", "net"),
        ("commission", "commission"),
        ("execution_cost", "execution_cost"),
    ):
        check(amount(item[total]) == sum(amount(r[key]) for r in rows.values()))


def validate(snapshot):
    days = snapshot["days"]
    check(
        snapshot["version"] == VERSION and days and digest(days) == snapshot["sha256"]
    )
    check(re.fullmatch(r"[0-9a-f]{32}", days[0]["profile"]))
    previous = None
    with localcontext() as ctx:
        ctx.prec = 48
        for day in reversed(days):
            check(
                day["source"] == "HTDY_LOCAL_PAPER"
                and day["profile"] == days[0]["profile"]
            )
            stamp = datetime.fromisoformat(day["checked_at"])
            check(stamp.utcoffset() is not None)
            check(
                date.fromisoformat(day["trading_day"]).isoformat() == day["trading_day"]
            )
            check(not previous or day["trading_day"] > previous["trading_day"])
            check(
                isinstance(day["issues"], list)
                and all(isinstance(x, str) and x for x in day["issues"])
            )
            check(day["qualified_at_close"] is (not day["issues"]))
            books = day["accounts"]
            check(set(books) == set(GROUPS))
            for group, book in books.items():
                account(book, group, previous["accounts"][group] if previous else None)
            boundaries = {v["execution_boundary"] for v in books.values()}
            check(len(boundaries) == 1)
            boundary = boundaries.pop()
            if boundary is not None:
                switched = datetime.fromisoformat(boundary)
                check(switched.utcoffset() is not None and switched <= stamp)
            for p in PRODUCTS:
                check(len({v["products"][p]["contract"] for v in books.values()}) == 1)
            previous = day
    return snapshot


def review(root: Path):
    path = root / FILE
    safe_result_root(path.parent)
    raw = read_result_file(path)
    check(len(raw) <= MAX_SIZE)
    return validate(json.loads(raw))
