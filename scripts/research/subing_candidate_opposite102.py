"""Offline JM opposite-quote limit study. The CLI reads only pinned 89/92/95 reports."""
from collections import Counter
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal
from hashlib import sha256
import json
from pathlib import Path
import re
from typing import Literal

ROOT = Path(__file__).resolve().parents[2]
REPORT95 = "4d071584847b9f59839ab9ac820e2e457630dd32991a4a4a94f14cb4961b28c9"
WINDOW = date(2023, 1, 3), date(2026, 3, 31)
JM_TICK = Decimal("0.5")
JM_MULTIPLIER = 60
POLICY = "subing_candidate102_opposite_limit_l1_v1"
FILL_FIELDS = frozenset({
    "action", "bar_end", "bar_source", "contract", "decision_id", "execution_source",
    "fee", "fee_kind", "fee_source", "fill_at", "fill_id", "gross", "price", "quantity",
    "side", "trading_day",
})
ORDER_EVENT_FIELDS = frozenset({"at", "contract", "decision_id", "reason", "status"})
LEDGER_COMMAND_KINDS = frozenset({
    "Basis", "ManagementClose", "ManagementHandover", "ReviewOpportunity", "SubmitExit", "SubmitOpenings",
})


@dataclass(frozen=True)
class Level:
    price: Decimal
    lots: int
    # Identity for independently evidenced liquidity, not a quote/message ID.
    liquidity_id: str | None = None


@dataclass(frozen=True)
class Quote:
    sequence: int  # Contiguous sequence within this feed/contract/session.
    observed_at: datetime
    known_at: datetime
    contract: str
    session: str
    bid: Level
    ask: Level


@dataclass(frozen=True)
class Order:
    contract: str
    session: str
    side: Literal["BUY", "SELL"]
    lots: int
    submitted_at: datetime
    cancel_at: datetime  # Exclusive horizon, within the same continuous session.
    tick_size: Decimal
    lower_limit: Decimal
    upper_limit: Decimal


@dataclass(frozen=True)
class SimulatedFill:
    quote_sequence: int
    observed_at: datetime
    available_at: datetime
    price: Decimal
    lots: int


@dataclass(frozen=True)
class Result:
    status: str
    limit_price: Decimal | None
    fills: tuple[SimulatedFill, ...]
    remaining: int


def _aware(at: datetime) -> bool:
    return at.utcoffset() is not None


def _price(price: Decimal, order: Order) -> bool:
    return (
        isinstance(price, Decimal) and price.is_finite()
        and order.lower_limit <= price <= order.upper_limit
        and price % order.tick_size == 0
    )


def _valid(quote: Quote, order: Order) -> bool:
    return (
        (quote.contract, quote.session) == (order.contract, order.session)
        and type(quote.sequence) is int and quote.sequence >= 0
        and _aware(quote.observed_at) and _aware(quote.known_at)
        and quote.observed_at <= quote.known_at
        and all(_price(level.price, order) and type(level.lots) is int and level.lots >= 0
                for level in (quote.bid, quote.ask))
        and quote.bid.price < quote.ask.price
    )


def simulate(
    order: Order,
    quotes: tuple[Quote, ...],
    *,
    max_quote_age: timedelta,
    covered_until: datetime | None = None,
) -> Result:
    """Model one isolated limit order using a certified continuous L1 prefix.

    The first row must be the last quote known strictly before submitting. The caller attests
    feed origin, session, order terms, clock meaning and optional coverage horizon.
    A missing or conflicting prefix stops simulation. No passive queue is modeled.
    """
    if (
        not re.fullmatch(r"[A-Z]{1,3}[0-9]{3,4}", order.contract) or not order.session
        or order.side not in ("BUY", "SELL") or type(order.lots) is not int or order.lots <= 0
        or not _aware(order.submitted_at) or not _aware(order.cancel_at)
        or order.submitted_at >= order.cancel_at or max_quote_age <= timedelta(0)
        or any(not isinstance(x, Decimal) or not x.is_finite()
               for x in (order.tick_size, order.lower_limit, order.upper_limit))
        or not 0 < order.tick_size or not 0 < order.lower_limit < order.upper_limit
        or not all(_price(price, order) for price in (order.lower_limit, order.upper_limit))
        or (covered_until is not None and not _aware(covered_until))
    ):
        raise ValueError("INVALID_ORDER_TERMS")

    def opposite(quote: Quote) -> Level:
        return quote.ask if order.side == "BUY" else quote.bid

    if not quotes:
        return Result("SUBMISSION_QUOTE_MISSING", None, (), order.lots)
    first = quotes[0]
    if not _valid(first, order) or first.known_at >= order.submitted_at:
        return Result("SUBMISSION_QUOTE_INVALID", None, (), order.lots)
    if covered_until is not None and order.submitted_at > covered_until:
        return Result("SUBMISSION_COVERAGE_UNPROVEN", None, (), order.lots)
    if order.submitted_at - first.observed_at > max_quote_age:
        return Result("SUBMISSION_QUOTE_STALE", None, (), order.lots)
    if opposite(first).lots == 0:
        return Result("SUBMISSION_OPPOSITE_EMPTY", None, (), order.lots)
    limit = opposite(first).price
    remaining = order.lots
    fills: list[SimulatedFill] = []
    liquidity: dict[str, tuple[Decimal, int]] = {}
    previous = first
    status = "EXECUTION_COVERAGE_UNKNOWN"
    for quote in quotes[1:]:
        if covered_until is not None and _aware(quote.known_at) and quote.known_at > covered_until:
            break
        if not _valid(quote, order):
            status = "EXECUTION_QUOTE_INVALID"
            break
        if (
            quote.sequence != previous.sequence + 1
            or quote.observed_at < previous.observed_at or quote.known_at < previous.known_at
        ):
            status = "EXECUTION_SEQUENCE_UNPROVEN"
            break
        if quote.known_at < order.submitted_at:
            return Result("SUBMISSION_QUOTE_NOT_LATEST", None, (), order.lots)
        if quote.known_at == order.submitted_at:
            return Result("SUBMISSION_SEQUENCE_AMBIGUOUS", None, (), order.lots)
        if quote.known_at >= order.cancel_at:
            break
        previous = quote
        if quote.observed_at <= order.submitted_at:
            continue
        if quote.known_at - quote.observed_at > max_quote_age:
            status = "EXECUTION_QUOTE_STALE"
            break
        level = opposite(quote)
        marketable = level.price <= limit if order.side == "BUY" else level.price >= limit
        if not marketable or not level.lots:
            continue
        if fills and (level.liquidity_id is None or "" in liquidity):
            status = "ADDITIONAL_LIQUIDITY_UNPROVEN"
            break
        identity = level.liquidity_id or ""
        price, consumed = liquidity.get(identity, (level.price, 0))
        if price != level.price:
            status = "LIQUIDITY_ID_CONFLICT"
            break
        filled = min(remaining, max(0, level.lots - consumed))
        if filled:
            liquidity[identity] = (price, consumed + filled)
            fills.append(SimulatedFill(quote.sequence, quote.observed_at, quote.known_at, level.price, filled))
            remaining -= filled
        if not remaining:
            return Result("SIMULATED_FULL", limit, tuple(fills), 0)
    if status == "EXECUTION_COVERAGE_UNKNOWN" and covered_until is not None and covered_until >= order.cancel_at:
        status = "PASSIVE_REMAINDER_UNKNOWN"
    return Result(status, limit, tuple(fills), remaining)


def _read_pin(folder: Path, pin: str) -> dict:
    if not re.fullmatch(r"[a-f0-9]{64}", pin):
        raise ValueError("INVALID_REPORT_PIN")
    raw = (folder / f"{pin}.json").read_bytes()
    if sha256(raw).hexdigest() != pin:
        raise ValueError("REPORT_HASH_MISMATCH")
    return json.loads(raw)


def _audit_account(account: dict, entry_ticks: int, exit_ticks: int) -> dict:
    days = account["daily"]
    if (
        (date.fromisoformat(days[0]["day"]), date.fromisoformat(days[-1]["day"])) != WINDOW
        or len(days) != 783 or account["minute_count"] != 270720 or account["withheld"]
        or account["window"] != "2023_2026Q1_JM15"
        or account.get("entry_ticks", account.get("slippage_ticks")) != entry_ticks
        or account.get("exit_ticks", account.get("slippage_ticks")) != exit_ticks
    ):
        raise ValueError("REPORT_SCOPE_MISMATCH")
    day_ids = {d["day"] for d in days}
    if not {row["command"]["kind"] for row in account["ledger_commands"]} <= LEDGER_COMMAND_KINDS:
        raise ValueError("UNREVIEWED_COMMAND_EVIDENCE")
    queued = {}
    completed: Counter = Counter()
    rejects: Counter = Counter()
    for event in account["order_events"]:
        if event.keys() != ORDER_EVENT_FIELDS:
            raise ValueError("UNREVIEWED_ORDER_EVIDENCE")
        key = (event["decision_id"], event["contract"])
        when = datetime.fromisoformat(event["at"])
        if event["status"] == "PENDING":
            queued.setdefault(key, when)
        if event["status"] == "FILLED":
            completed[key, when, event["reason"]] += 1
        if event["status"] in ("REJECTED", "UNFILLED"):
            rejects[event["reason"]] += 1

    sides: Counter = Counter()
    lots: Counter = Counter()
    open_sizes: Counter = Counter()
    gross_sensitivity: Counter = Counter()
    fill_ids = set()
    fees = Decimal(0)
    for fill in account["fills"]:
        if fill.keys() != FILL_FIELDS:
            raise ValueError("UNREVIEWED_FILL_EVIDENCE")
        at = datetime.fromisoformat(fill["fill_at"])
        key = (fill["decision_id"], fill["contract"])
        action = fill["action"]
        fee = Decimal(fill["fee"])
        price = Decimal(fill["price"])
        event_key = (key, at, action)
        if (
            not re.fullmatch(r"JM\d{4}", fill["contract"])
            or fill["trading_day"] not in day_ids
            or fill["fill_id"] in fill_ids or type(fill["quantity"]) is not int or fill["quantity"] <= 0
            or fill["side"] not in ("LONG", "SHORT") or action not in ("OPEN", "REDUCE", "CLEAR")
            or key not in queued or not queued[key] < at
            or at != datetime.fromisoformat(fill["bar_end"])
            or not fill["bar_source"] or not fill["execution_source"]
            or completed[event_key] != 1
            or not fee.is_finite() or fee < 0
            or not price.is_finite() or price <= 0 or price % JM_TICK != 0
        ):
            raise ValueError("REPORT_FILL_PROVENANCE")
        completed[event_key] -= 1
        fill_ids.add(fill["fill_id"])
        group = "entry" if action == "OPEN" else "exit"
        sides[group] += 1
        lots[group] += fill["quantity"]
        if action == "OPEN":
            open_sizes[fill["quantity"]] += 1
        gross_sensitivity[group] += fill["quantity"] * JM_TICK * JM_MULTIPLIER
        fees += fee
    if any(completed.values()) or fees != Decimal(account["fees"]):
        raise ValueError("REPORT_RECONCILIATION")

    return dict(
        run_id=account["run_id"], archive_days=len(days), archived_minutes=account["minute_count"],
        prior_model_fills=dict(sides), prior_model_lots=dict(lots),
        prior_model_open_lots_histogram=dict(open_sizes), paired_to_native_order_status=len(fill_ids),
        prior_quote_rejection_events=dict(rejects),
        prior_model_fees=str(fees), prior_settled_net=account["settled_net"],
        prior_minute_drawdown=account["minute_drawdown"],
        prior_ending_lots=account["ending_lots"], prior_pending_orders=account["pending_orders"],
        frozen_path_one_tick_gross_per_side={k: str(v) for k, v in gross_sensitivity.items()},
        archived_submission_l1_covered=0, archived_later_l1_with_depth_covered=0,
        order_and_counterparty_comparable=0, measured_broker_fills=0,
    )


def audit_reports() -> dict:
    folder95 = ROOT / "output/subing-adaptive-95/legs"
    index = _read_pin(folder95, REPORT95)
    if set(index["results"]) != {"89", "92"}:
        raise ValueError("REPORT_SCOPE_MISMATCH")
    controls = {
        "89": ROOT / "output/subing-original-89/quarter/accounts",
        "92": ROOT / "output/subing-adaptive-92/accounts92/accounts",
    }
    reports = {}
    for version, source in index["results"].items():
        if set(source["accounts"]) != {"1/1", "1/2", "2/1", "2/2"}:
            raise ValueError("REPORT_SCOPE_MISMATCH")
        for pair, reference in source["accounts"].items():
            entry, exit_ = map(int, pair.split("/"))
            folder = controls[version] if entry == exit_ else folder95 / "accounts"
            pin = reference["account"]
            audit = _audit_account(_read_pin(folder, pin), entry, exit_)
            if (
                sum(audit["prior_model_fills"].values()) != reference["fills"]
                or Decimal(audit["prior_settled_net"]) != Decimal(reference["net"])
            ):
                raise ValueError("BATCH_95_RECONCILIATION")
            reports[f"{version}:{pair}"] = dict(archive=str(folder.relative_to(ROOT) / f"{pin}.json"), **audit)
    totals = dict(
        prior_model_fills=sum(sum(r["prior_model_fills"].values()) for r in reports.values()),
        submission_l1=sum(r["archived_submission_l1_covered"] for r in reports.values()),
        later_l1_with_depth=sum(r["archived_later_l1_with_depth_covered"] for r in reports.values()),
        comparable_fills=sum(r["order_and_counterparty_comparable"] for r in reports.values()),
    )
    return dict(model=POLICY, evidence="FROZEN_RESEARCH_ACCOUNTS_ONLY", window=list(map(str, WINDOW)),
                batch_95_index=REPORT95, aggregate=totals, opposite_quote_result="UNKNOWN", accounts=reports)


if __name__ == "__main__":
    print(json.dumps(audit_reports(), indent=2, sort_keys=True))
