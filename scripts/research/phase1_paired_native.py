"""Replay Newow Trend and long-only Donchian through one isolated Plus execution policy."""

from dataclasses import replace
from datetime import date, datetime
from decimal import Decimal
from hashlib import sha256
from pathlib import Path

from app.backtest_center.codec import digest
from app.backtest_center.errors import BacktestError
from app.backtest_center.native_plus import _bar_input, run_engine
from app.backtest_center.native_signal_bars import intraday_endpoints
from app.backtest_center.native_strategy import strategy_for
from app.backtest_center.plus_costs import DatedCosts
from app.backtest_center.plus_inputs import NativeConfig, local, preflight
from app.backtest_center.plus_reconcile import MONEY_POLICY
from app.backtest_center.provenance import code_digest, signal_authority_digest
from app.backtest_center.rollover_identity import rollover_code_digest
from app.backtest_center.rollover_trial import _require
from phase1_donchian_native import COSTS, STRATEGY, ChannelLeg, ChannelRun

TREND = strategy_for("newow_trend")
REGISTRATION = "phase1-p12-newow-trend-vs-donchian-60m-v1"
EXECUTION = "phase1_paired_physical_next_minute_v1"
INITIAL = Decimal(1000000)


def conditions(input_sha, tier):
    ticks, fees = COSTS[tier]
    return {
        "currency": "CNY", "initial_capital": str(INITIAL), "initial_position": "FLAT",
        "risk_fraction": "0.005", "atr_multiple": "2", "atr_bars": 20,
        "direction": "long_only", "interval": "60m", "warmup_bars": TREND.warmup_bars,
        "slippage_ticks": ticks, "commission_multiplier": fees,
        "input_manifest_sha256": input_sha, "execution_policy": EXECUTION,
        "qualification": "DESCRIPTIVE_HISTORICAL",
    }


def execution_calendar(config, packet):
    # Prefix prices warm formulas while the common account starts in cash on the first evaluation day.
    return tuple(day for day in packet.days if day >= config.start)


def typed_bars(config, packet, through, owner):
    ends = intraday_endpoints(packet.sessions, config.signal_frequency)
    rows = []
    for minute in packet.minutes.values():
        if minute.session.day > through:
            break
        rows.append(minute)
        if minute.end in ends:
            yield _bar_input(rows, packet.slice_hash, config, owner)
            rows.clear()
    _require(not rows, "PAIRED_INCOMPLETE_SIGNAL_WINDOW")


class PairedLeg(ChannelLeg):
    def execution_calendar(self, config, packet):
        return execution_calendar(config, packet)

    def __init__(self, manager, index, config, packet, costs, through):
        super().__init__(manager, index, config, packet, costs, through)
        _require(self.warmup >= TREND.warmup_bars, "PAIRED_TREND_WARMUP_INCOMPLETE")
        self.strategy_scope = digest([manager.snapshot["input_sha256"], self.contract])
        self.payloads = iter(typed_bars(config, packet, through, self.strategy_scope))
        self.state = TREND.seed() if manager.is_trend else None
        self.decisions = []
        self.position = self.consumed_fills = 0
        self.process_until(self.initial_session, active=False, callback=False)

    def attempt(self, role, end, known, side, created, atr=None):
        attempt = super().attempt(role, end, known, side, created, atr)
        attempt["contract"] = self.contract
        return attempt

    def advance_signals(self, at, active):
        self.process_until(at, active=active, callback=True)

    def process_until(self, at, *, active, callback):
        while self.stream and (at is None or self.stream[0].known < at):
            bar = self.stream.popleft()
            payload = next(self.payloads)
            raw = payload.bar.bar
            _require(bar.end == local(raw.bar_end) and bar.known == payload.available_at
                     and (bar.high, bar.low, bar.close) == (raw.high, raw.low, raw.close),
                     "PAIRED_FORMULA_INPUT_MISMATCH")
            signal = self.channel.push(bar)
            while self.consumed_fills < len(self.fills):
                fill = self.fills[self.consumed_fills]
                if datetime.fromisoformat(fill["native_fill_at"]) >= bar.known:
                    break
                self.position += fill["quantity"] if fill["side"] == "BUY" else -fill["quantity"]
                self.consumed_fills += 1
            _require(self.position >= 0, "PAIRED_POSITION_PREFIX_INVALID")
            action, exit_long, state, reason, candidate = None, None, None, None, False
            if self.manager.is_trend:
                previous = self.fills[self.consumed_fills - 1] if self.consumed_fills else None
                self.state, decision = TREND.advance(
                    self.state, payload, scope_id=self.strategy_scope, config_revision=self.packet.slice_hash,
                    account_as_of=bar.known, fill_prefix_ref=previous["native_trade_id"] if previous else "initial-flat",
                    position=Decimal(bool(self.position)), position_contract=self.contract,
                )
                action = decision.main_action.value if decision.main_action is not None else None
                state, reason, candidate = decision.state.value, decision.reason, decision.execution_candidate
                if active:
                    self.accept_trend(signal, action, candidate, at)
            elif signal is not None:
                action = "BREAKOUT_LONG" if signal.entry == 1 else None
                exit_long = signal.exit_long
                self.accept(signal, active, at)
            self.decisions.append({
                "contract": self.contract, "end": bar.end.isoformat(), "known_at": bar.known.isoformat(),
                "callback_at": at.isoformat() if callback else None, "eligible": raw.observation_eligible,
                "active": active, "atr20": str(signal.atr) if signal is not None else None,
                "action": action, "exit_long": exit_long, "state": state, "reason": reason,
                "execution_candidate": candidate, "position_known": self.position,
            })

    def accept_trend(self, signal, action, candidate, at):
        if signal is None or signal.bar.end < self.initial_session:
            return
        if self.index:
            flat = self.manager.rollovers[self.index - 1]["old_flat_at"]
            if flat is None or signal.bar.end <= datetime.fromisoformat(flat):
                return
        if self.pending:
            self.pending["reason"] = "SUPERSEDED_BY_CONFIRMED_BAR"
            self.pending = None
        if not candidate:
            return
        side = self.witness.side
        if action == "CLEAR" and side and self.exit is None:
            self.exit = self.attempt("TREND_EXIT", signal.bar.end, signal.bar.known, 1, at)
        elif action == "BUILD" and not side:
            self.pending = self.attempt("TREND_ENTRY", signal.bar.end, signal.bar.known, 1, at, signal.atr)


class PairedRun(ChannelRun):
    leg_type = PairedLeg

    def __init__(self, *args, is_trend, **kwargs):
        self.is_trend = is_trend
        super().__init__(*args, **kwargs)

    def result(self, native):
        for leg in self.legs:
            leg.process_until(None, active=False, callback=False)
            _require(next(leg.payloads, None) is None, "PAIRED_SIGNAL_TRACE_INCOMPLETE")
            for attempt in leg.attempts:
                if not attempt["orders"] and not attempt.get("reason"):
                    attempt["reason"] = "NO_ELIGIBLE_SUBMISSION_BEFORE_TERMINAL_OR_HANDOFF"
        result = super().result(native)
        result["report"]["signal_trace"] = [row for leg in self.legs for row in leg.decisions]
        return result


def prepare_window(source, bundle):
    _require(source["frequency"] == "60m", "PAIRED_INTERVAL_UNVERIFIED")
    specs, terms = [], {}
    for part in source["segments"]:
        config = NativeConfig(part["contract"], date.fromisoformat(part["warmup"]), date.fromisoformat(part["start"]),
                              date.fromisoformat(part["through"]), INITIAL, Decimal(1), 1, "historical",
                              signal_frequency="60m", strategy_id=STRATEGY)
        sessions = {d: w for d, w in source["sessions"].items() if part["warmup"] <= d <= part["through"]}
        packet = preflight(config, bundle, sessions=sessions)
        _require(config.contract not in terms, "DONCHIAN_REPEATED_CONTRACT_WINDOWS_UNVERIFIED")
        costs = DatedCosts.load(None, config.contract, execution_calendar(config, packet),
                                signal_frequency="60m", verified_sessions=packet.sessions)
        specs.append((config, packet, costs))
        terms[config.contract] = costs
    return specs, terms


def simulate(source, input_sha, bundle, tier, is_trend, prepared):
    specs, terms = prepared
    options = conditions(input_sha, tier)
    specs = [(replace(c, slippage_ticks=options["slippage_ticks"],
                      commission_multiplier=Decimal(options["commission_multiplier"])), p, t) for c, p, t in specs]
    config = replace(specs[0][0], end=date.fromisoformat(source["through"]))
    frozen = [{"contract": c.contract, "market_slice": p.slice_hash, "bundle_revision": p.dataset_revision,
               "costs": t.rows_sha256, "cost_file": t.artifact_sha256, "files": p.snapshot()["data_files"]}
              for c, p, t in specs]
    code = {p.name: sha256(p.read_bytes()).hexdigest() for p in (
        Path(__file__), Path(__file__).with_name("phase1_donchian_native.py"),
        Path(__file__).with_name("phase1_donchian_model.py"),
    )}
    snapshot = {
        "registration": REGISTRATION, "strategy_id": TREND.strategy_id if is_trend else STRATEGY,
        "pair_side": "strategy" if is_trend else "baseline",
        "product": source["product"], "frequency": source["frequency"],
        "start": source["since"], "end": source["through"], "conditions": options,
        "formula_version": TREND.formula_version if is_trend else STRATEGY,
        "profile_id": TREND.profile_id if is_trend else "donchian_20_10_long_only_v1",
        "decision_policy": TREND.decision_policy if is_trend else "donchian_close_channel_v1",
        "execution_policy_version": EXECUTION, "availability_policy": "completed_plus_2_seconds",
        "money_policy": MONEY_POLICY, "physical_contracts": list(terms), "inputs": frozen, "code": code,
        "native_code_sha256": code_digest("luyao_mechanical"), "newow_code_sha256": code_digest(TREND.strategy_id),
        "rollover_code_sha256": rollover_code_digest(), "signal_authority_sha256": signal_authority_digest(),
        "direction": "long_only", "params": (20, 10), "stress": tier,
        "input_sha256": digest([input_sha, frozen]),
    }
    configuration_id = digest(snapshot)
    run = PairedRun(config, configuration_id, specs, terms, source["segments"], source["rank1"], snapshot,
                    lambda _: None, params=(20, 10), direction="long_only", inputs=source["segments"], is_trend=is_trend)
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
