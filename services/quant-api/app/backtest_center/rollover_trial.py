"""One-transition native FU research, with both physical contracts in one account."""

from dataclasses import replace
from datetime import datetime
from decimal import Decimal

from guiyi_quant.newow.product_contracts import ActionKind

from .codec import digest
from .errors import BacktestError
from .ec_transition import bind_native_transition
from .execution_ticks import bind_native_tick
from .native_products import GUIDED_PRODUCTS
from .native_plus import (AVAILABILITY, CheckedRun, LicenseChannel, NativeRun, SubmissionPrice, _bar_input,
                          _input_identity, instrument_identity, run_engine)
from .native_signal_bars import PUBLISHED_FREQUENCIES
from .plus_costs import DatedCostDataSource
from .plus_inputs import MINUTE, finite, local, native_trading_hours
from .plus_reconcile import AccountWitness, ZERO, money, text
from .rollover_identity import POLICY


def _require(condition: bool, reason: str) -> None:
    if not condition:
        raise BacktestError(reason)


def settlement_attribution(marks, fills, previous_positions, *, multiplier: int = 10, reporting_fees=None):
    """Reconcile the one-account daily change by applying each fill to its own mark."""
    _require(type(multiplier) is int and multiplier > 0, "ROLLOVER_CONTRACT_SPEC_UNVERIFIED")
    if reporting_fees is not None:
        _require(reporting_fees.keys() <= {mark["contract"] for mark in marks},
                 "CFFEX_REPORTING_SETTLEMENT_UNVERIFIED")
    for mark in marks:
        contract = mark["contract"]
        start_quantity = previous_positions.get(contract, 0)
        current = Decimal(mark["settlement"])
        prior = Decimal(mark["previous_settlement"])
        trades = [row for row in fills if row["contract"] == contract]
        fees = sum((Decimal(row["fee"]) for row in trades), ZERO)
        if reporting_fees is not None:
            reporting = reporting_fees.get(contract, ZERO)
            mark["order_reporting_fees"] = text(money(reporting))
            fees += reporting
        gross = (current - prior) * start_quantity * multiplier
        inventory = start_quantity
        for row in trades:
            change = row["quantity"] * (1 if row["side"] == "BUY" else -1)
            inventory += change
            gross += (current - Decimal(row["price"])) * change * multiplier
        _require(inventory == mark["quantity"], "ROLLOVER_SETTLEMENT_INVENTORY_MISMATCH")
        mark.update(previous_quantity=start_quantity, gross=text(money(gross)), fees=text(money(fees)),
                    net=text(money(gross - fees)))
    return sum((Decimal(mark["net"]) for mark in marks), ZERO)


class _Terms:
    def __init__(self, base, costs, *, scope_trading_clock=False):
        self.base = base
        self.routes = {code: DatedCostDataSource(base, profile) for code, profile in costs.items()}
        self.trading_days = {code: frozenset(profile.rows) for code, profile in costs.items()} if scope_trading_clock else {}

    def get_futures_trading_parameters(self, instrument, at):
        return self.routes[instrument.order_book_id].get_futures_trading_parameters(instrument, at)

    def get_trading_minutes_for(self, instrument, trading_date):
        # Plus unions every subscribed future's minutes. A contract whose
        # strategy is still warming up must contribute no account callbacks.
        day = trading_date.date() if isinstance(trading_date, datetime) else trading_date
        days = self.trading_days.get(instrument.order_book_id)
        if days is not None and day not in days:
            return None
        return self.base.get_trading_minutes_for(instrument, trading_date)

    def __getattr__(self, name):
        return getattr(self.base, name)


def init_account(run, legs, terms, *, allow_expiry=False):
    from rqalpha import api
    from rqalpha.const import INSTRUMENT_TYPE, MARKET, MATCHING_TYPE
    from rqalpha.core.events import EVENT
    from rqalpha.environment import Environment
    from rqalpha.mod.rqalpha_mod_sys_simulation.simulation_broker import SimulationBroker
    from rqalpha_mod_ricequant_data.data_sources.bundle_data_source import BundleDataSource
    from .plus_reconcile import parse_rates

    run.env = env = Environment.get_instance()
    _require(run.license_channel.granted_transport and isinstance(env.broker, SimulationBroker)
             and isinstance(env.data_source, BundleDataSource) and not env.rqdatac_init
             and env.config.mod.sys_simulation.matching_type is MATCHING_TYPE.NEXT_BAR_OPEN,
             "ROLLOVER_NATIVE_ENGINE_UNVERIFIED")
    from .bd_luyao_terms import dated_account
    run.router = _Terms(env.data_source, terms,
                        scope_trading_clock=run.config.signal_frequency in PUBLISHED_FREQUENCIES or dated_account(run.config))
    env.set_data_source(run.router)
    env.data_proxy._data_source = run.router
    run.board = SubmissionPrice(env.price_board)
    env.set_price_board(run.board)
    env.data_proxy._price_board = run.board
    for leg in legs:
        leg.ec_transition = bind_native_transition(env, leg.contract, leg.packet.days)
    for leg in legs:
        code = leg.contract
        spec = GUIDED_PRODUCTS[leg.config.product]
        leg.env, leg.board = env, run.board
        leg.instrument = ins = env.data_proxy.instrument(code)
        last = next(reversed(leg.packet.days))
        _require(ins is not None and ins.order_book_id == code and ins.type is INSTRUMENT_TYPE.FUTURE
                 and ins.market is MARKET.CN and ins.exchange == spec.exchange
                 and ins.underlying_symbol == leg.config.product.upper()
                 and ins.listed_date.date() <= next(iter(leg.packet.days))
                 and last <= ins.de_listed_date.date() and (allow_expiry or last < ins.de_listed_date.date()),
                 "ROLLOVER_CONTRACT_IDENTITY_UNVERIFIED")
        _require(tuple((window.start, window.end) for window in ins.trading_hours) == native_trading_hours(code),
                 "PLUS_NATIVE_INSTRUMENT_SESSIONS_UNVERIFIED")
        leg.expiry = ins.de_listed_date.date()
        _require(all(not facts.delivery_settlement or day == leg.expiry for day, facts in leg.packet.days.items()),
                 "PLUS_PHYSICAL_CLOSE_EVIDENCE_INVALID")
        leg.owner = f"rqalpha_plus:{code}:{ins.listed_date.date().isoformat()}"
        actual_multiplier = finite(ins.contract_multiplier, positive=True)
        _require(actual_multiplier == spec.multiplier, "ROLLOVER_CONTRACT_SPEC_UNVERIFIED")
        bind_native_tick(env, ins, leg.config.product, "ROLLOVER_CONTRACT_SPEC_UNVERIFIED")
        leg.multiplier = int(actual_multiplier)
        leg.instrument_identity = instrument_identity(ins, leg.config.product)
        leg.witness = AccountWitness(leg.config.initial_capital, code, leg.multiplier)
        leg.rates = {}
        for day in leg.execution_days:
            facts = leg.packet.days[day]
            query_at = datetime.combine(day, datetime.min.time())
            leg.rates[day] = parse_rates(env.data_proxy.get_futures_trading_parameters(code, query_at))
            _require(finite(env.data_proxy.get_settle_price(code, query_at), positive=True) == facts.settlement,
                     "ROLLOVER_NATIVE_SETTLEMENT_PRICE_MISMATCH")
    for code in terms:
        api.subscribe(code)
    _require(run.positions() == {}, "ROLLOVER_INITIAL_POSITION_NOT_FLAT")
    env.event_bus.add_listener(EVENT.PRE_BAR, run.checked(run.before_bar))
    env.event_bus.add_listener(EVENT.TRADE, run.checked(run.fill))
    env.event_bus.add_listener(EVENT.PRE_SETTLEMENT, run.checked(run.pre_settlement))
    env.event_bus.add_listener(EVENT.POST_SETTLEMENT, run.checked(run.post_settlement))


class _Leg(NativeRun):
    def __init__(self, owner, packet, config, costs):
        super().__init__(packet, config, owner.identity, lambda snapshot: None, owner.license_channel, costs)
        self.manager = owner

    def advance(self, at, *, trading):
        if self.contract == self.manager.old and self.pending is not None:
            if self.pending.bar.bar.trading_day >= self.manager.roll_day:
                self.pending = None
                return
        super().advance(at, trading=trading)

    def submit(self, action, payload, opening, attempt):
        self.manager.submit_leg(self, action, payload, opening, attempt)


class NativeRolloverTrial(CheckedRun):
    """Uses NativeRun's completed-bar, native fill and candidate guards per leg."""

    def __init__(self, config, packets, terms, proof):
        self.config = config
        self.old, self.new = proof["old_contract"], proof["new_contract"]
        self.roll_day = datetime.fromisoformat(proof["trading_day"]).date()
        self.switch_at = local(datetime.fromisoformat(proof["switch_at"]))
        self.packet = packets[self.old]
        self.proof = proof
        self.costs = self
        self.terms = terms
        self.packets = packets
        self.input_sha256 = {code: _input_identity(packet, terms[code]) for code, packet in packets.items()}
        self.identity = digest({"inputs": self.input_sha256, "proof": proof, "policy": POLICY})
        self.license_channel = LicenseChannel()
        self.legs = {
            code: _Leg(self, packet, replace(config, contract=code, start=config.start if code == self.old else self.roll_day),
                       terms[code])
            for code, packet in packets.items()
        }
        self.engine_start = next(iter(self.packet.days))
        self.started = False
        self.interruption = self.error = self.native_checkpoint = None
        self.fills = []
        self.settlements = []
        self.native_daily_equity = {}
        self.roll_close = None
        self.before_settlement = None
        self.roll_signal = digest({"run": self.identity, "switch_at": self.switch_at.isoformat()})

    def verify_unchanged(self):
        for packet in self.packets.values():
            packet.verify_unchanged()
        for profile in self.terms.values():
            profile.verify_unchanged()

    def init(self, _):
        init_account(self, self.legs.values(), self.terms)
        self.started = True

    @property
    def account(self):
        return self.env.get_account(self.old)

    def positions(self):
        found = {}
        for ins in self.account.get_positions():
            if ins.quantity:
                _require(ins.direction.name == "LONG" and ins.quantity == 1 and ins.order_book_id in self.legs,
                         "ROLLOVER_UNEXPECTED_NATIVE_POSITION")
                found[ins.order_book_id] = 1
        _require(len(found) <= 1, "ROLLOVER_SIMULTANEOUS_PHYSICAL_POSITIONS")
        return found

    def submit_leg(self, leg, action, payload, opening, attempt):
        positions = self.positions()
        opened_new = any(fill["role"] == "ROLL_OPEN_NEW" for fill in self.fills)
        if leg.contract == self.new:
            close_at = local(datetime.fromisoformat(self.roll_close["native_fill_at"])) if self.roll_close else None
            if close_at is None or opening <= close_at or (
                action is ActionKind.BUILD and not opened_new and payload.available_at <= close_at
            ):
                attempt["reason"] = "ROLLOVER_WAITING_FOR_OLD_CLOSE"
                return
        elif opening >= self.switch_at and attempt.get("role") != "ROLL_CLOSE_OLD":
            attempt["reason"] = "ROLLOVER_OLD_CONTRACT_REVOKED"
            return
        _require(positions == ({} if action is ActionKind.BUILD else {leg.contract: 1}),
                 "ROLLOVER_ORDER_POSITION_MISMATCH")
        attempt["positions_before"] = positions
        if "role" not in attempt:
            attempt["role"] = ("ROLL_OPEN_NEW" if leg.contract == self.new and action is ActionKind.BUILD and not opened_new
                               else "STRATEGY_OPEN" if action is ActionKind.BUILD else "STRATEGY_CLOSE")
        NativeRun.submit(leg, action, payload, opening, attempt)

    def before_bar(self, event):
        for leg in self.legs.values():
            leg.guard_candidate(event)

    def fill(self, event):
        code = event.trade.order_book_id
        leg = self.legs.get(code)
        _require(leg is not None and leg.outstanding is not None, "ROLLOVER_UNEXPECTED_NATIVE_FILL")
        _, attempt = leg.outstanding
        leg.fill(event)
        row = {**leg.fills[-1], "role": attempt["role"], "signal_bar_end": attempt.get("signal_bar_end"),
               "signal_available_at": attempt["signal_available_at"], "positions_before": attempt["positions_before"],
               "order_reference_available_at": attempt.get("order_reference_available_at", attempt["signal_available_at"]),
               "order_reference_price": attempt["order_reference_price"]}
        row["positions_after"] = {} if row["side"] == "SELL" else {code: 1}
        _require(self.positions() == row["positions_after"], "ROLLOVER_FILL_NATIVE_POSITION_MISMATCH")
        self.fills.append(row)
        if row["role"] == "ROLL_CLOSE_OLD":
            self.roll_close = row
            self.legs[self.new].witness.cash_basis = leg.witness.cash_basis

    def handle_bar(self, context, bars):
        at = local(self.env.calendar_dt)
        for leg in self.legs.values():
            leg.handle_bar(context, bars)
        if self.env.trading_dt.date() != self.roll_day or at <= self.switch_at or self.roll_close is not None:
            return
        old = self.legs[self.old]
        _require(self.positions() == {self.old: 1} and old.witness.open_fill is not None,
                 "ROLLOVER_NO_NATURAL_OLD_POSITION")
        source = old.packet.minutes[at]
        next_bar = old.packet.minutes.get(at + MINUTE)
        if next_bar is None or next_bar.session != source.session:
            return
        reference = next((row for row in reversed(old.packet.minutes.values()) if row.end + AVAILABILITY <= at), None)
        _require(reference is not None, "ROLLOVER_ORDER_REFERENCE_UNVERIFIED")
        payload = _bar_input([reference], old.packet.dataset_revision, old.config, old.owner)
        attempt = {"signal_id": self.roll_signal, "role": "ROLL_CLOSE_OLD", "action": ActionKind.CLEAR.value,
                   "contract": self.old, "trading_day": self.roll_day.isoformat(),
                   "signal_available_at": self.switch_at.isoformat(), "effective_after": self.switch_at.isoformat(),
                   "order_reference_available_at": payload.available_at.isoformat()}
        old.attempts.append(attempt)
        old.submit(ActionKind.CLEAR, payload, at, attempt)

    def _account_leg(self):
        current = self.positions()
        code = next(iter(current), self.new if self.roll_close else self.old)
        return self.legs[code]

    def pre_settlement(self, _):
        day = self.env.trading_dt.date()
        leg = self._account_leg()
        facts = leg.packet.days[day]
        self.before_settlement, _ = leg.witness.account(self.account, day, facts.pre_settlement_close,
                                                         leg.rates[day]["margin"], settled=False)
        for code, source in self.router.routes.items():
            source.begin_settlement(day, self.legs[code].instrument)

    def post_settlement(self, _):
        day = self.env.trading_dt.date()
        clock = local(self.env.calendar_dt)
        leg = self._account_leg()
        facts = leg.packet.days[day]
        marks = {code: packet.days[day] for code, packet in self.packets.items()}
        positions = self.positions()
        native, equity = leg.witness.account(self.account, day, facts.settlement,
                                              self.terms[leg.contract].settlement_long_margin(day), settled=True)
        _require(day.isoformat() not in self.native_daily_equity and self.before_settlement is not None,
                 "ROLLOVER_NATIVE_SETTLEMENT_TRACE_INCOMPLETE")
        self.native_daily_equity[day.isoformat()] = native["native_equity"]["repr"]
        if day >= self.config.start:
            previous = Decimal(self.settlements[-1]["equity"]) if self.settlements else self.config.initial_capital
            day_fills = [row for row in self.fills if row["trading_day"] == day.isoformat()]
            fees = sum((Decimal(row["fee"]) for row in day_fills), ZERO)
            previous_positions = self.settlements[-1]["positions"] if self.settlements else {}
            contract_marks = [{"contract": code, "settlement": text(mark.settlement),
                               "previous_settlement": text(mark.previous_settlement), "quantity": positions.get(code, 0)}
                              for code, mark in marks.items()]
            net = settlement_attribution(contract_marks, day_fills, previous_positions)
            _require(net == money(equity - previous), "ROLLOVER_SETTLEMENT_ATTRIBUTION_MISMATCH")
            self.settlements.append({"trading_day": day.isoformat(), "at": clock.isoformat(),
                                     "equity": text(equity), "previous_equity": text(previous),
                                     "fees": text(money(fees)), "contract": leg.contract,
                                     "settlement_price": text(facts.settlement), "native": native,
                                     "native_before": self.before_settlement, "positions": positions,
                                     "marks": contract_marks})
        self.before_settlement = None
        for source in self.router.routes.values():
            source._settling = None

    def result(self, result):
        expected = [day.isoformat() for day in self.packet.days]
        _require(self.started and list(self.native_daily_equity) == expected
                 and [row["trading_day"] for row in self.settlements]
                 == [day.isoformat() for day in self.packet.days if day >= self.config.start]
                 and self.before_settlement is None and all(
                     next(leg.visited, None) is None and not leg.rows and leg.outstanding is None
                     and leg.awaiting_submission is None for leg in self.legs.values()
                 ), "ROLLOVER_NATIVE_EXECUTION_TRACE_INCOMPLETE")
        for leg in self.legs.values():
            if leg.pending is not None:
                leg.advance(leg.pending.available_at, trading=False)
        roles = [fill["role"] for fill in self.fills]
        _require("ROLL_CLOSE_OLD" in roles and "ROLL_OPEN_NEW" in roles, "ROLLOVER_BOTH_LEGS_NOT_CONFIRMED")
        close_index, open_index = roles.index("ROLL_CLOSE_OLD"), roles.index("ROLL_OPEN_NEW")
        old_entry = next((row for row in reversed(self.fills[:close_index]) if row["contract"] == self.old), None)
        _require(old_entry is not None and old_entry["role"] == "STRATEGY_OPEN" and self.config.start < self.roll_day
                 and old_entry["trading_day"] < self.roll_day.isoformat()
                 and close_index < open_index and {self.old: 1} == self.fills[close_index]["positions_before"]
                 and self.fills[open_index]["positions_before"] == {}, "ROLLOVER_NATURAL_CHAIN_NOT_CONFIRMED")
        old_entry["role"] = "NATURAL_OPEN_OLD"
        analysis = result.get("sys_analyser", {})
        trades, portfolio = analysis.get("trades"), analysis.get("portfolio")
        _require(trades is not None and portfolio is not None and len(trades) == len(self.fills)
                 and len(portfolio) == len(expected), "ROLLOVER_NATIVE_ANALYSER_MISMATCH")
        for (_, native), fill in zip(trades.iterrows(), self.fills, strict=True):
            _require((str(native["exec_id"]), str(native["order_id"]), native["order_book_id"],
                      int(native["last_quantity"]))
                     == (fill["native_trade_id"], fill["native_order_id"], fill["contract"], fill["quantity"]),
                     "ROLLOVER_NATIVE_ANALYSER_MISMATCH")
        for (day, native), (witness_day, equity) in zip(portfolio.iterrows(), self.native_daily_equity.items(), strict=True):
            _require(day.date().isoformat() == witness_day and float(native["total_value"]) == round(float(equity), 4),
                     "ROLLOVER_NATIVE_ANALYSER_MISMATCH")
        orders = {row["native_order_id"] for row in (old_entry, self.fills[close_index], self.fills[open_index])}
        key_attempts = [attempt for leg in self.legs.values() for attempt in leg.attempts
                        if attempt.get("native_order_id") in orders]
        _require(len(key_attempts) == 3, "ROLLOVER_KEY_ORDER_EVIDENCE_MISSING")
        return {"status": "PASSED", "qualification": "TRIAL", "strategy": "牛哇趋势 · 5 分钟",
                "product": "FU", "start": self.config.start.isoformat(), "end": self.config.end.isoformat(),
                "old_contract": self.old, "new_contract": self.new, "switch_at": self.switch_at.isoformat(),
                "source_policy": self.proof["source_policy"], "rank1_proof": self.proof,
                "execution_policy": POLICY, "initial_capital": text(self.config.initial_capital),
                "fills": self.fills, "settlements": self.settlements, "key_signals": key_attempts,
                "input_sha256": self.input_sha256,
                "run_id": self.identity}


def execute_rollover_trial(config, packets, terms, proof):
    old, new = proof["old_contract"], proof["new_contract"]
    _require(old != new and tuple(packets) == (old, new) and set(terms) == set(packets),
             "ROLLOVER_INPUT_CONTRACT_MISMATCH")
    left, right = packets.values()
    _require(tuple(left.days) == tuple(right.days) and left.sessions == right.sessions
             and tuple(left.minutes) == tuple(right.minutes), "ROLLOVER_NATIVE_INPUT_CLOCK_MISMATCH")
    switch = datetime.fromisoformat(proof["switch_at"])
    roll_day = datetime.fromisoformat(proof["trading_day"]).date()
    first_session = next((session for session in left.sessions if session.day == roll_day), None)
    _require(switch.utcoffset() is not None and first_session is not None and config.start < roll_day <= config.end
             and first_session.start <= switch < first_session.end, "ROLLOVER_DECISION_CLOCK_UNVERIFIED")
    return run_engine(NativeRolloverTrial(config, packets, terms, proof))
