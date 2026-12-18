"""Serial, isolated HTDY paper account. Receives already verified facts, no market I/O.

No implied fills: the caller must provide the assigned physical minute and explicit
settlements. A missing exit blocks settlement rather than dropping the position.
"""
from dataclasses import asdict, dataclass, replace
from datetime import date, datetime, timedelta
from decimal import Decimal as D
import re

from guiyi_quant.paper import FeeSchedule
from . import CAPITAL, SECTOR, Decision, ExecutionMinute, Observation, decide, frequencies, local_fill
from . import _priced_fill, positive, product, require
from .execution import LEGACY, INDEPENDENT, can_submit, slippage_cost

ROLL_SOURCE = "htdy_roll_exit_v1:"
ROLL_EVIDENCE = re.compile(ROLL_SOURCE + "[a-f0-9]{64}")


@dataclass(frozen=True)
class Terms:
    contract: str
    day: date
    known: datetime
    source_id: str
    minimum: int
    maximum: int
    tick: D
    multiplier: D
    margin_rate: D
    limit_down: D
    limit_up: D
    fees: FeeSchedule

    def __post_init__(self):
        product(self.contract)
        require(type(self.day) is date and self.known.utcoffset() is not None and self.source_id
                and type(self.minimum) is type(self.maximum) is int and 0 < self.minimum <= self.maximum
                and all(positive(x) for x in (self.tick, self.multiplier, self.margin_rate,
                                             self.limit_down, self.limit_up))
                and self.limit_up > self.limit_down and self.margin_rate <= 1
                and isinstance(self.fees, FeeSchedule), "PAPER_TERMS_UNPROVEN")


@dataclass(frozen=True)
class Lot:
    contract: str
    entered: date
    signed: int
    basis: D
    multiplier: D
    mark: D
    rate: D


@dataclass(frozen=True)
class RollClose:
    """An administrative close with no strategy observation or opening leg."""
    contract: str
    successor: str
    delta: int
    target: int = 0
    role: str = "ROLL_CLOSE"
    policy: str = "htdy_roll_close_v1"


@dataclass(frozen=True)
class Pending:
    decision: Decision | RollClose
    terms: Terms
    created: datetime
    expected_end: datetime
    reservation: D


@dataclass(frozen=True)
class Account:
    group: str
    activated: datetime
    margin_limit: D
    slippage: int
    balance: D = CAPITAL
    positions: tuple[Lot, ...] = ()
    pending: tuple[Pending, ...] = ()
    # Every transition is immutable. A duplicate signal never silently creates a new order.
    watermarks: tuple[tuple[str, datetime], ...] = ()
    last_event: datetime | None = None
    open_day: date | None = None
    settled_day: date | None = None
    reverse: tuple[Observation, ...] = ()
    deferred: tuple[Observation, ...] = ()
    execution_policy: str = LEGACY

    def __post_init__(self):
        frequencies(self.group)
        require(self.execution_policy in (LEGACY, INDEPENDENT)
                and self.activated.utcoffset() is not None and positive(self.margin_limit)
                and self.margin_limit <= 1 and type(self.slippage) is int and 1 <= self.slippage <= 3,
                "PAPER_PROFILE_INVALID")

    def switch_execution(self, *, now: datetime, policy: str):
        """A one-way journal boundary, retaining the basis and charges of all old fills."""
        require(policy == INDEPENDENT and self.execution_policy == LEGACY
                and now.utcoffset() is not None and now >= (self.last_event or self.activated)
                and not (self.pending or self.reverse or self.deferred),
                "PAPER_EXECUTION_BOUNDARY_INVALID")
        return replace(self, execution_policy=policy, last_event=now), dict(
            previous=LEGACY, execution_policy=policy, at=now)

    @property
    def unrealized(self):
        return sum(((x.mark - x.basis) * x.signed * x.multiplier for x in self.positions), D(0))

    @property
    def equity(self):
        return self.balance + self.unrealized

    @property
    def margin(self):
        return sum((x.mark * abs(x.signed) * x.multiplier * x.rate for x in self.positions), D(0))

    @property
    def frozen(self):
        return sum((x.reservation for x in self.pending), D(0))

    @property
    def available(self):
        # Do not use unrealized profit for new reservations.
        return min(self.balance, self.equity) - self.margin - self.frozen

    def _clock(self, at, day):
        require(at.utcoffset() is not None and at >= (self.last_event or self.activated)
                and (self.open_day is None or self.open_day == day)
                and (self.settled_day is None or day > self.settled_day), "PAPER_CLOCK_OR_SETTLEMENT_GAP")

    def _position(self, contract):
        old = next((x for x in self.positions if product(x.contract) == product(contract)), None)
        require(old is None or old.contract == contract, "PAPER_OLD_CONTRACT_NEEDS_EXIT")
        return old

    def defer(self, signal: Observation, *, now: datetime):
        """Keep a last-session intent, without pretending to know the next day's terms.

        The host proves that no eligible candidate remains and that the eventual
        resumption day is the immediately following trading day.
        """
        self._clock(now, signal.day)
        p = product(signal.contract)
        watermarks = dict(self.watermarks)
        reverse = signal in self.reverse and signal.end == watermarks.get(p)
        require(signal.group == self.group and signal.directions
                and self.activated < signal.end <= signal.seen <= now
                and (reverse or signal.end > watermarks.get(p, self.activated)),
                "PAPER_DEFER_UNBOUND")
        require(not any(product(x.terms.contract) == p for x in self.pending)
                and not any(product(x.contract) == p for x in self.deferred),
                "PAPER_DEFER_OCCUPIED")
        lot = self._position(signal.contract)
        watermarks[p] = signal.end
        state = replace(self, watermarks=tuple(sorted(watermarks.items())),
                        reverse=tuple(s for s in self.reverse if product(s.contract) != p),
                        last_event=now, open_day=signal.day)
        target = lot.signed if lot else 0
        if lot and (lot.signed > 0) == (signal.directions == ("buy",)):
            return state, Decision(signal, "HOLD", target, 0, "NO_STACK")
        return replace(state, deferred=self.deferred + (signal,)), Decision(
            signal, "DEFER", target, 0, "NO_CANDIDATE_TODAY")

    def plan(self, signal: Observation, terms: Terms, *, now: datetime, expected_end: datetime):
        self._clock(now, terms.day)
        require(not terms.source_id.startswith(ROLL_SOURCE), "PAPER_ROLL_CLOSE_ONLY")
        c = signal.contract
        p = product(c)
        watermarks = dict(self.watermarks)
        reverse = signal in self.reverse and signal.end == watermarks.get(p)
        carried = signal in self.deferred and signal.end == watermarks.get(p)
        require(carried or all(product(s.contract) != p for s in self.deferred),
                "PAPER_DEFER_OCCUPIED")
        if carried or (reverse and signal.day != terms.day):
            require(self.settled_day == signal.day < terms.day, "PAPER_DEFER_SETTLEMENT_REQUIRED")
        else:
            require(terms.day == signal.day, "PAPER_SIGNAL_DUPLICATE_OR_UNBOUND")
        require(signal.group == self.group and terms.contract == c
                and terms.known <= now and expected_end.utcoffset() is not None
                and expected_end - timedelta(minutes=1) > now
                and (reverse or carried or signal.end > watermarks.get(p, self.activated)),
                "PAPER_SIGNAL_DUPLICATE_OR_UNBOUND")
        require(all(product(x.terms.contract) != p or x.terms.contract == c for x in self.pending),
                "PAPER_OLD_CONTRACT_ORDER_PENDING")
        old = self._position(c)
        require(not old or old.multiplier == terms.multiplier, "PAPER_TERMS_DRIFT")
        # Upper exchange limit bounds both long and short opening notional.
        amount = terms.limit_up * terms.multiplier * terms.minimum * terms.margin_rate
        fee = terms.fees.amount("open", terms.limit_up, terms.multiplier) * terms.minimum
        if self.execution_policy == INDEPENDENT:
            fee += slippage_cost(self.slippage, terms.tick, terms.multiplier, terms.minimum)
        decision = decide(signal, activation=self.activated, position=old.signed if old else 0,
                          pending=any(x.terms.contract == c for x in self.pending),
                          minimum=terms.minimum, maximum=terms.maximum, equity=self.equity,
                          available=max(D(0), self.available), margin=self.margin, reserved=self.frozen,
                          opening_margin=amount, opening_fee=fee, margin_limit=self.margin_limit, as_of=now)
        pending = self.pending
        if self.group == "B_SECTOR" and decision.role == "SIGNAL_OPEN":
            occupied = [x.contract for x in self.positions] + [x.terms.contract for x in pending]
            if any(SECTOR[product(contract)] == SECTOR[p] for contract in occupied):
                decision = Decision(signal, "REJECT", 0, 0, "SECTOR_ALREADY_RESERVED")
        if decision.delta:
            require(abs(decision.delta) <= terms.maximum, "PAPER_ORDER_SIZE")
            reserve = amount + fee if decision.role == "SIGNAL_OPEN" else D(0)
            pending += (Pending(decision, terms, now, expected_end, reserve),)
        watermarks[p] = signal.end
        return replace(self, pending=pending, watermarks=tuple(sorted(watermarks.items())),
                       reverse=tuple(s for s in self.reverse if product(s.contract) != p),
                       deferred=tuple(s for s in self.deferred if s != signal),
                       last_event=now, open_day=terms.day), decision

    def roll_close(self, *, terms: Terms, successor: str, now: datetime, expected_end: datetime):
        """Reserve only the exact carried lot. The host proves the successor and session."""
        self._clock(now, terms.day)
        contract = terms.contract
        p = product(contract)
        lot = self._position(contract)
        require(lot and self.settled_day and lot.entered <= self.settled_day < terms.day
                and product(successor) == p and successor != contract
                and terms.multiplier == lot.multiplier and 0 < abs(lot.signed) <= terms.maximum
                and ROLL_EVIDENCE.fullmatch(terms.source_id), "PAPER_ROLL_UNBOUND")
        require(terms.known <= now and expected_end.utcoffset() is not None
                and expected_end.second == expected_end.microsecond == 0
                and expected_end - timedelta(minutes=1) > now, "PAPER_ORDER_CLOCK")
        require(not any(product(x.terms.contract) == p for x in self.pending)
                and not any(product(x.contract) == p for x in (*self.reverse, *self.deferred)),
                "PAPER_ROLL_OCCUPIED")
        decision = RollClose(contract, successor, -lot.signed)
        intent = Pending(decision, terms, now, expected_end, D(0))
        return replace(self, pending=self.pending + (intent,), last_event=now, open_day=terms.day), decision

    def expire(self, *, contract: str, day: date, now: datetime,
               expected_end: datetime | None = None, source_id: str | None = None):
        """Record a missed candidate or invalidated intent without a fill or a new signal."""
        self._clock(now, day)
        product(contract)
        require((expected_end is None) != (source_id is None), "PAPER_EXPIRY_UNBOUND")
        if expected_end is not None:
            require(expected_end.utcoffset() is not None and expected_end <= now, "PAPER_EXPIRY_EARLY")
            match = [x for x in self.pending if x.terms.contract == contract and x.terms.day == day
                     and x.expected_end == expected_end]
            require(len(match) == 1, "PAPER_EXPIRY_UNBOUND")
            kind, item = "pending", match[0]
        else:
            matches = [(key, x) for key in ("deferred", "reverse") for x in getattr(self, key)
                       if x.contract == contract and x.source_id == source_id and x.day <= day]
            require(len(matches) == 1, "PAPER_EXPIRY_UNBOUND")
            kind, item = matches[0]
        remaining = tuple(x for x in getattr(self, kind) if x != item)
        state = replace(self, **{kind: remaining}, last_event=now, open_day=day)
        return state, dict(role="EXPIRE", contract=contract, kind=kind, expected_end=expected_end,
                           source_id=source_id, policy="htdy_expire_unfilled_v1")

    def execute(self, bar: ExecutionMinute, *, retry_end: datetime | None = None, now: datetime | None = None):
        received = bar.confirmed_at if now is None else now
        self._clock(received, bar.day)
        require(bar.confirmed_at.utcoffset() is not None and received >= bar.confirmed_at,
                "PAPER_RECEIPT_BEFORE_CONFIRMATION")
        match = next((x for x in self.pending if x.terms.contract == bar.contract), None)
        require(match is not None, "PAPER_ORDER_MISSING")
        terms = match.terms
        require(bar.terms_id == terms.source_id and terms.day == bar.day and terms.tick == bar.tick_size
                and terms.multiplier == bar.multiplier and self.slippage == bar.slippage_ticks
                and terms.limit_down == bar.limit_down and terms.limit_up == bar.limit_up,
                "PAPER_TERMS_DRIFT")
        old = self._position(bar.contract)
        rolling = isinstance(match.decision, RollClose)
        if rolling:
            require(old and old.signed == -match.decision.delta and old.entered < bar.day
                    and ROLL_EVIDENCE.fullmatch(bar.source_id), "PAPER_ROLL_UNBOUND")
            require(match.created < match.expected_end - timedelta(minutes=1)
                    and match.expected_end == bar.bar_end <= bar.confirmed_at
                    and received - bar.bar_end <= timedelta(seconds=30), "PAPER_ORDER_CLOCK")
            fill = _priced_fill(bar, match.decision.delta, None, terms.fees, old.entered, self.execution_policy)
            if fill:
                fill.update(role=match.decision.role, policy=match.decision.policy,
                            successor=match.decision.successor)
        else:
            fill = local_fill(match.decision, bar, intent_at=match.created,
                              ordered_at=match.expected_end - timedelta(minutes=1),
                              expected_end=match.expected_end, fees=terms.fees,
                              entry_day=old.entered if old else None, execution_policy=self.execution_policy)
        other = tuple(x for x in self.pending if x != match)
        settled = replace(self, pending=other, last_event=received)
        if fill is None:
            if old and (not rolling or retry_end is not None):
                require(retry_end is not None and retry_end.utcoffset() is not None
                        and (not rolling or retry_end.second == retry_end.microsecond == 0)
                        and can_submit(retry_end - timedelta(minutes=1), received),
                        "PAPER_EXIT_REQUIRES_NEXT_CANDIDATE")
                retry = replace(match, created=received, expected_end=retry_end)
                return replace(settled, pending=other + (retry,)), None
            return settled, None
        balance = self.balance - fill["fee"]
        if old:
            if not rolling:
                signal = match.decision.observation
                if dict(self.watermarks)[product(bar.contract)] == signal.end:
                    settled = replace(settled, reverse=self.reverse + (signal,))
            balance += old.signed * old.multiplier * (fill["price"] - old.basis)
            lots = tuple(x for x in self.positions if x != old)
        else:
            lots = self.positions + (Lot(bar.contract, bar.day, fill["signed_quantity"], fill["price"],
                                         terms.multiplier, fill["price"], terms.margin_rate),)
        return replace(settled, positions=lots, balance=balance), fill

    def mark(self, *, day: date, at: datetime, marks: dict[str, tuple[D, D]], source_id: str,
             settlement: bool):
        """One complete account mark. The caller verifies session and settlement provenance."""
        self._clock(at, day)
        require(not settlement or (not self.reverse and all(s.day == day for s in self.deferred)),
                "PAPER_INTENT_UNRESOLVED")
        require(source_id and type(settlement) is bool and (not settlement or not self.pending)
                and set(marks) == {x.contract for x in self.positions}, "PAPER_MARK_INCOMPLETE")
        lots, change = [], D(0)
        for lot in self.positions:
            price, rate = marks[lot.contract]
            require(positive(price) and positive(rate) and rate <= 1, "PAPER_MARK_INVALID")
            change += (price - lot.basis) * lot.signed * lot.multiplier
            lots.append(replace(lot, mark=price, rate=rate, basis=price if settlement else lot.basis))
        state = replace(self, positions=tuple(lots), balance=self.balance + (change if settlement else D(0)),
                        last_event=at, settled_day=day if settlement else self.settled_day,
                        open_day=None if settlement else day, reverse=() if settlement else self.reverse)
        return state, dict(source_id=source_id, day=day, at=at, settlement=settlement,
                           equity=state.equity, margin=state.margin, available=state.available,
                           positions=tuple(asdict(x) for x in state.positions))
