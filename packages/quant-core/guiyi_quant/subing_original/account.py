"""Offline multi-lot execution for independently identified Original decisions."""
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Literal

from ..subing_inputs import ExecutionBar
from ..subing_one_lot.portfolio import required_margin
from .exits import ExitObligation

D = Decimal
ZERO = D(0)
EXECUTION_VERSION = "subing_original_completed_close_research_v3"


@dataclass(frozen=True)
class ResearchPolicy:
    products: tuple[str, ...]
    initial_cash: Decimal = D("1000000")
    trade_risk_limit: Decimal = D("5000")
    day_loss_limit: Decimal = D("20000")
    margin_fraction: Decimal = D(".70")
    fee_factor: Decimal = D(1)
    slippage_ticks: int = 1

    def __post_init__(self):
        if (not self.products or len(set(self.products)) != len(self.products)
                or any(not p or p != p.lower() for p in self.products)
                or any(type(v) is not Decimal or not v.is_finite() or v <= 0 for v in (
                    self.initial_cash, self.trade_risk_limit, self.day_loss_limit,
                    self.margin_fraction, self.fee_factor,
                )) or self.margin_fraction > 1 or type(self.slippage_ticks) is not int
                or self.slippage_ticks < 1):
            raise ValueError("ORIGINAL_RESEARCH_POLICY_INVALID")


@dataclass(frozen=True)
class ExecutionMinute:
    execution: ExecutionBar
    received_at: datetime
    facts_known_at: datetime
    active_rank1: bool
    minimum_order: int | None
    maximum_order: int | None

    def __post_init__(self):
        b, f = self.execution.bar, self.execution.facts
        if (self.received_at.utcoffset() is None or self.facts_known_at.utcoffset() is None
                or self.received_at < max(b.confirmed_at, self.facts_known_at)
                or not b.observation_eligible or b.session_open_at is None or b.session_close_at is None
                or b.bar_end - timedelta(minutes=1) < b.session_open_at
                or b.volume != b.volume.to_integral_value()):
            raise ValueError("ORIGINAL_EXECUTION_MINUTE_UNPROVEN")
        if any(x % f.tick_size or not f.limit_down <= x <= f.limit_up
               for x in (b.open, b.high, b.low, b.close)):
            raise ValueError("ORIGINAL_EXECUTION_PRICE_CONFLICT")
        if (any(x is not None and (type(x) is not int or x < 1)
                for x in (self.minimum_order, self.maximum_order))
                or self.minimum_order is not None and self.maximum_order is not None
                and self.maximum_order < self.minimum_order):
            raise ValueError("ORIGINAL_EXECUTION_ORDER_BOUNDS")


@dataclass(frozen=True)
class OpenRequest:
    decision_id: str
    product: str
    contract: str
    side: Literal["LONG", "SHORT"]
    quantity: int
    confirmed_at: datetime
    risk_stop: Decimal
    evidence_id: str
    protective_stop: bool = False

    def __post_init__(self):
        if (not all((self.decision_id, self.product, self.contract, self.evidence_id))
                or self.side not in ("LONG", "SHORT") or self.confirmed_at.utcoffset() is None
                or type(self.quantity) is not int or self.quantity < 1
                or type(self.risk_stop) is not Decimal or not self.risk_stop.is_finite()
                or self.risk_stop <= 0 or type(self.protective_stop) is not bool):
            raise ValueError("ORIGINAL_OPEN_REQUEST_INVALID")


@dataclass(frozen=True)
class SubmitOpenings:
    confirmed_at: datetime
    requests: tuple[OpenRequest, ...]


@dataclass(frozen=True)
class SubmitExit:
    obligation: ExitObligation


@dataclass(frozen=True)
class MinuteBatch:
    rows: tuple[ExecutionMinute, ...]


@dataclass(frozen=True)
class Fill:
    fill_id: str
    decision_id: str
    contract: str
    side: str
    action: str
    quantity: int
    price: Decimal
    fee: Decimal
    fee_kind: str
    gross: Decimal
    bar_end: datetime
    fill_at: datetime
    trading_day: date
    bar_source: str
    execution_source: str
    fee_source: str


@dataclass(frozen=True)
class OrderEvent:
    decision_id: str
    contract: str
    at: datetime
    status: str
    reason: str


@dataclass(frozen=True)
class Lot:
    quantity: int
    price: Decimal
    trading_day: date


@dataclass
class Position:
    position_id: str
    product: str
    contract: str
    side: str
    lots: list[Lot]
    protective_stop: Decimal | None = None

    @property
    def quantity(self):
        return sum(lot.quantity for lot in self.lots)


def _known_bounds(row, quantity):
    if row.minimum_order is None or row.maximum_order is None:
        return "ORDER_BOUNDS_UNPROVEN"
    if quantity < row.minimum_order or quantity > row.maximum_order:
        return "ORDER_VOLUME_OUT_OF_BOUNDS"
    return None


def _direction(side):
    return 1 if side == "LONG" else -1


def _quote(row, side, opening, ticks):
    b, f = row.execution.bar, row.execution.facts
    buy = (side == "LONG") == opening
    price = b.close + (1 if buy else -1) * ticks * f.tick_size
    if b.volume == 0:
        return price, "ZERO_VOLUME"
    if (buy and b.low == f.limit_up) or (not buy and b.high == f.limit_down):
        return price, "LOCKED_LIMIT"
    if not f.limit_down <= price <= f.limit_up:
        return price, "EXCHANGE_LIMIT"
    if not b.low <= price <= b.high:
        return price, "SLIPPAGE_OUTSIDE_BAR"
    return price, None


@dataclass
class OriginalAccount:
    run_id: str
    policy: ResearchPolicy
    cash: Decimal = field(init=False)
    day: date | None = field(init=False, default=None)
    day_start: Decimal = field(init=False)
    day_halted: bool = field(init=False, default=False)
    last_at: datetime | None = field(init=False, default=None)
    last_received_at: datetime | None = field(init=False, default=None)
    last_command_at: datetime | None = field(init=False, default=None)
    positions: dict[str, Position] = field(init=False, default_factory=dict)
    pending_opens: dict[str, OpenRequest] = field(init=False, default_factory=dict)
    pending_exits: dict[str, ExitObligation] = field(init=False, default_factory=dict)
    working_exit_days: dict[str, date] = field(init=False, default_factory=dict)
    marks: dict[str, ExecutionMinute] = field(init=False, default_factory=dict)
    rank1: dict[str, str] = field(init=False, default_factory=dict)
    unproven_marks: set[str] = field(init=False, default_factory=set)
    order_events: list[OrderEvent] = field(init=False, default_factory=list)
    fills: list[Fill] = field(init=False, default_factory=list)
    daily: dict[date, dict] = field(init=False, default_factory=dict)
    _seen: dict[str, OpenRequest | ExitObligation] = field(init=False, default_factory=dict)
    _tape: list[SubmitOpenings | SubmitExit | MinuteBatch] = field(init=False, default_factory=list)

    def __post_init__(self):
        if not self.run_id:
            raise ValueError("ORIGINAL_RUN_ID_REQUIRED")
        self.cash = self.day_start = self.policy.initial_cash

    @property
    def tape(self):
        return tuple(self._tape)

    def equity(self):
        return self.cash + sum((
            (self.marks[c].execution.bar.close - lot.price) * _direction(p.side)
            * self.marks[c].execution.facts.multiplier * lot.quantity
            for c, p in self.positions.items() for lot in p.lots
        ), ZERO)

    def margin(self):
        return sum((p.quantity * required_margin(self.marks[c].execution.bar.close,
                    self.marks[c].execution.facts, p.side) for c, p in self.positions.items()), ZERO)

    def apply(self, command: SubmitOpenings | SubmitExit | MinuteBatch):
        if isinstance(command, SubmitOpenings):
            self._submit_openings(command)
        elif isinstance(command, SubmitExit):
            self._submit_exit(command.obligation)
        elif isinstance(command, MinuteBatch):
            self._minute_batch(command.rows)
        else:
            raise ValueError("ORIGINAL_UNKNOWN_COMMAND")
        self._tape.append(command)

    def _new_id(self, identity, command):
        if identity in self._seen:
            if command != self._seen[identity]:
                raise ValueError("ORIGINAL_ORDER_IDENTITY_CONFLICT")
            return False
        self._seen[identity] = command
        return True

    def _event(self, decision, contract, at, status, reason):
        self.order_events.append(OrderEvent(decision, contract, at, status, reason))

    def _submit_openings(self, command):
        at, requests = command.confirmed_at, command.requests
        if (at.utcoffset() is None or self.last_received_at is None
                or any(r.product not in self.policy.products or r.confirmed_at != at for r in requests)):
            raise ValueError("ORIGINAL_OPEN_SUBMISSION_TIME_OR_PRODUCT")
        checks = {}
        for request in requests:
            prior = self._seen.get(request.decision_id, checks.get(request.decision_id))
            if prior is not None and prior != request:
                raise ValueError("ORIGINAL_ORDER_IDENTITY_CONFLICT")
            checks[request.decision_id] = request
        has_new = any(k not in self._seen for k in checks)
        if has_new and self.last_command_at is not None and at < self.last_command_at:
            raise ValueError("ORIGINAL_COMMAND_TIME_REGRESSION")
        for request in sorted(requests, key=lambda r: (self.policy.products.index(r.product), r.decision_id)):
            if not self._new_id(request.decision_id, request):
                continue
            if (self.rank1.get(request.product) != request.contract or self.day_halted or self.unproven_marks
                    or any(p.product == request.product for p in self.positions.values())
                    or any(p.product == request.product for p in self.pending_opens.values())):
                self._event(request.decision_id, request.contract, at, "REJECTED", "OPEN_CONTEXT_BLOCKED")
            else:
                self.pending_opens[request.contract] = request
                self._event(request.decision_id, request.contract, at, "PENDING", "AFTER_CONFIRMATION_ONLY")
        if has_new:
            self.last_command_at = at

    def _submit_exit(self, obligation):
        p = self.positions.get(obligation.contract)
        if obligation.intent_id in self._seen:
            self._new_id(obligation.intent_id, obligation)
            return
        if (p is None or p.position_id != obligation.position_id or self.last_received_at is None
                or obligation.confirmed_at.utcoffset() is None
                or not 1 <= obligation.remaining == obligation.quantity <= p.quantity
                or obligation.action not in ("REDUCE", "CLEAR")
                or obligation.action == "CLEAR" and obligation.quantity != p.quantity):
            raise ValueError("ORIGINAL_EXIT_SUBMISSION_CONFLICT")
        if self.last_command_at is not None and obligation.confirmed_at < self.last_command_at:
            raise ValueError("ORIGINAL_COMMAND_TIME_REGRESSION")
        self._new_id(obligation.intent_id, obligation)
        self.last_command_at = obligation.confirmed_at
        existing = self.pending_exits.get(obligation.contract)
        if existing and (existing.action == "CLEAR" or obligation.action == "REDUCE"):
            self._event(obligation.intent_id, obligation.contract, obligation.confirmed_at,
                        "IGNORED", "EXIT_OBLIGATION_ALREADY_PENDING")
            return
        if existing:
            self._event(existing.intent_id, obligation.contract, obligation.confirmed_at,
                        "SUPERSEDED", "REPLACED_BY_FULL_CLEAR")
            self.working_exit_days.pop(existing.intent_id, None)
        self.pending_exits[obligation.contract] = obligation
        self._event(obligation.intent_id, obligation.contract, obligation.confirmed_at,
                    "PENDING", "EXIT_OBLIGATION_RETAINED")

    def _minute_batch(self, rows):
        if not rows:
            raise ValueError("ORIGINAL_EMPTY_EXECUTION_BATCH")
        first = rows[0]
        at = first.execution.bar.bar_end
        day = first.execution.bar.trading_day
        received = max(r.received_at for r in rows)
        contracts = set()
        active_products = set()
        for row in rows:
            b = row.execution.bar
            prior = self.marks.get(b.physical_contract)
            if (b.bar_end != at or b.trading_day != day or b.product not in self.policy.products
                    or b.physical_contract in contracts or (row.active_rank1 and b.product in active_products)
                    or prior and (b.product != prior.execution.bar.product
                                  or row.execution.facts.multiplier != prior.execution.facts.multiplier
                                  or b.session_open_at == prior.execution.bar.session_open_at
                                  and b.bar_end - prior.execution.bar.bar_end != timedelta(minutes=1))):
                raise ValueError("ORIGINAL_EXECUTION_BATCH_IDENTITY_OR_GAP")
            contracts.add(b.physical_contract)
            if row.active_rank1:
                active_products.add(b.product)
        if (self.last_at is not None and at <= self.last_at or self.day is not None and day < self.day
                or self.last_command_at is not None and any(r.received_at < self.last_command_at for r in rows)):
            raise ValueError("ORIGINAL_EXECUTION_BATCH_REGRESSION")
        if day != self.day:
            self.day_start, self.day, self.day_halted = self.equity(), day, False
        for row in rows:
            b = row.execution.bar
            self.marks[b.physical_contract] = row
            if row.active_rank1:
                old = self.rank1.get(b.product)
                if old and old != b.physical_contract:
                    if old in self.positions:
                        self._event(self.positions[old].position_id, old, received, "WAITING",
                                    "ROLLOVER_OLD_PHYSICAL_POSITION")
                        if old not in contracts:
                            self.unproven_marks.add(old)
                    old_order = self.pending_opens.pop(old, None)
                    if old_order is not None:
                        self._event(old_order.decision_id, old, received, "CANCELLED", "NO_LONGER_RANK1")
                self.rank1[b.product] = b.physical_contract
        # A new-leg mark never replaces the old physical leg. On subsequent batches its
        # value remains unproven if only the new leg is still arriving.
        for c, position in self.positions.items():
            if self.rank1.get(position.product) != c and position.product in active_products and c not in contracts:
                self.unproven_marks.add(c)
            elif c in contracts:
                self.unproven_marks.discard(c)
        ordered = sorted(rows, key=lambda r: self.policy.products.index(r.execution.bar.product))
        self._check_day_loss(received)
        for row in ordered:
            c = row.execution.bar.physical_contract
            p = self.positions.get(c)
            if (p is not None and p.protective_stop is not None
                    and _direction(p.side) * (row.execution.bar.close - p.protective_stop) <= 0):
                self._protect(p, received, "RESEARCH_EXPLICIT_PRICE_STOP")
        for row in ordered:
            self._try_close(row, received)
        for row in ordered:
            self._try_open(row, received)
        self.last_at, self.last_received_at, self.last_command_at = at, received, received
        self._check_day_loss(received)
        self.daily[day] = dict(at=at, **self.valuation())

    def valuation(self):
        return dict(cash=self.cash, equity=None if self.unproven_marks else self.equity(),
                    margin=None if self.unproven_marks else self.margin(),
                    valuation_unproven=tuple(sorted(self.unproven_marks)), day_halted=self.day_halted)

    def _check_day_loss(self, at):
        if self.unproven_marks or self.day_halted or self.equity() - self.day_start > -self.policy.day_loss_limit:
            return
        self.day_halted = True
        for c, request in self.pending_opens.items():
            self._event(request.decision_id, c, at, "CANCELLED", "RESEARCH_DAY_LOSS_LIMIT")
        self.pending_opens.clear()
        for position in self.positions.values():
            self._protect(position, at, "RESEARCH_DAY_LOSS_LIMIT")

    def _protect(self, position, at, reason):
        c = position.contract
        existing = self.pending_exits.get(c)
        if existing is not None and existing.action == "CLEAR":
            return
        if existing is not None:
            self._event(existing.intent_id, c, at, "SUPERSEDED", reason)
            self.working_exit_days.pop(existing.intent_id, None)
        intent = ExitObligation(f"{position.position_id}:{reason}:{at.isoformat()}", position.position_id,
                                c, "CLEAR", position.quantity, position.quantity, at,
                                (reason,), (EXECUTION_VERSION,))
        self.pending_exits[c] = intent
        self._event(intent.intent_id, c, at, "PENDING", reason)

    @staticmethod
    def _eligible(row, confirmed_at):
        return row.execution.bar.bar_end > max(confirmed_at, row.facts_known_at)

    def _append_fill(self, decision, row, received, side, action, quantity, price, fee_kind, gross):
        b, f = row.execution.bar, row.execution.facts
        fee = f.fees.amount(fee_kind, price, f.multiplier) * self.policy.fee_factor * quantity
        self.cash += gross - fee
        self.fills.append(Fill(f"{self.run_id}:fill:{len(self.fills) + 1}", decision, b.physical_contract,
                               side, action, quantity, price, fee, fee_kind, gross, b.bar_end,
                               received, b.trading_day, b.source_identity, f.source_id, f.fees.source_id))

    def _try_open(self, row, received):
        b, f = row.execution.bar, row.execution.facts
        request = self.pending_opens.get(b.physical_contract)
        if request is None or not self._eligible(row, request.confirmed_at):
            return
        price, reason = _quote(row, request.side, True, self.policy.slippage_ticks)
        gap = _direction(request.side) * (price - request.risk_stop)
        cost = (f.fees.amount("open", price, f.multiplier) * self.policy.fee_factor
                + f.tick_size * self.policy.slippage_ticks * f.multiplier) * request.quantity
        projected = self.equity() - cost
        if self.unproven_marks or self.day_halted or self.rank1.get(b.product) != request.contract:
            reason = "OPEN_CONTEXT_BLOCKED"
        elif projected - self.day_start <= -self.policy.day_loss_limit:
            reason = "RESEARCH_OPEN_COST_EXCEEDS_DAY_LIMIT"
        elif gap <= 0 or gap * f.multiplier * request.quantity + cost > self.policy.trade_risk_limit:
            reason = "RESEARCH_PLANNED_RISK_LIMIT"
        elif self.margin() + request.quantity * required_margin(price, f, request.side) > projected * self.policy.margin_fraction:
            reason = "SHARED_MARGIN_LIMIT"
        reason = reason or _known_bounds(row, request.quantity)
        if reason is None and b.volume < request.quantity:
            reason = "INSUFFICIENT_VOLUME_FOR_OPEN"
        del self.pending_opens[request.contract]
        if reason:
            self._event(request.decision_id, request.contract, received, "REJECTED", reason)
            return
        self._append_fill(request.decision_id, row, received, request.side, "OPEN",
                          request.quantity, price, "open", ZERO)
        self.positions[request.contract] = Position(request.decision_id, b.product, request.contract,
                                                   request.side, [Lot(request.quantity, price, b.trading_day)],
                                                   request.risk_stop if request.protective_stop else None)
        self._event(request.decision_id, request.contract, received, "FILLED", "OPEN")

    def _try_close(self, row, received):
        b, f = row.execution.bar, row.execution.facts
        contract = b.physical_contract
        obligation = self.pending_exits.get(contract)
        if obligation is None or not self._eligible(row, obligation.confirmed_at):
            return
        position = self.positions[contract]
        price, reason = _quote(row, position.side, False, self.policy.slippage_ticks)
        # An admitted remainder belongs to the same working research order during
        # this trading day. A new day must prove that its replacement order is legal.
        if self.working_exit_days.get(obligation.intent_id) != b.trading_day:
            reason = reason or _known_bounds(row, obligation.remaining)
        if reason:
            self._event(obligation.intent_id, contract, received, "UNFILLED", reason)
            return
        remaining_fill = min(int(b.volume), obligation.remaining)
        filled = remaining_fill
        while remaining_fill:
            lot = position.lots[0]
            quantity = min(lot.quantity, remaining_fill)
            fee_kind = "close_today" if lot.trading_day == b.trading_day else "close"
            gross = _direction(position.side) * (price - lot.price) * f.multiplier * quantity
            self._append_fill(obligation.intent_id, row, received, position.side, obligation.action,
                              quantity, price, fee_kind, gross)
            if quantity == lot.quantity:
                position.lots.pop(0)
            else:
                position.lots[0] = replace(lot, quantity=lot.quantity - quantity)
            remaining_fill -= quantity
        left = obligation.remaining - filled
        if left:
            self.pending_exits[contract] = replace(obligation, remaining=left)
            self.working_exit_days[obligation.intent_id] = b.trading_day
        else:
            del self.pending_exits[contract]
            self.working_exit_days.pop(obligation.intent_id, None)
        if position.quantity == 0:
            del self.positions[contract]
            self.unproven_marks.discard(contract)
        self._event(obligation.intent_id, contract, received, "PARTIAL" if left else "FILLED",
                    "EXIT_OBLIGATION_RETAINED" if left else obligation.action)


def replay_account(run_id: str, policy: ResearchPolicy, tape) -> OriginalAccount:
    account = OriginalAccount(run_id, policy)
    for command in tape:
        account.apply(command)
    if account.cash != policy.initial_cash + sum((f.gross - f.fee for f in account.fills), ZERO):
        raise ValueError("ORIGINAL_ACCOUNT_CASH_RECONCILIATION")
    return account
