"""Local Paper close snapshots only. A GET never opens an account or starts a job."""

from datetime import date, datetime
from decimal import Decimal as D, localcontext
import json
from pathlib import Path
import re

from app.backtest_center.codec import digest
from app.research_result_files import read_result_file, safe_result_root
from app.simulation_center.htdy_forward_store import GROUPS, ORIGINAL_GROUPS
from guiyi_quant.htdy_paper import CAPITAL, SHARED_LIMITS, frequencies, product
from guiyi_quant.htdy_paper.execution import INDEPENDENT, LEGACY

VERSION = "htdy_paper_close_v1"
FIVE = "five_local_paper_close_v2"
FILE = "sprint43/paper/review.json"
ACTIVE_FILE = "sprint9/active.json"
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
    check(set(item["products"]) == set(frequencies(group)))
    check(re.fullmatch("[a-f0-9]{64}", item["settlement_digest"]))
    check(count(item["settlement_sequence"]) > 0)
    check(item["policy_at_settlement"] in (LEGACY, INDEPENDENT))
    legacy = item["policy_at_settlement"] == LEGACY
    check((item["execution_boundary"] is None) == legacy)
    if group in SHARED_LIMITS:
        check(not legacy and set(item["fills_by_policy"]) <= {INDEPENDENT})
        if group == "UNCAPPED":
            check(
                not any(
                    row["rejections"].get("ESTIMATED_MARGIN_LIMIT")
                    for row in item["products"].values()
                )
            )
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


def _series(days, profile, *, shared):
    check(isinstance(days, list) and re.fullmatch(r"[0-9a-f]{32}", profile))
    groups = tuple(SHARED_LIMITS) if shared else GROUPS
    # Historical three-account snapshots remain verifiable as one fixed cohort.
    if not shared and days and set(days[0]["accounts"]) == set(ORIGINAL_GROUPS):
        groups = ORIGINAL_GROUPS
    source = "SHARED_LOCAL_PAPER" if shared else "HTDY_LOCAL_PAPER"
    previous = None
    with localcontext() as ctx:
        ctx.prec = 48
        for day in reversed(days):
            check(day["source"] == source and day["profile"] == profile)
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
            check(set(books) == set(groups))
            for group, book in books.items():
                account(book, group, previous["accounts"][group] if previous else None)
            boundaries = {v["execution_boundary"] for v in books.values()}
            check(len(boundaries) == 1)
            boundary = boundaries.pop()
            if boundary is not None:
                switched = datetime.fromisoformat(boundary)
                check(switched.utcoffset() is not None and switched <= stamp)
            for p in frequencies(groups[0]):
                check(len({v["products"][p]["contract"] for v in books.values()}) == 1)
            check(isinstance(day["limit_checks"], dict))
            previous = day


def validate(snapshot):
    days = snapshot["days"]
    check(days)
    profile = days[0]["profile"]
    if snapshot["version"] == FIVE:
        check(set(snapshot) == {"version", "days", "shared", "sha256"})
        shared = snapshot["shared"]
        check(set(shared) == {"profile", "days"} and shared["profile"] != profile)
        check(digest(dict(days=days, shared=shared)) == snapshot["sha256"])
        _series(shared["days"], shared["profile"], shared=True)
    else:
        check(
            snapshot["version"] == VERSION
            and "shared" not in snapshot
            and digest(days) == snapshot["sha256"]
        )
    _series(days, profile, shared=False)
    if snapshot["version"] == FIVE:
        for series in (days, shared["days"]):
            original = digest(series)
            compare(series)
            check(original == digest(series))
    return snapshot


def verified(day):
    books = day["accounts"]
    return (
        day["qualified_at_close"]
        and not any(v["fee_alerts"] for v in books.values())
        and all(
            v in ("LIMIT_DIRECT", "LIMIT_MATCH") for v in day["limit_checks"].values()
        )
    )


def closed_today(book, inventory, eligible, valid):
    """Only count flat-to-flat round trips opened within the current eligible streak."""
    closed = 0
    if not valid:
        eligible.clear()
    for p, row in book["products"].items():
        check(len(row["moves"]) == row["fills"])
        for contract, qty in row["moves"]:
            check(product(contract) == p and type(qty) is int and qty != 0)
            before = inventory.get(contract, 0)
            after = before + qty
            check(not before or before * qty < 0 and before * after >= 0)
            if after:
                inventory[contract] = after
                if valid and not before:
                    eligible.add(contract)
            else:
                del inventory[contract]
                if contract in eligible:
                    closed += 1
                    eligible.remove(contract)
    check(
        inventory
        == {
            k: v
            for row in book["products"].values()
            for k, v in row["positions"].items()
        }
    )
    return closed


def compare(days, *, active=False):
    """Compute only within a cohort, preserving each settlement and excluding unverified dates."""
    streak = total = 0
    previous_boundary = None
    previous_day = None
    inventory = {g: {} for g in SHARED_LIMITS}
    eligible = {g: set() for g in SHARED_LIMITS}
    closed = dict.fromkeys(SHARED_LIMITS, 0)
    with localcontext() as ctx:
        ctx.prec = 48
        for day in reversed(days):
            books = day["accounts"]
            boundary = next(iter(books.values()))["execution_boundary"]
            if previous_boundary != boundary:
                streak = total = 0
            previous_boundary = boundary
            valid = verified(day)
            if active and books["A"]["policy_at_settlement"] == INDEPENDENT:
                if any(book.get("fills_by_policy", {}).get(LEGACY, 0) for book in books.values()):
                    valid = False
                if previous_day and day.get("previous_market_day") != previous_day:
                    streak = 0
            previous_day = day["trading_day"]
            total += int(valid)
            streak = streak + 1 if valid else 0
            day["pair"] = dict(verified=valid, cumulative=total, consecutive=streak)
            if "CAP30" in books:
                for group, book in books.items():
                    if streak <= 1:
                        closed[group] = 0
                        eligible[group].clear()
                    closed[group] += closed_today(
                        book, inventory[group], eligible[group], valid
                    )
                    book["streak_closed"] = closed[group]
                day["pair"]["sample_ready"] = (
                    streak >= 60 and min(closed.values()) >= 30
                )
                limited = sum(
                    r["rejections"].get("ESTIMATED_MARGIN_LIMIT", 0)
                    for r in books["CAP30"]["products"].values()
                )
                check(isinstance(day["limits"], list) and len(day["limits"]) == limited)
                for row in day["limits"]:
                    check(
                        row["side"] in ("buy", "sell")
                        and row["outcome"]
                        in ("FILLED", "UNFILLED", "NO_ATTEMPT", "NO_MATCHING_OPEN")
                    )
                    check(
                        books["CAP30"]["products"][product(row["contract"])]["contract"]
                        == row["contract"]
                    )
                    signal, candidate = (
                        datetime.fromisoformat(row[k])
                        for k in ("signal_end", "candidate")
                    )
                    check(
                        signal.utcoffset() is not None
                        and candidate.utcoffset() is not None
                        and signal < candidate
                    )
                for book in books.values():
                    jm = amount(book["products"]["jm"]["net"])
                    book["strategy_net"] = {
                        "HT": str(amount(book["daily_change"]) - jm),
                        "JM": str(jm),
                    }
                cap, free = books["CAP30"], books["UNCAPPED"]
                day["pair"].update(
                    delta=str(
                        amount(cap["daily_change"]) - amount(free["daily_change"])
                    ),
                    by_strategy={
                        k: str(
                            amount(cap["strategy_net"][k])
                            - amount(free["strategy_net"][k])
                        )
                        for k in ("HT", "JM")
                    },
                    limited=limited,
                    free_filled=sum(
                        row["outcome"] == "FILLED" for row in day["limits"]
                    ),
                )


def review(root: Path):
    path = root / FILE
    safe_result_root(path.parent)
    raw = read_result_file(path)
    check(len(raw) <= MAX_SIZE)
    return validate(json.loads(raw))


def active_sample(days):
    """Replay from inception. A carried position does not count as a new round trip."""
    compare(days, active=True)
    inventory = {g: {} for g in GROUPS}
    eligible = {g: set() for g in GROUPS}
    closed = dict.fromkeys(GROUPS, 0)
    for day in reversed(days):
        check(set(day["accounts"]) == set(GROUPS))
        pair = day["pair"]
        for g, book in day["accounts"].items():
            if pair["consecutive"] <= 1:
                closed[g] = 0
                eligible[g].clear()
            closed[g] += closed_today(book, inventory[g], eligible[g], pair["verified"])
            book["streak_closed"] = closed[g]
        pair["sample_ready"] = (
            pair["consecutive"] >= 60 and min(closed.values()) >= 30
            and day["accounts"]["A"]["policy_at_settlement"] == INDEPENDENT
        )


def active_projection(snapshot):
    validate(snapshot)
    check(snapshot["version"] == VERSION)
    days = snapshot["days"]
    active_sample(days)
    check(digest(days) == snapshot["sha256"])
    return {"version": "htdy_ab_close_v1", "days": days,
            "source_sha256": snapshot["sha256"], "sha256": digest(days)}


def active_review(root: Path):
    """Validate the complete archive before projecting the current accounts."""
    path = root / ACTIVE_FILE
    safe_result_root(path.parent)
    if path.is_symlink() or path.exists():
        raw = read_result_file(path)
        check(len(raw) <= MAX_SIZE)
        return active_projection(json.loads(raw))
    snapshot = review(root)
    days = snapshot["days"]
    for day in days:
        day["accounts"] = {group: day["accounts"][group] for group in GROUPS}
    compare(days)
    return {"version": "htdy_ab_close_v1", "days": days,
            "source_sha256": snapshot["sha256"], "sha256": digest(days)}
