"""BD research on physical futures, using native Plus orders, fills and daily settlement."""

from __future__ import annotations

from datetime import datetime, time
from decimal import Decimal

from guiyi_quant.bd_strategy import (
    ACCOUNT_FLOOR,
    FORMULA_VERSION,
    MARGIN_SHARE,
    PROFILE_ID,
    TRADE_LOSS_LIMIT,
    BDStrategy,
)

from .bd_account import BDWitness, fee_per_lot
from .codec import digest
from .errors import BacktestError, ExpiryInterrupted
from .native_plus import AVAILABILITY, CheckedRun, LicenseChannel, SubmissionPrice, _input_identity, run_engine
from .plus_costs import DatedCostDataSource
from .plus_inputs import MINUTE, finite, local, preflight, session_windows
from .plus_reconcile import MONEY_POLICY, ZERO, candidate_quote, metrics, money, parse_rates, raw_money, text

EXECUTION_POLICY = "bd_next_same_session_1m_v1"
AVAILABILITY_POLICY = "historical_session_30m_plus_2_seconds_v1"


class BDRun(CheckedRun):
    def __init__(self, packet, config, run_id, costs, admit):
        self.packet, self.config, self.costs = packet, config, costs
        self.run_id, self.admit = run_id, admit
        self.contract = config.contract
        self.engine_start = next(iter(packet.days))
        self.license_channel = LicenseChannel()
        self.error = self.interruption = None
        self.started = False
        self.strategy = BDStrategy()
        self.visited = iter(packet.minutes)
        self.rows = []
        self.actions = []
        self.orders = {}
        self.awaiting = None
        self.bars, self.markers, self.fills, self.settlements, self.curve = [], [], [], [], []
        self.pre_account = None
        self.peak = config.initial_capital
        self.days = [d.isoformat() for d in packet.days if d >= config.start]
        self.first_session = next(s.start for s in packet.sessions if s.day >= config.start)
        self.warmup_bars = 0

    @property
    def account(self):
        return self.env.get_account(self.contract)

    def init(self, _context):
        from rqalpha import api
        from rqalpha.const import INSTRUMENT_TYPE, MARKET, MATCHING_TYPE
        from rqalpha.core.events import EVENT
        from rqalpha.environment import Environment
        from rqalpha.mod.rqalpha_mod_sys_simulation.simulation_broker import SimulationBroker
        from rqalpha_mod_ricequant_data.data_sources.bundle_data_source import BundleDataSource

        self.env = env = Environment.get_instance()
        if not (
            isinstance(env.data_source, BundleDataSource)
            and isinstance(env.broker, SimulationBroker)
            and not env.rqdatac_init
            and env.config.mod.sys_simulation.matching_type is MATCHING_TYPE.NEXT_BAR_OPEN
            and (env.config.base.start_date, env.config.base.end_date) == (self.engine_start, max(self.packet.days))
        ):
            raise BacktestError("PLUS_NATIVE_RUNTIME_CONTRACT_MISMATCH")
        if not self.license_channel.granted_transport:
            raise BacktestError("PLUS_LICENSE_UNVERIFIED")
        product = self.contract.rstrip("0123456789")
        exchange = {"RB": "SHFE", "I": "DCE", "UR": "CZCE"}.get(product)
        ins = env.data_proxy.instrument(self.contract)
        if (
            ins is None
            or ins.type != INSTRUMENT_TYPE.FUTURE
            or ins.exchange != exchange
            or ins.market is not MARKET.CN
            or ins.order_book_id != self.contract
            or ins.underlying_symbol != product
            or ins.listed_date.date() > self.engine_start
            or ins.de_listed_date.date() < max(self.packet.days)
        ):
            raise BacktestError("PLUS_PHYSICAL_CONTRACT_OUTSIDE_LIFETIME")
        windows = session_windows(self.contract)
        if tuple((w.start, w.end) for w in ins.trading_hours) != tuple(
            (time(a.hour, a.minute + 1), b) for a, b in windows
        ):
            raise BacktestError("PLUS_NATIVE_INSTRUMENT_SESSIONS_UNVERIFIED")
        self.ins, self.expiry = ins, ins.de_listed_date.date()
        self.tick = finite(ins.tick_size(), positive=True)
        multiplier = finite(ins.contract_multiplier, positive=True)
        if multiplier != int(multiplier):
            raise BacktestError("PLUS_NATIVE_CONTRACT_MULTIPLIER_INVALID")
        self.multiplier = int(multiplier)
        if any(p % self.tick for row in self.packet.minutes.values() for p in (row.open, row.high, row.low, row.close)):
            raise BacktestError("PLUS_INPUT_PRICE_OFF_TICK_GRID")
        self.witness = BDWitness(self.config.initial_capital, self.contract, self.multiplier)
        self.cost_source = DatedCostDataSource(env.data_source, self.costs)
        env.set_data_source(self.cost_source)
        env.data_proxy._data_source = self.cost_source
        self.board = SubmissionPrice(env.price_board)
        env.set_price_board(self.board)
        env.data_proxy._price_board = self.board
        self.rates = {}
        for day, fact in self.packet.days.items():
            dt = datetime.combine(day, time.min)
            self.rates[day] = parse_rates(env.data_proxy.get_futures_trading_parameters(self.contract, dt))
            if finite(env.data_proxy.get_settle_price(self.contract, dt), positive=True) != fact.settlement:
                raise BacktestError("PLUS_NATIVE_SETTLEMENT_PRICE_MISMATCH")
        for event, handler in (
            (EVENT.TRADE, self.fill),
            (EVENT.PRE_BAR, self.guard),
            (EVENT.PRE_SETTLEMENT, self.pre_settle),
            (EVENT.POST_SETTLEMENT, self.post_settle),
        ):
            env.event_bus.add_listener(event, self.checked(handler))
        api.subscribe(self.contract)
        snapshot = self.packet.snapshot()
        snapshot.update(self.costs.snapshot())
        snapshot["data_files"]["dated_cost_profile.json"] = self.costs.artifact_sha256
        snapshot.update(
            input_sha256=_input_identity(self.packet, self.costs),
            research_profile_id=PROFILE_ID,
            physical_contract=self.contract,
            contract_expiry=self.expiry.isoformat(),
            source_instrument=exchange,
            contract_multiplier=self.multiplier,
            tick_size=text(self.tick),
            evaluation_trading_days=self.days,
            execution_policy_version=EXECUTION_POLICY,
            roll_policy_version="interrupt_single_physical_v1",
            money_policy=MONEY_POLICY,
            availability_policy=AVAILABILITY_POLICY,
            execution_delay_minutes=self.config.execution_delay_minutes,
        )
        self.admit(snapshot)
        self.started = True

    def handle_bar(self, _context, bars):
        at = local(self.env.calendar_dt)
        if next(self.visited, None) != at:
            raise BacktestError("PLUS_NATIVE_CALLBACK_MINUTE_COVERAGE_MISMATCH")
        source = self.packet.minutes[at]
        bar = bars[self.contract]
        if (
            self.env.trading_dt.date() != source.session.day
            or local(bar.datetime) != at
            or any(
                finite(getattr(bar, k), positive=True) != getattr(source, k) for k in ("open", "high", "low", "close")
            )
            or finite(bar.volume) != source.volume
        ):
            raise BacktestError("PLUS_NATIVE_CALLBACK_BAR_MISMATCH")
        for order, child, _ in self.orders.values():
            if child["candidate_bar_end"] != at.isoformat():
                raise BacktestError("PLUS_NATIVE_ORDER_EXPIRY_CLOCK_MISMATCH")
            if not order.is_final():
                self.env.broker.cancel_order(order)
            child["status"] = order.status.name
            if int(order.filled_quantity) != child["filled"]:
                raise BacktestError("PLUS_NATIVE_ORDER_FILLS_MISMATCH")
        self.orders.clear()
        if self.awaiting:
            opening, attempt, decision, reference = self.awaiting
            if at > opening:
                raise BacktestError("PLUS_NATIVE_ORDER_CALLBACK_MISSING")
            if at == opening:
                self.awaiting = None
                self.submit(source.session.day, opening, attempt, decision, reference)
        self.rows.append(source)
        if len(self.rows) == 30 or at == source.session.end:
            self.completed()
            self.rows.clear()

    def completed(self):
        first, last = self.rows[0], self.rows[-1]
        if last.session != first.session or last.end - first.end != (len(self.rows) - 1) * MINUTE:
            raise BacktestError("BD_SIGNAL_WINDOW_INCOMPLETE")
        end, day, close = last.end, last.session.day, last.close
        ohlc = (first.open, max(m.high for m in self.rows), min(m.low for m in self.rows), close)
        account = None
        if day >= self.config.start:
            if self.warmup_bars < 34:
                raise BacktestError("BD_WARMUP_INCOMPLETE")
            account = self.witness.strategy_account(day, close, self.rates[day], self.config.commission_multiplier)
        decision = self.strategy.on_bar(end, *ohlc, account)
        if account is None:
            self.warmup_bars += 1
            return
        self.bars.append(
            dict(zip(("open", "high", "low", "close"), map(text, ohlc), strict=True))
            | {"at": end.isoformat(), "contract": self.contract, "trading_day": day.isoformat()}
        )
        if not decision:
            return
        available = end + AVAILABILITY
        opening = end + (1 + self.config.execution_delay_minutes) * MINUTE
        signal_id = digest([self.run_id, self.contract, end.isoformat(), decision.reason])
        attempt = {
            "signal_id": signal_id,
            "action": decision.reason,
            "reason": decision.reason,
            "signal_bar_end": end.isoformat(),
            "signal_observed_at": end.isoformat(),
            "signal_confirmed_at": available.isoformat(),
            "signal_available_at": available.isoformat(),
            "effective_after": available.isoformat(),
            "contract": self.contract,
            "trading_day": day.isoformat(),
            "core_target": decision.core_target,
            "tactical_target": decision.tactical_target,
            "side": decision.side,
            "orders": [],
        }
        self.actions.append(attempt)
        self.markers.append(
            {
                "at": end.isoformat(),
                "kind": "SIGNAL",
                "label": decision.reason,
                "price": text(close),
                "signal_id": signal_id,
                "contract": self.contract,
            }
        )
        if opening + MINUTE > last.session.end:
            attempt["reason"] = "NO_SAME_SESSION_CANDIDATE"
            return
        if self.awaiting:
            raise BacktestError("PLUS_NATIVE_ORDER_CALLBACK_MISSING")
        self.awaiting = opening, attempt, decision, close

    def submit(self, day, opening, attempt, decision, reference):
        from rqalpha import api

        side = self.witness.side or decision.side
        if self.witness.side and decision.side not in (0, self.witness.side):
            raise BacktestError("BD_UNEXPECTED_SIDE_SWITCH")
        for role, target in (("tactical", decision.tactical_target), ("core", decision.core_target)):
            delta = target - self.witness.quantity(role)
            legs = []
            if delta > 0:
                legs.append(("OPEN", delta))
            elif delta < 0:
                remaining = -delta
                for today in (False, True):
                    eligible = sum(
                        lot.quantity for lot in self.witness.lots if lot.role == role and (lot.day == day) == today
                    )
                    size = min(eligible, remaining)
                    if size:
                        legs.append(("CLOSE_TODAY" if today else "CLOSE", size))
                        remaining -= size
                if remaining:
                    raise BacktestError("BD_UNMATCHED_NATIVE_EXIT")
            for effect, qty in legs:
                buying = (side > 0) == (effect == "OPEN")
                child = {
                    "sleeve": role,
                    "position_effect": effect,
                    "quantity": qty,
                    "side": "BUY" if buying else "SELL",
                    "direction": "LONG" if side > 0 else "SHORT",
                    "filled": 0,
                    "candidate_open_at": opening.isoformat(),
                    "candidate_bar_end": (opening + MINUTE).isoformat(),
                    "order_reference_price": text(reference),
                }
                attempt["orders"].append(child)
                with self.board.freeze(self.contract, reference):
                    if effect == "OPEN":
                        order = (api.buy_open if buying else api.sell_open)(self.contract, qty)
                    else:
                        order = (api.buy_close if buying else api.sell_close)(
                            self.contract, qty, close_today=effect == "CLOSE_TODAY"
                        )
                if not order:
                    child["status"] = "NATIVE_ORDER_REJECTED"
                    continue
                if isinstance(order, list) or local(order.datetime) != opening or order.order_book_id != self.contract:
                    raise BacktestError("PLUS_NATIVE_ORDER_IDENTITY_MISMATCH")
                child.update(
                    native_order_id=str(order.order_id),
                    native_order_at=opening.isoformat(),
                    native_order_trading_at=local(order.trading_datetime).isoformat(),
                    native_frozen_price=raw_money(reference, order.frozen_price),
                )
                self.orders[order.order_id] = order, child, attempt

    def guard(self, _event):
        at = local(self.env.calendar_dt)
        for order, child, _ in self.orders.values():
            if child["candidate_bar_end"] != at.isoformat():
                raise BacktestError("PLUS_NATIVE_ORDER_EXPIRY_CLOCK_MISMATCH")
            minute = self.packet.minutes[at]
            price, blocked = candidate_quote(
                minute,
                self.packet.days[minute.session.day],
                self.tick,
                self.config.slippage_ticks,
                buying=child["side"] == "BUY",
            )
            if not blocked and child["position_effect"] == "OPEN":
                day = minute.session.day
                side = 1 if child["direction"] == "LONG" else -1
                a = self.witness.strategy_account(day, minute.open, self.rates[day], self.config.commission_multiplier)
                rate = self.rates[day]["margin" if side > 0 else "short_margin"]
                qty = child["quantity"]
                projected = a.equity - qty * (
                    abs(price - minute.open) * self.multiplier
                    + fee_per_lot(self.rates[day], "OPEN", price, self.multiplier, self.config.commission_multiplier)
                )
                budget = max(ZERO, projected) * MARGIN_SHARE
                current_margin = self.witness.quantity() * minute.open * self.multiplier * rate
                add_margin = qty * max(minute.open, price) * self.multiplier * rate
                if projected <= self.config.initial_capital * ACCOUNT_FLOOR:
                    blocked = "BD_ACCOUNT_FLOOR_AT_OPEN"
                elif current_margin + add_margin > budget:
                    blocked = "BD_TOTAL_MARGIN_LIMIT_AT_OPEN"
                elif child["sleeve"] == "core" and add_margin * 2 > budget:
                    blocked = "BD_CORE_HALF_BUDGET_AT_OPEN"
                elif self.witness.side and a.trade_net_profit <= -TRADE_LOSS_LIMIT * a.trade_start_equity:
                    blocked = "BD_TRADE_LOSS_LIMIT_AT_OPEN"
                elif self.witness.side and a.core_net_profit <= 0:
                    blocked = "BD_ADD_PROFIT_LOST_AT_OPEN"
            if blocked and not order.is_final():
                self.env.broker.cancel_order(order)
                child["candidate_guard"] = blocked

    def fill(self, event):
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
        fee = qty * fee_per_lot(
            self.rates[m.session.day], effect, price, self.multiplier, self.config.commission_multiplier
        )
        amounts = {
            "price": raw_money(price, trade.last_price),
            "fee": raw_money(fee, trade.transaction_cost),
            "commission": raw_money(fee, trade.commission),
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

    def pre_settle(self, _event):
        day = self.env.trading_dt.date()
        at = local(self.env.calendar_dt)
        facts = self.packet.days[day]
        if self.orders or self.awaiting or self.rows:
            raise BacktestError("PLUS_SETTLEMENT_WITH_LIVE_ORDER")
        if at.date() != day or at.time() < time(15):
            raise BacktestError("PLUS_NATIVE_SETTLEMENT_CLOCK_MISMATCH")
        key = "margin" if self.witness.side >= 0 else "short_margin"
        self.pre_account, _ = self.witness.reconcile(self.account, day, facts.pre_settlement_close, self.rates[day][key])
        if day == self.expiry and self.witness.lots:
            lots = self.witness.marked(at, facts.settlement)
            qty = self.witness.quantity()
            raise ExpiryInterrupted(
                {
                    "status": "ROLLOVER_INTERRUPTED",
                    "contract": self.contract,
                    "trading_day": day.isoformat(),
                    "marked_at": at.isoformat(),
                    "mark_price": text(facts.settlement),
                    "quantity": qty,
                    "direction": lots[0]["direction"],
                    "entry_at": min(r["entry_at"] for r in lots),
                    "entry_price": text(money(sum(lot.price * lot.quantity for lot in self.witness.lots) / qty)),
                    "unrealized_pnl": text(sum(Decimal(r["unrealized_pnl"]) for r in lots)),
                    "lots": lots,
                }
            )
        self.cost_source.begin_settlement(day, self.ins)

    def post_settle(self, _event):
        day = self.env.trading_dt.date()
        at = local(self.env.calendar_dt)
        if self.pre_account is None or at.date() != day or at.time() < time(15):
            raise BacktestError("PLUS_NATIVE_SETTLEMENT_CLOCK_MISMATCH")
        mark = self.packet.days[day].settlement
        key = "short_margin_ratio" if self.witness.side < 0 else "long_margin_ratio"
        rate = Decimal(self.costs.margin_at_settlement[day][key])
        raw, equity = self.witness.reconcile(self.account, day, mark, rate, settled=True)
        self.settlements.append(
            {
                "trading_day": day.isoformat(),
                "at": at.isoformat(),
                "settlement_price": text(mark),
                "settlement_margin_rate": text(rate),
                "before": self.pre_account,
                "after": raw,
            }
        )
        self.pre_account = None
        if day >= self.config.start:
            self.peak = max(self.peak, equity)
            self.curve.append(
                {
                    "trading_day": day.isoformat(),
                    "at": at.isoformat(),
                    "equity": text(equity),
                    "drawdown": text(1 - equity / self.peak),
                }
            )

    def result(self, native):
        if (
            not self.started
            or next(self.visited, None) is not None
            or self.rows
            or self.awaiting
            or self.orders
            or [r["trading_day"] for r in self.curve] != self.days
            or [r["trading_day"] for r in self.settlements] != [d.isoformat() for d in self.packet.days]
        ):
            raise BacktestError("PLUS_NATIVE_EXECUTION_TRACE_INCOMPLETE")
        analysis = native.get("sys_analyser") if isinstance(native, dict) else None
        if not isinstance(analysis, dict) or "portfolio" not in analysis or "trades" not in analysis:
            raise BacktestError("PLUS_NATIVE_ANALYSER_OUTPUT_MISSING")
        if len(analysis["portfolio"]) != len(self.settlements) or len(analysis["trades"]) != len(self.fills):
            raise BacktestError("PLUS_NATIVE_ANALYSER_TRACE_MISMATCH")
        for (day, row), verified in zip(analysis["portfolio"].iterrows(), self.settlements, strict=True):
            if day.date().isoformat() != verified["trading_day"] or float(row["total_value"]) != round(
                float(verified["after"]["native_equity"]["repr"]), 4
            ):
                raise BacktestError("PLUS_NATIVE_ANALYSER_TRACE_MISMATCH")
        for (_, row), fill in zip(analysis["trades"].iterrows(), self.fills, strict=True):
            if (str(row["exec_id"]), str(row["order_id"]), row["order_book_id"], int(row["last_quantity"])) != (
                fill["native_trade_id"],
                fill["native_order_id"],
                self.contract,
                fill["quantity"],
            ):
                raise BacktestError("PLUS_NATIVE_ANALYSER_TRACE_MISMATCH")
        terminal = self.witness.marked(
            datetime.fromisoformat(self.curve[-1]["at"]), self.packet.days[max(self.packet.days)].settlement
        )
        trades = self.witness.trades + terminal
        measured = metrics(self.curve, trades, self.config.initial_capital)
        measured["trade_count"]["definition"] = "按核心仓与机动仓各自的原生开平配对记录计数，部分平仓分别计数"
        measured["win_rate"]["definition"] = "扣费后盈利的已平配对记录数 / 已平配对记录总数"
        return {
            "summary": {
                "metrics": measured,
                "sample_type": self.config.sample_type,
                "qualification": "TRIAL",
                "contract": self.contract,
                "currency": "CNY",
                "cost_basis": MONEY_POLICY,
            },
            "equity": self.curve,
            "trades": trades,
            "bars": self.bars,
            "markers": self.markers,
            "report": {
                "evaluation_trading_days": self.days,
                "first_evaluation_session_open": self.first_session.isoformat(),
                "evaluation_start_at": self.first_session.isoformat(),
                "initial_position": "FLAT",
                "evaluation_initial_position": "FLAT",
                "evaluation_initial_equity": text(self.config.initial_capital),
                "warmup_bars": self.warmup_bars,
                "attempts": self.actions,
                "native_fills": self.fills,
                "native_settlements": self.settlements,
                "terminal_lots": terminal,
                "benchmark": "cash",
                "native_analysis_source": "rqalpha-plus/sys_analyser",
                "availability_policy": AVAILABILITY_POLICY,
                "money_policy": MONEY_POLICY,
                "input_minute_count": len(self.packet.minutes),
                "dated_cost_profile": self.costs.snapshot(),
                "formula_version": FORMULA_VERSION,
                "profile_id": PROFILE_ID,
            },
        }


def execute(config, run_id, bundle, expected_snapshot, admit, *, cost_profile=None, source=None, checkpoint_out=None):
    from .bd_inputs import dated_costs, native_config

    if source is not None:
        raise BacktestError("BACKTEST_CHECKPOINT_UNAVAILABLE")
    native = native_config(config)
    packet = preflight(native, bundle)
    costs = dated_costs(native.contract, packet.days, path=cost_profile)
    if expected_snapshot is not None and (
        expected_snapshot.get("data_revision") != packet.dataset_revision
        or expected_snapshot.get("input_sha256") != _input_identity(packet, costs)
        or expected_snapshot.get("cost_artifact_sha256") != costs.artifact_sha256
    ):
        raise BacktestError("PLUS_ORIGINAL_INPUT_UNREPRODUCIBLE")
    return run_engine(BDRun(packet, native, run_id, costs, admit))
