"""P7 execution on the offline ranked account and its immutable minute journal."""

from dataclasses import dataclass, replace
from datetime import timedelta
from decimal import Decimal

from . import subing_original_risk22 as rules
from .subing_one_lot.portfolio import required_margin
from .subing_original.account import Lot, Position, _direction, _known_bounds, _quote
from .subing_original_discipline import SessionProof
from .subing_original_ranked_account import RankedAccount, VERSION as RANKED_VERSION
from .subing_original_risk17 import ClosedRound


VERSION = RANKED_VERSION + '_p7_floating_discipline_v1'
DAILY = 'P7_DAY_START_EQUITY_FLOATING_LOSS_CLEAR'
STREAK = 'P7_PRODUCT_NET_LOSS_STREAK'


@dataclass(frozen=True)
class ReviewOpportunity:
    evidence: rules.Opportunity


@dataclass(frozen=True)
class InstrumentDay:
    contract: str
    sessions: tuple[SessionProof, ...]


@dataclass
class Account(RankedAccount):
    """Keep legacy execution terms; replace the legacy account daily-loss rule."""

    calendar: tuple[InstrumentDay, ...] = ()

    def __post_init__(self):
        super().__post_init__()
        self.risk = rules.State(self.run_id, VERSION)
        self._day_start_day = None
        self.day_start_known_at = None
        self.clear_pending = False
        self.day_loss_triggers = []
        self.largest_floating_loss = Decimal(0)
        self.daily_floating_losses = {}
        self.closed_rounds = []
        self.round_legs = {}
        self.reviews = {}
        self._submission_gate = None
        self._windows = {}
        for item in self.calendar:
            if not item.sessions or not rules._product(item.contract):
                raise ValueError('P7_MARKET_CALENDAR_IDENTITY')
            key = item.contract, item.sessions[0].trading_day
            if (key in self._windows or any(s.trading_day != key[1] or not rules.capital._aware(s.start)
                    or not rules.capital._aware(s.end) or not s.start < s.end
                    or not rules.capital._visible(s.known_at, s.source_identity, s.start) for s in item.sessions)
                    or any(a.end > b.start for a, b in zip(item.sessions, item.sessions[1:]))):
                raise ValueError('P7_MARKET_CALENDAR_IDENTITY')
            self._windows[key] = item.sessions

    def _active_session(self, bar):
        windows = self._windows.get((bar.physical_contract, bar.trading_day))
        if windows is None:
            return None
        found = next((s for s in windows if s.start < bar.bar_end <= s.end), None)
        if (found is None or found.start != bar.session_open_at
                or bar.session_close_at not in (found.end, windows[-1].end)):
            raise ValueError('P7_MARKET_CALENDAR_MINUTE')
        return found

    def apply(self, command):
        if isinstance(command, ReviewOpportunity):
            self._review(command.evidence)
            self._tape.append(command)
        else:
            super().apply(command)

    def _minute_batch(self, rows):
        self._missing_current = set()
        if rows:
            at, day = rows[0].execution.bar.bar_end, rows[0].execution.bar.trading_day
            actual = {r.execution.bar.physical_contract for r in rows}
            for row in rows:
                self._active_session(row.execution.bar)
            for key in self.positions.keys() - actual:
                windows = self._windows.get((key, day))
                # Only an authoritative schedule can establish that an absent
                # held leg had no executable bar at this portfolio clock.
                if windows is None or any(s.start < at <= s.end for s in windows):
                    self._missing_current.add(key)
        self._can_bind_day_start = not self.unproven_marks and (
            not rows or day == self.day or self._previous_close_proven())
        try:
            super()._minute_batch(rows)
        finally:
            self._can_bind_day_start = False
            self._missing_current = set()
        self.risk = replace(self.risk, last=self._frame(self.last_received_at))

    def _previous_close_proven(self):
        for key in self.positions:
            windows = self._windows.get((key, self.day))
            mark = self.marks.get(key)
            if not windows or mark is None:
                return False
            bar = mark.execution.bar
            if (bar.trading_day, bar.bar_end) != (self.day, windows[-1].end):
                return False
        return True

    def _frame(self, at, rounds=()):
        equity = None if self.unproven_marks else self.equity()
        start = self.day_start_known_at
        limit = (rules.DayStartEquity(self.run_id, self.day, self.day_start, start, VERSION)
                 if start is not None and self.day_start > 0 else None)
        return rules.Frame(self.run_id, VERSION, at, self.day,
                           tuple(sorted((key, p.side, p.quantity) for key, p in self.positions.items())),
                           tuple((v.decision_id, k) for k, v in self.pending_opens.items()),
                           tuple(sorted((v.intent_id, k) for k, v in self.pending_exits.items())),
                           equity - self.cash if equity is not None else None, self.day_start, equity,
                           limit, tuple(rounds), True)

    def _check_day_loss(self, at):
        if self._day_start_day != self.day:
            self._day_start_day = self.day
            self.day_start_known_at = at if self._can_bind_day_start else None
        self.unproven_marks.update(self._missing_current)
        if not self.positions and not self.pending_opens and not self.pending_exits:
            self.clear_pending = False
        frame = self._frame(at)
        basis, floating, threshold = rules._day_policy(self.risk, frame)
        self.risk = replace(self.risk, day_basis=basis)
        if floating is not None:
            self.largest_floating_loss = max(self.largest_floating_loss, floating)
            self.daily_floating_losses[self.day] = max(self.daily_floating_losses.get(self.day, Decimal(0)), floating)
        if self.day_halted or floating is None or floating < threshold:
            return
        self.day_halted = True
        self.clear_pending = bool(self.positions or self.pending_opens or self.pending_exits)
        self.day_loss_triggers.append((self.day, at, self.day_start, floating))
        for key, order in tuple(self.pending_opens.items()):
            self._event(order.decision_id, key, at, 'CANCELLED', DAILY)
            del self.pending_opens[key]
        for _, position in sorted(self.positions.items()):
            self._protect(position, at, DAILY)

    def _gate(self, product):
        if self.day_halted or self.clear_pending:
            return DAILY
        if self.day_start_known_at is None or self.day_start <= 0 or self.unproven_marks:
            return 'P7_DAY_START_OR_MARK_UNPROVEN'
        if product in dict(self.risk.halted_products):
            return STREAK
        return None

    def _submit_openings(self, command):
        if len(command.requests) != 1:
            return super()._submit_openings(command)
        original = self.day_halted
        self._submission_gate = self._gate(command.requests[0].product)
        try:
            self.day_halted = original or self._submission_gate is not None
            super()._submit_openings(command)
        finally:
            self.day_halted = original
            self._submission_gate = None

    def _event(self, decision, contract, at, status, reason):
        super()._event(decision, contract, at, status, self._submission_gate
                       if self._submission_gate and reason == 'OPEN_CONTEXT_BLOCKED' else reason)

    def _try_open(self, row, received):
        # As in RankedAccount, admitted requests execute in their journal order.
        current, self._current_rows = self._current_rows, None
        if current is None:
            return
        # The parent has settled this clock's exits. A removed profitable leg
        # may expose a floating loss before the first pending open can fill.
        self._check_day_loss(received)
        for key in tuple(self.pending_opens):
            if key in current and key in self.pending_opens:
                self._fill_open(current[key], received)

    def _within_trade_budget(self, request, exposure):
        return exposure <= self.policy.trade_risk_limit

    def _fill_open(self, row, received):
        b, f = row.execution.bar, row.execution.facts
        request = self.pending_opens[b.physical_contract]
        if not self._eligible(row, request.confirmed_at):
            return
        price, reason = _quote(row, request.side, True, self.policy.slippage_ticks)
        gap = _direction(request.side) * (price - request.risk_stop)
        cost = (f.fees.amount('open', price, f.multiplier) * self.policy.fee_factor
                + f.tick_size * self.policy.slippage_ticks * f.multiplier) * request.quantity
        projected = self.equity() - cost
        reason = self._gate(b.product) or reason
        if reason is None and self.rank1.get(b.product) != request.contract:
            reason = 'OPEN_CONTEXT_BLOCKED'
        if reason is None and (gap <= 0 or not self._within_trade_budget(
                request, gap * f.multiplier * request.quantity + cost)):
            reason = 'RESEARCH_PLANNED_RISK_LIMIT'
        if (reason is None and self.margin() + request.quantity * required_margin(price, f, request.side)
                > projected * self.policy.margin_fraction):
            reason = 'SHARED_MARGIN_LIMIT'
        reason = reason or _known_bounds(row, request.quantity)
        if reason is None and b.volume < request.quantity:
            reason = 'INSUFFICIENT_VOLUME_FOR_OPEN'
        del self.pending_opens[request.contract]
        if reason:
            self._event(request.decision_id, request.contract, received, 'REJECTED', reason)
            return
        self._append_fill(request.decision_id, row, received, request.side, 'OPEN',
                          request.quantity, price, 'open', Decimal(0))
        self.positions[request.contract] = Position(request.decision_id, b.product, request.contract,
                                                   request.side, [Lot(request.quantity, price, b.trading_day)],
                                                   request.risk_stop if request.protective_stop else None)
        self.round_legs[request.contract] = [self.fills[-1]]
        self._event(request.decision_id, request.contract, received, 'FILLED', 'OPEN')
        # An adverse new mark can cross the threshold before the next queued open.
        self._check_day_loss(received)

    def _try_close(self, row, received):
        bar = row.execution.bar
        key = bar.physical_contract
        pending = self.pending_exits.get(key)
        if pending is not None and self._eligible(row, pending.confirmed_at) and bar.volume < 1:
            self._event(pending.intent_id, key, received, 'UNFILLED', 'ZERO_EXECUTABLE_EXIT_VOLUME')
            return
        count = len(self.fills)
        super()._try_close(row, received)
        if len(self.fills) == count:
            return
        legs = self.round_legs[key]
        legs.extend(self.fills[count:])
        if key in self.positions:
            return
        opened, closed = legs[0], legs[-1]
        if (opened.quantity != sum(f.quantity for f in legs[1:])
                or any((f.contract, f.side) != (opened.contract, opened.side) for f in legs)):
            raise ValueError('P7_ROUND_FILL_MISMATCH')
        round_ = ClosedRound(opened.decision_id, key, 'EXECUTION_ONLY', opened.quantity,
                            tuple(f.fill_id for f in legs), closed.fill_at, closed.trading_day,
                            sum((f.gross for f in legs), Decimal(0)), sum((f.fee for f in legs), Decimal(0)))
        counts, halted, settled_ids, fills, _ = rules._rounds(self.risk, self._frame(received, (round_,)))
        self.risk = replace(self.risk, counters=tuple(sorted(counts.items())), halted_products=tuple(sorted(halted.items())),
                            round_ids=settled_ids, fill_ids=fills)
        self.closed_rounds.append(round_)
        del self.round_legs[key]

    def _review(self, evidence):
        at = evidence.known_at
        key = (evidence.contract, evidence.bar_end, evidence.source_identity)
        if key in self.reviews:
            if self.reviews[key][0] != evidence:
                raise ValueError('P7_RECOVERY_IDENTITY_CONFLICT')
            return
        row = self.marks.get(evidence.contract)
        if (row is None or not rules.capital._aware(at)
                or not row.received_at <= at <= row.received_at + timedelta(microseconds=1)
                or row.received_at != self.last_received_at or evidence.bar_end != self.last_at
                or self.last_command_at is not None and at < self.last_command_at
                or row.active_rank1 is not True
                or self.rank1.get(row.execution.bar.product) != evidence.contract
                or not self._recovery_session(row, evidence)
                or not rules._fresh(evidence, self._frame(at))):
            raise ValueError('P7_RECOVERY_EVIDENCE_OR_CLOCK')
        product = row.execution.bar.product
        halted = dict(self.risk.halted_products)
        flat = (not any(p.product == product for p in self.positions.values())
                and not any(p.product == product for p in self.pending_opens.values()))
        allowed = (product in halted and halted[product] < self.day and flat and not self.day_halted
                   and not self.clear_pending and not self.unproven_marks and self.day_start_known_at is not None
                   and self.day_start > 0)
        if allowed:
            counters = dict(self.risk.counters)
            counters[product] = 0
            del halted[product]
            self.risk = replace(self.risk, counters=tuple(sorted(counters.items())), halted_products=tuple(sorted(halted.items())))
        self.reviews[key] = evidence, allowed
        self.last_command_at = at

    def _recovery_session(self, row, evidence):
        bar = row.execution.bar
        trusted = self._active_session(bar)
        given = evidence.completion.session
        if trusted is None:
            return (evidence.completion.frequency != '1d' and not evidence.completion.final_session
                    and (given.start, given.end) == (bar.session_open_at, bar.session_close_at))
        windows = self._windows[bar.physical_contract, bar.trading_day]
        final = trusted == windows[-1]
        return given == trusted and (evidence.completion.frequency != '1d' or final) and (
            not evidence.completion.final_session or final)
