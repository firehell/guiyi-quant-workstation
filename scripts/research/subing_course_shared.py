"""One Plus futures account. Strategy state remains separate per underlying.

Orders, fills, trade prices, dated costs and settlements are native callbacks.
Per-contract witnesses only reconcile those receipts against the one account.
"""
from collections import defaultdict
from datetime import datetime, time, timedelta, timezone
from decimal import Decimal as D

from app.backtest_center.execution_ticks import execution_tick
from app.backtest_center.native_plus import CheckedRun, LicenseChannel, SubmissionPrice, run_engine
from app.backtest_center.plus_inputs import local
from app.backtest_center.plus_reconcile import money, raw_money
from app.backtest_center.rollover_native import NativeRollover
from app.backtest_center.rollover_trial import _require, init_account, settlement_attribution
from app.backtest_center.signed_account import SignedWitness, fee_per_lot
from scripts.research.subing_course_receipts import CourseRun
from scripts.research.subing_dynamic_management import BUDGET, Leg

VERSION = "su_course_native_shared_v2"
AT = datetime.fromisoformat
ZERO = D(0)


class SharedBoard(SubmissionPrice):
    """Only the submitted contract uses its frozen admission price."""

    def get_last_price(self, contract):
        if self.override and self.override[0] != contract:
            return self.native.get_last_price(contract)
        return super().get_last_price(contract)


def _rank(ranks, day, product):
    rank = ranks[str(day)][product]
    _require(rank is None or type(rank) is int and rank > 0, "PORTFOLIO_RANK")
    return rank is None, rank or 0, product


def _admission(snapshot, equity, committed, occupied, product, additional, costs, *, adding=False):
    if adding and product not in occupied:
        return "PORTFOLIO_NO_BASE"
    if not adding and product in occupied:
        return "PORTFOLIO_ALREADY_HELD"
    if not adding and len(occupied) >= snapshot["max_positions"]:
        return "PORTFOLIO_POSITION_LIMIT"
    if committed + additional > (equity - costs) * D(snapshot["max_margin"]):
        return "PORTFOLIO_MARGIN_LIMIT"
    return None


def _breach(previous, equity, margin, fraction):
    if equity <= previous * D(".95"):
        return "PORTFOLIO_DAY_LOSS"
    if margin > equity * fraction:
        return "PORTFOLIO_MARGIN_BREACH"
    return None


class SharedLeg(Leg):
    """Retain the original decision tape and warmup, run only the common execution days."""

    def __init__(self, *args):
        super().__init__(*args)
        self.execution_days = tuple(d for d in self.packet.days if d >= self.config.start)
        self.engine_start = self.execution_days[0]
        self.visited = (m.end for m in self.packet.minutes.values() if m.session.day >= self.engine_start)

    def submit_native(self, minute, attempt, qty, side, effect):
        # All exits reach the broker before any same-minute entry. An exit
        # request cannot release budget until the corresponding actual fill.
        if effect == "OPEN":
            self.manager.parent.queue.append((self, minute, attempt, qty, side))
        else:
            super().submit_native(minute, attempt, qty, side, effect)

    def dispatch(self, minute, attempt, qty, side):
        _require(self.pending is attempt and not self.orders, "PORTFOLIO_STALE_OPEN")
        super().submit_native(minute, attempt, qty, side, "OPEN")

    def guard(self, at):
        # P7's single-order check and the reservation check must both see the
        # one account's last confirmed equity. Keep the sleeve witness intact.
        book, parent = self.manager.policy.book, self.manager.parent
        cash = book.cash
        try:
            book.cash = parent.equity
            if self.manager.policy.staged:
                for _, child, attempt in self.orders.values():
                    if child["position_effect"] == "OPEN":
                        _require(book.day_start == parent.previous and book.day == self.packet.minutes[at].session.day,
                                 "PORTFOLIO_BUDGET_DAY")
                        attempt.update(budget_start=str(parent.previous), risk_budget=str(parent.previous * BUDGET))
            super().guard(at)
        finally:
            book.cash = cash

    def reserve(self, day, price, side, qty):
        rates = self.rates[day]
        tick = execution_tick(self.config.product, day)
        adverse = tick * self.config.slippage_ticks
        quote = price + (adverse if side == "LONG" else -adverse)
        fees = fee_per_lot(rates, "OPEN", quote, self.multiplier, self.config.commission_multiplier)
        rate = rates["margin" if side == "LONG" else "short_margin"]
        return qty * max(price, quote) * self.multiplier * rate, qty * (fees + adverse * self.multiplier)


class SharedSleeve(CourseRun):
    leg_type = SharedLeg

    def positions(self):
        return {k: q for k, q in self.parent.positions().items() if k in self.terms}


class SharedRun(CheckedRun):
    def __init__(self, books, snapshot, stream=None):
        self.books = dict(sorted(books.items()))
        self.snapshot, self.stream = snapshot, stream
        self.capital = D(snapshot["capital"])
        self.fraction = D(snapshot["max_margin"])
        _require(self.capital == 1000000 and self.fraction == D(".70") and snapshot["max_positions"] == 5
                 and snapshot["delay"] == 2 and snapshot["slip"] in (1, 2) and len(books) > 1, "PORTFOLIO_POLICY")
        lead = next(iter(self.books.values()))
        self.config, self.packet, self.engine_start = lead.config, lead.packet, lead.engine_start
        self.days = tuple(lead.days)
        self.license_channel = LicenseChannel()
        self.error = self.interruption = self.native_checkpoint = None
        self.started = False
        self.costs = self
        self.legs = [leg for book in self.books.values() for leg in book.legs]
        self.refs = {leg.contract: leg for leg in self.legs}
        self.terms = {leg.contract: leg.costs for leg in self.legs}
        self.schedules = defaultdict(lambda: defaultdict(list))
        _require(len(self.legs) == len(self.refs) and self.days and self.engine_start == self.days[0]
                 and set(snapshot["rank"]) == {str(day) for day in self.days}, "PORTFOLIO_SCOPE")
        for p, book in self.books.items():
            _require(not book.started and isinstance(book, SharedSleeve)
                     and tuple(book.days) == book.execution_days == self.days, "PORTFOLIO_DAYS")
            book.parent = self
            for leg in book.legs:
                cfg = leg.config
                _require(isinstance(leg, SharedLeg) and cfg.product == p and leg.packet.root == self.packet.root
                         and cfg.initial_capital == self.capital and cfg.slippage_ticks == snapshot["slip"]
                         and cfg.commission_multiplier == 1 and leg.packet.compatibility == self.packet.compatibility,
                         "PORTFOLIO_INPUT")
                for day in leg.execution_days:
                    self.schedules[day][p].append(leg)
        self.priority = {d: sorted(self.books, key=lambda p: _rank(snapshot["rank"], d, p)) for d in self.days}
        self.queue, self.daily, self.fills, self.stops = [], [], [], []
        self.previous = self.equity = self.cash_min = self.capital
        self.margin = self.frozen = self.peak_margin = ZERO
        self.held, self.reserved = set(), set()
        self.last_inv, self.native_daily_equity = {}, {}
        self.halt_day = self.last_at = self.pre = None
        self.protected = {}
        self.cursor = self.steps = self.peak_positions = 0

    def verify_unchanged(self):
        for book in self.books.values():
            book.verify_unchanged()

    @property
    def account(self):
        return self.env.get_account(self.config.contract)

    def positions(self):
        result = {}
        for pos in self.account.get_positions():
            if pos.quantity:
                key = pos.order_book_id
                _require(key in self.refs and key not in result and pos.direction.name in ("LONG", "SHORT"),
                         "PORTFOLIO_POSITION")
                result[key] = int(pos.quantity) * (1 if pos.direction.name == "LONG" else -1)
        return result

    def init(self, _):
        init_account(self, self.legs, self.terms, allow_expiry=True)
        _require((self.env.config.base.start_date, self.env.config.base.end_date)
                 == (self.days[0], self.days[-1]), "PORTFOLIO_CLOCK")
        self.board = SharedBoard(self.board.native)
        self.env.set_price_board(self.board)
        self.env.data_proxy._price_board = self.board
        for book in self.books.values():
            book.env, book.board, book.router = self.env, self.board, self.router
            _require(book.account is self.account, "PORTFOLIO_SINGLE_ACCOUNT")
            for leg in book.legs:
                leg.board = self.board
                leg.witness = SignedWitness(self.capital, leg.contract, leg.multiplier)
            book.started = True
        self.started = True

    def _budget(self, leg, day, price, side, qty, occupied, committed, costs, *, adding=False):
        p = leg.config.product
        margin, fee = leg.reserve(day, price, side, qty)
        reason = ("PORTFOLIO_HALTED" if self.halt_day == day or self.protected else
                  _admission(self.snapshot, self.equity, committed, occupied, p, margin, costs + fee, adding=adding))
        return reason, margin, fee

    def before_bar(self, _):
        """Candidate guard. Use the opening quote, never the candidate high, low or close."""
        day, at = self.env.trading_dt.date(), local(self.env.calendar_dt)
        occupied, committed, costs = self.held.copy(), self.margin, ZERO
        for p in self.priority[day]:
            book = self.books[p]
            leg = book.legs[book.active]
            if not leg.orders:
                continue
            leg.guard(at)
            for order, child, attempt in leg.orders.values():
                if child["position_effect"] != "OPEN" or order.is_final() or child.get("candidate_guard"):
                    continue
                reason, margin, fee = self._budget(leg, day, leg.packet.minutes[at].open, child["direction"],
                                                    child["quantity"], occupied, committed, costs,
                                                    adding=bool(attempt.get("add_to")))
                if reason:
                    child["candidate_guard"] = reason
                    self.env.broker.cancel_order(order)
                else:
                    occupied.add(p)
                    committed += margin
                    costs += fee

    def fill(self, event):
        leg = self.refs[event.trade.order_book_id]
        leg.manager.fill(event)
        row = leg.manager.fills[-1]
        self.fills.append(row)
        if not leg.witness.quantity():
            self.protected.pop(leg.contract, None)

    def _send(self, day, at):
        occupied = self.held | self.reserved
        committed, costs = self.margin + self.frozen, ZERO
        for leg, minute, attempt, qty, side in sorted(
                self.queue, key=lambda row: _rank(self.snapshot["rank"], day, row[0].config.product)):
            p = leg.config.product
            _require(minute.end == at and AT(attempt["signal_available_at"]) < at, "PORTFOLIO_OPEN_CLOCK")
            reason, margin, fee = self._budget(leg, day, D(attempt["order_reference_price"]), side, qty,
                                                occupied, committed, costs, adding=bool(attempt.get("add_to")))
            attempt.update(portfolio_at=at.isoformat(), priority_day=str(day),
                           priority=self.snapshot["rank"][str(day)][p], available_equity=str(self.equity),
                           committed=str(committed), estimated_margin=str(margin), occupied=sorted(occupied))
            if reason:
                leg.cancel_entry(at, reason)
                continue
            leg.dispatch(minute, attempt, qty, side)
            if leg.orders:
                occupied.add(p)
                committed += margin
                costs += fee

    def _observe_risk(self, day, at, equity, margin):
        _require(equity > 0 and margin >= 0 and len(self.held) <= self.snapshot["max_positions"],
                 "PORTFOLIO_EXPOSURE")
        self.equity, self.margin = equity, margin
        self.peak_positions = max(self.peak_positions, len(self.held))
        self.peak_margin = max(self.peak_margin, margin / equity)
        reason = _breach(self.previous, equity, margin, self.fraction)
        if reason and self.halt_day != day:
            self.halt_day = day
            self.protected.update({k: reason for k in self.positions()})
            self.stops.append(dict(day=str(day), at=at.isoformat(), reason=reason, start=str(self.previous),
                                   equity=str(equity), margin=str(margin), positions=self.positions()))

    def _protect(self, leg, minute):
        key, at = leg.contract, minute.end
        if key not in self.protected or leg.orders:
            return
        policy = leg.manager.policy
        state = policy.book
        _require(key in state.positions, "PORTFOLIO_PROTECTION_POSITION")
        state._protect(state.positions[key], at.astimezone(timezone.utc) + timedelta(microseconds=1),
                       self.protected[key])
        policy.sync_exit(key)
        state_exit = state.pending_exits[key]
        leg.queue(at, minute.close, "CLEAR", state_exit)

    def _cancel_halted(self, day, at):
        if self.halt_day != day and not self.protected:
            return
        self.queue.clear()
        for book in self.books.values():
            leg = book.legs[book.active]
            if leg.pending and leg.pending["role"] == "OPEN" and not leg.orders:
                # Also revoke a just-confirmed close-of-session intention so
                # a missing submission window cannot carry it into a new day.
                stamp = max(at, AT(leg.pending["signal_available_at"]))
                leg.cancel_entry(stamp, "PORTFOLIO_HALTED")

    def _revoke_adds(self):
        # A completed mark may impose a CLEAR while a prior add is awaiting
        # dispatch. Revoke the unsubmitted add without losing the new exit.
        ready = []
        for item in self.queue:
            leg, _, attempt, _, _ = item
            if not attempt.get("add_to") or leg.pending is attempt:
                ready.append(item)
                continue
            policy, key = leg.manager.policy, leg.contract
            owner = policy.managers[key]
            _require(leg.pending and leg.pending["role"] == "CLEAR" and key in policy.book.pending_exits
                     and owner.queued_add == attempt["decision"], "PORTFOLIO_REVOKED_ADD")
            policy.book.pending_opens.pop(key, None)
            owner.queued_add = None
            attempt["reason"] = "ADD_REVOKED"
        self.queue[:] = ready

    def handle_bar(self, _, bars):
        at, day = local(self.env.calendar_dt), self.env.trading_dt.date()
        _require(self.last_at is None or self.last_at < at, "PORTFOLIO_MINUTE_ORDER")
        self.last_at = at
        self.steps += 1
        self.queue.clear()
        present = []
        for p, legs in self.schedules[day].items():
            if at not in legs[0].packet.minutes:
                continue
            book = self.books[p]
            planned = book.days[day]
            old = book.legs[book.active]
            if planned is not old and not old.witness.quantity():
                _require(planned.index == book.active + 1, "PORTFOLIO_HANDOFF")
                book.handoff(AT(book.rollovers[book.active]["switch_at"]))
            for leg in legs:
                minute = leg.verify_bar(at, bars[leg.contract])
                active = leg.index == book.active
                rolling = active and planned is not leg
                if active and not rolling:
                    present.append((leg, minute))
                    if leg.contract in self.protected:
                        self._protect(leg, minute)
                leg.drive(minute, active, rolling)
        a = self.account
        # First account for receipts and terminal cancellations already delivered
        # on this callback. No unfilled exit can create margin room.
        self.held = {p for p, b in self.books.items() if b.legs[b.active].witness.side}
        self.reserved = {p for p, b in self.books.items() if any(
            child["position_effect"] == "OPEN" for _, child, _ in b.legs[b.active].orders.values())}
        self.frozen = money(D(str(a.frozen_cash)))
        self._observe_risk(day, at, money(D(str(a.total_value))), money(D(str(a.margin))))
        self._revoke_adds()
        self._cancel_halted(day, at)
        if self.protected:
            for leg, minute in present:
                self._protect(leg, minute)
        self._send(day, at)
        cash, self.frozen = money(D(str(a.cash))), money(D(str(a.frozen_cash)))
        _require(cash >= 0 and self.frozen >= 0, "PORTFOLIO_CASH")
        self.cash_min = min(self.cash_min, cash)
        if self.stream is not None:
            self.stream.write(f"{at.isoformat()}|{day}|{self.equity}|{self.margin}|{cash}|{self.frozen}\n")

    def _reconcile(self, day, settled):
        equity, margin, floating, positions = self.capital, ZERO, ZERO, {}
        for book in self.books.values():
            leg = book.legs[book.active]
            w = leg.witness
            facts = leg.packet.days[day]
            price = facts.settlement if settled else facts.pre_settlement_close
            if w.quantity():
                key = "short" if w.side < 0 else "long"
                rate = (D(leg.costs.margin_at_settlement[day][key + "_margin_ratio"]) if settled
                        else leg.rates[day]["short_margin" if w.side < 0 else "margin"])
                positions[leg.contract] = w.side * w.quantity()
                if settled:
                    w.average = price
                floating += (price - w.average) * leg.multiplier * positions[leg.contract]
                margin += money(price * rate * leg.multiplier * w.quantity())
            equity += w.equity(price) - self.capital
        _require(positions == self.positions(), "PORTFOLIO_SETTLEMENT_POSITIONS")
        native = {k: raw_money(value, getattr(self.account, k), account=True)["repr"] for k, value in (
            ("total_value", equity), ("margin", margin), ("cash", equity - floating - margin), ("frozen_cash", ZERO))}
        return dict(equity=str(money(equity)), margin=str(margin), positions=positions, native=native)

    def pre_settlement(self, _):
        day, at = self.env.trading_dt.date(), local(self.env.calendar_dt)
        _require(day == at.date() and at.time() >= time(15) and self.pre is None
                 and all(b.legs[b.active] is b.days[day] for b in self.books.values())
                 and not any(leg.orders for leg in self.legs), "PORTFOLIO_ROLL_INCOMPLETE")
        self.pre = self._reconcile(day, False)
        for legs in self.schedules[day].values():
            for leg in legs:
                _require(day != leg.expiry or not leg.witness.quantity(), "PORTFOLIO_EXPIRY")
                self.router.routes[leg.contract].begin_settlement(day, leg.instrument)

    def post_settlement(self, _):
        day, at = self.env.trading_dt.date(), local(self.env.calendar_dt)
        after = self._reconcile(day, True)
        self.native_daily_equity[str(day)] = after["native"]["total_value"]
        changes, details = {}, {}
        for p, legs in self.schedules[day].items():
            marks = [dict(contract=leg.contract, quantity=after["positions"].get(leg.contract, 0),
                          settlement=str(leg.packet.days[day].settlement),
                          previous_settlement=str(leg.packet.days[day].previous_settlement)) for leg in legs]
            changes[p] = settlement_attribution(marks, self.fills[self.cursor:], self.last_inv,
                                                 multiplier=legs[0].multiplier)
            details[p] = marks
            self.books[p].equity.append(dict(equity=after["equity"]))
        self.cursor = len(self.fills)
        equity, margin = D(after["equity"]), D(after["margin"])
        _require(self.previous + sum(changes.values()) == equity and equity >= margin, "PORTFOLIO_SETTLEMENT")
        self._observe_risk(day, at, equity, margin)
        self._cancel_halted(day, at)
        self.cash_min = min(self.cash_min, equity - margin)
        self.last_inv = after["positions"]
        self.previous = equity
        self.daily.append(dict(day=str(day), at=at.isoformat(), pre=self.pre, after=after,
                               changes={p: str(amount) for p, amount in changes.items()}, marks=details))
        self.pre = None
        for route in self.router.routes.values():
            route._settling = None
        if len(self.daily) % 100 == 0:
            print("PORTFOLIO", day, len(self.daily), len(self.fills), flush=True)

    def result(self, native):
        analysis = NativeRollover._verify_analysis(self, native)
        _require(self.started and list(self.native_daily_equity) == list(map(str, self.days))
                 and self.pre is None and self.cursor == len(self.fills)
                 and all(next(leg.visited, None) is None and not leg.orders for leg in self.legs),
                 "PORTFOLIO_INCOMPLETE")
        trades, rolls = [], {}
        for p, b in self.books.items():
            _require(b.active == len(b.legs) - 1 and len(b.applications) == len(b.schedule)
                     and len(b.fills) == len(b.policy.book.fills)
                     and all(r["old_flat_at"] for r in b.rollovers), "PORTFOLIO_RECEIPTS")
            for roll in b.rollovers:
                roll["outcome"] = "REOPENED" if roll["new_entry"] else "FLAT"
            rolls[p] = b.rollovers
            trades.extend(trade for leg in b.legs for trade in leg.witness.trades)
            last = b.legs[-1]
            trades.extend(last.witness.marked(AT(self.daily[-1]["at"]), last.packet.days[self.days[-1]].settlement))
        return dict(analysis=analysis, daily=self.daily, trades=trades, fills=self.fills, rolls=rolls,
                    attempts=[a for leg in self.legs for a in leg.attempts], steps=self.steps,
                    min_cash=str(self.cash_min), peak_margin_pct=str(self.peak_margin * 100),
                    peak_positions=self.peak_positions, stops=self.stops,
                    applications={p: b.applications for p, b in self.books.items()},
                    management={p: b.policy.managed for p, b in self.books.items()})


def run_shared(sleeves, snapshot, stream=None):
    return run_engine(SharedRun(sleeves, snapshot, stream))
