"""One native JM account, physical fills and a fixed-stop/target mechanical research profile."""

from collections import defaultdict
from datetime import datetime, time
from decimal import Decimal

from guiyi_quant.compute import BarSeries, CompletedBar, SeriesIdentity
from guiyi_quant.luyao_mechanical import fixed_levels, observations

from .bd_account import BDWitness
from .bd_native import BDRun
from .codec import digest
from .execution_ticks import execution_tick
from .native_plus import AVAILABILITY
from .native_signal_bars import execution_days, intraday_endpoints
from .bd_luyao_terms import RB_LIMIT
from .plus_inputs import MINUTE, finite, local
from .plus_reconcile import candidate_quote, metrics, raw_money, text
from .rollover_native import NativeRollover, _rollover_summary
from .rollover_trial import _require, init_account


def _levels(leg, observation, day, price, at):
    key = "margin" if observation.setup.side == "LONG" else "short_margin"
    delivery_year, delivery_month = 2000 + int(leg.contract[-4:-2]), int(leg.contract[-2:])
    months_to_delivery = 12 * (delivery_year - day.year) + delivery_month - day.month
    return fixed_levels(
        observation, entry=price, tick_size=leg.tick, multiplier=Decimal(leg.multiplier),
        margin_per_lot=price * leg.multiplier * leg.rates[day][key],
        open_interest=leg.packet.minutes[observation.setup.bar_end].open_interest,
        outside_delivery_and_prior_month=months_to_delivery > 1, decision_at=at,
    )


class LuyaoLeg:
    fusion_comparison = False

    def __init__(self, owner, index, config, packet, costs, through):
        self.manager, self.index = owner, index
        self.config, self.contract, self.packet, self.costs = config, config.contract, packet, costs
        self.execution_days = execution_days(config, packet)
        self.engine_start = self.execution_days[0]
        self.initial_session = next(s.start for s in packet.sessions if s.day >= config.start)
        self.through = through
        self.tick = execution_tick(config.product, config.start)
        self.orders, self.pending, self.levels, self.entry_group = {}, None, None, []
        self.fills, self.markers, self.bars, self.attempts = [], [], [], []
        self.visited = (at for at, minute in packet.minutes.items() if minute.session.day >= self.engine_start)
        segment = f"{self.contract}/{config.start.isoformat()}"
        identity = SeriesIdentity(config.product, self.contract, segment, config.signal_frequency, packet.dataset_revision)
        ends = intraday_endpoints(packet.sessions, config.signal_frequency)
        rows, history = [], []
        for row in packet.minutes.values():
            rows.append(row)
            if row.end not in ends:
                continue
            values = (rows[0].open, max(m.high for m in rows), min(m.low for m in rows), row.close)
            available = row.end + AVAILABILITY
            if row.session.day <= through:
                history.append(CompletedBar(self.contract, segment, row.session.day, row.session.start.isoformat(),
                                        row.end, available, available, *map(float, values),
                                        float(sum(m.volume for m in rows)), "VALID"))
            if row.session.day >= config.start:
                self.bars.append(dict(zip(("open", "high", "low", "close"), map(text, values), strict=True))
                                 | {"at": row.end.isoformat(), "contract": self.contract,
                                    "trading_day": row.session.day.isoformat()})
            rows.clear()
        _require(not rows and history, "LUYAO_INCOMPLETE_SIGNAL_WINDOW")
        self.warmup = sum(bar.trading_day < config.start for bar in history)
        _require(self.warmup >= 120, "LUYAO_WARMUP_INCOMPLETE")
        self.build_signals(identity, history)

    def build_signals(self, identity, history):
        self.signals = defaultdict(list)
        for observation in observations(BarSeries(identity, tuple(history)), as_of=history[-1].available_at):
            self.signals[observation.setup.bar_end].append(observation)

    def verify_bar(self, at, bar):
        _require(next(self.visited, None) == at, "PLUS_NATIVE_CALLBACK_MINUTE_COVERAGE_MISMATCH")
        minute = self.packet.minutes[at]
        _require(self.env.trading_dt.date() == minute.session.day and local(bar.datetime) == at
                 and all(finite(getattr(bar, key), positive=True) == getattr(minute, key)
                         for key in ("open", "high", "low", "close"))
                 and finite(bar.volume) == (minute.volume if minute.native_volume is None else minute.native_volume),
                 "PLUS_NATIVE_CALLBACK_BAR_MISMATCH")
        for order, child, _ in self.orders.values():
            _require(child["candidate_bar_end"] == at.isoformat(), "PLUS_NATIVE_ORDER_EXPIRY_CLOCK_MISMATCH")
            if not order.is_final():
                self.env.broker.cancel_order(order)
            child["status"] = order.status.name
            _require(order.filled_quantity == child["filled"], "PLUS_NATIVE_ORDER_FILLS_MISMATCH")
        self.orders.clear()
        return minute

    def attempt(self, role, at, available, reference, *, obs=None):
        setup = obs.setup if obs else None
        signal = digest([self.manager.identity, self.index, at.isoformat(), role,
                         [setup.pattern_id, setup.trigger] if setup else None])
        attempt = {"signal_id": signal, "contract": self.contract, "role": role, "action": role,
                   "signal_bar_end": at.isoformat(), "signal_available_at": available.isoformat(),
                   "effective_after": available.isoformat(), "order_reference_price": text(reference), "orders": []}
        if setup:
            attempt.update(pattern_id=setup.pattern_id, trigger=setup.trigger, direction=setup.side,
                           reference_obstacle=text(obs.obstacle) if obs.obstacle is not None else None,
                           input_prefix_digest=setup.input_prefix_digest)
        self.attempts.append(attempt)
        return attempt

    def submit(self, minute, attempt, obs):
        at, day = minute.end, minute.session.day
        opening = obs is not None
        if opening:
            _require(not self.witness.quantity(), "LUYAO_POSITION_ALREADY_OPEN")
            try:
                levels = _levels(self, obs, day, obs.setup.reference_price, at)
            except ValueError as exc:
                attempt["reason"] = str(exc)
                return
            qty, side, effect = levels.lots, obs.setup.side, "OPEN"
        else:
            qty, side = self.witness.quantity(), "LONG" if self.witness.side > 0 else "SHORT"
            effect = "CLOSE_TODAY" if self.witness.lots[0].day == day else "CLOSE"
        self.order_observation = obs
        self.submit_native(minute, attempt, qty, side, effect)

    def submit_native(self, minute, attempt, qty, side, effect, *, sleeve="anchor"):
        from rqalpha import api

        at, day, opening = minute.end, minute.session.day, effect == "OPEN"
        opened_today = sum(row["quantity"] for row in self.fills
                           if row["position_effect"] == "OPEN" and row["trading_day"] == day.isoformat())
        if not self.costs.order_quantity_admitted(day, qty, opening=opening, opened_today=opened_today):
            attempt["reason"] = "DATED_ORDER_QUANTITY_LIMIT"
            return
        buying = (side == "LONG") == opening
        reference = Decimal(attempt["order_reference_price"])
        child = {"direction": side, "side": "BUY" if buying else "SELL", "quantity": qty, "filled": 0,
                 "sleeve": sleeve, "position_effect": effect, "candidate_open_at": at.isoformat(),
                 "candidate_bar_end": (at + MINUTE).isoformat(), "order_reference_price": text(reference)}
        attempt.update(trading_day=day.isoformat(), positions_before=self.manager.positions())
        attempt["orders"].append(child)
        arguments = {}
        frozen = reference
        if self.costs.order_policy == RB_LIMIT:
            from rqalpha.model.order import LimitOrder
            # The session's published price band is known at submission. Never use the candidate open.
            daily = self.packet.days[day]
            frozen = daily.limit_up if buying else daily.limit_down
            arguments["style"] = LimitOrder(float(frozen))
            child.update(order_type="LIMIT", order_limit_price=text(frozen))
        with self.board.freeze(self.contract, reference):
            if opening:
                order = (api.buy_open if buying else api.sell_open)(self.contract, qty, **arguments)
            else:
                order = (api.buy_close if buying else api.sell_close)(
                    self.contract, qty, close_today=effect == "CLOSE_TODAY", **arguments)

        if not order:
            child["status"] = "NATIVE_ORDER_REJECTED"
            return
        _require(not isinstance(order, list) and local(order.datetime) == at and order.order_book_id == self.contract,
                 "PLUS_NATIVE_ORDER_IDENTITY_MISMATCH")
        if self.costs.order_policy == RB_LIMIT:
            _require(order.type.name == "LIMIT" and Decimal(str(order.price)) == frozen and order.quantity == qty,
                     "PLUS_NATIVE_ORDER_IDENTITY_MISMATCH")
        child.update(native_order_at=at.isoformat(), native_order_id=str(order.order_id),
                     native_frozen_price=raw_money(frozen, order.frozen_price))
        self.orders[order.order_id] = order, child, attempt

    def guard(self, at):
        for order, child, _ in self.orders.values():
            _require(child["candidate_bar_end"] == at.isoformat(), "PLUS_NATIVE_ORDER_EXPIRY_CLOCK_MISMATCH")
            minute = self.packet.minutes[at]
            price, blocked = candidate_quote(minute, self.packet.days[minute.session.day], self.tick,
                                            self.config.slippage_ticks, buying=child["side"] == "BUY")
            if self.fusion_comparison and not blocked and minute.volume < child["quantity"]:
                blocked = "INSUFFICIENT_CANDIDATE_VOLUME"
            if not blocked and child["position_effect"] == "OPEN":
                try:
                    levels = _levels(self, self.order_observation, minute.session.day, price, at - MINUTE)
                except ValueError as exc:
                    blocked = str(exc)
                else:
                    if levels.lots != child["quantity"]:
                        blocked = "SIZE_CHANGED_AT_OPEN"
                    else:
                        self.proposed_levels = levels
            if blocked:
                child["candidate_guard"] = blocked
                if not order.is_final():
                    self.env.broker.cancel_order(order)

    def record_fill(self, event):
        _, child, attempt = self.orders[event.trade.order_id]
        BDRun.fill(self, event)
        row = self.fills[-1]
        row.update(role=attempt["role"], signal_available_at=attempt["signal_available_at"],
                   signal_bar_end=attempt["signal_bar_end"], positions_before=attempt["positions_before"],
                   positions_after=self.manager.positions())
        if child["position_effect"] == "OPEN":
            levels = self.proposed_levels
            _require(0 < row["quantity"] <= levels.lots and levels.entry == Decimal(row["price"]),
                     "LUYAO_NATIVE_ENTRY_MISMATCH")
            self.levels = levels
            row["sized_quantity"] = levels.lots
            if self.index and not self.manager.rollovers[self.index - 1]["new_entry"]:
                flat_at = datetime.fromisoformat(self.manager.rollovers[self.index - 1]["old_flat_at"])
                _require(self.order_observation.setup.available_at > flat_at, "ROLLOVER_WAITING_FOR_FRESH_BUILD")
                row["role"] = "ROLL_OPEN_NEW"
            row.update(initial_stop=text(levels.initial_stop), fixed_target=text(levels.profit_review_trigger))
        elif not self.witness.quantity():
            self.levels = None
            self.pending = None
        elif row["role"] == "ROLL_CLOSE_OLD":
            row["role"] = "ROLL_PARTIAL_CLOSE_OLD"
        return row

    def drive(self, minute, active, rolling):
        at = minute.end
        if rolling:
            if self.pending is None or self.pending[0]["role"] != "ROLL_CLOSE_OLD":
                roll = self.manager.rollovers[self.index]
                switch = datetime.fromisoformat(roll["switch_at"])
                self.pending = (self.attempt("ROLL_CLOSE_OLD", switch, switch, minute.open), None)
                self.pending[0]["order_reference_available_at"] = (at - MINUTE).isoformat()
        if not active:
            self.entry_group = []
            self.pending = None
            return
        if rolling:
            self.entry_group = []
        if self.entry_group:
            source = self.entry_group[0][1].setup
            if at > source.available_at + self.config.execution_delay_minutes * MINUTE and at + MINUTE <= minute.session.end:
                chosen = False
                for attempt, obs in self.entry_group:
                    if chosen:
                        attempt["reason"] = "SIMULTANEOUS_SAME_SIDE_ANCHOR"
                        continue
                    try:
                        _levels(self, obs, minute.session.day, obs.setup.reference_price, at)
                    except ValueError as exc:
                        attempt["reason"] = str(exc)
                        continue
                    self.pending = attempt, obs
                    chosen = True
                self.entry_group = []
        if self.pending is not None:
            attempt, obs = self.pending
            available = datetime.fromisoformat(attempt["signal_available_at"])
            if at > available + self.config.execution_delay_minutes * MINUTE and at + MINUTE <= minute.session.end:
                if obs is not None:
                    self.pending = None
                self.submit(minute, attempt, obs)
        if rolling:
            return
        if self.witness.quantity():
            if self.pending or self.orders or (self.fusion_comparison and not minute.volume):
                return
            levels = self.levels
            long = levels.side == "LONG"
            stop = minute.low <= levels.initial_stop if long else minute.high >= levels.initial_stop
            target = minute.high >= levels.profit_review_trigger if long else minute.low <= levels.profit_review_trigger
            if stop or target:
                role = "FIXED_STOP" if stop else "FIXED_TARGET"
                self.pending = self.attempt(role, at, at + AVAILABILITY, minute.close), None
            return
        candidates = self.signals.get(at, ())
        for obs in sorted(candidates, key=lambda item: (item.setup.pattern_id, item.setup.trigger)):
            attempt = self.attempt("STRATEGY_OPEN", at, obs.setup.available_at, obs.setup.reference_price, obs=obs)
            if len({item.setup.side for item in candidates}) > 1:
                attempt["reason"] = "CONFLICTING_ANCHOR_DIRECTIONS"
                continue
            if self.orders or self.pending:
                attempt["reason"] = "ENTRY_ALREADY_PENDING"
                continue
            if self.fusion_comparison and at + 2 * MINUTE > minute.session.end:
                attempt["reason"] = "NO_SAME_SESSION_CANDIDATE"
                continue
            # Qualification runs only after signal availability, at a native callback.
            self.entry_group.append((attempt, obs))


class LuyaoRun(NativeRollover):
    leg_type = LuyaoLeg

    def init(self, _):
        init_account(self, self.legs, self.terms, allow_expiry=True)
        _require((self.env.config.base.start_date, self.env.config.base.end_date)
                 == (self.engine_start, max(self.packet.days)), "PLUS_NATIVE_RUNTIME_CONTRACT_MISMATCH")
        for leg in self.legs:
            leg.witness = BDWitness(self.config.initial_capital, leg.contract, leg.multiplier)
        self.admit(self.snapshot)
        self.started = True

    def positions(self):
        positions = {}
        for pos in self.account.get_positions():
            if pos.quantity:
                _require(not positions and pos.order_book_id in self.terms and pos.direction.name in ("LONG", "SHORT"),
                         "ROLLOVER_SIMULTANEOUS_PHYSICAL_POSITIONS")
                positions[pos.order_book_id] = int(pos.quantity) * (1 if pos.direction.name == "LONG" else -1)
        return positions

    def handoff(self, at, close=None):
        old = self.legs[self.active]
        _require(not self.positions() and not old.witness.quantity(), "ROLLOVER_HANDOFF_INVALID")
        self.rollovers[self.active].update(old_flat_at=at.isoformat(), old_close=close)
        old.pending = None
        self.active += 1
        self.legs[self.active].witness.realized_cash = old.witness.realized_cash

    def before_bar(self, _):
        self.legs[self.active].guard(local(self.env.calendar_dt))

    def fill(self, event):
        leg = self.legs[self.active]
        _require(event.trade.order_book_id == leg.contract and event.trade.order_id in leg.orders,
                 "ROLLOVER_UNEXPECTED_NATIVE_FILL")
        row = leg.record_fill(event)
        expected = leg.witness.quantity() * leg.witness.side
        _require(self.positions() == ({leg.contract: expected} if expected else {}), "ROLLOVER_FILL_NATIVE_POSITION_MISMATCH")
        self.fills.append(row)
        if row["role"] == "ROLL_CLOSE_OLD" and not expected:
            self.handoff(datetime.fromisoformat(row["native_fill_at"]), row)
        elif self.active and row["position_effect"] == "OPEN" and not self.rollovers[self.active - 1]["new_entry"]:
            self.rollovers[self.active - 1]["new_entry"] = row

    def handle_bar(self, _, bars):
        at, day = local(self.env.calendar_dt), self.env.trading_dt.date()
        planned = self.days.get(day)
        if planned and planned.index != self.active and not self.positions():
            _require(planned.index == self.active + 1, "ROLLOVER_HANDOFF_INVALID")
            self.handoff(datetime.fromisoformat(self.rollovers[self.active]["switch_at"]))
        for leg in self.legs:
            if day < leg.engine_start or day not in leg.packet.days:
                continue
            minute = leg.verify_bar(at, bars[leg.contract])
            leg.drive(minute, planned is not None and leg.index == self.active,
                      planned is not None and leg.index == self.active and planned is not leg)

    def pre_settlement(self, _):
        day, at = self.env.trading_dt.date(), local(self.env.calendar_dt)
        leg = self.legs[self.active]
        _require(self.days.get(day, leg) is leg and (day != leg.expiry or not leg.witness.quantity()),
                 "ROLLOVER_OLD_CLOSE_UNFILLED")
        _require(at.date() == day and at.time() >= time(15) and not any(item.orders for item in self.legs),
                 "PLUS_NATIVE_SETTLEMENT_CLOCK_MISMATCH")
        facts = leg.packet.days[day]
        key = "short_margin" if leg.witness.side < 0 else "margin"
        self.before_settlement, _ = leg.witness.reconcile(self.account, day, facts.pre_settlement_close, leg.rates[day][key])
        for item in self.legs:
            if day in item.packet.days:
                self.router.routes[item.contract].begin_settlement(day, item.instrument)

    def post_settlement(self, _):
        day, at = self.env.trading_dt.date(), local(self.env.calendar_dt)
        leg = self.legs[self.active]
        key = "short_margin_ratio" if leg.witness.side < 0 else "long_margin_ratio"
        margin = Decimal(leg.costs.margin_at_settlement[day][key])
        after, equity = leg.witness.reconcile(self.account, day, leg.packet.days[day].settlement, margin, settled=True)
        _require(self.before_settlement is not None and day.isoformat() not in self.native_daily_equity,
                 "ROLLOVER_NATIVE_SETTLEMENT_TRACE_INCOMPLETE")
        self.native_daily_equity[day.isoformat()] = after["native_equity"]["repr"]
        if day in self.days:
            self._record_settlement(day, at, equity, leg, margin, after)
            self.settlements[-1]["settlement_margin_rate"] = self.settlements[-1].pop("settlement_long_margin")
        self.before_settlement = None
        for route in self.router.routes.values():
            route._settling = None

    def result(self, native):
        days = [day.isoformat() for day in self.days]
        _require(self.started and self.active == len(self.legs) - 1 and self.before_settlement is None
                 and all(next(leg.visited, None) is None and not leg.orders for leg in self.legs)
                 and days == [row["trading_day"] for row in self.equity]
                 and list(self.native_daily_equity) == [d.isoformat() for d in self.execution_days],
                 "ROLLOVER_NATIVE_EXECUTION_TRACE_INCOMPLETE")
        analysis = self._verify_analysis(native)
        last = self.legs[-1]
        terminal = last.witness.marked(datetime.fromisoformat(self.equity[-1]["at"]), last.packet.days[max(self.days)].settlement)
        trades = [row for leg in self.legs for row in leg.witness.trades] + terminal
        # Each native entry is one position decision; partial exits share its win/loss.
        closed_pnl = defaultdict(Decimal)
        open_ids = {r["native_entry_id"] for r in terminal}
        for row in trades:
            if row["status"] == "CLOSED" and row["native_entry_id"] not in open_ids:
                closed_pnl[row["native_entry_id"]] += Decimal(row["net_pnl"])
        measured = metrics(self.equity, [{"status": "CLOSED", "net_pnl": pnl} for pnl in closed_pnl.values()],
                           self.config.initial_capital)
        measured["trade_count"]["definition"] = "已全部平仓的原生开仓笔数；一次开仓的分批平仓合并计数"
        for roll in self.rollovers:
            _require(roll["old_flat_at"] is not None, "ROLLOVER_HANDOFF_INVALID")
            roll["outcome"] = "REOPENED" if roll["new_entry"] else "FLAT"
        return {
            "summary": {"metrics": measured,
                        "sample_type": self.config.sample_type, "qualification": "TRIAL", "currency": "CNY",
                        "cost_basis": self.snapshot["money_policy"], "contract": self.config.contract,
                        "physical_contracts": self.snapshot["physical_contracts"],
                        "rollovers": [_rollover_summary(roll) for roll in self.rollovers]},
            "equity": self.equity, "trades": trades, "bars": [r for leg in self.legs for r in leg.bars],
            "markers": [r for leg in self.legs for r in leg.markers],
            "report": {"rollovers": self.rollovers, "evaluation_trading_days": days,
                       "first_evaluation_session_open": self.initial_session.isoformat(),
                       "evaluation_start_at": self.initial_session.isoformat(), "initial_position": "FLAT",
                       "evaluation_initial_position": "FLAT", "evaluation_initial_equity": text(self.config.initial_capital),
                       "terminal_position": terminal[0] if terminal else None, "native_fills": self.fills,
                       "native_settlements": self.settlements, "attempts": [r for leg in self.legs for r in leg.attempts],
                       "benchmark": "cash", "native_analysis_source": "rqalpha-plus/sys_analyser",
                       "native_analysis": analysis, "warmup_bars_by_leg": [leg.warmup for leg in self.legs],
                       "input_minute_count": sum(len(leg.packet.minutes) for leg in self.legs),
                       "dated_cost_profiles": {code: profile.snapshot() for code, profile in self.terms.items()},
                       "decision_policy": self.snapshot["decision_policy"],
                       "availability_policy": self.snapshot["availability_policy"], "money_policy": self.snapshot["money_policy"]},
        }
