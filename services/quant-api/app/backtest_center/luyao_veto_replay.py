"""Read-only replay of original mechanical reward-space rejections under pinned Plus inputs."""

from bisect import bisect_right
from collections import Counter
from dataclasses import replace
from datetime import date, datetime
from decimal import Decimal, ROUND_CEILING, ROUND_FLOOR
import json
from pathlib import Path
import platform
import re
import sqlite3
import sys
from types import SimpleNamespace

# The native Plus interpreter runs this file in isolated mode, like selection_probe.
if __name__ == "__main__" and not __package__:
    api = Path(__file__).resolve().parents[2]
    sys.path[:0] = [str(api), str(api.parents[1] / "packages/quant-core")]
    __package__ = "app.backtest_center"

from guiyi_quant.compute import BarSeries, CompletedBar, SeriesIdentity
from app.backtest_center.luyao_mechanical import FORMULA_VERSION, PROFILE_ID, STRATEGY_ID, _nearest, observations
from app.backtest_center.luyao_strategy import CASH_RISK, MARGIN_BUDGET

from .codec import digest
from .errors import BacktestError
from .execution_ticks import execution_tick
from .luyao_native import _levels
from .luyao_veto_path import evaluate_veto_path, summarize_veto_paths
from .native_plus import AVAILABILITY, _input_identity
from .native_products import GUIDED_PRODUCTS
from .native_signal_bars import execution_days, intraday_endpoints
from .plus_costs import DatedCosts
from .plus_inputs import MINUTE, NativeConfig, preflight
from .plus_reconcile import candidate_quote
from .provenance import code_digest
from .rollover_identity import rollover_code_digest
from .rollover_trial import _require

VETO = "INSUFFICIENT_REWARD_SPACE"


def _source(path, run_id):
    with sqlite3.connect(path.resolve(strict=True).as_uri() + "?mode=ro", uri=True) as conn:
        conn.execute("BEGIN")
        conn.row_factory = sqlite3.Row
        row = conn.execute("SELECT * FROM bt_runs WHERE run_id=? AND status='SUCCEEDED' AND phase='PUBLISHED'",
                           (run_id,)).fetchone()
        _require(row is not None, "LUYAO_VETO_PUBLICATION_UNAVAILABLE")
        result = {key: json.loads(row[key]) for key in ("summary", "report")}
        for kind in ("trades", "equity", "bars", "markers"):
            result[kind] = [json.loads(r[0]) for r in conn.execute(
                "SELECT payload FROM bt_rows WHERE run_id=? AND kind=? ORDER BY seq", (run_id, kind))]
        _require(digest(result) == row["result_digest"], "LUYAO_VETO_SOURCE_RESULT_CHANGED")
        return (json.loads(row["config"]), json.loads(row["snapshot"]), json.loads(row["submission_identity"]),
                result["report"], row["result_digest"])


def _signal_series(config, packet, through):
    segment = f"{config.contract}/{config.start.isoformat()}"
    identity = SeriesIdentity(config.product, config.contract, segment, config.signal_frequency, packet.dataset_revision)
    ends = intraday_endpoints(packet.sessions, config.signal_frequency)
    bars, chunk = [], []
    for m in packet.minutes.values():
        if m.session.day > through:
            break
        chunk.append(m)
        if m.end in ends:
            available = m.end + AVAILABILITY
            bars.append(CompletedBar(config.contract, segment, m.session.day, m.session.start.isoformat(),
                                     m.end, available, available, float(chunk[0].open), float(max(x.high for x in chunk)),
                                     float(min(x.low for x in chunk)), float(m.close), float(sum(x.volume for x in chunk)),
                                     "VALID"))
            chunk.clear()
    _require(bars and not chunk, "LUYAO_INCOMPLETE_SIGNAL_WINDOW")
    return BarSeries(identity, tuple(bars))


def _budget(price, side, leg, day):
    sign = 1 if side == "LONG" else -1
    key = "margin" if side == "LONG" else "short_margin"
    lots = int(MARGIN_BUDGET // (price * leg.multiplier * leg.rates[day][key]))
    _require(lots > 0, "LUYAO_VETO_BUDGET_UNAVAILABLE")
    ticks = CASH_RISK / (leg.tick * leg.multiplier * lots)
    stop = price - sign * ticks.to_integral_value(rounding=ROUND_FLOOR) * leg.tick
    protect = price + sign * ticks.to_integral_value(rounding=ROUND_CEILING) * leg.tick
    target = price + sign * (2 * ticks).to_integral_value(rounding=ROUND_CEILING) * leg.tick
    return lots, stop, protect, target


def _reason(leg, obs, day, price, at, expected_budget=None):
    try:
        levels = _levels(leg, obs, day, price, at)
    except ValueError as exc:
        return str(exc)
    if expected_budget is not None:
        _require((levels.lots, levels.initial_stop, levels.breakeven_trigger, levels.profit_review_trigger)
                 == expected_budget, "LUYAO_VETO_BUDGET_CHANGED")
    return None


def _case(attempt, obs, leg, series, minutes, stamps, fills, overlap, identity, index):
    setup = obs.setup
    ref, obstacle, side = setup.reference_price, obs.obstacle, setup.side
    sign = 1 if side == "LONG" else -1
    source_clock = setup.bar_end.isoformat()
    _require((attempt["direction"], Decimal(attempt["order_reference_price"]), Decimal(attempt["reference_obstacle"]),
              attempt["input_prefix_digest"], attempt["signal_available_at"], attempt["orders"]) ==
             (side, ref, obstacle, setup.input_prefix_digest, setup.available_at.isoformat(), [])
             and attempt["signal_id"] == digest([identity, index, source_clock, "STRATEGY_OPEN",
                                                 [setup.pattern_id, setup.trigger]]), "LUYAO_VETO_SIGNAL_CHANGED")
    after = setup.available_at + leg.config.execution_delay_minutes * MINUTE
    start = bisect_right(stamps, after)
    while start < len(minutes) and minutes[start].end + MINUTE > minutes[start].session.end:
        start += 1
    _require(start + 1 < len(minutes), "LUYAO_VETO_CANDIDATE_UNAVAILABLE")
    callback, candidate = minutes[start], minutes[start + 1]
    at, day = callback.end, candidate.session.day
    _require(candidate.end == at + MINUTE and candidate.session == callback.session, "LUYAO_VETO_CANDIDATE_CHANGED")
    _require(_reason(leg, obs, day, ref, at) == VETO, "LUYAO_VETO_ORIGINAL_REASON_CHANGED")
    entry, quote_block = candidate_quote(candidate, leg.packet.days[day], leg.tick, leg.config.slippage_ticks,
                                         buying=side == "LONG")
    ref_budget = _budget(ref, side, leg, day)
    ref_qty, _, _, ref_target = ref_budget
    _require(_reason(leg, replace(obs, obstacle=ref_target, confirmed_prices=()), day, ref, at, ref_budget) is None,
             "LUYAO_VETO_REFERENCE_REJECTION_CHANGED")
    qty, stop, protect, target = _budget(entry, side, leg, day)
    # At exactly the target the space comparison passes by equality. All other
    # native entry gates run unchanged, including the original structural stop.
    without_space = replace(obs, obstacle=target, confirmed_prices=())
    actual_reason = _reason(leg, without_space, day, entry, at, (qty, stop, protect, target))
    opened_today = sum(f["quantity"] for f in fills if f["contract"] == leg.contract
                       and f["position_effect"] == "OPEN" and f["trading_day"] == day.isoformat()
                       and datetime.fromisoformat(f["native_fill_at"]) <= at)
    blocks = []
    if not leg.costs.order_quantity_admitted(day, ref_qty, opening=True, opened_today=opened_today):
        blocks.append("DATED_ORDER_QUANTITY_LIMIT")
    if quote_block:
        blocks.append(quote_block)
    if actual_reason:
        blocks.append(actual_reason)
    if ref_qty != qty:
        blocks.append("SIZE_CHANGED_AT_OPEN")
    effective = _nearest(obs.confirmed_prices, entry, side)
    effective = obstacle if effective is None else (min if side == "LONG" else max)(effective, obstacle)
    group = (leg.contract, source_clock, side)
    path = evaluate_veto_path(side=side, entry=entry, stop=stop, protect=protect, target=target, pivot=obstacle,
                              required=abs(ref_target - ref), required_actual=abs(target - entry),
                              prefix=series.bars[:obs.bar_index + 1], path=minutes[start + 1:])
    return {
        **{k: attempt[k] for k in ("signal_id", "pattern_id", "trigger", "contract", "direction", "signal_bar_end",
                                   "signal_available_at", "input_prefix_digest", "reason")},
        "kind": setup.kind, "boundary_price": str(setup.boundary_price),
        "reference_price": str(ref), "reference_obstacle": str(obstacle),
        "reference_room": str(sign * (obstacle - ref)), "reference_target_distance": str(abs(ref_target - ref)),
        "reference_lots": ref_qty, "candidate_open_at": at.isoformat(), "candidate_bar_end": candidate.end.isoformat(),
        "candidate_open_price": str(candidate.open), "entry": str(entry), "actual_lots": qty,
        "actual_obstacle": str(effective), "actual_room": str(sign * (effective - entry)),
        "actual_target_distance": str(abs(target - entry)), "stop": str(stop), "protect": str(protect),
        "target": str(target), "non_space_blocks": blocks, "execution_eligible": not blocks,
        "candidate_volume": candidate.volume, "overlap_group": digest(group), "overlap_group_size": overlap[group],
        "intact_open_eligible": not blocks and path["intact_verdict"] == path["intact_open_verdict"] == "SUFFICIENT",
        "path": path,
    }


def _review_sessions(snapshot, proof, native):
    sessions = snapshot.get("selection_sessions")
    _require(isinstance(sessions, dict) and bool(sessions) and digest(sessions) == proof.get("sessions_sha256"),
             "LUYAO_VETO_INPUT_CHANGED")
    return {day: windows for day, windows in sessions.items()
            if native.warmup_start.isoformat() <= day <= native.end.isoformat()}


def build_review(run_id, store, bundle, cost_profile=None):
    config, snapshot, submission, report, result_digest = _source(Path(store), run_id)
    _require((config["strategy_id"], config["formula_version"], config["profile_id"], config["product"],
              config["signal_frequency"], config["slippage_ticks"]) ==
             (STRATEGY_ID, FORMULA_VERSION, PROFILE_ID, "jm", "30m", 1), "LUYAO_VETO_SOURCE_SCOPE_MISMATCH")
    _require(code_digest(STRATEGY_ID) == snapshot["code_sha256"] == submission["code_sha256"]
             and rollover_code_digest() == snapshot["rollover_code_sha256"], "LUYAO_VETO_SOURCE_ENGINE_CHANGED")
    proof = submission["selection_proof"]
    roll = proof["rollover"]
    _require(digest(roll) == snapshot["input_sha256"] == proof["input_sha256"]
             and roll["segments"] == snapshot["contract_segments"], "LUYAO_VETO_INPUT_CHANGED")
    candidates = [a for a in report["attempts"] if a["role"] == "STRATEGY_OPEN" and a.get("reason") == VETO]
    ids = [a["signal_id"] for a in candidates]
    _require(len(set(ids)) == len(ids), "LUYAO_VETO_DUPLICATE_SIGNAL")
    source_by_key = {(a["contract"], a["signal_bar_end"], a["pattern_id"], a["trigger"]): a for a in candidates}
    overlap = Counter((a["contract"], a["signal_bar_end"], a["direction"]) for a in candidates)
    identity = digest({"input_sha256": snapshot["input_sha256"], "policy": roll["policy"], "mapping": proof["rank1_proof"]})
    rank1 = {r["trading_day"]: r["contract"] for r in proof["rank1_proof"]}
    cases = {}
    for index, (segment, expected) in enumerate(zip(roll["segments"], roll["legs"], strict=True)):
        native = NativeConfig.from_effective(expected["config"])
        packet = preflight(native, Path(bundle), sessions=_review_sessions(snapshot, proof, native))
        costs = DatedCosts.load(Path(cost_profile) if cost_profile else None, native.contract, execution_days(native, packet),
                                signal_frequency=native.signal_frequency, verified_sessions=packet.sessions)
        _require(_input_identity(packet, costs) == expected["input_sha256"]
                 and packet.dataset_revision == expected["data_revision"] == snapshot["data_revision"]
                 and all(snapshot["data_files"].get(k) == v for k, v in packet.snapshot()["data_files"].items())
                 and digest(costs.snapshot()) == digest(report["dated_cost_profiles"][native.contract]), "BACKTEST_PREFLIGHT_INPUT_CHANGED")
        through = date.fromisoformat(segment["end"])
        active_days = {d for d in packet.days if native.start <= d <= through}
        _require(native.contract == segment["contract"] and native.start.isoformat() == segment["start"]
                 and all(rank1.get(d.isoformat()) == native.contract for d in active_days), "LUYAO_VETO_MAPPING_CHANGED")
        series = _signal_series(native, packet, through)
        _require(sum(b.trading_day < native.start for b in series.bars) == report["warmup_bars_by_leg"][index],
                 "LUYAO_VETO_WARMUP_CHANGED")
        minutes = [m for m in packet.minutes.values() if m.session.day in active_days]
        stamps = [m.end for m in minutes]
        rates = {d: {"margin": Decimal(str(r["long_margin_ratio"])), "short_margin": Decimal(str(r["short_margin_ratio"]))}
                 for d, r in costs.rows.items()}
        leg = SimpleNamespace(config=native, contract=native.contract, packet=packet, costs=costs, rates=rates,
                              multiplier=GUIDED_PRODUCTS[native.product].multiplier, tick=execution_tick(native.product, native.start))
        for obs in observations(series, as_of=series.bars[-1].available_at):
            setup = obs.setup
            key = (native.contract, setup.bar_end.isoformat(), setup.pattern_id, setup.trigger)
            if a := source_by_key.get(key):
                _require(a["signal_id"] not in cases, "LUYAO_VETO_DUPLICATE_REPLAY")
                cases[a["signal_id"]] = _case(a, obs, leg, series, minutes, stamps, report["native_fills"],
                                               overlap, identity, index)
        packet.verify_unchanged()
        costs.verify_unchanged()
    _require(set(cases) == set(ids), "LUYAO_VETO_COHORT_INCOMPLETE")
    ordered = [cases[i] for i in ids]
    summary = summarize_veto_paths(c["path"] for c in ordered)
    signal_passed = [c for c in ordered if c["path"]["intact_verdict"] == "SUFFICIENT"]
    open_passed = [c for c in signal_passed if c["path"]["intact_open_verdict"] == "SUFFICIENT"]
    summary["intact_gate_counts"] = dict(signal_sufficient=len(signal_passed), open_sufficient=len(open_passed),
                                         non_space_passed=sum(c["execution_eligible"] for c in open_passed))
    return dict(source_run_id=run_id, source_result_digest=result_digest, cases=ordered, summary=summary)


def main():
    def deny_side_effects(event, _):
        if event.startswith("socket.") or event in {"subprocess.Popen", "os.posix_spawn", "os.fork", "os.exec", "os.system"}:
            raise BacktestError("BACKTEST_PREFLIGHT_EXTERNAL_ACCESS_BLOCKED")

    platform.processor()
    sys.addaudithook(deny_side_effects)
    try:
        value = build_review(**json.load(sys.stdin))
    except (ValueError, OSError, KeyError, TypeError, sqlite3.Error) as exc:
        reason = str(exc)
        value = {"error": reason if re.fullmatch(r"[A-Z][A-Z0-9_]{0,95}", reason) else "LUYAO_SPACE_REVIEW_FAILED"}
    print(json.dumps(value, ensure_ascii=False, allow_nan=False))


if __name__ == "__main__":
    main()
