"""Run the annual SI windows with separate ownership for repeated rank-one tenures."""

import argparse
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor
from dataclasses import replace
from datetime import date
from decimal import Decimal
import fcntl
from hashlib import sha256
from itertools import repeat
import json
import os
from pathlib import Path
import sys
from types import SimpleNamespace

from app.backtest_center.codec import digest
from app.backtest_center.errors import BacktestError
from app.backtest_center.native_plus import run_engine
from app.backtest_center.native_strategy import strategy_for
from app.backtest_center.plus_bundle_access import bundle_access
from app.backtest_center.plus_inputs import NativeConfig, preflight
from app.backtest_center.plus_reconcile import MONEY_POLICY
from app.backtest_center.provenance import code_digest
from app.backtest_center.rollover_trial import _require
from newow_period_native import (
    COSTS,
    EXECUTION,
    FREQUENCIES,
    INITIAL,
    REGISTRATION,
    STRATEGIES,
    WINDOWS,
    PeriodLeg,
    PeriodRun,
    conditions,
    dated_costs,
    execution_calendar,
    execution_code,
    period_limits,
    read_original,
    write_json,
)


OWNERSHIP_POLICY = "rank1_physical_contract_activation_segment_v1"


def leg_input(input_sha, part):
    return digest([input_sha, part["contract"], part["start"], part["end"]])


def leg_scope(input_sha, part):
    return digest([leg_input(input_sha, part), part["contract"]])


class ReentryLeg(PeriodLeg):
    def __init__(self, manager, index, config, packet, costs, through):
        # Warm the unmodified shared leg under an activation-level scope.
        # Reconnect to the real account manager before any native callbacks.
        source = manager.inputs[index]
        segment = leg_input(manager.snapshot["input_sha256"], source)
        prefix = SimpleNamespace(snapshot={"input_sha256": segment}, inputs=manager.inputs, strategy=manager.strategy)
        self.owner_evidence = {"leg_index": index, "segment_id": leg_scope(manager.snapshot["input_sha256"], source)}
        super().__init__(prefix, index, config, packet, costs, through)
        self.manager = manager
        _require(self.strategy_scope == self.owner_evidence["segment_id"], "NEWOW_PERIOD_REENTRY_SCOPE_CONFLICT")

    def process_until(self, at, *, active, callback):
        before = len(self.decisions)
        super().process_until(at, active=active, callback=callback)
        for row in self.decisions[before:]:
            row.update(self.owner_evidence)

    def attempt(self, role, end, known, side, created, atr=None):
        attempt = super().attempt(role, end, known, side, created, atr)
        attempt.update(self.owner_evidence)
        attempt["signal_id"] = digest([attempt["signal_id"], self.strategy_scope])
        return attempt


class ReentryRun(PeriodRun):
    leg_type = ReentryLeg

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for index, roll in enumerate(self.rollovers):
            old, new = self.legs[index], self.legs[index + 1]
            roll.update(old_leg_index=old.index, new_leg_index=new.index,
                        old_segment_id=old.strategy_scope, new_segment_id=new.strategy_scope)

    def fill(self, event):
        leg = self.legs[self.active]
        super().fill(event)
        self.fills[-1].update(leg.owner_evidence)

    def post_settlement(self, event):
        super().post_settlement(event)
        day = self.env.trading_dt.date()
        if day in self.days:
            leg = self.legs[self.active]
            settlement = self.settlements[-1]
            settlement.update(leg.owner_evidence)
            marked = [leg] if not leg.index or day != leg.config.start else [self.legs[leg.index - 1], leg]
            for row, owner in zip(settlement["marks"], marked, strict=True):
                _require(row["contract"] == owner.contract, "NEWOW_PERIOD_REENTRY_SETTLEMENT_OWNER_CONFLICT")
                row.update(owner.owner_evidence)


def prepare_reentry(source, bundle):
    frequency = source["frequency"]
    _require(source["product"] == "si" and frequency in FREQUENCIES
             and (source["since"], source["through"]) == WINDOWS["year"], "NEWOW_PERIOD_REENTRY_INPUT_UNVERIFIED")
    specs, by_contract = [], defaultdict(list)
    for part in source["segments"]:
        config = NativeConfig(part["contract"], date.fromisoformat(part["warmup"]), date.fromisoformat(part["start"]),
                              date.fromisoformat(part["through"]), INITIAL, Decimal(1), 1, "historical",
                              signal_frequency=frequency)
        _require(config.product == source["product"], "NEWOW_PERIOD_REENTRY_PHYSICAL_CONTRACT_UNVERIFIED")
        sessions = {day: rows for day, rows in source["sessions"].items() if part["warmup"] <= day <= part["through"]}
        packet = preflight(config, bundle, sessions=sessions)
        costs = dated_costs(bundle, config, packet)
        spec = config, packet, costs
        specs.append(spec)
        by_contract[config.contract].append(spec)
    _require(any(len(takes) > 1 for takes in by_contract.values()), "NEWOW_PERIOD_REENTRY_MISSING_REPEATED_CONTRACT")
    routes = {}
    for contract, takes in by_contract.items():
        config, packet, costs = takes[0]
        if len(takes) == 1:
            routes[contract] = costs
            continue
        days, sessions = {}, []
        for leg_config, leg_packet, _ in takes:
            trading_days = execution_calendar(leg_config, leg_packet)
            _require(not days.keys() & set(trading_days), "NEWOW_PERIOD_REENTRY_OVERLAPPING_SAME_CONTRACT")
            days.update((day, leg_packet.days[day]) for day in trading_days)
            sessions.extend(s for s in leg_packet.sessions if s.day in trading_days)
        union = replace(packet, days=days, sessions=tuple(sessions))
        route = dated_costs(bundle, config, union)
        route_bounds = period_limits(config, union, route, tuple(days))
        for leg_config, leg_packet, leg_costs in takes:
            trading_days = execution_calendar(leg_config, leg_packet)
            leg_bounds = period_limits(leg_config, leg_packet, leg_costs, trading_days)
            _require(all(route.rows[day] == leg_costs.rows[day]
                         and route.margin_at_settlement[day] == leg_costs.margin_at_settlement[day]
                         and all(combined[day] == sliced[day] for combined, sliced in zip(route_bounds, leg_bounds))
                         for day in trading_days), "NEWOW_PERIOD_REENTRY_COST_ROUTE_CONFLICT")
        routes[contract] = route
    return specs, routes


def source_identity():
    code = execution_code()
    path = Path(__file__).resolve()
    code["code"][path.name] = sha256(path.read_bytes()).hexdigest()
    return code


def simulate(source, input_sha, tier, strategy_id, prepared, code):
    strategy = strategy_for(strategy_id)
    options = conditions(source, input_sha, tier)
    specs, terms = prepared
    specs = [(replace(config, slippage_ticks=options["slippage_ticks"], strategy_id=strategy_id,
                      commission_multiplier=Decimal(options["commission_multiplier"])), packet, costs)
             for config, packet, costs in specs]
    config = replace(specs[0][0], end=date.fromisoformat(source["through"]))
    frozen = [{"contract": c.contract, "market_slice": packet.slice_hash, "bundle_revision": packet.dataset_revision,
               "costs": costs.rows_sha256, "cost_file": costs.artifact_sha256, "files": packet.snapshot()["data_files"]}
              for c, packet, costs in specs]
    physical_sha = digest([input_sha, frozen])
    for i, (item, part) in enumerate(zip(frozen, source["segments"], strict=True)):
        item.update(leg_index=i, segment_id=leg_scope(physical_sha, part), start=part["start"], end=part["end"])
    snapshot = {"registration": REGISTRATION, "scope": "year", "strategy_id": strategy_id,
                "product": source["product"], "frequency": source["frequency"], "start": source["since"],
                "end": source["through"], "conditions": options, "formula_version": strategy.formula_version,
                "profile_id": strategy.profile_id, "decision_policy": strategy.decision_policy,
                "execution_policy_version": EXECUTION, "rollover_ownership_policy": OWNERSHIP_POLICY,
                "availability_policy": "completed_plus_2_seconds", "money_policy": MONEY_POLICY,
                "physical_contracts": list(terms), "inputs": frozen, "direction": "long_only", "stress": tier,
                "input_sha256": physical_sha, "newow_code_sha256": code_digest(strategy_id),
                "routing_costs": {symbol: cost.rows_sha256 for symbol, cost in terms.items()}, **code}
    config_id = digest(snapshot)
    run = ReentryRun(config, config_id, specs, terms, source["segments"], source["rank1"], snapshot,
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
    return {"run_id": digest([config_id, result_sha]), "configuration_id": config_id,
            "input_manifest_sha256": input_sha, "snapshot": snapshot, "result": result, "result_sha256": result_sha}


def replay(path, tiers, retry_incomplete):
    source = json.loads(path.read_bytes())
    payload, fingerprint = source["payload"], source["sha256"]
    _require(digest(payload) == fingerprint and path.name == f"year-si-{payload['frequency']}-input.json",
             "NEWOW_PERIOD_REENTRY_INPUT_DIGEST_OR_NAME_MISMATCH")
    state_path = path.with_name(path.name.removesuffix("-input.json") + "-reentry-execution-state.json")
    lock_path = path.with_name(path.name.removesuffix("-input.json") + "-execution-state.lock")
    bundle = Path(os.environ["GUIYI_BACKTEST_PLUS_BUNDLE"])
    code = source_identity()
    code_sha = digest(code)
    with lock_path.open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise BacktestError("NEWOW_PERIOD_EXECUTION_ALREADY_RUNNING") from None
        prior = json.loads(state_path.read_bytes()) if state_path.exists() else {}
        _require(not prior or prior["input_sha256"] == fingerprint, "NEWOW_PERIOD_STATE_INPUT_CHANGED")
        originals = prior.get("originals_by_tier", {}) if prior.get("execution_sha256") == code_sha else {}
        state = {"status": "RUNNING", "input_sha256": fingerprint, "execution_sha256": code_sha,
                 "rollover_ownership_policy": OWNERSHIP_POLICY, "originals_by_tier": originals}
        pending = []
        for tier in tiers:
            for strategy in STRATEGIES:
                row = originals.get(str(tier), {}).get(strategy)
                if row is None or (retry_incomplete and row["status"] != "COMPLETE"):
                    pending.append((tier, strategy))
                elif "artifact" in row:
                    read_original(path.parent, row, fingerprint, strategy, tier)
        if pending:
            write_json(state_path, state)
            with bundle_access(bundle):
                failure = None
                try:
                    prepared = prepare_reentry(payload, bundle)
                except BacktestError as exc:
                    failure = exc.code
                for tier, strategy in pending:
                    row = {"status": "EVIDENCE_INSUFFICIENT", "reason": failure}
                    if failure is None:
                        try:
                            original = simulate(payload, fingerprint, tier, strategy, prepared, code)
                        except BacktestError as exc:
                            row["reason"] = exc.code
                        else:
                            artifact = original["run_id"] + ".json"
                            write_json(path.parent / artifact, original, immutable=True)
                            row = {"id": original["run_id"], "artifact": artifact, "status": "COMPLETE"}
                            if reason := original["result"].get("diagnostic"):
                                row.update(status="EVIDENCE_INSUFFICIENT", reason=reason)
                    originals.setdefault(str(tier), {})[strategy] = row
                    write_json(state_path, state)
                    print(json.dumps(dict(input=path.name, tier=tier, strategy=strategy, **row)), flush=True)
        state["status"] = "COMPLETE" if all(set(originals.get(str(tier), {})) == STRATEGIES.keys()
                                            for tier in range(len(COSTS))) else "PARTIAL"
        write_json(state_path, state)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--native", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("input", nargs="+", type=Path)
    parser.add_argument("--tier", type=int, choices=range(len(COSTS)), action="append")
    parser.add_argument("--retry-incomplete", action="store_true")
    args = parser.parse_args()
    tiers = tuple(dict.fromkeys(args.tier if args.tier is not None else range(len(COSTS))))
    inputs = tuple(dict.fromkeys(path.resolve() for path in args.input))
    with ProcessPoolExecutor(max_workers=min(2, len(inputs))) as pool:
        list(pool.map(replay, inputs, repeat(tiers), repeat(args.retry_incomplete)))


if __name__ == "__main__":
    if "--native" not in sys.argv:
        from app.api.workstation_settings import PLUS, PROFILE, profile
        from app.runtime_handover import runtime_directory

        values, _ = profile(runtime_directory() / PROFILE)
        python = values["GUIYI_BACKTEST_PLUS_PYTHON"]
        env = {**os.environ, **{name: values[name] for name in PLUS}, "PYTHONDONTWRITEBYTECODE": "1"}
        os.execve(python, [python, "-u", str(Path(__file__).resolve()), "--native", *sys.argv[1:]], env)
    main()
