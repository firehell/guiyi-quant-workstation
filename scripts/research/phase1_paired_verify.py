"""Independently read paired original clocks, signals, physical fills and daily accounts."""

from bisect import bisect_left, bisect_right
from collections import Counter
from dataclasses import replace
from datetime import date, datetime, timedelta
from decimal import Decimal as D, localcontext
from hashlib import sha256
import json

from app.backtest_center.codec import digest
from app.backtest_center.native_strategy import decode_strategy_state, encode_strategy_state
from app.backtest_center.plus_inputs import MINUTE, local
from app.backtest_center.plus_reconcile import MONEY_CONTEXT
from guiyi_quant.newow.product_adapters import build_product_identity, iter_replay_strategy_steps
from guiyi_quant.newow.product_contracts import FeatureRuntimeStatus, ProductStrategy, TradeEligibility
from phase1_donchian_verify import require, verify
from phase1_paired_native import TREND, execution_calendar, typed_bars


def frame_shape(frame):
    action = frame.actions[-1] if frame.actions and frame.bar.bar.observation_eligible else None
    return frame.main_state.value, action.kind.value if action else None, frame.availability


def audit_trend(trace, payloads, owner, packet, positions):
    bars = [payload.bar for payload in payloads]
    identity = build_product_identity(bars[0].bar.product, ProductStrategy.TREND, bars[0].frequency,
                                      input_quality_policy=payloads[0].quality_policy, series_kind=bars[0].series_kind)
    frames = [frame for frame, _ in iter_replay_strategy_steps(identity, bars)]
    cut = len(bars) // 2
    prefix = [frame_shape(frame) for frame in frames[:cut]]
    truncated = [frame_shape(frame) for frame, _ in iter_replay_strategy_steps(identity, bars[:cut])]
    edited = [replace(bar, bar=replace(bar.bar, **{
        name: getattr(bar.bar, name) * D("1.02") for name in ("open", "high", "low", "close")
    })) for bar in bars[cut:cut + 4]]
    extended = [frame_shape(frame) for frame, _ in iter_replay_strategy_steps(identity, bars[:cut] + edited)]
    require(prefix == truncated == extended[:cut], "trend prefix/injected future mismatch")
    state = TREND.seed()
    allowed = {}
    for i, (row, payload, frame, position) in enumerate(zip(trace, payloads, frames, positions, strict=True)):
        if i == cut:
            state = decode_strategy_state(encode_strategy_state(state))
        known = datetime.fromisoformat(row["known_at"])
        physical = row["contract"]
        state, resumed = TREND.advance(state, payload, scope_id=owner, config_revision=packet.slice_hash,
                                       account_as_of=known, fill_prefix_ref="independent-confirmed-fill-prefix",
                                       position=D(bool(position)), position_contract=physical)
        eligible = frame.bar.bar.observation_eligible
        ready = frame.availability.status == FeatureRuntimeStatus.READY
        action = frame.actions[-1] if eligible and ready and frame.actions else None
        candidate = False
        if action and action.trade_eligibility is TradeEligibility.ELIGIBLE:
            candidate = position == 0 if action.kind.value == "BUILD" else position > 0
        expected = (frame.main_state.value, action.kind.value if action else None, candidate)
        from_checkpoint = (resumed.state.value, resumed.main_action.value if resumed.main_action else None,
                           resumed.execution_candidate)
        require((row["state"], row["action"], row["execution_candidate"]) == expected == from_checkpoint,
                f"trend formula/state/checkpoint mismatch {physical} {row['end']}")
        require(row["reason"] == resumed.reason, "trend eligibility reason")
        if candidate and row["active"]:
            allowed[physical, row["end"]] = expected[1]
    return allowed, cut


def audit_signals(run, payload, prepared):
    report, snapshot = run["result"]["report"], run["snapshot"]
    trend = snapshot["pair_side"] == "strategy"
    expected_days = {row["trading_day"]: row["contract"] for row in payload["rank1"]}
    original_trace = report["signal_trace"]
    trace_by_contract = {item["contract"]: [] for item in snapshot["inputs"]}
    for row in original_trace:
        trace_by_contract[row["contract"]].append(row)
    traces, trend_allowed, prefix_checks = {}, {}, 0
    for (config, packet, _), part in zip(prepared[0], payload["segments"], strict=True):
        trace = trace_by_contract[config.contract]
        owner = digest([snapshot["input_sha256"], config.contract])
        payloads = list(typed_bars(config, packet, date.fromisoformat(part["end"]), owner))
        calendar = execution_calendar(config, packet)
        starts = [minute.end for minute in packet.minutes.values() if minute.session.day >= calendar[0]]
        actual_fills = [f for f in report["native_fills"] if f["contract"] == config.contract]
        fill_times, known_positions = [], [0]
        for fill in actual_fills:
            fill_times.append(datetime.fromisoformat(fill["native_fill_at"]))
            known_positions.append(known_positions[-1] + (fill["quantity"] if fill["side"] == "BUY" else -fill["quantity"]))
        require(fill_times == sorted(fill_times) and min(known_positions) == 0, "position timing/direction")
        warmup, closes, highs, lows, ranges, positions = 0, [], [], [], [], []
        for row, bar, market_row in zip(trace, payloads, part["signal_bars"], strict=True):
            end, opening, high, low, close = market_row
            require(row["end"] == local(bar.bar.bar.bar_end).isoformat() == local(datetime.fromisoformat(end)).isoformat()
                    and tuple(map(D, (opening, high, low, close))) == tuple(
                        getattr(bar.bar.bar, name) for name in ("open", "high", "low", "close")),
                    "paired Canonical/Natively aggregated OHLC and boundary")
            known = datetime.fromisoformat(row["known_at"])
            require(known == datetime.fromisoformat(end) + timedelta(seconds=2) == bar.available_at, "signal first-known")
            evaluated = bar.bar.bar.observation_eligible
            warmup += not evaluated
            callback = bisect_right(starts, known)
            expected_at = starts[callback].isoformat() if evaluated and callback < len(starts) else None
            require(row["callback_at"] == expected_at and row["eligible"] == evaluated, "first available native callback")
            if row["active"]:
                require(evaluated and expected_at and expected_days[packet.minutes[starts[callback]].session.day.isoformat()]
                        == config.contract, "active rank1 clock")
            position = known_positions[bisect_left(fill_times, known)]
            positions.append(position)
            require(row["position_known"] == position, "strict-before position prefix")
            hi, lo, cl = map(D, (high, low, close))
            if closes:
                ranges.append(max(hi - lo, abs(hi - closes[-1]), abs(lo - closes[-1])))
            if len(ranges) >= 20:
                require(D(row["atr20"]) == sum(ranges[-20:]) / 20, "shared ATR20")
                if not trend:
                    expected = "BREAKOUT_LONG" if cl > max(highs[-20:]) else None
                    require((row["action"], row["exit_long"]) == (expected, cl < min(lows[-10:])),
                            "reference Donchian close/channel")
            else:
                require(row["atr20"] is None, "unseeded ATR20")
            closes.append(cl)
            highs.append(hi)
            lows.append(lo)
            traces[config.contract, row["end"]] = row
        require(warmup >= TREND.warmup_bars, "common warmup coverage")
        if trend:
            allowed, prefix = audit_trend(trace, payloads, owner, packet, positions)
            trend_allowed.update(allowed)
            prefix_checks += prefix
        packet.verify_unchanged()
    return traces, trend_allowed, prefix_checks


def audit_attempts(run, traces, strategy_actions, prepared):
    report, snapshot = run["result"]["report"], run["snapshot"]
    trend = snapshot["pair_side"] == "strategy"
    packets = {config.contract: packet for config, packet, _ in prepared[0]}
    attempts = {}
    for a in report["attempts"]:
        require(a["signal_id"] not in attempts, "duplicate attempt identity")
        attempts[a["signal_id"]] = a
        key = a["contract"], a["signal_bar_end"]
        if a["role"] != "ROLL_CLOSE_OLD":
            trace = traces[key]
            require(trace["active"] and trace["known_at"] == a["signal_available_at"]
                    and trace["callback_at"] == a["intent_created_at"], "attempt signal/callback chronology")
            opening = a["role"] in ("CHANNEL_ENTRY", "TREND_ENTRY")
            if opening:
                require(D(a["atr20"]) == D(trace["atr20"]), "attempt ATR provenance")
            if trend:
                require(strategy_actions.get(key) == ("BUILD" if opening else "CLEAR"), "trend exploratory intent")
            else:
                require(trace["action"] == "BREAKOUT_LONG" if opening else trace["exit_long"], "channel exploratory intent")
        require(a["side"] == 1, "non-long attempt")
        for child in a["orders"]:
            packet = packets[a["contract"]]
            opening = datetime.fromisoformat(child["candidate_open_at"])
            closing = datetime.fromisoformat(child["candidate_bar_end"])
            require(closing - opening == MINUTE and packet.minutes[opening].session == packet.minutes[closing].session,
                    "same verified submission/fill session")
            require(child["status"] == "NATIVE_ORDER_REJECTED" or child["native_order_at"] == child["candidate_open_at"],
                    "actual native submit clock")
            require(child["filled"] <= child["quantity"] and (child["filled"] or child["status"] != "FILLED"),
                    "canceled or rejected remainder")
    for roll in report["rollovers"]:
        flat = datetime.fromisoformat(roll["old_flat_at"])
        require(datetime.fromisoformat(roll["switch_at"]) <= flat, "handoff chronology")
        if new := roll["new_entry"]:
            attempt = attempts[new["signal_id"]]
            require(flat < datetime.fromisoformat(attempt["signal_bar_end"]) < datetime.fromisoformat(new["signal_available_at"]),
                    "new physical signal after old flat")


def returns(run):
    return [D(row["equity"]) / D(row["previous_equity"]) - 1 for row in run["result"]["report"]["native_settlements"]]


def side_metrics(path, run, overview, traces, prefix_checks):
    report = run["result"]["report"]
    net = D(overview["net_cny"])
    return {"id": run["run_id"], "artifact": path.name, "sha256": sha256(path.read_bytes()).hexdigest(),
            "fills_count": overview["fills"], "settlements_count": overview["days"]}, {
        "net_cny": str(net), "net_return": str(net / D(1000000)), "max_drawdown": overview["max_dd"],
        "fills": overview["fills"], "days": overview["days"], "closed_trades": overview["closed_long"],
        "fees_cny": overview["fees_cny"], "net_expectancy_cny": overview["closed_expectancy_cny"] or None,
        "terminal_open_entries": overview["terminal_open_entries"], "rollovers": len(report["rollovers"]),
        "signal_bars": traces,
        "prefix_checks": prefix_checks if run["snapshot"]["pair_side"] == "strategy" else overview["prefixes"],
        "intents": len(report["attempts"]),
        "attempt_dispositions": dict(Counter(a["reason"] for a in report["attempts"] if a.get("reason"))),
        "order_dispositions": dict(Counter(o.get("candidate_guard") or o["status"]
                                           for a in report["attempts"] for o in a["orders"])),
    }


def verify_pair(folder, input_file, payload, originals, bundle, prepared):
    with localcontext(MONEY_CONTEXT):
        runs, links, metrics = {}, {}, {}
        for side in ("strategy", "baseline"):
            path = folder / originals[side]["artifact"]
            run = json.loads(path.read_bytes())
            snap = run["snapshot"]
            require(run["configuration_id"] == digest(snap)
                    and run["run_id"] == originals[side]["id"] == digest([run["configuration_id"], run["result_sha256"]])
                    and snap["pair_side"] == side, "paired original identity")
            require(snap["physical_contracts"] == list(prepared[1]) and snap["inputs"] == [
                {"contract": c.contract, "market_slice": p.slice_hash, "bundle_revision": p.dataset_revision,
                 "costs": t.rows_sha256, "cost_file": t.artifact_sha256, "files": p.snapshot()["data_files"]}
                for c, p, t in prepared[0]
            ], "reopened input/cost identity")
            traces, trend_actions, checked = audit_signals(run, payload, prepared)
            audit_attempts(run, traces, trend_actions, prepared)
            overview = verify(path, input_file, bundle, trend_actions=trend_actions if side == "strategy" else None)
            require(overview["closed_short"] == 0, "long-only comparison")
            links[side], metrics[side] = side_metrics(path, run, overview, len(traces), checked)
            runs[side] = run
        lhs, rhs = (runs[side]["snapshot"] for side in ("strategy", "baseline"))
        require(all(lhs[field] == rhs[field] for field in ("inputs", "input_sha256", "physical_contracts", "conditions",
                    "execution_policy_version", "availability_policy", "start", "end", "product")), "pair parity")
        d = [r_l - r_r for r_l, r_r in zip(returns(runs["strategy"]), returns(runs["baseline"]), strict=True)]
        require(bool(d), "paired daily distribution missing")
        return links, dict(metrics, days=len(d),
            mean_daily_return_difference=str(sum(d) / len(d)),
            cumulative_return_difference=str(D(metrics["strategy"]["net_return"]) - D(metrics["baseline"]["net_return"])),
            max_drawdown_difference=str(D(metrics["strategy"]["max_drawdown"]) - D(metrics["baseline"]["max_drawdown"])),
            sample_size_status="SMALL_SAMPLE" if len(d) < 60 or min(m["closed_trades"] for m in metrics.values()) < 30
            else "DESCRIPTIVE_HISTORICAL")
