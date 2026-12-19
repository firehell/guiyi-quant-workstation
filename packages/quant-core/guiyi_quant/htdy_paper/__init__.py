"""Local HTDY Paper. No network, service registration or broker order effects."""
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta
from decimal import Decimal
import re

from guiyi_quant.paper import FeeSchedule, execution_fill_price
from .execution import INDEPENDENT, LEGACY, slippage_cost

VERSION = "htdy_paper_v1"
CAPITAL = Decimal("200000")
PRODUCTS = ("al", "oi", "pk", "ta", "ur", "zn")
SECTOR = {"al": "metals", "zn": "metals", "ta": "chemicals", "ur": "chemicals",
          "oi": "oils", "pk": "oils"}


def require(condition, code):
    if not condition:
        raise ValueError(code)


def frequencies(group: str) -> dict[str, str]:
    require(group in ("A", "B", "B_SECTOR"), "PAPER_UNKNOWN_GROUP")
    return {p: "5m" if p == "zn" and group != "A" else "60m" for p in PRODUCTS}


def product(contract: str) -> str:
    require(isinstance(contract, str) and re.fullmatch("[A-Z]{2}[0-9]{4}", contract)
            and contract[:2].lower() in PRODUCTS, "PAPER_UNKNOWN_CONTRACT")
    return contract[:2].lower()


def positive(value: Decimal, *, zero=False):
    return (type(value) is Decimal and value.is_finite()
            and (value >= 0 if zero else value > 0))


@dataclass(frozen=True)
class Observation:
    group: str
    source_id: str
    window_digest: str
    contract: str
    period: str
    day: date
    end: datetime
    confirmed: datetime
    seen: datetime
    directions: tuple[str, ...]

    def __post_init__(self):
        require(frequencies(self.group)[product(self.contract)] == self.period
                and self.source_id and re.fullmatch("[a-f0-9]{64}", self.window_digest)
                and type(self.day) is date and self.directions in ((), ("buy",), ("sell",)),
                "PAPER_SIGNAL_UNPROVEN")
        require(all(t.utcoffset() is not None for t in (self.end, self.confirmed, self.seen))
                and self.end <= self.confirmed <= self.seen, "PAPER_SIGNAL_CLOCK")


@dataclass(frozen=True)
class Decision:
    observation: Observation
    role: str
    target: int
    delta: int
    reason: str


def decide(signal: Observation, *, activation: datetime, position: int, pending: bool,
           minimum: int, maximum: int, equity: Decimal, available: Decimal,
           margin: Decimal, reserved: Decimal, opening_margin: Decimal,
           opening_fee: Decimal, margin_limit: Decimal, as_of: datetime) -> Decision:
    """One contract, one decision. Opening estimates cover the entire minimum lot.

    Process serially against current account reservations. Reverse signals authorize
    only a close until a separate post-fill risk check using the same observation.
    """
    require(activation.utcoffset() is not None and as_of.utcoffset() is not None
            and activation < signal.end <= signal.seen <= as_of, "PAPER_BEFORE_ACTIVATION")
    require(type(position) is int and type(pending) is bool, "PAPER_POSITION_UNPROVEN")
    if pending or not signal.directions:
        return Decision(signal, "HOLD", position, 0, "PENDING" if pending else "NO_SIGNAL")
    sign = 1 if signal.directions == ("buy",) else -1
    if position:
        if sign * position > 0:
            return Decision(signal, "HOLD", position, 0, "NO_STACK")
        return Decision(signal, "REVERSE_CLOSE", 0, -position, "FLATTEN_FIRST")
    require(type(minimum) is int and type(maximum) is int and 0 < minimum <= maximum
            and positive(equity) and positive(opening_margin)
            and all(positive(x, zero=True) for x in (available, margin, reserved, opening_fee))
            and positive(margin_limit) and margin_limit <= 1, "PAPER_RISK_UNPROVEN")
    if available < opening_margin + opening_fee:
        return Decision(signal, "REJECT", 0, 0, "FREE_CASH")
    if margin + reserved + opening_margin > (equity - opening_fee) * margin_limit:
        return Decision(signal, "REJECT", 0, 0, "MARGIN_CAP")
    return Decision(signal, "SIGNAL_OPEN", minimum * sign, minimum * sign, "MINIMUM")


@dataclass(frozen=True)
class ExecutionMinute:
    """Validated physical minute and terms. The price function uses buy/sell semantics."""
    contract: str
    day: date
    bar_end: datetime
    confirmed_at: datetime
    open: Decimal
    low: Decimal
    high: Decimal
    volume: Decimal
    limit_down: Decimal
    limit_up: Decimal
    tick_size: Decimal
    slippage_ticks: int
    multiplier: Decimal
    session_open: bool
    source_id: str
    terms_id: str


def local_fill(decision: Decision, minute: ExecutionMinute, *, intent_at: datetime,
               ordered_at: datetime, expected_end: datetime, fees: FeeSchedule,
               entry_day: date | None, execution_policy: str = LEGACY) -> dict | None:
    """Evaluate one paper order at its assigned first candidate, never search later bars."""
    signal = decision.observation
    opening = decision.role == "SIGNAL_OPEN"
    require((opening or decision.role == "REVERSE_CLOSE") and decision.delta
            and signal.directions and decision.delta * (1 if signal.directions == ("buy",) else -1) > 0
            and minute.contract == signal.contract and minute.source_id and minute.terms_id
            and (entry_day is None if opening else entry_day is not None and entry_day <= minute.day),
            "PAPER_ORDER_UNBOUND")
    require(all(t.utcoffset() is not None for t in
                (intent_at, ordered_at, expected_end, minute.bar_end, minute.confirmed_at))
            and signal.seen <= intent_at < ordered_at == minute.bar_end - timedelta(minutes=1)
            and expected_end == minute.bar_end <= minute.confirmed_at and signal.day <= minute.day,
            "PAPER_ORDER_CLOCK")
    return _priced_fill(minute, decision.delta, signal.source_id, fees, entry_day, execution_policy)


def _priced_fill(minute: ExecutionMinute, delta: int, signal_id: str | None,
                 fees: FeeSchedule, entry_day: date | None, execution_policy: str) -> dict | None:
    """Shared physical execution for a validated strategy order or a close-only roll."""
    require(all(positive(x) for x in (minute.open, minute.high, minute.low, minute.limit_up,
                                       minute.limit_down, minute.tick_size, minute.multiplier))
            and minute.limit_down <= minute.low <= minute.open <= minute.high <= minute.limit_up
            and positive(minute.volume, zero=True) and type(minute.session_open) is bool
            and type(minute.slippage_ticks) is int and minute.slippage_ticks >= 0,
            "PAPER_MINUTE_INVALID")
    require(execution_policy in (LEGACY, INDEPENDENT), "PAPER_EXECUTION_POLICY_INVALID")
    quote = minute
    if execution_policy == INDEPENDENT:
        require(not minute.open % minute.tick_size, "PAPER_OPEN_OFF_GRID")
        quote = replace(minute, slippage_ticks=0)
    # The JM helper names the buying leg OPEN and the selling leg CLOSE.
    price = execution_fill_price("OPEN" if delta > 0 else "CLOSE", quote)
    quantity = abs(delta)
    if price is None or not minute.low <= price <= minute.high or quantity > minute.volume:
        return None
    kind = "open" if entry_day is None else ("close_today" if entry_day == minute.day else "close")
    commission = fees.amount(kind, price, minute.multiplier) * quantity
    fill = dict(source=minute.source_id, signal=signal_id, contract=minute.contract,
                signed_quantity=delta, price=price, effect=kind, terms=minute.terms_id, fee=commission,
                fee_source=fees.source_id, fill_at=minute.bar_end, known_at=minute.confirmed_at)
    if execution_policy == INDEPENDENT:
        cost = slippage_cost(minute.slippage_ticks, minute.tick_size, minute.multiplier, quantity)
        fill.update(execution_policy=execution_policy, commission=commission,
                    execution_cost=cost, fee=commission + cost)
    return fill
