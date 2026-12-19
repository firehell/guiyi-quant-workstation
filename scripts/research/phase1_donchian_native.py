"""Isolated Donchian adapter to the workstation's RQAlpha Plus physical futures account."""
import argparse
from collections import deque
from datetime import date, datetime
from decimal import Decimal
import gzip
import hashlib
import json
import os
from pathlib import Path

from app.backtest_center.signed_account import fee_per_lot
from app.backtest_center.codec import digest
from app.backtest_center.errors import BacktestError
from app.backtest_center.execution_ticks import execution_tick
from app.backtest_center.signed_futures import SignedLeg, SignedRollover
from app.backtest_center.native_plus import AVAILABILITY, run_engine
from app.backtest_center.native_products import GUIDED_PRODUCTS
from app.backtest_center.native_signal_bars import execution_days, intraday_endpoints, published_schedule
from app.backtest_center.plus_bundle_access import bundle_access
from app.backtest_center.plus_costs import DatedCosts
from app.backtest_center.plus_inputs import MINUTE, NativeConfig, local, preflight
from app.backtest_center.plus_reconcile import MONEY_POLICY, raw_money, text
from app.backtest_center.rollover_trial import _require
from app.backtest_center.provenance import code_digest, signal_authority_digest
from app.backtest_center.rollover_identity import rollover_code_digest
from phase1_donchian_model import Bar, Channel, quote, size

STRATEGY = "donchian_breakout_v1"
POLICY = "donchian_physical_next_minute_v2"
VARIANTS = ((20, 10), (18, 10), (22, 10), (20, 9), (20, 11))
COSTS = ((1, "1"), (2, "1.5"), (3, "2"), (2, "1"))


def bars_for(config, packet, source):
    if config.signal_frequency == "1d":
        schedule = published_schedule(packet, "1d", source["publications"], date.fromisoformat(source["end"]),
                                      activation_start=config.start)
        return [Bar(local(item.bar.bar_end), local(item.available_at), item.bar.high, item.bar.low, item.bar.close)
                for item in schedule.values()]
    expected = {local(datetime.fromisoformat(end)): tuple(map(Decimal, prices))
                for end, *prices in source["signal_bars"]}
    ends = intraday_endpoints(packet.sessions, "60m")
    result, rows = [], []
    for minute in packet.minutes.values():
        if minute.session.day > date.fromisoformat(source["end"]):
            break
        rows.append(minute)
        if minute.end in ends:
            prices = rows[0].open, max(m.high for m in rows), min(m.low for m in rows), rows[-1].close
            _require(expected.pop(minute.end, None) == prices, "DONCHIAN_MDS_NATIVE_SIGNAL_MISMATCH")
            result.append(Bar(minute.end, minute.end+AVAILABILITY, *prices[1:]))
            rows.clear()
    _require(not rows and not expected, "DONCHIAN_INCOMPLETE_SIGNAL_WINDOW")
    return result


def quantity_limits(costs, days):
    if costs.quantity_limits and all(day in costs.quantity_limits for day in days):
        return costs.quantity_limits
    # Some exchange packages authenticate explicit market order and daily gross limits separately.
    raw = json.loads(costs.path.read_bytes())
    evidence = raw.get("evidence", {})
    exchange = GUIDED_PRODUCTS[costs.contract[:-4].lower()].exchange.lower()
    policy = evidence.get(exchange + "_market_order_quantity", {})
    cap = policy.get("separate_daily_opening_limit")
    if isinstance(cap, dict):
        cap = cap.get(costs.contract)
    _require(policy.get("order_type") == "MarketOrder" and costs.contract in policy.get("contracts", ())
             and cap is not None and not policy.get("daily_opening_limit_evidence")
             and exchange + "_order_report_fee" in evidence, "DONCHIAN_DATED_QUANTITY_LIMITS_MISSING")
    rows = {row["trading_date"]: row for row in raw["rows"] if row["contract"] == costs.contract}
    bounds = {}
    for day in days:
        row = rows[day.isoformat()]
        _require(policy["effective_trading_date"] <= day.isoformat() <= policy["valid_through_sample_trading_date"]
                 and row.get("exchange_market_order_max_quantity") == policy["maximum_per_order"]
                 and row.get("exchange_market_order_min_quantity") == policy["minimum_per_order"],
                 "DONCHIAN_DATED_QUANTITY_LIMITS_MISSING")
        limits = (max(Decimal(row["min_order_quantity"]), Decimal(policy["minimum_per_order"])),
                  min(Decimal(row["max_order_quantity"]), Decimal(policy["maximum_per_order"])), Decimal(str(cap)))
        _require(all(v > 0 and v == int(v) for v in limits), "DONCHIAN_DATED_QUANTITY_LIMITS_MISSING")
        bounds[day] = tuple(map(int, limits))
    return bounds


def verify_cash_reference(result, initial):
    report = result["report"]
    _require(not any((report["attempts"], report["native_fills"], report["terminal_position"],
                      result["trades"])), "DONCHIAN_CASH_CONTROL_POSITION_OR_ORDER")
    _require(all(row["outcome"] == "FLAT" for row in report["rollovers"]),
             "DONCHIAN_CASH_CONTROL_ROLLOVER")
    _require(bool(report["native_settlements"]), "DONCHIAN_CASH_CONTROL_SETTLEMENT_MISSING")
    for row in report["native_settlements"]:
        after = row["after"]
        _require(Decimal(row["previous_equity"]) == Decimal(row["equity"])
                 == Decimal(after["native_equity"]["repr"]) == Decimal(after["native_cash"]["repr"]) == initial
                 and Decimal(row["fees"]) == Decimal(after["native_margin"]["repr"])
                 == Decimal(after["native_frozen_cash"]["repr"]) == 0 and not row["positions"],
                 "DONCHIAN_CASH_CONTROL_SETTLEMENT")


class ChannelLeg(SignedLeg):
    def execution_calendar(self, config, packet):
        return execution_days(config, packet)

    def __init__(self, manager, index, config, packet, costs, through):
        self.manager, self.index, self.config = manager, index, config
        self.contract, self.packet, self.costs, self.through = config.contract, packet, costs, through
        self.execution_days = self.execution_calendar(config, packet)
        self.engine_start = self.execution_days[0]
        self.initial_session = next(s.start for s in packet.sessions if s.day >= config.start)
        self.orders, self.fills, self.attempts, self.markers, self.bars = {}, [], [], [], []
        self.visited = iter(m.end for m in packet.minutes.values() if m.session.day >= self.engine_start)
        self.limits = quantity_limits(costs, [d for d in self.execution_days if d >= config.start])
        self.channel = Channel(*manager.params)
        self.stream = deque(bars_for(config, packet, manager.inputs[index]))
        self.warmup = sum(b.end < self.initial_session for b in self.stream)
        _require(self.warmup >= max(20, manager.params[0]), "DONCHIAN_WARMUP_INCOMPLETE")
        self.pending = self.exit = self.flat_at = self.previous_quote = None
        self.opened = {}

    @property
    def tick(self):
        # Plus also selects its slippage grid by exchange trading day, including night sessions.
        return execution_tick(self.config.product, self.env.trading_dt.date())

    def attempt(self, role, end, known, side, created, atr=None):
        attempt = {"signal_id": digest([self.manager.run_id, self.contract, end.isoformat(), role, side]),
                   "role": role, "side": side, "signal_bar_end": end.isoformat(),
                   "signal_available_at": known.isoformat(), "intent_created_at": created.isoformat(), "orders": []}
        if atr is not None:
            attempt["atr20"] = str(atr)
        self.attempts.append(attempt)
        return attempt

    def accept(self, signal, active, created):
        if self.manager.direction == "cash" or not active or signal.bar.end < self.initial_session:
            return
        if self.index:
            flat = self.manager.rollovers[self.index-1]["old_flat_at"]
            if flat is None or signal.bar.end <= datetime.fromisoformat(flat):
                return
        side = self.witness.side
        if self.pending:
            self.pending["reason"] = "SUPERSEDED_BY_CONFIRMED_BAR"
            self.pending = None
        if not self.exit and ((side == 1 and signal.exit_long) or (side == -1 and signal.exit_short)):
            self.exit = self.attempt("CHANNEL_EXIT", signal.bar.end, signal.bar.known, side, created)
        if signal.entry and (signal.entry == 1 or self.manager.direction == "both") and (
                not side or (self.exit and signal.entry != side)):
            self.pending = self.attempt("CHANNEL_ENTRY", signal.bar.end, signal.bar.known, signal.entry, created, signal.atr)

    def unit_cash(self, day, price, side):
        rates = self.rates[day]
        margin = rates["margin" if side == 1 else "short_margin"] * self.multiplier * price
        return margin + fee_per_lot(rates, "OPEN", price, self.multiplier, self.config.commission_multiplier)

    def submit(self, minute, attempt, opening):
        from rqalpha import api

        at, day, side = minute.end, minute.session.day, attempt["side"]
        if self.previous_quote is None or self.previous_quote[0] >= at:
            attempt["reason"] = "PRIOR_PHYSICAL_QUOTE_UNAVAILABLE"
            return
        quote_at, reference = self.previous_quote
        cash = Decimal(str(self.manager.account.cash))
        if opening:
            # Flat account at submission: native free cash, last closed day's equity and zero frozen orders.
            settled = self.manager.equity[-1] if self.manager.equity else None
            equity = Decimal(settled["equity"]) if settled else self.config.initial_capital
            settlement_at = datetime.fromisoformat(settled["at"]) if settled else self.manager.initial_session
            _require(settlement_at < at, "DONCHIAN_PREVIOUS_EQUITY_CLOCK_INVALID")
            attempt.update(prior_settlement_at=settlement_at.isoformat(),
                           prior_settlement_day=settled["trading_day"] if settled else "INITIAL_CAPITAL")
            reserve = self.unit_cash(day, reference+self.config.slippage_ticks*self.tick, side)
            qty = size(equity, cash, Decimal(attempt["atr20"]), self.multiplier, reserve,
                       self.limits[day], self.opened.get(day, 0))
            attempt.update(prior_equity=str(equity), free_cash=str(cash), reserve_per_lot=str(reserve),
                           dated_limits=self.limits[day])
            if not qty:
                attempt["reason"] = "RISK_CASH_OR_LOT_LIMIT"
                return
            effect = "OPEN"
        else:
            lot = self.witness.lots[0]
            effect = "CLOSE_TODAY" if lot.day == day else "CLOSE"
            qty = min(self.limits[day][1], sum(x.quantity for x in self.witness.lots if (x.day == day) == (lot.day == day)))
            if qty < self.limits[day][0]:
                attempt["reason"] = "EXIT_BELOW_MINIMUM"
                return
        buying = (side == 1) == opening
        child = {"candidate_open_at": at.isoformat(), "candidate_bar_end": (at+MINUTE).isoformat(),
                 "side": "BUY" if buying else "SELL", "direction": "LONG" if side == 1 else "SHORT",
                 "position_effect": effect, "quantity": qty, "filled": 0, "sleeve": "channel",
                 "reference_known_at": quote_at.isoformat(), "order_reference_price": str(reference),
                 "free_cash_before": str(cash), "intent_created_at": attempt["intent_created_at"],
                 "ready_after": attempt["ready_after"]}
        attempt.update(trading_day=day.isoformat())
        attempt["orders"].append(child)
        with self.board.freeze(self.contract, reference):
            if opening:
                order = (api.buy_open if buying else api.sell_open)(self.contract, qty)
            else:
                order = (api.buy_close if buying else api.sell_close)(self.contract, qty, close_today=effect=="CLOSE_TODAY")
        if not order:
            child["status"] = "NATIVE_ORDER_REJECTED"
            return
        _require(not isinstance(order, list) and local(order.datetime) == at and order.order_book_id == self.contract,
                 "PLUS_NATIVE_ORDER_IDENTITY_MISMATCH")
        child.update(native_order_at=at.isoformat(), native_order_id=str(order.order_id),
                     native_frozen_price=raw_money(reference, order.frozen_price))
        self.orders[order.order_id] = order, child, attempt

    def guard(self, at):
        for order, child, attempt in self.orders.values():
            _require(child["candidate_bar_end"] == at.isoformat(), "PLUS_NATIVE_ORDER_EXPIRY_CLOCK_MISMATCH")
            minute = self.packet.minutes[at]
            day = minute.session.day
            price, reason = quote(minute, self.packet.days[day], self.tick, self.config.slippage_ticks,
                                  child["side"] == "BUY")
            if child["position_effect"] == "OPEN" and self.unit_cash(day, price, attempt["side"])*child["quantity"] > Decimal(child["free_cash_before"]):
                reason = "CASH_INSUFFICIENT_AT_OPEN"
            child.update(candidate_reference_open=text(minute.open), minute_volume=text(Decimal(minute.volume)),
                         modeled_price=text(price))
            if reason:
                child["candidate_guard"] = reason
                if not order.is_final():
                    self.env.broker.cancel_order(order)

    def advance_signals(self, at, active):
        while self.stream and self.stream[0].known < at:
            signal = self.channel.push(self.stream.popleft())
            if signal is not None:
                self.accept(signal, active, at)

    def drive(self, minute, active, rolling):
        at = minute.end
        self.advance_signals(at, active and not rolling)
        if rolling and self.witness.quantity():
            self.pending = None
            if not self.exit or self.exit["role"] != "ROLL_CLOSE_OLD":
                switch = datetime.fromisoformat(self.manager.rollovers[self.index]["switch_at"])
                self.exit = self.attempt("ROLL_CLOSE_OLD", switch, switch, self.witness.side, at)
        if active and at + MINUTE <= minute.session.end:
            target = self.exit or self.pending
            if target:
                known = datetime.fromisoformat(target["intent_created_at"])
                if self.flat_at is not None:
                    known = max(known, self.flat_at)
                if at > known and (self.exit or not self.witness.quantity()):
                    target["ready_after"] = known.isoformat()
                    self.submit(minute, target, self.exit is None)
                    if self.exit is None:
                        self.pending = None
        self.previous_quote = at+AVAILABILITY, minute.close


class DonchianLeg(ChannelLeg):
    """Do not use the outcome of the just-finished physical minute in that same callback."""

    def submit(self, minute, attempt, opening):
        if not opening and attempt["orders"]:
            previous = attempt["orders"][-1]
            end = datetime.fromisoformat(previous["candidate_bar_end"])
            _require(end <= minute.end and previous["position_effect"] != "OPEN",
                     "DONCHIAN_EXIT_RETRY_UNBOUND")
            ready = max(datetime.fromisoformat(attempt["ready_after"]), end + AVAILABILITY)
            if minute.end <= ready:
                return
            attempt["ready_after"] = ready.isoformat()
        super().submit(minute, attempt, opening)


class ChannelRun(SignedRollover):
    leg_type = DonchianLeg

    def __init__(self, *args, params, direction, inputs):
        self.params, self.direction, self.inputs = params, direction, inputs
        super().__init__(*args)
        _require(self.reporting is None, "DONCHIAN_REPORTING_FEE_UNVERIFIED")

    def fill(self, event):
        leg = self.legs[self.active]
        _require(event.trade.order_book_id == leg.contract and event.trade.order_id in leg.orders,
                 "DONCHIAN_UNEXPECTED_NATIVE_FILL")
        _, child, attempt = leg.orders[event.trade.order_id]
        row = leg.record_native_fill(event)
        at = datetime.fromisoformat(row["native_fill_at"])
        _require(child["filled"] <= leg.packet.minutes[at].volume, "DONCHIAN_MINUTE_CAPACITY_EXCEEDED")
        _require(at > datetime.fromisoformat(row["modeled_fill_at"]) > datetime.fromisoformat(attempt["signal_available_at"]),
                 "DONCHIAN_FILL_CLOCK_INVALID")
        row.update(role=attempt["role"], signal_available_at=attempt["signal_available_at"],
                   intent_created_at=attempt["intent_created_at"],
                   reference_open=child["candidate_reference_open"])
        signed = leg.witness.side*leg.witness.quantity()
        _require(self.positions() == ({leg.contract: signed} if signed else {}), "DONCHIAN_FILL_POSITION_MISMATCH")
        if row["position_effect"] == "OPEN":
            day = date.fromisoformat(row["trading_day"])
            leg.opened[day] = leg.opened.get(day, 0)+row["quantity"]
            if self.active and not self.rollovers[self.active-1]["new_entry"]:
                self.rollovers[self.active-1]["new_entry"] = row
        elif not signed:
            leg.exit = None
            leg.flat_at = at
        self.fills.append(row)

    def handle_bar(self, _, bars):
        at, day = local(self.env.calendar_dt), self.env.trading_dt.date()
        present = [(leg, leg.verify_bar(at, bars[leg.contract])) for leg in self.legs if day in leg.execution_days]
        planned = self.days.get(day)
        old = self.legs[self.active]
        if planned and planned is not old and not self.positions() and not old.orders:
            last = old.fills[-1] if old.fills and old.fills[-1]["role"] == "ROLL_CLOSE_OLD" else None
            switch_at = datetime.fromisoformat(self.rollovers[self.active]["switch_at"])
            self.handoff(max(switch_at, old.flat_at or switch_at), last)
        for leg, minute in present:
            active = planned is not None and leg.index == self.active
            leg.drive(minute, active, active and planned is not leg)

    def pre_settlement(self, event):
        day = self.env.trading_dt.date()
        if day in self.days and self.days[day].index != self.active:
            raise BacktestError("ROLLOVER_INTERRUPTED")
        super().pre_settlement(event)

    def result(self, native):
        result = super().result(native)
        if self.direction == "cash":
            verify_cash_reference(result, self.config.initial_capital)
        return result


def simulate(source, input_sha, params, direction, stress, bundle):
    _require(direction in {"both", "long_only", "cash"}, "DONCHIAN_DIRECTION_INVALID")
    _require(direction != "cash" or (params == VARIANTS[0] and stress == 0),
             "DONCHIAN_CASH_CONTROL_REQUIRES_BASELINE")
    _require(type(stress) is int and 0 <= stress < len(COSTS), "DONCHIAN_COST_INVALID")
    slip, fee = COSTS[stress]
    options = dict(params=params, direction=direction, stress=stress)
    specs, terms = [], {}
    for part in source["segments"]:
        config = NativeConfig(part["contract"], date.fromisoformat(part["warmup"]), date.fromisoformat(part["start"]),
                              date.fromisoformat(part["through"]), Decimal(1000000), Decimal(fee), slip, "historical",
                              signal_frequency=source["frequency"], strategy_id=STRATEGY)
        sessions = {d: windows for d, windows in source["sessions"].items() if part["warmup"] <= d <= part["through"]}
        packet = preflight(config, bundle, sessions=sessions)
        _require(config.contract not in terms, "DONCHIAN_REPEATED_CONTRACT_WINDOWS_UNVERIFIED")
        costs = DatedCosts.load(None, config.contract, execution_days(config, packet),
                                signal_frequency=config.signal_frequency, verified_sessions=packet.sessions)
        specs.append((config, packet, costs))
        terms[config.contract] = costs
    from dataclasses import replace
    config = replace(specs[0][0], end=date.fromisoformat(source["through"]))
    frozen = [{"contract": c.contract, "market_slice": p.slice_hash, "bundle_revision": p.dataset_revision,
               "costs": t.rows_sha256, "cost_file": t.artifact_sha256, "files": p.snapshot()["data_files"]}
              for c, p, t in specs]
    code = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in (
        Path(__file__), Path(__file__).with_name("phase1_donchian_model.py"),
        Path(__file__).with_name("phase1_donchian_inputs.py"))}
    snapshot = dict(strategy_id=STRATEGY, execution_policy_version=POLICY, decision_policy="donchian_close_channel_v1",
                    availability_policy="published_receipt" if config.signal_frequency=="1d" else "completed_plus_2_seconds",
                    money_policy=MONEY_POLICY, physical_contracts=list(terms), inputs=frozen, code=code,
                    native_code_sha256=code_digest("signed_futures"), rollover_code_sha256=rollover_code_digest(),
                    signal_authority_sha256=signal_authority_digest(), **options)
    snapshot["input_sha256"] = digest([input_sha, frozen])
    run_id = digest(snapshot)
    run = ChannelRun(config, run_id, specs, terms, source["segments"], source["rank1"], snapshot, lambda _: None,
                     params=params, direction=direction, inputs=source["segments"])
    try:
        result = run_engine(run)
    except BacktestError as exc:
        if not run.started:
            raise
        # Keep already confirmed callbacks when a later day, rollover or reconciliation fails.
        result = {"diagnostic": exc.code, "native_fills": run.fills, "native_settlements": run.settlements,
                  "attempts": [a for leg in run.legs for a in leg.attempts]}
    result_sha = digest(result)
    return {"run_id": digest([run_id, result_sha]), "configuration_id": run_id,
            "input_manifest_sha256": input_sha, "snapshot": snapshot, "result": result, "result_sha256": result_sha}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path)
    parser.add_argument("destination", type=Path)
    directions = parser.add_mutually_exclusive_group()
    directions.add_argument("--long-only", dest="direction", action="store_const", const="long_only")
    directions.add_argument("--cash-only", dest="direction", action="store_const", const="cash",
                            help="run the native account flat at baseline costs and channel parameters")
    parser.set_defaults(direction="both")
    parser.add_argument("--stress", type=int, choices=range(len(COSTS)), default=0)
    parser.add_argument("--variant", type=int, choices=range(len(VARIANTS)), default=0)
    args = parser.parse_args()
    source = json.loads(args.input.read_bytes())
    _require(digest(source["payload"]) == source["sha256"], "DONCHIAN_INPUT_DIGEST_MISMATCH")
    bundle = Path(os.environ["GUIYI_BACKTEST_PLUS_BUNDLE"])
    with bundle_access(bundle):
        output = simulate(source["payload"], source["sha256"], VARIANTS[args.variant], args.direction, args.stress, bundle)

    encoded = gzip.compress(json.dumps(output, separators=(",", ":")).encode(), mtime=0)
    args.destination.mkdir(parents=True, exist_ok=True)
    artifact = args.destination / (output["run_id"]+".json.gz")
    # Publish a complete immutable artifact. An interrupted process leaves no partial Run.
    import tempfile
    with tempfile.NamedTemporaryFile(dir=artifact.parent) as staged:
        staged.write(encoded)
        staged.flush()
        try:
            os.link(staged.name, artifact)
        except FileExistsError:
            _require(artifact.read_bytes() == encoded, "DONCHIAN_RESULT_ID_CONFLICT")
    if "diagnostic" in output["result"]:
        print(json.dumps(dict(status="interrupted", code=output["result"]["diagnostic"], run_id=output["run_id"])))
        raise SystemExit(2)
    report = output["result"]["report"]
    print(json.dumps(dict(run_id=output["run_id"], result_sha256=output["result_sha256"],
                          fills=len(report["native_fills"]), days=len(report["native_settlements"]))))


if __name__ == "__main__":
    try:
        main()
    except BacktestError as exc:
        print(json.dumps({"status":"excluded", "code":exc.code}))
        raise SystemExit(2)
