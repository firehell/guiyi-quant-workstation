"""Replay frozen Newow Trend and Main Rise 30m/60m inputs in independent Plus accounts."""

import argparse
from collections import defaultdict, deque
from concurrent.futures import ProcessPoolExecutor
from dataclasses import replace
from datetime import date, datetime
from decimal import Decimal
import fcntl
from hashlib import sha256
from itertools import repeat
import json
import os
from pathlib import Path
import re
import sys

from app.api.workstation_settings import PLUS, PROFILE, profile
from app.backtest_center import cffex_reporting
from app.backtest_center.codec import digest
from app.backtest_center.errors import BacktestError
from app.backtest_center.native_plus import AVAILABILITY, run_engine
from app.backtest_center.native_products import GUIDED_PRODUCTS
from app.backtest_center.native_signal_bars import intraday_endpoints, next_intraday_open
from app.backtest_center.native_strategy import strategy_for
from app.backtest_center.plus_bundle_access import bundle_access
from app.backtest_center.plus_costs import CFFEX_INDEX_PRODUCTS, DatedCosts
from app.backtest_center.plus_inputs import MINUTE, NativeConfig, local, preflight
from app.backtest_center.plus_reconcile import MONEY_POLICY, ZERO
from app.backtest_center.provenance import code_digest, signal_authority_digest
from app.backtest_center.rollover_identity import rollover_code_digest
from app.backtest_center.rollover_native import NativeRollover
from app.backtest_center.rollover_trial import _require
from app.runtime_handover import runtime_directory
from phase1_donchian_model import Bar, Channel
from phase1_donchian_native import COSTS, quantity_limits
from phase1_paired_native import INITIAL, PairedLeg, PairedRun, execution_calendar, typed_bars
from phase1_paired_run import write_json


STRATEGIES = {"newow_trend": "TREND", "newow_main_rise": "MAIN_RISE"}
WINDOWS = {"year": ("2025-01-02", "2025-12-31"), "scope": ("2026-11-16", "2026-12-01")}
FREQUENCIES = frozenset({"30m", "60m"})
WARMUP = max(strategy_for(strategy).warmup_bars for strategy in STRATEGIES)
REGISTRATION = "newow-trend-main-rise-30m-60m-202612-v1"
EXECUTION = "newow_period_physical_same_session_v1"
_RUN_ID = re.compile(r"[a-f0-9]{64}\Z")
_ABSENT_COST = {"PLUS_COST_PROFILE_COVERAGE_MISSING", "PLUS_POINT_IN_TIME_TRADING_PARAMETERS_UNAVAILABLE"}


def dated_costs(bundle, config, packet):
    configured = os.environ.get("GUIYI_BACKTEST_PLUS_COST_PROFILE")
    if not configured:
        configured = profile(runtime_directory() / PROFILE)[0].get("GUIYI_BACKTEST_PLUS_COST_PROFILE")
    path = Path(configured).expanduser() if configured else None
    exchange = GUIDED_PRODUCTS[config.product].exchange
    if config.product in CFFEX_INDEX_PRODUCTS:
        cffex = os.environ.get("GUIYI_NEWOW_PERIOD_CFFEX_COST_INDEX")
        if cffex:
            path = Path(cffex).expanduser()
        _require(path is not None and path.name == "index.json", "NEWOW_PERIOD_PINNED_CFFEX_COST_INDEX_MISSING")
    elif exchange in {"DCE", "CZCE", "GFEX", "INE"} or config.product == "ao":
        path = bundle.parent / "historical-terms-2023-2026-v2" / "index.json"
        if not path.is_file():
            path = None
    days = execution_calendar(config, packet)
    options = {"signal_frequency": config.signal_frequency, "verified_sessions": packet.sessions,
               "minimum_order_size": True}
    try:
        return DatedCosts.load(path, config.contract, days, **options)
    except BacktestError as exc:
        if path is None or config.product in CFFEX_INDEX_PRODUCTS or exc.code not in _ABSENT_COST:
            raise
        # If the archive omits the whole dated slice, re-open the reviewed
        # exchange package directly. Reject a conflict with an available archive.
        return DatedCosts.load(None, config.contract, days, **options)


def period_limits(config, packet, costs, days):
    _require(costs.order_policy is None, "NEWOW_PERIOD_DATED_LIMIT_ORDER_EXECUTION_UNSUPPORTED")
    if costs.quantity_limits or not costs.minimum_market_bounds:
        limits = quantity_limits(costs, days)
        return limits, {day: limits[day][0] for day in days}, {day: limits[day][2] for day in days}
    close_minima = {day: costs.minimum_market_bounds[day][1] for day in days}
    exchange = GUIDED_PRODUCTS[config.product].exchange.lower()
    if exchange == "cffex":
        _require(costs.opening_budget is not None, "NEWOW_PERIOD_DATED_DAILY_GROSS_LIMIT_UNVERIFIED")
        caps = {day: costs.opening_budget.days[day][1] for day in days}
    else:
        # read the same hash-verified exchange evidence DatedCosts checked;
        # use the dated market order range and gross cap independently.
        encoded = costs.path.read_bytes()
        _require(sha256(encoded).hexdigest() == (costs.order_terms_sha256 or costs.artifact_sha256),
                 "PLUS_COST_PROFILE_CHANGED_DURING_RUN")
        sources = json.loads(encoded)["evidence"]
        market = sources.get(exchange + "_market_order_quantity", {})
        _require(exchange + "_order_report_fee" in sources and "separate_daily_opening_limit" in market,
                 "NEWOW_PERIOD_DATED_REPORTING_OR_ORDER_LIMIT_UNVERIFIED")
        separate = market["separate_daily_opening_limit"]
        if isinstance(separate, dict):
            separate = separate[costs.contract]
        if separate is not None:
            value = Decimal(str(separate))
            _require(value > 0 and value == int(value), "NEWOW_PERIOD_DATED_DAILY_GROSS_LIMIT_UNVERIFIED")
            caps = dict.fromkeys(days, int(value))
        else:
            field = {"czce": "clearing_limit", "gfex": "gross_daily_client_open_cap"}.get(exchange)
            _require(field is not None, "NEWOW_PERIOD_DATED_DAILY_GROSS_LIMIT_UNVERIFIED")
            review = sources[exchange + "_daily_opening_limit"]["trading_days"]
            caps = {day: int(str(value).replace(",", "")) if value not in (None, "") else None
                    for day in days for value in (review[day.isoformat()][field],)}
    sessions = defaultdict(list)
    for session in packet.sessions:
        if session.day in caps and caps[session.day] is None:
            sessions[session.day].append(session)
    limits = {}
    for day in days:
        lower, _, upper = costs.minimum_market_bounds[day]
        cap = caps[day]
        if cap is None:
            # When there is no exchange daily cap, the executable slots times
            # the reviewed per-order maximum is the mechanical day capacity.
            slots = sum(next_intraday_open(end + AVAILABILITY, session.end, delay=1) is not None
                        for session in sessions[day] for end in intraday_endpoints((session,), config.signal_frequency))
            cap = slots * upper
        limits[day] = (lower, upper, cap)
    return limits, close_minima, caps


class PeriodLeg(PairedLeg):
    def __init__(self, manager, index, config, packet, costs, through):
        self.manager, self.index, self.config = manager, index, config
        self.contract, self.packet, self.costs, self.through = config.contract, packet, costs, through
        self.execution_days = execution_calendar(config, packet)
        self.engine_start = self.execution_days[0]
        self.initial_session = next(s.start for s in packet.sessions if s.day >= config.start)
        self.orders, self.fills, self.attempts, self.markers, self.bars = {}, [], [], [], []
        self.visited = iter(m.end for m in packet.minutes.values() if m.session.day >= self.engine_start)
        self.limits, self.close_minima, self.published_caps = period_limits(config, packet, costs, self.execution_days)
        self.channel = Channel()
        self.strategy_scope = digest([manager.snapshot["input_sha256"], self.contract])
        payloads = list(typed_bars(config, packet, through, self.strategy_scope))
        expected = manager.inputs[index]["signal_bars"]
        _require(len(payloads) == len(expected), "NEWOW_PERIOD_SIGNAL_COVERAGE_MISMATCH")
        self.stream = deque()
        for item, (end, *prices) in zip(payloads, expected, strict=True):
            raw = item.bar.bar
            end = local(datetime.fromisoformat(end))
            _require(end == local(raw.bar_end) and tuple(map(Decimal, prices)) ==
                     (raw.open, raw.high, raw.low, raw.close), "NEWOW_PERIOD_CANONICAL_NATIVE_SIGNAL_MISMATCH")
            self.stream.append(Bar(end, item.available_at, raw.high, raw.low, raw.close))
        self.warmup = sum(b.end < self.initial_session for b in self.stream)
        _require(self.warmup >= WARMUP, "NEWOW_PERIOD_WARMUP_INCOMPLETE")
        self.payloads = iter(payloads)
        self.state = manager.strategy.seed()
        self.pending = self.exit = self.flat_at = self.previous_quote = None
        self.opened, self.decisions = {}, []
        self.position = self.consumed_fills = 0
        self.process_until(self.initial_session, active=False, callback=False)

    def process_until(self, at, *, active, callback):
        while self.stream and (at is None or self.stream[0].known < at):
            bar = self.stream.popleft()
            payload = next(self.payloads)
            atr = self.channel.push(bar)
            while self.consumed_fills < len(self.fills):
                fill = self.fills[self.consumed_fills]
                if datetime.fromisoformat(fill["native_fill_at"]) >= bar.known:
                    break
                self.position += fill["quantity"] if fill["side"] == "BUY" else -fill["quantity"]
                self.consumed_fills += 1
            _require(self.position >= 0, "NEWOW_PERIOD_POSITION_PREFIX_INVALID")
            previous = self.fills[self.consumed_fills - 1] if self.consumed_fills else None
            self.state, decision = self.manager.strategy.advance(
                self.state, payload, scope_id=self.strategy_scope, config_revision=self.packet.slice_hash,
                account_as_of=bar.known, fill_prefix_ref=previous["native_trade_id"] if previous else "initial-flat",
                position=Decimal(bool(self.position)), position_contract=self.contract,
            )
            action = decision.main_action.value if decision.main_action is not None else None
            eligible = payload.bar.bar.observation_eligible
            if active and eligible and decision.execution_candidate:
                _require(atr is not None and action in ("BUILD", "CLEAR"), "NEWOW_PERIOD_ACTION_UNVERIFIED")
                self.accept_action(atr, action, at)
            self.decisions.append({
                "contract": self.contract, "end": bar.end.isoformat(), "known_at": bar.known.isoformat(),
                "callback_at": at.isoformat() if callback else None, "eligible": eligible,
                "active": active and eligible, "atr20": str(atr.atr) if atr is not None else None,
                "action": action, "state": decision.state.value, "reason": decision.reason,
                "decision_id": decision.decision_id, "formula_versions": decision.formula_versions,
                "position_known": self.position, "execution_candidate": decision.execution_candidate,
                "hints": [{"id": hint.hint_id, "kind": hint.kind, "known_at": hint.known_at.isoformat(),
                           "quantity_effect": hint.quantity_effect} for hint in getattr(decision, "hints", ())],
            })

    def accept_action(self, signal, action, at):
        end, known = signal.bar.end, signal.bar.known
        if self.index:
            flat = self.manager.rollovers[self.index - 1]["old_flat_at"]
            if flat is None or end <= datetime.fromisoformat(flat):
                return
        opening = action == "BUILD"
        role = STRATEGIES[self.manager.strategy.strategy_id] + ("_ENTRY" if opening else "_EXIT")
        if self.exit:
            return  # A confirmed exit remains in force until account inventory is flat.
        attempt = self.attempt(role, end, known, 1, at, signal.atr if opening else None)
        attempt["ready_after"] = attempt["intent_created_at"]
        if bool(self.witness.quantity()) == opening:
            attempt["reason"] = "POSITION_CHANGED_AFTER_SIGNAL_AVAILABLE"
            return
        if not opening:
            self.exit = attempt
            return
        session = self.packet.minutes[end].session
        candidate = next_intraday_open(known, session.end, delay=1)
        if candidate is None:
            attempt["reason"] = "NO_ELIGIBLE_SAME_SESSION_OPEN"
            return
        _require(candidate == at + MINUTE and self.packet.minutes[at].session == session,
                 "NEWOW_PERIOD_OPEN_CLOCK_MISMATCH")
        self.pending = candidate, attempt

    def submit(self, minute, attempt, opening):
        day = minute.session.day
        if opening:
            attempt["published_gross_open_limit"] = self.published_caps[day]
            super().submit(minute, attempt, True)
            return
        limits = self.limits[day]
        self.limits[day] = (self.close_minima[day], limits[1], limits[2])
        try:
            super().submit(minute, attempt, False)
        finally:
            self.limits[day] = limits

    def drive(self, minute, active, rolling):
        at = minute.end
        self.advance_signals(at, active and not rolling)
        if rolling and self.witness.quantity():
            if not self.exit or self.exit["role"] != "ROLL_CLOSE_OLD":
                if self.exit and not self.exit["orders"]:
                    self.exit["reason"] = "SUPERSEDED_BY_ROLLOVER_EXIT"
                switch = datetime.fromisoformat(self.manager.rollovers[self.index]["switch_at"])
                self.exit = self.attempt("ROLL_CLOSE_OLD", switch, switch, 1, at)
                self.exit["ready_after"] = self.exit["intent_created_at"]
        if active and not rolling and self.pending:
            candidate, attempt = self.pending
            if candidate == at:
                self.pending = None
                self.submit(minute, attempt, True)
            else:
                _require(at < candidate, "NEWOW_PERIOD_OPEN_CALLBACK_MISSING")
        if active and self.exit and at + MINUTE <= minute.session.end and self.previous_quote and not self.orders:
            created = datetime.fromisoformat(self.exit["intent_created_at"])
            if at > created:
                self.submit(minute, self.exit, False)
        self.previous_quote = at + AVAILABILITY, minute.close


class PeriodRun(PairedRun):
    leg_type = PeriodLeg

    def __init__(self, *args, strategy, inputs):
        self.strategy, self.inputs = strategy, inputs
        self.direction = "long_only"
        # ChannelRun disallows CFFEX reporting. This experiment binds the same
        # native reporting callbacks as the regular physical rollover adapter.
        NativeRollover.__init__(self, *args)

    def init(self, context):
        super().init(context)
        if self.reporting is not None:
            from rqalpha.core.events import EVENT

            self.reporting.bind(self.account)
            for kind, callback in ((EVENT.ORDER_CREATION_PASS, self.reporting.submit),
                                   (EVENT.ORDER_CANCELLATION_PASS, self.reporting.cancel)):
                self.env.event_bus.add_listener(kind, self.checked(self._reporting_callback(callback)))
            self.env.event_bus.add_listener(EVENT.ORDER_UNSOLICITED_UPDATE, self.checked(self._reporting_implicit_cancel))

    def fill(self, event):
        super().fill(event)
        if self.reporting is not None:
            leg, day, fill = self.legs[self.active], self.env.trading_dt.date(), self.fills[-1]
            self.reporting.trade(day, leg.contract, str(event.trade.order_id))
            cash = Decimal(str(self.account.cash))
            if fill["position_effect"] == "OPEN":
                margin = Decimal(fill["price"]) * leg.multiplier * fill["quantity"] * leg.rates[day]["margin"]
                cash = min(cash, cash + Decimal(str(self.account.margin)) - margin)
            self.reporting.verify_intraday_cash(day, cash)

    def pre_settlement(self, event):
        super().pre_settlement(event)
        if self.reporting is not None:
            self.reporting_reserve = self.reporting.minimum_cash_after_reserve
            self.reporting_amounts, self.reporting_details = self.reporting.prepare(self.env.trading_dt.date())

    def post_settlement(self, event):
        if self.reporting is not None:
            self.reporting.confirm(self.account)
            self.legs[self.active].witness.realized_cash -= sum(self.reporting_amounts.values(), ZERO)
        super().post_settlement(event)
        self.reporting_amounts = self.reporting_details = self.reporting_reserve = None


def prepare_window(source, bundle):
    frequency = source["frequency"]
    _require(frequency in FREQUENCIES and bool(source["segments"]), "NEWOW_PERIOD_INPUT_UNVERIFIED")
    specs, terms = [], {}
    for part in source["segments"]:
        config = NativeConfig(part["contract"], date.fromisoformat(part["warmup"]), date.fromisoformat(part["start"]),
                              date.fromisoformat(part["through"]), INITIAL, Decimal(1), 1, "historical",
                              signal_frequency=frequency)
        _require(config.product == source["product"] and config.contract not in terms,
                 "NEWOW_PERIOD_PHYSICAL_CONTRACT_UNVERIFIED")
        sessions = {day: windows for day, windows in source["sessions"].items() if part["warmup"] <= day <= part["through"]}
        packet = preflight(config, bundle, sessions=sessions)
        costs = dated_costs(bundle, config, packet)
        specs.append((config, packet, costs))
        terms[config.contract] = costs
    return specs, terms


def conditions(source, input_sha, tier):
    ticks, fees = COSTS[tier]
    return {"currency": "CNY", "initial_capital": str(INITIAL), "initial_position": "FLAT",
            "risk_fraction": "0.005", "atr_multiple": "2", "atr_bars": 20, "direction": "long_only",
            "interval": source["frequency"], "warmup_bars": WARMUP, "slippage_ticks": ticks,
            "commission_multiplier": fees, "input_manifest_sha256": input_sha, "execution_policy": EXECUTION,
            "qualification": "DESCRIPTIVE_HISTORICAL"}


def execution_code():
    here = Path(__file__).resolve()
    files = (here, here.with_name("phase1_paired_native.py"), here.with_name("phase1_donchian_native.py"),
             here.with_name("phase1_donchian_model.py"),
             Path(cffex_reporting.__file__).resolve())
    return {"code": {path.name: sha256(path.read_bytes()).hexdigest() for path in files},
            "native_code_sha256": code_digest("luyao_mechanical"),
            "rollover_code_sha256": rollover_code_digest(), "signal_authority_sha256": signal_authority_digest()}


def simulate(source, input_sha, bundle, tier, strategy_id, prepared, *, code=None):
    strategy = strategy_for(strategy_id)
    _require(strategy_id in STRATEGIES and strategy.selects(source["frequency"]), "NEWOW_PERIOD_STRATEGY_UNVERIFIED")
    scope = next((name for name, bounds in WINDOWS.items() if bounds == (source["since"], source["through"])), None)
    _require(scope is not None, "NEWOW_PERIOD_WINDOW_UNREGISTERED")
    specs, terms = prepared
    options = conditions(source, input_sha, tier)
    specs = [(replace(config, slippage_ticks=options["slippage_ticks"], strategy_id=strategy_id,
                      commission_multiplier=Decimal(options["commission_multiplier"])), packet, costs)
             for config, packet, costs in specs]
    config = replace(specs[0][0], end=date.fromisoformat(source["through"]))
    frozen = [{"contract": c.contract, "market_slice": packet.slice_hash, "bundle_revision": packet.dataset_revision,
               "costs": costs.rows_sha256, "cost_file": costs.artifact_sha256, "files": packet.snapshot()["data_files"]}
              for c, packet, costs in specs]
    snapshot = {"registration": REGISTRATION, "scope": scope, "strategy_id": strategy_id,
                "product": source["product"], "frequency": source["frequency"], "start": source["since"],
                "end": source["through"], "conditions": options,
                "formula_version": strategy.formula_version, "profile_id": strategy.profile_id,
                "decision_policy": strategy.decision_policy, "execution_policy_version": EXECUTION,
                "availability_policy": "completed_plus_2_seconds", "money_policy": MONEY_POLICY,
                "physical_contracts": list(terms), "inputs": frozen, "direction": "long_only", "stress": tier,
                "input_sha256": digest([input_sha, frozen]), "newow_code_sha256": code_digest(strategy_id),
                **(code if code is not None else execution_code())}
    if source["product"] in CFFEX_INDEX_PRODUCTS:
        snapshot["order_reporting_policy"] = cffex_reporting.POLICY
    configuration_id = digest(snapshot)
    run = PeriodRun(config, configuration_id, specs, terms, source["segments"], source["rank1"], snapshot,
                    lambda _: None, strategy=strategy, inputs=source["segments"])
    try:
        result = run_engine(run)
    except BacktestError as exc:
        if not run.started:
            raise
        result = {"diagnostic": exc.code, "native_fills": run.fills, "native_settlements": run.settlements,
                  "attempts": [a for leg in run.legs for a in leg.attempts],
                  "signal_trace": [row for leg in run.legs for row in leg.decisions]}
    result_sha = digest(result)
    return {"run_id": digest([configuration_id, result_sha]), "configuration_id": configuration_id,
            "input_manifest_sha256": input_sha, "snapshot": snapshot, "result": result, "result_sha256": result_sha}


def read_original(folder, row, input_sha, strategy_id, tier):
    run_id = row["id"]
    _require(bool(_RUN_ID.fullmatch(run_id)) and row["artifact"] == run_id + ".json",
             "NEWOW_PERIOD_ARTIFACT_ID_INVALID")
    original = json.loads((folder / row["artifact"]).read_bytes())
    snapshot, result = original["snapshot"], original["result"]
    _require(original["run_id"] == run_id and original["input_manifest_sha256"] == input_sha
             and snapshot["strategy_id"] == strategy_id and snapshot["stress"] == tier
             and snapshot["conditions"]["input_manifest_sha256"] == input_sha
             and digest(snapshot) == original["configuration_id"] and digest(result) == original["result_sha256"]
             and digest([original["configuration_id"], original["result_sha256"]]) == run_id,
             "NEWOW_PERIOD_ARTIFACT_ID_INVALID")
    return original


def replay_window(path, tiers, strategies, retry_incomplete):
    state_path = path.with_name(path.name.removesuffix("-input.json") + "-execution-state.json")
    envelope = json.loads(path.read_bytes())
    payload, input_sha = envelope["payload"], envelope["sha256"]
    _require(digest(payload) == input_sha, "NEWOW_PERIOD_INPUT_DIGEST_MISMATCH")
    scope = next((name for name, bounds in WINDOWS.items() if bounds == (payload["since"], payload["through"])), None)
    _require(scope is not None and payload["frequency"] in FREQUENCIES
             and path.name == f"{scope}-{payload['product']}-{payload['frequency']}-input.json",
             "NEWOW_PERIOD_INPUT_NAME_MISMATCH")
    code = execution_code()
    execution_sha = digest(code)
    bundle = Path(os.environ["GUIYI_BACKTEST_PLUS_BUNDLE"])
    with state_path.with_suffix(".lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise BacktestError("NEWOW_PERIOD_EXECUTION_ALREADY_RUNNING") from None
        old = json.loads(state_path.read_bytes()) if state_path.exists() else {}
        if old:
            _require(old["input_sha256"] == input_sha, "NEWOW_PERIOD_STATE_INPUT_CHANGED")
        originals = old.get("originals_by_tier", {}) if old.get("execution_sha256") == execution_sha else {}
        state = {"status": "RUNNING", "input_sha256": input_sha, "execution_sha256": execution_sha,
                 "originals_by_tier": originals}
        pending = []
        for tier in tiers:
            for strategy in strategies:
                row = originals.get(str(tier), {}).get(strategy)
                if row is None or (retry_incomplete and row["status"] != "COMPLETE"):
                    pending.append((tier, strategy))
                elif "artifact" in row:
                    read_original(path.parent, row, input_sha, strategy, tier)
        if pending:
            write_json(state_path, state)
            with bundle_access(bundle):
                reason = None
                try:
                    prepared = prepare_window(payload, bundle)
                except BacktestError as exc:
                    reason = exc.code
                for tier, strategy in pending:
                    row = {"status": "EVIDENCE_INSUFFICIENT", "reason": reason}
                    if reason is None:
                        try:
                            native = simulate(payload, input_sha, bundle, tier, strategy, prepared, code=code)
                        except BacktestError as exc:
                            row["reason"] = exc.code
                        else:
                            artifact = native["run_id"] + ".json"
                            write_json(path.parent / artifact, native, immutable=True)
                            diagnostic = native["result"].get("diagnostic")
                            row = {"id": native["run_id"], "artifact": artifact, "status": "COMPLETE"}
                            if diagnostic:
                                row.update(status="EVIDENCE_INSUFFICIENT", reason=diagnostic)
                    originals.setdefault(str(tier), {})[strategy] = row
                    write_json(state_path, state)
                    print(json.dumps(dict(input=path.name, tier=tier, strategy=strategy, **row)), flush=True)
        state["status"] = "COMPLETE" if all(set(originals.get(str(tier), {})) == STRATEGIES.keys()
                                            for tier in range(len(COSTS))) else "PARTIAL"
        write_json(state_path, state)


def launch():
    runner = Path(__file__).resolve()
    root = runner.parents[2]
    values, _ = profile(runtime_directory() / PROFILE)
    env = {**os.environ, **{name: values[name] for name in PLUS}, "PYTHONDONTWRITEBYTECODE": "1",
           "PYTHONPATH": os.pathsep.join(str(root / path) for path in ("services/quant-api", "packages/quant-core"))}
    executable = values["GUIYI_BACKTEST_PLUS_PYTHON"]
    os.execve(executable, [executable, "-u", str(runner), "--native", *sys.argv[1:]], env)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--native", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("input", type=Path, nargs="+")
    parser.add_argument("--tier", type=int, choices=range(len(COSTS)), action="append")
    parser.add_argument("--strategy", choices=tuple(STRATEGIES), action="append")
    parser.add_argument("--workers", type=int, default=1)
    parser.add_argument("--retry-incomplete", action="store_true")
    args = parser.parse_args()
    tiers = tuple(dict.fromkeys(args.tier if args.tier is not None else range(len(COSTS))))
    strategies = tuple(dict.fromkeys(args.strategy if args.strategy is not None else STRATEGIES))
    paths = tuple(dict.fromkeys(path.resolve() for path in args.input))
    if not 1 <= args.workers <= 8:
        parser.error("--workers must be in 1..8")
    if args.workers == 1:
        for path in paths:
            replay_window(path, tiers, strategies, args.retry_incomplete)
    else:
        with ProcessPoolExecutor(max_workers=args.workers) as pool:
            list(pool.map(replay_window, paths, repeat(tiers), repeat(strategies), repeat(args.retry_incomplete)))


if __name__ == "__main__":
    if "--native" not in sys.argv:
        launch()
    main()
