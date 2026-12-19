"""Shared long/short execution and daily settlement for native futures research."""

from collections import defaultdict
from datetime import datetime, time
from decimal import Decimal

from .errors import BacktestError
from .plus_inputs import finite, local
from .plus_reconcile import ZERO, candidate_quote, metrics, money, raw_money, text
from .rollover_native import NativeRollover, _rollover_summary
from .rollover_trial import _require, init_account
from .signed_account import SignedWitness, fee_per_lot


class SignedLeg:
    """Match native callbacks to one contract's submitted orders and independent witness."""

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

    def record_native_fill(self, event, *, execution_cost_per_lot: Decimal | None = None):
        trade = event.trade
        if trade.order_id not in self.orders:
            raise BacktestError("PLUS_UNEXPECTED_NATIVE_FILL")
        order, child, attempt = self.orders[trade.order_id]
        at, trade_time = local(trade.datetime), local(trade.trading_datetime)
        m = self.packet.minutes.get(at)
        qty = int(trade.last_quantity)
        effect = child["position_effect"]
        if (
            m is None
            or child["candidate_bar_end"] != at.isoformat()
            or m.session.day != trade_time.date()
            or attempt["trading_day"] != m.session.day.isoformat()
            or trade.order_book_id != self.contract
            or not 0 < qty <= child["quantity"] - child["filled"]
            or qty != trade.last_quantity
            or trade.side.name != child["side"]
            or trade.position_effect.name != effect
            or trade.position_direction.name != child["direction"]
            or (effect != "OPEN" and trade.close_today_amount != (qty if effect == "CLOSE_TODAY" else 0))
        ):
            raise BacktestError("PLUS_NATIVE_TRADE_IDENTITY_OR_TIME_MISMATCH")
        buying = child["side"] == "BUY"
        price, blocked = candidate_quote(
            m, self.packet.days[m.session.day], self.tick, self.config.slippage_ticks, buying=buying
        )
        if blocked or price % self.tick or child.get("candidate_guard"):
            raise BacktestError("PLUS_NATIVE_INELIGIBLE_FILL")
        commission = qty * fee_per_lot(
            self.rates[m.session.day], effect, price, self.multiplier, self.config.commission_multiplier
        )
        fee = commission
        if execution_cost_per_lot is not None:
            _require(self.config.slippage_ticks == 0 and execution_cost_per_lot.is_finite()
                     and execution_cost_per_lot >= ZERO, "PLUS_NATIVE_EXECUTION_COST_INVALID")
            fee += execution_cost_per_lot * qty
        amounts = {
            "price": raw_money(price, trade.last_price),
            "fee": raw_money(fee, trade.transaction_cost),
            "commission": raw_money(commission, trade.commission),
            "tax": raw_money(ZERO, trade.tax),
        }
        row = {
            "signal_id": attempt["signal_id"],
            "contract": self.contract,
            "position_effect": effect,
            "direction": child["direction"],
            "side": child["side"],
            "sleeve": child["sleeve"],
            "quantity": qty,
            "modeled_fill_at": child["candidate_open_at"],
            "native_fill_at": at.isoformat(),
            "native_fill_trading_at": trade_time.isoformat(),
            "native_order_at": child["native_order_at"],
            "native_order_id": str(order.order_id),
            "native_trade_id": str(trade.exec_id),
            "trading_day": m.session.day.isoformat(),
            "price": text(price),
            "fee": text(money(fee)),
            "native_amounts": amounts,
            "native_close_today_amount": trade.close_today_amount,
        }
        if execution_cost_per_lot is not None:
            row.update(commission=text(money(commission)), execution_cost=text(money(execution_cost_per_lot * qty)))
        self.fills.append(row)
        child["filled"] += qty
        if effect == "OPEN":
            self.witness.open(row, m.session.day, fee, price, child["sleeve"], 1 if buying else -1)
        else:
            self.witness.close(row, m.session.day, fee, price, child["sleeve"])
        self.markers.append(
            {
                "at": row["modeled_fill_at"],
                "kind": "ENTRY" if effect == "OPEN" else "EXIT",
                "price": text(price),
                "label": child["sleeve"],
                "native_trade_id": row["native_trade_id"],
                "signal_id": attempt["signal_id"],
                "contract": self.contract,
            }
        )
        return row


class SignedRollover(NativeRollover):
    """Reconcile one signed physical position and transfer cash only after it is flat."""

    def init(self, _):
        init_account(self, self.legs, self.terms, allow_expiry=True)
        _require((self.env.config.base.start_date, self.env.config.base.end_date)
                 == (self.engine_start, max(self.packet.days)), "PLUS_NATIVE_RUNTIME_CONTRACT_MISMATCH")
        for leg in self.legs:
            leg.witness = SignedWitness(self.config.initial_capital, leg.contract, leg.multiplier)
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
