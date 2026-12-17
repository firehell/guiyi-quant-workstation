"""Execute a verified calendar of main contracts in one native futures account."""

from bisect import bisect_right
from dataclasses import replace
from datetime import date, datetime, time
from decimal import Decimal
from math import isfinite
from pathlib import Path

from guiyi_quant.newow.product_contracts import ActionKind

from .codec import digest
from .execution_ticks import execution_tick, tick_identity
from .incremental import TIMELINE_VERSION, execution_identity
from .native_products import GUIDED_PRODUCTS
from .native_plus import AVAILABILITY, EXECUTION_POLICY_VERSION, ROLL_POLICY_VERSION, CheckedRun, LicenseChannel, NativeRun
from .native_plus import _bar_input, _input_identity, availability_policy, run_engine
from .native_signal_bars import PUBLISHED_ACCOUNT_SCOPE, PUBLISHED_EXECUTION_POLICY, PUBLISHED_FREQUENCIES, execution_days
from .native_strategy import strategy_for
from .plus_costs import DatedCosts, MINIMUM_SIZE_EXECUTION_POLICY
from .plus_inputs import MINUTE, NativeConfig, local, preflight
from .plus_reconcile import ACCOUNT_BINARY_TOLERANCE, MONEY_POLICY, ZERO, metrics, money, text
from .rank1_replay import CFFEX_REPLAY_POLICY, REPLAY_POLICY
from . import ao_delivery, cffex_reporting, rollover_checkpoint
from .rollover_identity import product_policy
from .rollover_trial import _require, init_account, settlement_attribution


def _rollover_summary(roll):
    summary = {name: value for name, value in roll.items() if name not in {"old_close", "new_entry"}}
    for side, fill in (("close", roll["old_close"]), ("open", roll["new_entry"])):
        summary.update({f"{side}_{name}": fill[field] if fill else None
                        for name, field in (("fill_id", "native_trade_id"), ("at", "native_fill_at"),
                                            ("price", "price"), ("fee", "fee"))})
    return summary


class _Leg(NativeRun):
    def __init__(self, owner, index, config, packet, costs, through):
        identity = owner.identity
        if owner.checkpointed:
            identity = execution_identity({"contract": config.contract, "start": config.start.isoformat(),
                                           "warmup_start": config.warmup_start.isoformat(), "strategy": config.strategy_id,
                                           "frequency": config.signal_frequency, "slippage": config.slippage_ticks,
                                           "delay": config.execution_delay_minutes, "capital": str(config.initial_capital),
                                           "commission": str(config.commission_multiplier), "segment": index}, packet, costs)
        super().__init__(packet, config, owner.run_id, lambda _: None, owner.license_channel, costs,
                         digest({"run": identity, "segment": index}), signal_through=through)
        self.manager, self.index, self.through = owner, index, through
        self.minute_ends = tuple(packet.minutes)

    def advance(self, at, *, trading):
        payload = self.pending
        if payload is None or payload.available_at > at:
            return
        bar = payload.bar.bar
        if bar.trading_day <= self.through:
            return super().advance(at, trading=trading)
        # Preserve overlap for replaying the old leg's physical close. Its
        # strategy no longer owns this contract on the switch trading day.
        self.pending = None
        self.bars.append({"at": local(bar.bar_end).isoformat(), "open": text(bar.open),
                          "high": text(bar.high), "low": text(bar.low), "close": text(bar.close),
                          "trading_day": bar.trading_day.isoformat(), "contract": self.contract})

    def submit(self, action, payload, opening, attempt):
        self.manager.submit_leg(self, action, payload, opening, attempt)

    def opening_fill_prefix(self) -> list[dict]:
        return self.manager.fills

    def warm_before(self, engine_start):
        if self.publication_signals:
            return
        rows = []
        for stamp, minute in self.packet.minutes.items():
            if minute.session.day >= engine_start:
                break
            rows.append(minute)
            if stamp in self.signal_ends:
                self.pending = _bar_input(rows, self.execution_identity, self.config, self.owner)
                self.advance(self.pending.available_at, trading=False)
                rows.clear()
        _require(not rows, "BACKTEST_INCREMENTAL_ENGINE_STATE_INVALID")


class NativeRollover(CheckedRun):
    leg_type = _Leg

    def __init__(self, config, run_id, specs, terms, segments, rank1_proof, snapshot, admit, *,
                 checkpointed=False, source=None):
        self.config, self.run_id, self.terms = config, run_id, terms
        self.identity = digest({"input_sha256": snapshot["input_sha256"], "policy": product_policy(config.product),
                                "mapping": rank1_proof})
        self.admit, self.snapshot = admit, snapshot
        self.rank1, self.checkpointed, self.source = rank1_proof, checkpointed, source
        self.previous = {key: [] for key in ("trades", "bars", "markers", "attempts", "strategy_hints")}
        self.license_channel = LicenseChannel()
        self.legs = [
            self.leg_type(self, index, native, packet, profile, date.fromisoformat(segment["end"]))
            for index, ((native, packet, profile), segment) in enumerate(zip(specs, segments, strict=True))
        ]
        days, sessions = {}, {}
        for leg in self.legs:
            days.update(leg.packet.days)
            leg_sessions = {}
            for window in leg.packet.sessions:
                leg_sessions.setdefault(window.day, []).append(window)
            for day, windows in leg_sessions.items():
                _require(day not in sessions or sessions[day] == windows, "ROLLOVER_NATIVE_INPUT_CLOCK_MISMATCH")
                sessions[day] = windows
        self.packet = replace(self.legs[0].packet, days=dict(sorted(days.items())))
        self.execution_days = tuple(sorted({day for leg in self.legs for day in leg.execution_days}))
        self.engine_start = self.execution_days[0]
        _require(self.engine_start == self.legs[0].engine_start, "ROLLOVER_NATIVE_INPUT_CLOCK_MISMATCH")
        self.initial_session = self.legs[0].initial_session
        mapping = {item["trading_day"]: item for item in rank1_proof}
        self.days = {}
        self.rollovers = []
        for index, leg in enumerate(self.legs):
            for day in leg.packet.days:
                if leg.config.start <= day <= leg.through:
                    _require(day not in self.days and mapping.get(day.isoformat(), {}).get("contract") == leg.contract,
                             "ROLLOVER_NATIVE_MAPPING_MISMATCH")
                    self.days[day] = leg
            if index == 0:
                continue
            old = self.legs[index - 1]
            day = leg.config.start
            row = mapping.get(day.isoformat(), {})
            switch = local(datetime.fromisoformat(row["first_session_open"]))
            if row.get("replay_policy") in {REPLAY_POLICY, CFFEX_REPLAY_POLICY}:
                proof_time = row.get("source_available_at", row["source_closed_at"])
            else:
                proof_time = row["readback_by"]
            _require(row["contract"] == leg.contract and local(datetime.fromisoformat(proof_time)) < switch
                     and day in old.packet.days and day in leg.packet.days and sessions[day][0].start == switch
                     and old.contract != leg.contract, "ROLLOVER_DECISION_CLOCK_UNVERIFIED")
            self.rollovers.append({"trading_day": day.isoformat(), "switch_at": switch.isoformat(),
                                   "old_contract": old.contract, "new_contract": leg.contract,
                                   "old_close": None, "new_entry": None, "old_flat_at": None})
        _require(tuple(day.isoformat() for day in self.days) == tuple(mapping)
                 and tuple(self.days) == tuple(day for day in self.packet.days if config.start <= day <= config.end),
                 "ROLLOVER_NATIVE_MAPPING_MISMATCH")
        self.costs = self
        self.reporting = (cffex_reporting.ReportingFees(terms)
                          if GUIDED_PRODUCTS[config.product].exchange == "CFFEX" else None)
        self.reporting_amounts, self.reporting_details, self.reporting_reserve = None, None, None
        self.active = 0
        self.started = False
        self.interruption = self.error = self.native_checkpoint = self.before_settlement = None
        self.fills, self.settlements, self.equity = [], [], []
        self.native_daily_equity = {}
        self.peak = config.initial_capital
        if self.source is not None:
            self.through, self.engine_start = rollover_checkpoint.verify(self, source)
            for leg in self.legs:
                leg.visited = (stamp for stamp, minute in leg.packet.minutes.items()
                               if minute.session.day >= self.engine_start and minute.session.day in leg.execution_day_set)
            self.snapshot["incremental"] = {"source_run_id": source["run_id"], "through": self.through.isoformat()}

    def verify_unchanged(self):
        for leg in self.legs:
            leg.packet.verify_unchanged()
        for profile in self.terms.values():
            profile.verify_unchanged()

    def init(self, _):
        from rqalpha.core.events import EVENT

        init_account(self, self.legs, self.terms, allow_expiry=True)
        if self.reporting is not None:
            _require(self.source is None, "CFFEX_REPORTING_INCREMENTAL_UNVERIFIED")
            self.reporting.bind(self.account)
            for kind, callback in ((EVENT.ORDER_CREATION_PASS, self.reporting.submit),
                                   (EVENT.ORDER_CANCELLATION_PASS, self.reporting.cancel)):
                self.env.event_bus.add_listener(kind, self.checked(self._reporting_callback(callback)))
            self.env.event_bus.add_listener(EVENT.ORDER_UNSOLICITED_UPDATE, self.checked(self._reporting_implicit_cancel))
        _require((self.env.config.base.start_date, self.env.config.base.end_date)
                 == (self.engine_start, next(reversed(self.packet.days))), "PLUS_NATIVE_RUNTIME_CONTRACT_MISMATCH")
        if self.source is not None:
            rollover_checkpoint.restore(self, self.source, self.through)
            for leg in self.legs[self.active + 1:]:
                leg.warm_before(self.engine_start)
        if self.checkpointed and self.reporting is None:
            self.env.event_bus.add_listener(EVENT.POST_STRATEGY_RUN, self.checked(self.capture_boundary))
        self.admit(self.snapshot)
        self.started = True

    def _reporting_callback(self, callback):
        def report(event):
            order = event.order
            day = self.env.trading_dt.date()
            _require(event.account is self.account and order.trading_datetime.date() == day,
                     cffex_reporting.EVENT_ERROR)
            callback(day, order.order_book_id, str(order.order_id))
            self.reporting.verify_intraday_cash(day, self.account.cash)
        return report

    def _reporting_implicit_cancel(self, event):
        if event.order.status.name == "CANCELLED":
            self._reporting_callback(self.reporting.cancel)(event)

    def capture_boundary(self, event):
        if self.source is not None:
            self.env.config.base.start_date = self.execution_days[0]
            self.env.mod_dict["sys_analyser"].generate_benchmark_daily_returns_and_portfolio(event)
        if next(reversed(self.days)) != self.legs[self.active].expiry:
            self.native_checkpoint = rollover_checkpoint.capture(self)

    @property
    def account(self):
        return self.env.get_account(self.config.contract)

    def positions(self):
        found = {}
        for ins in self.account.get_positions():
            if ins.quantity:
                _require(ins.direction.name == "LONG" and ins.quantity > 0 and ins.order_book_id in self.terms,
                         "ROLLOVER_UNEXPECTED_NATIVE_POSITION")
                found[ins.order_book_id] = ins.quantity
        _require(len(found) <= 1, "ROLLOVER_SIMULTANEOUS_PHYSICAL_POSITIONS")
        return found

    def _release_roll(self, successor, at, close=None):
        event = self.rollovers[successor.index - 1]
        if successor.pending is not None and successor.pending.available_at <= at:
            successor.advance(at, trading=successor.pending.bar.bar.observation_eligible)
        event.update(old_flat_at=at.isoformat(), old_close=close)
        successor.witness.cash_basis = self.legs[successor.index - 1].witness.cash_basis
        successor.account_as_of = at
        self.active = successor.index

    def submit_leg(self, leg, action, payload, opening, attempt):
        old_close = attempt.get("role") == "ROLL_CLOSE_OLD"
        next_leg = self.days.get(payload.bar.bar.trading_day)
        if not old_close and next_leg is not leg:
            attempt["reason"] = "ROLLOVER_OLD_CONTRACT_REVOKED"
            return
        if self.active != leg.index:
            attempt["reason"] = "ROLLOVER_WAITING_FOR_OLD_CLOSE"
            return
        first_open = action is ActionKind.BUILD and leg.index and not self.rollovers[leg.index - 1]["new_entry"]
        if first_open and payload.available_at <= datetime.fromisoformat(self.rollovers[leg.index - 1]["old_flat_at"]):
            attempt["reason"] = "ROLLOVER_WAITING_FOR_FRESH_BUILD"
            return
        positions = self.positions()
        target_position = {}
        if action is not ActionKind.BUILD:
            _require(leg.witness.open_fill is not None, "ROLLOVER_ORDER_POSITION_UNVERIFIED")
            target_position = {leg.contract: leg.witness.open_fill["quantity"]}
        _require(positions == target_position,
                 "ROLLOVER_ORDER_POSITION_MISMATCH")
        attempt["positions_before"] = positions
        if not old_close and attempt.get("role") != ao_delivery.CLOSE_ROLE:
            attempt["role"] = ("ROLL_OPEN_NEW" if first_open else "STRATEGY_OPEN" if action is ActionKind.BUILD
                               else "STRATEGY_CLOSE")
        NativeRun.submit(leg, action, payload, opening, attempt)

    def before_bar(self, event):
        self.legs[self.active].guard_candidate(event)

    def fill(self, event):
        leg = self.legs[self.active]
        _require(event.trade.order_book_id == leg.contract and leg.outstanding is not None,
                 "ROLLOVER_UNEXPECTED_NATIVE_FILL")
        _, attempt = leg.outstanding
        leg.fill(event)
        if self.reporting is not None:
            day = self.env.trading_dt.date()
            self.reporting.trade(day, leg.contract, str(event.trade.order_id))
            fill = leg.fills[-1]
            cash = Decimal(str(self.account.cash))
            if fill["position_effect"] == "OPEN":
                matched_margin = Decimal(fill["price"]) * leg.multiplier * fill["quantity"] * leg.rates[day]["margin"]
                cash = min(cash, cash + Decimal(str(self.account.margin)) - matched_margin)
            self.reporting.verify_intraday_cash(day, cash)
        row = {**leg.fills[-1], "role": attempt["role"], "signal_bar_end": attempt.get("signal_bar_end"),
               "signal_available_at": attempt["signal_available_at"], "positions_before": attempt["positions_before"],
               "order_reference_available_at": attempt.get("order_reference_available_at", attempt["signal_available_at"]),
               "order_reference_price": attempt["order_reference_price"]}
        row["positions_after"] = {} if row["side"] == "SELL" else {leg.contract: row["quantity"]}
        _require(self.positions() == row["positions_after"], "ROLLOVER_FILL_NATIVE_POSITION_MISMATCH")
        self.fills.append(row)
        if row["role"] == "ROLL_CLOSE_OLD":
            self._release_roll(self.legs[leg.index + 1], datetime.fromisoformat(row["native_fill_at"]), close=row)
        elif row["role"] == "ROLL_OPEN_NEW":
            self.rollovers[leg.index - 1]["new_entry"] = row

    def handle_bar(self, context, bars):
        at, day = local(self.env.calendar_dt), self.env.trading_dt.date()
        active = self.legs[self.active]
        expected = self.days.get(day, active)
        if expected is not active and not self.positions():
            _require(expected.index == self.active + 1 and active.outstanding is None
                     and active.witness.open_fill is None, "ROLLOVER_HANDOFF_INVALID")
            self._release_roll(expected, datetime.fromisoformat(self.rollovers[self.active]["switch_at"]))
        for leg in self.legs:
            if day in leg.execution_day_set:
                leg.handle_bar(context, bars)
        if expected.index == self.active:
            return
        _require(expected.index == self.active + 1 and active.witness.open_fill is not None
                 and self.positions() == {active.contract: active.witness.open_fill["quantity"]},
                 "ROLLOVER_HANDOFF_INVALID")
        self._close_old(active, day, at)

    def _close_old(self, old, day, at):
        event = self.rollovers[old.index]
        switch = datetime.fromisoformat(event["switch_at"])
        source = old.packet.minutes[at]
        next_bar = old.packet.minutes.get(at + MINUTE)
        if at <= switch or next_bar is None or next_bar.session != source.session:
            return
        index = bisect_right(old.minute_ends, at - AVAILABILITY)
        _require(index > 0, "ROLLOVER_ORDER_REFERENCE_UNVERIFIED")
        reference = old.packet.minutes[old.minute_ends[index - 1]]
        payload = _bar_input([reference], old.packet.dataset_revision, old.config, old.owner)
        attempt = {"signal_id": digest({"run": self.identity, "switch_at": event["switch_at"]}),
                   "role": "ROLL_CLOSE_OLD", "action": ActionKind.CLEAR.value, "contract": old.contract,
                   "trading_day": day.isoformat(), "signal_available_at": event["switch_at"],
                   "effective_after": event["switch_at"],
                   "order_reference_available_at": payload.available_at.isoformat()}
        old.attempts.append(attempt)
        old.submit(ActionKind.CLEAR, payload, at, attempt)

    def pre_settlement(self, _):
        day, clock = self.env.trading_dt.date(), local(self.env.calendar_dt)
        leg = self.legs[self.active]
        _require(self.days.get(day, leg) is leg, "ROLLOVER_OLD_CLOSE_UNFILLED")
        _require(clock.date() == day and clock.time() >= time(15), "PLUS_NATIVE_SETTLEMENT_CLOCK_MISMATCH")
        _require(day != leg.expiry or leg.witness.open_fill is None, "ROLLOVER_INTERRUPTED")
        for item in self.legs:
            if day in item.execution_day_set:
                item.settle_signal_clock(clock)
        facts = leg.packet.days[day]
        self.before_settlement, _ = leg.witness.account(self.account, day, facts.pre_settlement_close,
                                                         leg.rates[day]["margin"], settled=False,
                                                         carried_margin_mark=facts.intraday_margin_reference)
        if self.reporting is not None:
            self.reporting_reserve = self.reporting.minimum_cash_after_reserve
            self.reporting_amounts, self.reporting_details = self.reporting.prepare(day)
        for item in self.legs:
            if day in item.execution_day_set:
                self.router.routes[item.contract].begin_settlement(day, item.instrument)
                if item.ec_transition is not None:
                    item.ec_transition.begin_settlement(day)

    def post_settlement(self, _):
        day, clock = self.env.trading_dt.date(), local(self.env.calendar_dt)
        leg = self.legs[self.active]
        facts = leg.packet.days[day]
        margin = leg.costs.settlement_long_margin(day)
        if self.reporting is not None:
            self.reporting.confirm(self.account)
            leg.witness.cash_basis -= sum(self.reporting_amounts.values(), ZERO)
        after, equity = leg.witness.account(self.account, day, facts.settlement, margin, settled=True)
        _require(day.isoformat() not in self.native_daily_equity and self.before_settlement is not None,
                 "ROLLOVER_NATIVE_SETTLEMENT_TRACE_INCOMPLETE")
        self.native_daily_equity[day.isoformat()] = after["native_equity"]["repr"]
        if day in self.days:
            self._record_settlement(day, clock, equity, leg, margin, after)
        self.before_settlement = self.reporting_amounts = self.reporting_details = self.reporting_reserve = None
        for source in self.router.routes.values():
            source._settling = None

    def _record_settlement(self, day, clock, equity, leg, margin, after):
        previous = Decimal(self.equity[-1]["equity"]) if self.equity else self.config.initial_capital
        previous_positions = self.settlements[-1]["positions"] if self.settlements else {}
        day_fills = [row for row in self.fills if row["trading_day"] == day.isoformat()]
        fees = sum((Decimal(row["fee"]) for row in day_fills), ZERO)
        positions = self.positions()
        marked = [leg]
        if leg.index and day == leg.config.start:
            marked.insert(0, self.legs[leg.index - 1])
        marks = [{"contract": item.contract, "settlement": text(item.packet.days[day].settlement),
                  "previous_settlement": text(item.packet.days[day].previous_settlement),
                  "quantity": positions.get(item.contract, 0)} for item in marked]
        reporting = {}
        if self.reporting is not None:
            fee = sum(self.reporting_amounts.values(), ZERO)
            reporting = {"order_reporting_policy": cffex_reporting.POLICY, "order_reporting_fees": text(fee),
                         "order_reporting_by_contract": self.reporting_details,
                         "legacy_reporting_cash_after_reserve_min": (text(self.reporting_reserve)
                                                                     if self.reporting_reserve is not None else None)}
            fees += fee
        _require(settlement_attribution(marks, day_fills, previous_positions, multiplier=leg.multiplier,
                                        reporting_fees=self.reporting_amounts)
                 == money(equity - previous),
                 "ROLLOVER_SETTLEMENT_ATTRIBUTION_MISMATCH")
        self.settlements.append({"trading_day": day.isoformat(), "at": clock.isoformat(), "equity": text(equity),
                                 "previous_equity": text(previous), "fees": text(money(fees)), "contract": leg.contract,
                                 "settlement_price": text(leg.packet.days[day].settlement),
                                 "settlement_long_margin": text(margin), "before": self.before_settlement,
                                 "after": after, "positions": positions, "marks": marks, **reporting})
        self.peak = max(self.peak, equity)
        self.equity.append({"at": clock.isoformat(), "trading_day": day.isoformat(), "equity": text(equity),
                            "drawdown": text(1 - equity / self.peak)})

    def _verify_analysis(self, native):
        analysis = native.get("sys_analyser", {}) if isinstance(native, dict) else {}
        trades, portfolio = analysis.get("trades"), analysis.get("portfolio")
        _require(trades is not None and portfolio is not None and len(trades) == len(self.fills)
                 and len(portfolio) == len(self.native_daily_equity), "ROLLOVER_NATIVE_ANALYSER_MISMATCH")
        for (_, native), fill in zip(trades.iterrows(), self.fills, strict=True):
            _require((str(native["exec_id"]), str(native["order_id"]), native["order_book_id"],
                      int(native["last_quantity"]))
                     == (fill["native_trade_id"], fill["native_order_id"], fill["contract"], fill["quantity"]),
                     "ROLLOVER_NATIVE_ANALYSER_MISMATCH")
        for (day, native), (witness_day, equity) in zip(portfolio.iterrows(), self.native_daily_equity.items(), strict=True):
            _require(day.date().isoformat() == witness_day and float(native["total_value"]) == round(float(equity), 4),
                     "ROLLOVER_NATIVE_ANALYSER_MISMATCH")
        return {
            key: str(analysis["summary"][key])
            for key in ("total_value", "cash", "total_returns", "unit_net_value", "max_drawdown", "annualized_returns")
            if key in analysis.get("summary", {}) and isfinite(float(analysis["summary"][key]))
        }

    def result(self, native):
        days = [day.isoformat() for day in self.days]
        _require(self.started and self.active == len(self.legs) - 1
                 and list(self.native_daily_equity) == [day.isoformat() for day in self.execution_days]
                 and days == [row["trading_day"] for row in self.equity]
                 and self.before_settlement is None and all(
                     next(leg.visited, None) is None and not leg.rows and leg.outstanding is None
                     and leg.awaiting_submission is None for leg in self.legs
                 ), "ROLLOVER_NATIVE_EXECUTION_TRACE_INCOMPLETE")
        for leg in self.legs:
            leg.finish_signals()
        for roll in self.rollovers:
            _require(roll["old_flat_at"] is not None, "ROLLOVER_NATIVE_EXECUTION_TRACE_INCOMPLETE")
            roll["outcome"] = "REOPENED" if roll["new_entry"] else "FLAT"
        analysis = self._verify_analysis(native)
        last = self.legs[-1]
        terminal = last.witness.terminal(datetime.fromisoformat(self.equity[-1]["at"]),
                                         last.packet.days[next(reversed(self.days))].settlement)
        trades = sorted([*self.previous["trades"], *(row for leg in self.legs for row in leg.witness.trades)],
                        key=lambda row: row["entry_at"])
        attempts = sorted([*self.previous["attempts"], *(row for leg in self.legs for row in leg.attempts)],
                          key=lambda row: row["signal_available_at"])
        bars_by_key = {(row["at"], row["contract"]): row for row in self.previous["bars"]}
        bars_by_key.update({(row["at"], row["contract"]): row for leg in self.legs for row in leg.bars})
        output = {
            "summary": {"metrics": metrics(self.equity, trades, self.config.initial_capital),
                        "sample_type": self.config.sample_type, "qualification": "TRIAL", "currency": "CNY",
                        "cost_basis": MONEY_POLICY, "contract": self.config.contract,
                        "rollovers": [_rollover_summary(roll) for roll in self.rollovers],
                        "physical_contracts": self.snapshot["physical_contracts"]},
            "equity": self.equity, "trades": trades,
            "bars": [bars_by_key[key] for key in sorted(bars_by_key)],
            "markers": sorted([*self.previous["markers"], *(row for leg in self.legs for row in leg.markers)],
                              key=lambda row: row["at"]),
            "report": {
                "rollovers": self.rollovers, "evaluation_trading_days": days,
                "first_evaluation_session_open": self.initial_session.isoformat(),
                "evaluation_start_at": self.initial_session.isoformat(), "initial_position": "FLAT",
                "evaluation_initial_position": "FLAT", "evaluation_initial_equity": text(self.config.initial_capital),
                "terminal_position": terminal, "attempts": attempts, "native_fills": self.fills,
                "native_settlements": self.settlements, "benchmark": "cash",
                "native_analysis_source": "rqalpha-plus/sys_analyser", "native_analysis": analysis,
                "native_analysis_scope": "configured_warmup_and_evaluation",
                "availability_policy": availability_policy(self.config.signal_frequency),
                "money_policy": MONEY_POLICY, "account_binary_tolerance_cny": text(ACCOUNT_BINARY_TOLERANCE),
                "input_minute_count": sum(len(leg.packet.minutes) for leg in self.legs),
                "first_evaluation_state": self.legs[0].first_evaluation_state,
                "dated_cost_profiles": {code: profile.snapshot() for code, profile in self.terms.items()},
                "execution_delay_minutes": self.config.execution_delay_minutes,
                "decision_policy": last.strategy.decision_policy,
                "strategy_hints": [*self.previous["strategy_hints"], *(hint for leg in self.legs for hint in leg.hints)],
            },
        }
        if self.config.signal_frequency in PUBLISHED_FREQUENCIES:
            output["report"].update(
                native_analysis_scope="evaluation_only",
                native_execution_minute_count_by_leg=[sum(row.session.day in leg.execution_day_set
                                                          for row in leg.packet.minutes.values()) for leg in self.legs],
            )
            if proofs := [proof for leg in self.legs for proof in leg.daily_signal_execution_proofs]:
                output["report"]["daily_signal_execution_proofs"] = proofs
            if proofs := [proof for leg in self.legs for proof in leg.weekly_maintenance_signal_proofs]:
                output["report"]["weekly_maintenance_signal_proofs"] = proofs
            if proofs := [proof for leg in self.legs for proof in leg.legacy_daily_signal_proofs]:
                output["report"]["legacy_daily_signal_proofs"] = proofs
            if proofs := [proof for leg in self.legs for proof in leg.legacy_weekly_signal_proofs]:
                output["report"]["legacy_weekly_signal_proofs"] = proofs
        if self.source is not None:
            output["report"]["incremental"] = {
                **self.snapshot["incremental"],
                "appended_trading_days": [day for day in days if day > self.through.isoformat()],
                "executed_minutes": sum(leg.executed_minutes for leg in self.legs),
            }
        return output


def execute(config, run_id, bundle: Path, rollover, rank1_proof, admit, *, cost_profile: Path | None = None,
            signal_publications: tuple[tuple[dict, ...], ...] = (), source=None, checkpoint_out=None,
            sessions: dict | None = None):
    strategy = strategy_for(config["strategy_id"])
    from .native_strategy import FUSION, FUSION_PRODUCTS, FUSION_STUDIES
    study = None
    if config["strategy_id"] == FUSION and config["sample_type"] == "experiment":
        _require(config["profile_id"] in FUSION_STUDIES, "BD_LUYAO_PROFILE_INVALID")
        stage, direction = FUSION_STUDIES[config["profile_id"]]
        study = dict(stage=stage, direction=direction)
    _require(config["formula_version"] == strategy.formula_version
             and (study or config["profile_id"] == strategy.profile_id), "STRATEGY_FORMULA_OR_PROFILE_UNVERIFIED")
    fusion = config["strategy_id"] == FUSION
    mechanical = config["strategy_id"] == "luyao_mechanical"
    checkpointed = rollover.get("checkpoint_policy") == TIMELINE_VERSION
    run_config = NativeConfig.from_effective(config, logical=checkpointed)
    policy = product_policy(run_config.product)
    segments, inputs = rollover["segments"], rollover["legs"]
    _require(rollover["policy"] == policy and len(segments) == len(inputs) >= (1 if checkpointed or mechanical or fusion else 2)
             and (source is None or checkpointed),
             "ROLLOVER_INPUT_CONTRACT_MISMATCH")
    published = run_config.signal_frequency in PUBLISHED_FREQUENCIES
    if published:
        _require(len(signal_publications) == len(inputs), "PLUS_SIGNAL_PUBLICATION_EVIDENCE_MISSING")
    specs, days_by_contract, files = [], {}, {}
    sessions_by_contract = {}
    for index, (segment, expected) in enumerate(zip(segments, inputs, strict=True)):
        leg = NativeConfig.from_effective(expected["config"])
        if published:
            leg = replace(leg, signal_publications=tuple(signal_publications[index]))
        end = date.fromisoformat(segments[index + 1]["start"]) if index + 1 < len(segments) else run_config.end
        _require(leg.product == run_config.product and leg.contract == segment["contract"]
                 and leg.strategy_id == run_config.strategy_id and leg.signal_frequency == run_config.signal_frequency
                 and leg.start == date.fromisoformat(segment["start"])
                 and date.fromisoformat(segment["end"]) <= leg.end
                 and leg.end == end and leg.minimum_order_size == run_config.minimum_order_size
                 and leg.initial_capital == run_config.initial_capital,
                 "ROLLOVER_INPUT_CONTRACT_MISMATCH")
        leg_sessions = None if sessions is None else {
            day: windows for day, windows in sessions.items()
            if leg.warmup_start.isoformat() <= day <= leg.end.isoformat()
        }
        packet = preflight(leg, bundle, sessions=leg_sessions)
        cost_days = execution_days(leg, packet)
        costs = DatedCosts.load(cost_profile, leg.contract, cost_days, signal_frequency=leg.signal_frequency,
                                minimum_order_size=leg.minimum_order_size, verified_sessions=packet.sessions, fusion=fusion)
        _require(_input_identity(packet, costs, leg.signal_publications) == expected["input_sha256"]
                 and packet.dataset_revision == expected["data_revision"],
                 "BACKTEST_PREFLIGHT_INPUT_CHANGED")
        files.update(packet.snapshot()["data_files"])
        files[f"{leg.contract}.dated_cost_profile.json"] = costs.artifact_sha256
        specs.append((leg, packet, costs))
        days_by_contract.setdefault(leg.contract, set()).update(cost_days)
        sessions_by_contract.setdefault(leg.contract, set()).update(packet.sessions)
    first = specs[0][1]
    _require(all(packet.dataset_revision == first.dataset_revision and packet.compatibility == first.compatibility
                 for _, packet, _ in specs), "ROLLOVER_NATIVE_INPUT_IDENTITY_MISMATCH")
    terms = {
        code: DatedCosts.load(cost_profile, code, sorted(days), signal_frequency=run_config.signal_frequency,
                              minimum_order_size=run_config.minimum_order_size,
                              verified_sessions=tuple(sessions_by_contract[code]), fusion=fusion)
        for code, days in days_by_contract.items()
    }
    snapshot = first.snapshot()
    bridges = [item for _, packet, _ in specs for item in packet.ec_transition_identity]
    if bridges:
        snapshot["ec_transition"] = bridges
    spec = GUIDED_PRODUCTS[run_config.product]
    snapshot.update(physical_contract=run_config.contract, physical_contracts=list(days_by_contract),
                    decision_policy=strategy.decision_policy,
                    research_profile_id=strategy.research_profile(run_config.product, run_config.signal_frequency),
                    contract_segments=segments, rollover_policy=policy, rollover_code_sha256=rollover["code_sha256"],
                    input_sha256=digest(rollover), data_files=files, execution_policy_version=policy,
                    tick_size=text(execution_tick(run_config.product, specs[0][0].start)),
                    contract_multiplier=spec.multiplier, source_instrument=spec.exchange,
                    money_policy=MONEY_POLICY, availability_policy=availability_policy(run_config.signal_frequency),
                    evaluation_trading_days=[row["trading_day"] for row in rank1_proof])
    snapshot.update(tick_identity(run_config.product, run_config.end))
    if published:
        snapshot.update(signal_publications_sha256=digest(signal_publications),
                        signal_execution_policy=PUBLISHED_EXECUTION_POLICY,
                        native_account_scope=PUBLISHED_ACCOUNT_SCOPE,
                        native_account_trading_days=snapshot["evaluation_trading_days"],
                        native_account_trading_days_by_contract={
                            code: [day.isoformat() for day in sorted(days)] for code, days in days_by_contract.items()
                        })
    if len(segments) == 1:
        snapshot["execution_policy_version"] = PUBLISHED_EXECUTION_POLICY if published else EXECUTION_POLICY_VERSION
        snapshot["roll_policy_version"] = ROLL_POLICY_VERSION
        snapshot.update(specs[0][2].snapshot())
    if run_config.minimum_order_size:
        snapshot.update(execution_policy_version=MINIMUM_SIZE_EXECUTION_POLICY,
                        order_size_policy=MINIMUM_SIZE_EXECUTION_POLICY)
    if spec.exchange == "CFFEX":
        snapshot["order_reporting_policy"] = cffex_reporting.POLICY
    if checkpointed:
        snapshot["continuation_policy"] = TIMELINE_VERSION
    if fusion:
        from .bd_luyao_native import select_run
        _require(run_config.product in FUSION_PRODUCTS and run_config.signal_frequency == "30m"
                 and not checkpointed and source is None and bool(sessions)
                 and run_config.initial_capital == 1_000_000 and run_config.slippage_ticks in (1, 2)
                 and run_config.commission_multiplier == 1 and not config["parameters"]
                 and all(leg.slippage_ticks == run_config.slippage_ticks and leg.commission_multiplier == 1
                         and leg.execution_delay_minutes == 0 for leg, _, _ in specs),
                 "BD_LUYAO_NATIVE_SCOPE_MISMATCH")
        _require(all(c.quantity_limits for c in terms.values()), "PLUS_HISTORICAL_ORDER_RULES_UNVERIFIED")
        snapshot.update(execution_policy_version="bd_luyao_signed_sleeves_v1", selection_sessions=sessions)
        if run_config.product in ("rb", "ur"):
            snapshot.update(execution_policy_version=terms[run_config.contract].order_policy,
                            native_account_trading_days=snapshot["evaluation_trading_days"],
                            order_terms_by_contract={c: profile.snapshot() for c, profile in terms.items()})
        run_type = select_run(snapshot, study, run_config)
    elif mechanical:
        from .luyao_native import LuyaoRun
        _require(run_config.product == "jm" and run_config.signal_frequency == "30m" and not checkpointed
                 and source is None, "LUYAO_NATIVE_SCOPE_MISMATCH")
        _require(bool(sessions), "PLUS_SIGNAL_SELECTION_REQUIRED")
        snapshot.update(execution_policy_version="luyao_jm_long_short_next_executable_minute_v1",
                        selection_sessions=sessions)
        run_type = LuyaoRun
    else:
        run_type = NativeRollover
    run = run_type(run_config, run_id, specs, terms, segments, rank1_proof, snapshot, admit,
                         checkpointed=checkpointed, source=source)
    output = run_engine(run)
    if checkpoint_out is not None and run.native_checkpoint is not None:
        checkpoint_out(run.native_checkpoint)
    return output
