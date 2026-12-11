"""Read immutable 30m/60m Newow Runs, reconcile the accounts, and qualify matched pairs."""

import argparse
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
import csv
from dataclasses import replace
from datetime import date, datetime, timedelta
from decimal import Decimal as D, localcontext
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import sys

from app.api.workstation_settings import PLUS, PROFILE, profile
from app.backtest_center import cffex_reporting
from app.backtest_center.codec import digest
from app.backtest_center.execution_ticks import execution_tick
from app.backtest_center.native_plus import _bar_input
from app.backtest_center.native_products import GUIDED_PRODUCTS
from app.backtest_center.native_signal_bars import intraday_endpoints
from app.backtest_center.native_strategy import (
    decode_strategy_state,
    encode_strategy_state,
    strategy_for,
)
from app.backtest_center.plus_inputs import MINUTE, local
from app.backtest_center.plus_reconcile import MONEY_CONTEXT, money
from app.backtest_center.provenance import code_digest, signal_authority_digest
from app.backtest_center.rollover_identity import rollover_code_digest
from app.runtime_handover import runtime_directory
from guiyi_quant.newow.product_adapters import build_product_identity, iter_replay_strategy_steps
from guiyi_quant.newow.product_contracts import FeatureRuntimeStatus, ProductStrategy, TradeEligibility
from phase1_paired_run import write_json


ROOT = Path(__file__).resolve().parents[2]
WINDOWS = {"year": ("2025-01-02", "2025-12-31"), "scope": ("2026-11-16", "2026-12-01")}
STRATEGIES = {"newow_trend": ProductStrategy.TREND, "newow_main_rise": ProductStrategy.MAIN_RISE}
FREQUENCIES = ("30m", "60m")
COSTS = ((1, D(1)), (2, D("1.5")), (3, D(2)))
INITIAL = D(1000000)
ZERO = D(0)
FLOAT_TOLERANCE = D(".00001")
AVAILABILITY = timedelta(seconds=2)
FIELDS = ("days", "fills", "closed", "net_return", "net_cny", "fees", "max_drawdown")
SHA256 = re.compile(r"[a-f0-9]{64}")


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def clock(value):
    parsed = datetime.fromisoformat(value)
    require(parsed.utcoffset() is not None, "CLOCK_WITHOUT_OFFSET")
    return local(parsed)


def read_json(path):
    return json.loads(path.read_bytes())


def load_original(folder, item, input_sha, key):
    identity = item["id"]
    require(SHA256.fullmatch(identity) and item["artifact"] == identity + ".json", "RUN_FILENAME_IDENTITY")
    data = (folder / item["artifact"]).read_bytes()
    run = json.loads(data)
    snapshot, result = run["snapshot"], run["result"]
    require(
        run["input_manifest_sha256"] == input_sha == snapshot["conditions"]["input_manifest_sha256"]
        and run["configuration_id"] == digest(snapshot)
        and run["result_sha256"] == digest(result)
        and run["run_id"] == identity == digest([run["configuration_id"], run["result_sha256"]]),
        "RUN_ORIGINAL_IDENTITY",
    )
    require(
        tuple(snapshot[name] for name in ("product", "frequency", "strategy_id", "stress"))
        == (key["product"].lower(), key["frequency"], key["strategy"], key["tier"])
        and (snapshot["start"], snapshot["end"]) == WINDOWS[key["window"]]
        and snapshot.get("scope", key["window"]) == key["window"],
        "RUN_REGISTRATION_IDENTITY",
    )
    return run, sha256(data).hexdigest()


def check_snapshot(run, source, prepared, tier, strategy):
    snapshot = run["snapshot"]
    knobs = snapshot["conditions"]
    slip, scale = COSTS[tier]
    require(
        knobs["currency"] == "CNY"
        and D(knobs["initial_capital"]) == INITIAL
        and knobs["initial_position"] == "FLAT"
        and D(knobs["risk_fraction"]) == D(".005")
        and D(knobs["atr_multiple"]) == 2
        and knobs["atr_bars"] == 20
        and knobs["interval"] == source["frequency"]
        and knobs["warmup_bars"] == strategy.warmup_bars
        and knobs["slippage_ticks"] == slip
        and D(knobs["commission_multiplier"]) == scale
        and knobs["direction"] == "long_only"
        and snapshot["direction"] == "long_only"
        and snapshot["availability_policy"] == "completed_plus_2_seconds",
        "REPLAY_CONDITIONS",
    )
    require(
        snapshot["execution_policy_version"] == knobs["execution_policy"] == "newow_period_physical_same_session_v1"
        and snapshot["formula_version"] == strategy.formula_version
        and snapshot["profile_id"] == strategy.profile_id
        and snapshot["decision_policy"] == strategy.decision_policy
        and snapshot["newow_code_sha256"] == code_digest(strategy.strategy_id)
        and snapshot["native_code_sha256"] == code_digest("luyao_mechanical")
        and snapshot["rollover_code_sha256"] == rollover_code_digest()
        and snapshot["signal_authority_sha256"] == signal_authority_digest(),
        "FORMULA_AND_EXECUTION_VERSION",
    )
    for name, fingerprint in snapshot["code"].items():
        path = Path(cffex_reporting.__file__) if name == "cffex_reporting.py" else Path(__file__).with_name(name)
        require(sha256(path.read_bytes()).hexdigest() == fingerprint, f"SOURCE_CODE_IDENTITY:{name}")
    specs, terms = prepared
    physical = [
        {
            "contract": config.contract,
            "market_slice": packet.slice_hash,
            "bundle_revision": packet.dataset_revision,
            "costs": costs.rows_sha256,
            "cost_file": costs.artifact_sha256,
            "files": packet.snapshot()["data_files"],
        }
        for config, packet, costs in specs
    ]
    originals = snapshot["inputs"]
    if "rollover_ownership_policy" in snapshot:
        from newow_period_reentry_native import OWNERSHIP_POLICY, leg_scope

        require(snapshot["rollover_ownership_policy"] == OWNERSHIP_POLICY
                and snapshot["routing_costs"] == {code: cost.rows_sha256 for code, cost in terms.items()},
                "REENTRY_ROUTING_COST_IDENTITY")
        for index, (item, part) in enumerate(zip(originals, source["segments"], strict=True)):
            require(item["leg_index"] == index and (item["start"], item["end"]) == (part["start"], part["end"])
                    and item["segment_id"] == leg_scope(snapshot["input_sha256"], part),
                    "PHYSICAL_INPUT_SEGMENT_IDENTITY")
        recorded = [{k: v for k, v in item.items() if k not in {"leg_index", "segment_id", "start", "end"}}
                    for item in originals]
    else:
        recorded = originals
    require(snapshot["physical_contracts"] == list(terms) and recorded == physical
            and snapshot["input_sha256"] == digest([run["input_manifest_sha256"], recorded]),
            "REOPENED_MARKET_AND_COST_IDENTITY")
    rank1_days = [row["trading_day"] for row in source["rank1"]]
    require(rank1_days == sorted(set(rank1_days)) and bool(rank1_days), "PIT_RANK1_CALENDAR_COVERAGE")
    for row in source["rank1"]:
        day = row["trading_day"]
        prior = row.get("source_available_at") or row.get("source_closed_at") or row.get("readback_by")
        opening = clock(source["sessions"][day][0][0])
        require(prior and clock(prior) < opening == clock(row["first_session_open"]),
                f"PIT_RANK1_KNOWLEDGE_CLOCK:{row['contract']}:{day}")


def local_ohlc(raw):
    return tuple(getattr(raw, name) for name in ("open", "high", "low", "close"))


def rebuild_signal_bars(config, packet, part, owner):
    ends = intraday_endpoints(packet.sessions, config.signal_frequency)
    frozen = iter(part["signal_bars"])
    rows = []
    for minute in packet.minutes.values():
        if minute.session.day > date.fromisoformat(part["end"]):
            break
        require(not rows or minute.session == rows[-1].session, "SIGNAL_BUCKET_CROSSES_SESSION")
        rows.append(minute)
        if minute.end in ends:
            payload = _bar_input(rows, packet.slice_hash, config, owner)
            rows.clear()
            end, *ohlc = next(frozen)
            raw = payload.bar.bar
            require(
                clock(end) == local(raw.bar_end) and tuple(map(D, ohlc)) == local_ohlc(raw)
                and raw.completed and raw.physical_contract == config.contract
                and payload.available_at == minute.end + AVAILABILITY
                and payload.observed_at == minute.end and payload.confirmed_at == payload.available_at,
                f"CANONICAL_NATIVE_BAR_MISMATCH:{config.contract}:{end}",
            )
            yield payload
    require(not rows and next(frozen, None) is None, "CANONICAL_NATIVE_BAR_COVERAGE")


def frame_signature(frame):
    return (
        frame.main_state,
        frame.availability,
        tuple((a.kind, a.trade_eligibility, a.signal_id, a.reference_price) for a in frame.actions),
        tuple((hint.kind, hint.hint_id, hint.known_at, hint.quantity_effect) for hint in frame.hints),
    )


def expected_decision(frame, position):
    if not frame.bar.bar.observation_eligible:
        return frame.main_state.value, None, False, "WARMUP_ONLY"
    if frame.availability.status != FeatureRuntimeStatus.READY:
        return frame.main_state.value, None, False, frame.availability.reason_code or "FORMULA_UNAVAILABLE"
    if not frame.actions:
        return frame.main_state.value, None, False, frame.main_state.value
    action = frame.actions[-1]
    kind = action.kind.value
    if action.trade_eligibility != TradeEligibility.ELIGIBLE:
        return frame.main_state.value, kind, False, action.trade_eligibility.value
    if kind == "CLEAR" and not position:
        return frame.main_state.value, kind, False, "NO_CONFIRMED_POSITION"
    if kind == "BUILD" and position:
        return frame.main_state.value, kind, False, "POSITION_ALREADY_LONG"
    require(kind in {"BUILD", "CLEAR"}, f"UNEXPECTED_FORMULA_ACTION:{kind}")
    return frame.main_state.value, kind, True, kind


def verify_formula_prefixes(strategy, payloads):
    bars = [item.bar for item in payloads]
    first = payloads[0]
    identity = build_product_identity(first.bar.bar.product, STRATEGIES[strategy.strategy_id], first.bar.frequency,
                                      input_quality_policy=first.quality_policy, series_kind=first.bar.series_kind)
    frames = [frame for frame, _ in iter_replay_strategy_steps(identity, bars)]
    signatures = [frame_signature(frame) for frame in frames]
    cut = len(bars) // 2
    truncated = [frame_signature(frame) for frame, _ in iter_replay_strategy_steps(identity, bars[:cut])]
    # Change all four prices in a genuine future suffix, preserving the OHLC
    # order and timestamps. Comparing stored frames also detects backfilling.
    edited = [
        replace(bar, bar=replace(bar.bar, **{
            name: getattr(bar.bar, name) * (D("1.02") if i % 2 else D(".98"))
            for name in ("open", "high", "low", "close")
        }))
        for i, bar in enumerate(bars[cut:cut + 8])
    ]
    extended = [frame_signature(frame) for frame, _ in iter_replay_strategy_steps(identity, bars[:cut] + edited)]
    require(signatures[:cut] == truncated == extended[:cut], "FORMULA_PREFIX_OR_FUTURE_REPAINT")
    return frames, cut, len(edited)


def verify_signals(run, source, prepared, strategy, cached_bars, legs_by_day):
    report, snapshot = run["result"]["report"], run["snapshot"]
    rank1 = {row["trading_day"]: row["contract"] for row in source["rank1"]}
    old_flat = {index: clock(row["old_flat_at"]) for index, row in enumerate(report["rollovers"], start=1)}
    legs_by_contract = {config.contract: index for index, (config, _, _) in enumerate(prepared[0])}
    traces = defaultdict(list)
    fills = defaultdict(list)
    for row in report["signal_trace"]:
        leg = row.get("leg_index", legs_by_contract[row["contract"]])
        traces[leg].append(row)
    for row in report["native_fills"]:
        leg = legs_by_day[row["contract"], date.fromisoformat(row["trading_day"])]
        if "leg_index" in row:
            require(row["leg_index"] == leg and row["segment_id"] == snapshot["inputs"][leg]["segment_id"],
                    "PHYSICAL_FILL_ACTIVATION_SEGMENT")
        fills[leg].append(row)
    require(set(traces) == set(range(len(prepared[0]))), "SIGNAL_CONTRACT_SEGMENT_COVERAGE")
    signal_index = {}
    count = Counter()
    for leg, ((config, packet, _), part) in enumerate(zip(prepared[0], source["segments"], strict=True)):
        code = config.contract
        if "rollover_ownership_policy" in snapshot:
            from newow_period_reentry_native import leg_scope

            owner = leg_scope(snapshot["input_sha256"], part)
        else:
            owner = digest([snapshot["input_sha256"], code])
        if leg not in cached_bars:
            payloads = list(rebuild_signal_bars(config, packet, part, owner))
            frames, cut, edited = verify_formula_prefixes(strategy, payloads)
            cached_bars[leg] = payloads, frames, cut, edited, []
        payloads, frames, cut, edited, identities = cached_bars[leg]
        # On an identical physical prefix the selected formula states and
        # decision IDs depend on prices. Account eligibility below is
        # recomputed from each tier's own native fills at every bar.
        recheck_checkpoint = not identities
        fresh_identities = []
        states = strategy.seed() if recheck_checkpoint else None
        fill_times, positions = [], [0]
        for fill in fills[leg]:
            fill_times.append(clock(fill["native_fill_at"]))
            positions.append(positions[-1] + fill["quantity"] * (1 if fill["side"] == "BUY" else -1))
        require(fill_times == sorted(fill_times) and min(positions) == 0, "PHYSICAL_POSITION_CHRONOLOGY")
        available_callbacks = [minute.end for minute in packet.minutes.values() if minute.session.day >= config.start]
        true_ranges, previous_close = [], None
        warmup = evaluation = 0
        restart = {cut, len(payloads) - 1}
        for i, (row, payload, frame) in enumerate(zip(traces[leg], payloads, frames, strict=True)):
            known, end = payload.available_at, local(payload.bar.bar.bar_end)
            if recheck_checkpoint and i in restart:
                restored = decode_strategy_state(json.loads(json.dumps(encode_strategy_state(states))))
                require(encode_strategy_state(restored) == encode_strategy_state(states), "CHECKPOINT_SERIALIZATION")
                states = restored
            cutoff = bisect_left(fill_times, known)
            position = positions[cutoff]
            expected = expected_decision(frame, position)
            if recheck_checkpoint:
                states, decision = strategy.advance(
                    states, payload, scope_id=owner, config_revision=packet.slice_hash, account_as_of=known,
                    fill_prefix_ref=fills[leg][cutoff - 1]["native_trade_id"] if cutoff else "initial-flat",
                    position=D(bool(position)), position_contract=code,
                )
                action = decision.main_action.value if decision.main_action is not None else None
                require((decision.state.value, action, decision.execution_candidate, decision.reason) == expected,
                        f"STRATEGY_BATCH_OR_RESTART:{code}:{row['end']}")
                decision_id, formula_versions = decision.decision_id, decision.formula_versions
                fresh_identities.append((decision_id, formula_versions))
            else:
                decision_id, formula_versions = identities[i]
            require(
                expected == (row["state"], row["action"], row["execution_candidate"], row["reason"]),
                f"STRATEGY_FORMULA_OR_POSITION_GATE:{code}:{row['end']}",
            )
            require(row["decision_id"] == decision_id, f"DECISION_IDENTITY:{code}:{row['end']}")
            require(tuple(row["formula_versions"]) == formula_versions, "STRATEGY_FORMULA_VERSION")
            eligible = payload.bar.bar.observation_eligible
            next_at = bisect_right(available_callbacks, known)
            candidate_callback = available_callbacks[next_at] if eligible and next_at < len(available_callbacks) else None
            callback = clock(row["callback_at"]) if row["callback_at"] else None
            require(
                clock(row["end"]) == end and clock(row["known_at"]) == known
                and callback == candidate_callback and row["eligible"] == eligible
                and row["position_known"] == position and row["contract"] == code,
                f"FIRST_KNOWN_OR_POSITION_PREFIX:{code}:{row['end']}",
            )
            if "rollover_ownership_policy" in snapshot:
                require(row["leg_index"] == leg and row["segment_id"] == owner,
                        f"SIGNAL_ACTIVATION_SEGMENT:{code}:{row['end']}")
            active = bool(eligible and callback and rank1.get(packet.minutes[callback].session.day.isoformat()) == code
                          and (leg not in old_flat or old_flat[leg] <= callback))
            require(row["active"] == active, f"ACTIVE_PHYSICAL_OWNER:{code}:{row['end']}")
            if strategy.strategy_id == "newow_main_rise":
                formula_hints = frame.hints if eligible else ()
                for hint, fact in zip(formula_hints, row["hints"], strict=True):
                    hint_known = clock(fact["known_at"])
                    require((hint.hint_id, hint.kind, local(hint.known_at), hint.quantity_effect)
                            == (fact["id"], fact["kind"], hint_known, "none"),
                            f"MAIN_RISE_HINT_FORMULA:{code}:{row['end']}")
                    require(callback is None or callback > max(known, hint_known),
                            f"MAIN_RISE_HINT_FIRST_KNOWN:{code}:{row['end']}")
                    count["hints"] += 1
            high, low, close = (getattr(payload.bar.bar, name) for name in ("high", "low", "close"))
            if previous_close is not None:
                true_ranges.append(max(high - low, abs(high - previous_close), abs(low - previous_close)))
            atr = sum(true_ranges[-20:]) / 20 if len(true_ranges) >= 20 else None
            require((D(row["atr20"]) if row["atr20"] is not None else None) == atr, "ATR20_SOURCE")
            if active:
                require((code, row["end"]) not in signal_index, "DUPLICATE_ACTIVE_SIGNAL_SEGMENT")
                signal_index[code, row["end"]] = row
            previous_close = close
            warmup += not eligible
            evaluation += eligible
        require(warmup >= strategy.warmup_bars and evaluation > 0, f"WARMUP_OR_EVALUATION_COVERAGE:{code}")
        if recheck_checkpoint:
            identities.extend(fresh_identities)
        count.update({"bars": len(payloads), "evaluation_bars": evaluation, "prefix_bars": cut,
                      "future_bars_perturbed": edited, "warmup_bars": warmup, "checkpoint_probes": len(restart)})
        packet.verify_unchanged()
    return signal_index, dict(count)


def verify_attempts(report, specs, traces, strategy):
    attempts, orders = {}, {}
    role_prefix = "TREND" if strategy.strategy_id == "newow_trend" else "MAIN_RISE"
    legs_by_contract = {packet.paths[-1].stem: leg for leg, (packet, _, _, _, _) in enumerate(specs)}
    for attempt in report["attempts"]:
        signal_id, contract = attempt["signal_id"], attempt["contract"]
        require(signal_id not in attempts and attempt["side"] == 1, "ORDER_INTENT_IDENTITY")
        attempts[signal_id] = attempt
        known = clock(attempt["signal_available_at"])
        callback = clock(attempt["intent_created_at"])
        leg = attempt.get("leg_index", legs_by_contract[contract])
        packet = specs[leg][0]
        require(packet.paths[-1].stem == contract, "ATTEMPT_PHYSICAL_OWNER")
        require(known <= callback, "INTENT_BEFORE_FIRST_KNOWN")
        if attempt["role"] != "ROLL_CLOSE_OLD":
            row = traces[contract, attempt["signal_bar_end"]]
            expected = {"BUILD": role_prefix + "_ENTRY", "CLEAR": role_prefix + "_EXIT"}
            require(row["active"] and row["execution_candidate"] and row["known_at"] == attempt["signal_available_at"]
                    and clock(row["callback_at"]) == callback
                    and row.get("leg_index") == attempt.get("leg_index")
                    and row.get("segment_id") == attempt.get("segment_id")
                    and expected[row["action"]] == attempt["role"], "ATTEMPT_NOT_FROM_VERIFIED_ACTION")
            if row["action"] == "BUILD":
                require(D(attempt["atr20"]) == D(row["atr20"]), "ENTRY_ATR_MISMATCH")
        for child in attempt["orders"]:
            opened, end = (clock(child[name]) for name in ("candidate_open_at", "candidate_bar_end"))
            ready = clock(child["ready_after"])
            reference = clock(child["reference_known_at"])
            require(callback <= ready < opened and known < opened and reference < opened and end - opened == MINUTE
                    and packet.minutes[opened].session == packet.minutes[end].session, "ORDER_PHYSICAL_CLOCK")
            require(packet.minutes[reference - AVAILABILITY].close == D(child["order_reference_price"]),
                    "ORDER_REFERENCE_PRICE")
            if attempt["role"] != "ROLL_CLOSE_OLD":
                signal_end = clock(attempt["signal_bar_end"])
                signal_session = packet.minutes[signal_end].session
                first_open = clock(row["callback_at"]) + MINUTE
                require(opened >= first_open, "ORDER_BEFORE_FIRST_EXECUTABLE_OPEN")
                if child["position_effect"] == "OPEN":
                    require(signal_session == packet.minutes[end].session
                            and opened == first_open and end <= signal_session.end, "ENTRY_MISSED_FIRST_EXECUTABLE_OPEN")
            if native_id := child.get("native_order_id"):
                require(native_id not in orders and clock(child["native_order_at"]) == opened, "NATIVE_ORDER_IDENTITY")
                orders[native_id] = (attempt, child, packet.minutes[end].session.day.isoformat())
            else:
                require(child["filled"] == 0 and child["status"] == "NATIVE_ORDER_REJECTED", "NATIVE_ORDER_ABSENT")
    return attempts, orders


def amount_per_lot(row, effect, price, multiplier, scale):
    field = {"OPEN": "open_commission", "CLOSE": "close_commission", "CLOSE_TODAY": "close_commission_today"}[effect]
    scheme = row["commission_type"]
    require(scheme in {"by_money", "by_volume"}, "FEE_SCHEME")
    rate = D(row[field]) * scale
    return rate * price * multiplier if scheme == "by_money" else rate


def native_amount(raw, expected, reason, tolerance=FLOAT_TOLERANCE):
    binary = D.from_float(float.fromhex(raw["hex"]))
    require(D.from_float(float(raw["repr"])) == binary and abs(binary - expected) <= tolerance, reason)


def verify_fills(report, dated_specs, orders, source, tier, multiplier):
    slip, scale = COSTS[tier]
    by_day = defaultdict(list)
    filled, minute_used, opened_by_day = Counter(), Counter(), Counter()
    inventory = defaultdict(list)
    allocations = {}
    fees_exact = {}
    prior_basis = {row["trading_day"]: D(row["previous_equity"]) for row in report["native_settlements"]}
    fill_index = {}
    latest_fill = latest_flat = None
    entry_ids = set()
    for fill in report["native_fills"]:
        fid, oid = fill["native_trade_id"], fill["native_order_id"]
        attempt, order, day = orders[oid]
        contract = fill["contract"]
        trading_day = date.fromisoformat(day)
        packet, costs, limits, close_minima, _ = dated_specs[contract, trading_day]
        quote = packet.minutes[clock(fill["native_fill_at"])]
        opened, end = (clock(fill[name]) for name in ("modeled_fill_at", "native_fill_at"))
        known = clock(attempt["signal_available_at"])
        buying = fill["side"] == "BUY"
        effect, quantity = fill["position_effect"], fill["quantity"]
        require(
            fid not in fill_index and (latest_fill is None or end >= latest_fill)
            and fill["signal_id"] == attempt["signal_id"] and fill["role"] == attempt["role"]
            and fill["direction"] == order["direction"] == "LONG" and fill["side"] == order["side"]
            and effect == order["position_effect"] and buying == (effect == "OPEN")
            and contract == attempt["contract"] and day == fill["trading_day"] == quote.session.day.isoformat()
            and fill.get("leg_index") == attempt.get("leg_index")
            and clock(fill["native_fill_trading_at"]).date() == trading_day
            and type(quantity) is int and quantity > 0 and known < opened < end
            and opened == clock(order["candidate_open_at"]) == clock(fill["native_order_at"])
            and end == clock(order["candidate_bar_end"]),
            "NATIVE_FILL_CLOCK_AND_IDENTITY",
        )
        latest_fill = end
        tick = execution_tick(source["product"], trading_day)
        daily = packet.days[trading_day]
        price = quote.open + (slip * tick if buying else -slip * tick)
        minute_used[contract, end] += quantity
        require(
            daily.limit_down <= quote.open <= daily.limit_up
            and (quote.open < daily.limit_up if buying else quote.open > daily.limit_down)
            and daily.limit_down <= price <= daily.limit_up and quote.low <= price <= quote.high
            and quote.open % tick == price % tick == ZERO and quote.volume >= minute_used[contract, end]
            and quote.open == D(fill["reference_open"]) and quote.volume == D(order["minute_volume"])
            and price == D(order["modeled_price"]) == D(fill["price"]),
            "PHYSICAL_FILL_PRICE_LIMIT_TICK_OR_VOLUME",
        )
        dated = costs.rows[trading_day]
        fee_per_lot = amount_per_lot(dated, effect, price, multiplier, scale)
        fees_exact[fid] = fee = fee_per_lot * quantity
        require(money(fee) == D(fill["fee"]), "DATED_PER_LEG_FEE")
        amounts = fill["native_amounts"]
        for field, value in (("price", price), ("fee", fee), ("commission", fee), ("tax", ZERO)):
            native_amount(amounts[field], value, f"NATIVE_FILL_{field.upper()}", D(".000000005"))
        filled[oid] += quantity
        low, high, cap = limits[trading_day]
        require((low if buying else close_minima[trading_day]) <= order["quantity"] <= high, "DATED_ORDER_SIZE")
        if buying:
            require((not any(inventory.values()) or filled[oid] > quantity)
                    and (latest_flat is None or opened > latest_flat), "ENTRY_WITH_OPEN_POSITION")
            free = D(order["free_cash_before"])
            reference = D(order["order_reference_price"]) + slip * tick
            margin_rate = D(dated["long_margin_ratio"])
            reserve = reference * multiplier * margin_rate + amount_per_lot(dated, effect, reference, multiplier, scale)
            equity = prior_basis[day]
            budget = int(equity * D(".005") / (2 * D(attempt["atr20"]) * multiplier))
            if filled[oid] == quantity:
                require(D(attempt["prior_equity"]) == equity and tuple(attempt["dated_limits"]) == (low, high, cap)
                        and abs(D(attempt["reserve_per_lot"]) - reserve) < D(".00000001")
                        and order["quantity"] == min(budget, int(free / reserve), high, cap - opened_by_day[contract, day])
                        and free >= (price * multiplier * margin_rate + fee_per_lot) * order["quantity"],
                        "PRIOR_EQUITY_AND_CASH_SIZING")
            opened_by_day[contract, day] += quantity
            inventory[contract].append([fid, quantity])
            entry_ids.add(fid)
        else:
            require(fill["native_close_today_amount"] == (quantity if effect == "CLOSE_TODAY" else 0),
                    "NATIVE_CLOSE_TODAY_IDENTITY")
            left = quantity
            for lot in inventory[contract]:
                entry_id, remaining = lot
                trade_day = fill_index[entry_id]["trading_day"]
                if (trade_day == day) != (effect == "CLOSE_TODAY"):
                    continue
                used = min(left, remaining)
                if used:
                    allocations[entry_id, fid] = used
                    left -= used
                    lot[1] -= used
                if not left:
                    break
            require(not left, "FILL_CONTRACT_OR_CLOSE_TODAY_WITHOUT_POSITION")
            inventory[contract] = [lot for lot in inventory[contract] if lot[1]]
            if not inventory[contract]:
                latest_flat = end
        require(sum(bool(lots) for lots in inventory.values()) <= 1, "TWO_PHYSICAL_CONTRACT_POSITIONS")
        fill_index[fid] = fill
        by_day[day].append(fill)
    for oid, (_, order, _) in orders.items():
        require(filled[oid] == order["filled"] <= order["quantity"]
                and (not filled[oid] or filled[oid] <= D(order["minute_volume"])), "NATIVE_ORDER_QUANTITY_RECONCILIATION")
    return by_day, fill_index, inventory, allocations, fees_exact, entry_ids


def verify_rollovers(report, source, attempts, fills, snapshot):
    rollovers = report["rollovers"]
    mapping = {row["trading_day"]: row for row in source["rank1"]}
    require(len(rollovers) + 1 == len(source["segments"]), "ROLLOVER_COVERAGE")
    for leg, (roll, prior, successor) in enumerate(
        zip(rollovers, source["segments"][:-1], source["segments"][1:], strict=True),
    ):
        old, new = prior["contract"], successor["contract"]
        day = successor["start"]
        switch, flat = clock(roll["switch_at"]), clock(roll["old_flat_at"])
        require(
            (roll["old_contract"], roll["new_contract"], roll["trading_day"]) == (old, new, day)
            and clock(mapping[day]["first_session_open"]) == switch <= flat, "ROLLOVER_PHYSICAL_MAP_CLOCK",
        )
        if "old_leg_index" in roll:
            require((roll["old_leg_index"], roll["new_leg_index"]) == (leg, leg + 1), "ROLLOVER_LEG_IDENTITY")
            require((roll["old_segment_id"], roll["new_segment_id"]) ==
                    (snapshot["inputs"][leg]["segment_id"], snapshot["inputs"][leg + 1]["segment_id"]),
                    "ROLLOVER_ACTIVATION_SEGMENT_IDENTITY")
        old_fill = roll["old_close"]
        if old_fill:
            require(fills[old_fill["native_trade_id"]] == old_fill and old_fill["contract"] == old
                    and old_fill["role"] == "ROLL_CLOSE_OLD" and old_fill["side"] == "SELL"
                    and flat == clock(old_fill["native_fill_at"]), "ROLLOVER_OLD_CLOSE_PROOF")
        if new_entry := roll["new_entry"]:
            require(roll["outcome"] == "REOPENED" and new_entry == fills[new_entry["native_trade_id"]]
                    and new_entry["contract"] == new and new_entry["side"] == "BUY"
                    and flat < clock(attempts[new_entry["signal_id"]]["signal_bar_end"]), "ROLLOVER_REOPEN_PROOF")
        else:
            require(roll["outcome"] == "FLAT", "ROLLOVER_FLAT_PROOF")


def verify_reporting(row, orders, reporting):
    if not reporting:
        require("order_reporting_fees" not in row, "UNEXPECTED_ORDER_REPORTING")
        return {}
    day = row["trading_day"]
    by_contract = defaultdict(dict)
    for oid, (attempt, child, trading_day) in orders.items():
        if day == trading_day:
            by_contract[attempt["contract"]][oid] = child
    details = row["order_reporting_by_contract"]
    require(row["order_reporting_policy"] == cffex_reporting.POLICY
            and set(details) == set(by_contract), "CFFEX_ORDER_REPORT_COVERAGE")
    amounts = {}
    for contract, children in by_contract.items():
        entry = details[contract]
        submits = set(entry["submission_ids"])
        cancels = set(entry["cancellation_ids"])
        filled = {oid for oid, child in children.items() if child["filled"]}
        canceled_orders = {oid for oid, child in children.items() if child["status"] == "CANCELLED"}
        require(submits == set(children) and cancels == canceled_orders
                and filled == set(entry["filled_order_ids"])
                and len(filled) == entry["orders_with_fills"]
                and len(submits) == len(entry["submission_ids"]) and len(cancels) == len(entry["cancellation_ids"]),
                "CFFEX_ORDER_EVENT_IDENTITY")
        amount = cffex_reporting.reporting_fee(date.fromisoformat(day), len(submits) + len(cancels), len(filled))
        require(amount == D(entry["fee"]), "CFFEX_ORDER_REPORT_FEE")
        amounts[contract] = amount
    require(sum(amounts.values()) == D(row["order_reporting_fees"]), "CFFEX_DAILY_REPORT_FEE")
    return amounts


def verify_settlements(run, source, dated_specs, legs_by_day, orders, by_day, fees_exact, multiplier):
    result, snapshot = run["result"], run["snapshot"]
    report = result["report"]
    rows = report["native_settlements"]
    days = [row["trading_day"] for row in source["rank1"]]
    require(bool(days) and days == report["evaluation_trading_days"] == [row["trading_day"] for row in rows]
            and days == [row["trading_day"] for row in result["equity"]]
            and report["evaluation_initial_position"] == "FLAT"
            and D(report["evaluation_initial_equity"]) == INITIAL
            and clock(report["evaluation_start_at"]) == clock(source["rank1"][0]["first_session_open"]),
            "NATIVE_EVALUATION_WINDOW_AND_FLAT_SEED")
    reporting = GUIDED_PRODUCTS[snapshot["product"]].exchange == "CFFEX"
    equity = previous = peak = INITIAL
    fees = peak_drawdown = ZERO
    inventory = Counter()
    today_qty = Counter()
    daily_returns = {}
    rollover_before = {row["trading_day"]: row["old_contract"] for row in report["rollovers"]}
    for row, projected, owner in zip(rows, result["equity"], source["rank1"], strict=True):
        day_string, active = row["trading_day"], owner["contract"]
        day = date.fromisoformat(day_string)
        settled_at = clock(row["at"])
        require(row["at"] == projected["at"] and settled_at.date() == day and settled_at.hour >= 15
                and D(row["previous_equity"]) == previous and row["contract"] == active,
                f"NATIVE_SETTLEMENT_CLOCK_OR_OWNER:{day}")
        reporting_fees = verify_reporting(row, orders, reporting)
        expected_contracts = [rollover_before[day_string], active] if day_string in rollover_before else [active]
        require([item["contract"] for item in row["marks"]] == expected_contracts, f"PHYSICAL_MARK_COVERAGE:{day}")
        consumed, day_fees, today_qty = set(), sum(reporting_fees.values()), Counter()
        daily_mark = None
        for mark in row["marks"]:
            contract = mark["contract"]
            packet, costs, _, _, _ = dated_specs[contract, day]
            if "rollover_ownership_policy" in snapshot:
                leg = legs_by_day[contract, day]
                segment_id = snapshot["inputs"][leg]["segment_id"]
                require((mark["leg_index"], mark["segment_id"]) == (leg, segment_id),
                        f"SETTLEMENT_MARK_ACTIVATION_SEGMENT:{contract}:{day}")
                if contract == active:
                    require((row["leg_index"], row["segment_id"]) == (leg, segment_id),
                            f"SETTLEMENT_ACTIVATION_SEGMENT:{contract}:{day}")
            facts = packet.days[day]
            price = facts.settlement
            qty = inventory[contract]
            require(
                price == D(mark["settlement"]) and facts.previous_settlement == D(mark["previous_settlement"])
                and mark["previous_quantity"] == qty, f"PHYSICAL_MARK_OR_START_POSITION:{contract}:{day}",
            )
            gross = qty * (price - facts.previous_settlement) * multiplier
            commission = ZERO
            for fill in by_day.get(day_string, ()):
                if fill["contract"] != contract:
                    continue
                fid = fill["native_trade_id"]
                signed = fill["quantity"] * (1 if fill["side"] == "BUY" else -1)
                qty += signed
                if fill["position_effect"] in {"OPEN", "CLOSE_TODAY"}:
                    today_qty[contract] += signed
                gross += signed * (price - D(fill["price"])) * multiplier
                commission += fees_exact[fid]
                consumed.add(fid)
            inventory[contract] = qty
            require(
                qty >= 0 and qty == mark["quantity"] and money(gross) == D(mark["gross"])
                and money(commission) == D(mark["fees"]) and money(gross - commission) == D(mark["net"]),
                f"PHYSICAL_SETTLEMENT_PNL:{contract}:{day}",
            )
            equity += gross - commission
            day_fees += commission
            if contract == active:
                daily_mark = price
                margin_rate = D(costs.margin_at_settlement[day]["long_margin_ratio"])
                require(D(row["settlement_margin_rate"]) == margin_rate
                        and D(row["settlement_price"]) == price, f"DATED_MARGIN_OR_SETTLEMENT:{contract}:{day}")
        equity -= sum(reporting_fees.values())
        fees += day_fees
        net_equity = money(equity)
        expected_position = {contract: qty for contract, qty in inventory.items() if qty}
        require(
            len(consumed) == len(by_day.get(day_string, ())) and set(reporting_fees) <= set(expected_contracts)
            and set(expected_position) <= {active} and expected_position == row["positions"]
            and net_equity == D(row["equity"]) == D(projected["equity"])
            and money(day_fees) == D(row["fees"]), f"DAILY_NATIVE_EQUITY_OR_FEES:{day}",
        )
        require(net_equity > 0, f"NONPOSITIVE_SETTLED_EQUITY:{day}")
        after = row["after"]
        native_place = after["native_position"]
        held_quantity = expected_position.get(active, 0)
        margin = daily_mark * held_quantity * multiplier * margin_rate
        native_amount(after["native_equity"], equity, f"NATIVE_SETTLED_EQUITY:{day}")
        native_amount(after["native_margin"], margin, f"NATIVE_SETTLED_MARGIN:{day}")
        native_amount(after["native_cash"], equity - margin, f"NATIVE_SETTLED_CASH:{day}")
        native_amount(after["native_frozen_cash"], ZERO, f"NATIVE_SETTLED_FROZEN_CASH:{day}")
        if held_quantity:
            require(native_place["quantity"] == held_quantity
                    and native_place["today_quantity"] == today_qty[active], f"NATIVE_SETTLED_POSITION:{day}")
            native_amount(native_place["last_price"], daily_mark, f"NATIVE_SETTLED_PRICE:{day}")
            native_amount(native_place["basis"], daily_mark, f"NATIVE_SETTLED_BASIS:{day}")
            native_amount(native_place["equity"], ZERO, f"NATIVE_SETTLED_MARKED_PNL:{day}")
        else:
            require(native_place is None, f"NATIVE_POSITION_WHILE_FLAT:{day}")
        daily_returns[day_string] = str(net_equity / previous - 1)
        previous = net_equity
        peak = max(peak, net_equity)
        drawdown = 1 - net_equity / peak
        require(abs(D(projected["drawdown"]) - drawdown) <= D("1e-26"), f"NATIVE_DRAWDOWN:{day}")
        peak_drawdown = max(peak_drawdown, drawdown)
    require(set(by_day).issubset(daily_returns), "FILLS_OUTSIDE_EVALUATED_DAYS")
    return net_equity - INITIAL, fees, peak_drawdown, daily_returns


def verify_trades(result, fill_index, inventory, allocations, fees_exact, entry_ids, multiplier):
    terminal = {entry_id: remaining for lots in inventory.values() for entry_id, remaining in lots}
    marks = {mark["contract"]: D(mark["settlement"]) for mark in result["report"]["native_settlements"][-1]["marks"]}
    remaining = dict(terminal)
    closed = dict(allocations)
    for trade in result["trades"]:
        entry_id = trade["native_entry_id"]
        entry = fill_index[entry_id]
        qty = trade["quantity"]
        opening_price = D(entry["price"])
        require(
            entry_id in entry_ids and trade["contract"] == entry["contract"]
            and trade["direction"] == "LONG" and trade["entry_at"] == entry["modeled_fill_at"]
            and D(trade["entry_price"]) == opening_price and trade["entry_signal_id"] == entry["signal_id"],
            "TRADE_ENTRY_OR_PHYSICAL_CONTRACT",
        )
        opening_fees = qty * (fees_exact[entry_id] / entry["quantity"])
        if trade["status"] == "CLOSED":
            exit_id = trade["native_exit_id"]
            closing = fill_index[exit_id]
            total_fees = opening_fees + qty * (fees_exact[exit_id] / closing["quantity"])
            closing_price = D(closing["price"])
            net_pnl = qty * (closing_price - opening_price) * multiplier - total_fees
            require(
                closed.pop((entry_id, exit_id)) == qty and trade["exit_at"] == closing["modeled_fill_at"]
                and trade["exit_signal_id"] == closing["signal_id"] and D(trade["exit_price"]) == closing_price
                and D(trade["fees"]) == money(total_fees) and D(trade["net_pnl"]) == money(net_pnl),
                "CLOSED_TRADE_NATIVE_FILL_ALLOCATION",
            )
        else:
            mark = marks[trade["contract"]]
            require(
                trade["status"] == "OPEN" and remaining.pop(entry_id) == qty and D(trade["mark_price"]) == mark
                and D(trade["fees"]) == money(opening_fees)
                and D(trade["unrealized_pnl"]) == money(qty * (mark - opening_price) * multiplier),
                "OPEN_TRADE_NATIVE_FILL_ALLOCATION",
            )
    require(not closed and not remaining, "UNPROJECTED_NATIVE_TRADE_ALLOCATION")
    return len(entry_ids - terminal.keys())


def comparison_inputs(run, source, dated_specs):
    report, snap = run["result"]["report"], run["snapshot"]
    execution_knobs = {k: v for k, v in snap["conditions"].items()
                       if k not in {"interval", "input_manifest_sha256", "warmup_bars"}}
    return {
        "valuation_window": (
            snap["start"], snap["end"], report["evaluation_start_at"], report["evaluation_trading_days"],
        ),
        "execution_terms": (execution_knobs, snap["availability_policy"], snap["money_policy"], snap["execution_policy_version"]),
        "strategy_identity": (snap["strategy_id"], snap["formula_version"], snap["profile_id"], snap["decision_policy"]),
        "rank1": {row["trading_day"]: row for row in source["rank1"]},
        "segments": [[part[k] for k in ("contract", "start", "end", "through")] for part in source["segments"]],
        "sessions": {day: source["sessions"][day] for day in report["evaluation_trading_days"]},
        "files": {item["contract"]: item["files"] for item in snap["inputs"]},
        "dated_terms": {
            (contract, day.isoformat()): (
                {k: D(v) if k != "commission_type" else v for k, v in costs.rows[day].items()
                 if k in {"commission_type", "open_commission", "close_commission", "close_commission_today",
                          "long_margin_ratio", "short_margin_ratio"}},
                {k: D(v) for k, v in costs.margin_at_settlement[day].items()
                 if k in {"long_margin_ratio", "short_margin_ratio"}},
                (limits[day][0], close_minima[day], limits[day][1], caps[day]), execution_tick(source["product"], day),
            )
            for (contract, day), (_, costs, limits, close_minima, caps) in dated_specs.items()
        },
    }


def compare_inputs(lhs, rhs):
    for field in ("valuation_window", "execution_terms", "strategy_identity", "segments"):
        require(lhs[field] == rhs[field], f"PAIR_DIFFERENT_{field.upper()}")
    for field in ("rank1", "sessions", "files", "dated_terms"):
        left, right = lhs[field], rhs[field]
        for key in sorted(left.keys() | right.keys()):
            if left.get(key) != right.get(key):
                suffix = ":".join(key) if isinstance(key, tuple) else key
                raise ValueError(f"PAIR_DIFFERENT_{field.upper()}:{suffix}")


def verify_original(run, source, prepared, tier, strategy, cached_bars):
    from newow_period_native import period_limits

    check_snapshot(run, source, prepared, tier, strategy)
    specs = [
        (packet, costs, *period_limits(config, packet, costs, tuple(day for day in packet.days if day >= config.start)))
        for config, packet, costs in prepared[0]
    ]
    legs_by_day = {}
    for index, ((config, _, _), (_, costs, _, _, _)) in enumerate(zip(prepared[0], specs, strict=True)):
        for day in costs.rows:
            key = config.contract, day
            require(key not in legs_by_day, f"DUPLICATE_PHYSICAL_EVALUATION_DAY:{key[0]}:{key[1]}")
            legs_by_day[key] = index
    dated_specs = {key: specs[index] for key, index in legs_by_day.items()}
    traces, causality = verify_signals(run, source, prepared, strategy, cached_bars, legs_by_day)
    report = run["result"]["report"]
    attempts, orders = verify_attempts(report, specs, traces, strategy)
    multiplier = GUIDED_PRODUCTS[source["product"]].multiplier
    by_day, fills, inventory, allocations, exact_fees, entry_ids = verify_fills(
        report, dated_specs, orders, source, tier, multiplier,
    )
    verify_rollovers(report, source, attempts, fills, run["snapshot"])
    net, fees, drawdown, daily = verify_settlements(run, source, dated_specs, legs_by_day, orders, by_day, exact_fees, multiplier)
    closed = verify_trades(run["result"], fills, inventory, allocations, exact_fees, entry_ids, multiplier)
    for _, packet, _ in prepared[0]:
        packet.verify_unchanged()
    metrics = {
        "days": len(daily), "fills": len(fills), "closed": closed, "net_return": str(net / INITIAL),
        "net_cny": str(net), "fees": str(money(fees)), "max_drawdown": str(drawdown),
        "causality": causality, "attempts": len(attempts), "rollovers": len(report["rollovers"]),
    }
    return metrics, (daily, comparison_inputs(run, source, dated_specs))


def gap_row(row, gap):
    return dict(row, status="EVIDENCE_INSUFFICIENT", reason=gap.get("reason") or gap["code"],
                day=gap.get("trading_day", gap.get("day")), contract=gap.get("contract"),
                affected_since=gap.get("affected_since"), affected_through=gap.get("affected_through"),
                gap_domain=gap.get("gap_domain"))


def diagnose_admission(payload, bundle, expected):
    from app.backtest_center.errors import BacktestError
    from newow_period_native import execution_calendar, period_limits, prepare_window

    seen = set()
    for part in payload["segments"]:
        contract = part["contract"]
        domain = "PHYSICAL_EXECUTION_INPUT"
        try:
            if contract in seen:
                raise BacktestError("NEWOW_PERIOD_PHYSICAL_CONTRACT_UNVERIFIED")
            seen.add(contract)
            # Isolate the first failed physical subwindow without changing the
            # registered input or starting the native account.
            specs, _ = prepare_window(dict(payload, segments=[part]), bundle)
            config, packet, costs = specs[0]
            domain = "DATED_EXECUTION_TERMS"
            period_limits(config, packet, costs, execution_calendar(config, packet))
        except (BacktestError, KeyError, OSError) as exc:
            actual = getattr(exc, "code", None)
            if actual != expected:
                return {}
            if any(token in actual for token in ("COST", "ORDER", "LIMIT", "TRADING_PARAMETERS")):
                domain = "DATED_EXECUTION_TERMS"
            day = getattr(exc, "trading_day", None)
            return {
                "contract": contract, "trading_day": str(day) if day else None,
                "affected_since": part["start"], "affected_through": part["through"], "gap_domain": domain,
            }
    return {}


def verify_cell(key, folder, bundle):
    from newow_period_native import prepare_window

    window, product, frequency = key
    stem = f"{window}-{product.lower()}-{frequency}"
    source_path = folder / f"{stem}-input.json"
    state_path = folder / f"{stem}-execution-state.json"
    reentry_path = folder / f"{stem}-reentry-execution-state.json"
    gap_path = folder / f"{stem}-gap.json"
    base = dict(window=window, product=product, frequency=frequency, status="PENDING", run_id=None, artifact=None,
                reason="WAITING_FOR_RESEARCH_ORIGINAL", day=None, contract=None,
                **dict.fromkeys(FIELDS))
    state, gap = {}, None
    payload = prepared = None
    input_sha = None
    error = None
    cache = defaultdict(dict)
    try:
        if gap_path.exists():
            gap = read_json(gap_path)
        if state_path.exists():
            state = read_json(state_path)
        if reentry_path.exists():
            from newow_period_reentry_native import prepare_reentry

            reentry = read_json(reentry_path)
            require(not state or state["input_sha256"] == reentry["input_sha256"], "REENTRY_STATE_INPUT_IDENTITY")
            state = reentry
            prepare_window = prepare_reentry
        if source_path.exists():
            source = read_json(source_path)
            payload, input_sha = source["payload"], source["sha256"]
            require(digest(payload) == input_sha and state.get("input_sha256", input_sha) == input_sha
                    and tuple(payload[field] for field in ("since", "through")) == WINDOWS[window]
                    and payload["product"] == product.lower()
                    and payload["frequency"] == frequency, "FROZEN_INPUT_IDENTITY")
            require(not gap, "FROZEN_INPUT_AND_GAP_CONFLICT")
    except (OSError, KeyError, TypeError, ValueError) as exc:
        error = type(exc).__name__ if isinstance(exc, OSError) else str(exc)
    rows, daily = [], {}
    admissions = {}
    for name in STRATEGIES:
        strategy = strategy_for(name)
        for tier in range(3):
            row = dict(base, strategy=name, tier=tier)
            item = state.get("originals_by_tier", {}).get(str(tier), {}).get(name, {})
            if error:
                rows.append(gap_row(row, {"reason": error}))
                continue
            if "id" not in item:
                if item or gap:
                    evidence = item or {**gap, "gap_domain": "CANONICAL_INPUT"}
                    if item and payload and item.get("reason") and not item.get("contract"):
                        reason = item["reason"]
                        if reason not in admissions:
                            admissions[reason] = diagnose_admission(payload, bundle, reason)
                        evidence = {**item, **admissions[reason]}
                    rows.append(gap_row(row, evidence))
                else:
                    rows.append(row)
                continue
            row.update(run_id=item["id"], artifact=item["artifact"])
            try:
                run, artifact_hash = load_original(folder, item, input_sha, row)
                row["artifact_sha256"] = artifact_hash
                if code := run["result"].get("diagnostic"):
                    require(item.get("reason") == code, "RUN_EXECUTION_DIAGNOSTIC_IDENTITY")
                    rows.append(gap_row(row, {**item, "gap_domain": "NATIVE_EXECUTION"}))
                    continue
                require(item["status"] == "COMPLETE", "RUN_EXECUTION_STATUS")
                if prepared is None:
                    prepared = prepare_window(payload, bundle)
                with localcontext(MONEY_CONTEXT):
                    metrics, evidence = verify_original(run, payload, prepared, tier, strategy, cache[name])
                daily[name, tier] = evidence
                rows.append(dict(row, **metrics, status="VERIFIED", reason=None))
            except (ArithmeticError, KeyError, OSError, RuntimeError, StopIteration, TypeError, ValueError) as exc:
                reason = getattr(exc, "code", None) or (type(exc).__name__ if isinstance(exc, OSError) else str(exc))
                rows.append(gap_row(row, {"reason": reason or type(exc).__name__, "gap_domain": "INDEPENDENT_VERIFICATION",
                                          "contract": getattr(exc, "contract", None),
                                          "trading_day": str(day) if (day := getattr(exc, "trading_day", None)) else None}))
    return rows, daily


def verify_matched(key, folder, bundle):
    base = dict(zip(("window", "product"), key, strict=True))
    cells, matrices = {}, {}
    for frequency in FREQUENCIES:
        rows, evidence = verify_cell((*key, frequency), folder, bundle)
        cells[frequency] = {(row["strategy"], row["tier"]): row for row in rows}
        matrices[frequency] = evidence
    pairs = []
    for name in STRATEGIES:
        for tier in range(3):
            pair = dict(base, strategy=name, tier=tier, status="PENDING", days=None,
                        mean_daily_return_difference=None, cumulative_return_difference=None,
                        max_drawdown_difference=None, reason=None, day=None, contract=None)
            one, two = (cells[f][name, tier] for f in FREQUENCIES)
            pair.update(run_id_30m=one["run_id"], run_id_60m=two["run_id"])
            missing = [row for row in (one, two) if row["status"] != "VERIFIED"]
            if missing:
                blocker = next((row for row in missing if row["status"] == "EVIDENCE_INSUFFICIENT"), missing[0])
                pair.update(status=blocker["status"], day=blocker["day"], contract=blocker["contract"],
                            reason=" | ".join(f"{r['frequency']}:{r['reason']}" for r in missing))
            else:
                a, left = matrices["30m"][name, tier]
                b, right = matrices["60m"][name, tier]
                try:
                    compare_inputs(left, right)
                    require(list(a) == list(b) and bool(a), "PAIR_SETTLEMENT_CALENDAR")
                    with localcontext(MONEY_CONTEXT):
                        daily_diff = [D(a[day]) - D(b[day]) for day in a]
                        pair.update(
                            status="VERIFIED", days=len(a),
                            mean_daily_return_difference=str(sum(daily_diff) / len(a)),
                            cumulative_return_difference=str(D(one["net_return"]) - D(two["net_return"])),
                            max_drawdown_difference=str(D(one["max_drawdown"]) - D(two["max_drawdown"])),
                        )
                except ValueError as exc:
                    reason = str(exc)
                    tokens = reason.split(":")
                    pair.update(status="EVIDENCE_INSUFFICIENT", reason=reason,
                                day=next((p for p in tokens if re.fullmatch(r"\d{4}-\d{2}-\d{2}", p)), None),
                                contract=next((p for p in tokens if re.fullmatch(r"[A-Z]+\d{4}", p)), None))
            pairs.append(pair)
    return [row for cell in cells.values() for row in cell.values()], pairs


def run_job(arguments):
    return verify_matched(*arguments)


def retain_verified_snapshot(output, rows, pairs):
    previous = read_json(output)
    require(previous["schema_version"] == 1, "RESULTS_SCHEMA_VERSION")
    merged = []
    for name, inputs, keys in (
        ("rows", rows, ("window", "product", "frequency", "strategy", "tier")),
        ("pairs", pairs, ("window", "product", "strategy", "tier")),
    ):
        indexed = {tuple(row[key] for key in keys): row for row in previous[name]}
        require(len(indexed) == len(previous[name]), "DUPLICATE_RESULTS_IDENTITY")
        for row in inputs:
            identity = tuple(row[key] for key in keys)
            require(identity in indexed, "RESULTS_SUBSET_IDENTITY")
            indexed[identity] = row
        merged.append(list(indexed.values()))
    return merged


def launch():
    values, _ = profile(runtime_directory() / PROFILE)
    env = {**os.environ, **{name: values[name] for name in PLUS}, "PYTHONDONTWRITEBYTECODE": "1",
           "PYTHONPATH": os.pathsep.join(str(ROOT / path) for path in ("services/quant-api", "packages/quant-core"))}
    executable = values["GUIYI_BACKTEST_PLUS_PYTHON"]
    os.execve(executable, [executable, "-u", str(Path(__file__).resolve()), "--native", *sys.argv[1:]], env)


def main():
    with (ROOT / "docs/research/phase1-market-coverage.csv").open(encoding="utf-8", newline="") as stream:
        registered_products = sorted({row["symbol"].lower() for row in csv.DictReader(stream)})
    require(len(registered_products) == 43, "REGISTERED_PRODUCT_COUNT")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--native", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--folder", type=Path, default=ROOT / "output/newow-period-202612")
    parser.add_argument("--bundle", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--cohort", choices=WINDOWS, action="append")
    parser.add_argument("--product", type=str.lower, choices=registered_products, action="append")
    parser.add_argument("--workers", type=int, choices=range(1, 9), default=1)
    parser.add_argument("--update", action="store_true", help="Replace checked cells in an existing full results file.")
    args = parser.parse_args()
    if args.bundle:
        bundle = args.bundle
    elif "GUIYI_BACKTEST_PLUS_BUNDLE" in os.environ:
        bundle = Path(os.environ["GUIYI_BACKTEST_PLUS_BUNDLE"])
    else:
        values, _ = profile(runtime_directory() / PROFILE)
        bundle = Path(values["GUIYI_BACKTEST_PLUS_BUNDLE"])
    output = args.output or args.folder / "verified-results.json"
    jobs = [
        ((window, product.upper()), args.folder, bundle)
        for window in (args.cohort or WINDOWS)
        for product in (args.product or registered_products)
    ]
    rows, pairs = [], []
    if args.workers == 1:
        outcomes = list(map(run_job, jobs))
    else:
        with ProcessPoolExecutor(max_workers=args.workers) as pool:
            outcomes = list(pool.map(run_job, jobs))
    for cell_rows, cell_pairs in outcomes:
        rows.extend(cell_rows)
        pairs.extend(cell_pairs)
    if args.update:
        rows, pairs = retain_verified_snapshot(output, rows, pairs)
    write_json(output, {"schema_version": 1, "rows": rows, "pairs": pairs})
    print(json.dumps({"rows": dict(Counter(row["status"] for row in rows)),
                      "pairs": dict(Counter(pair["status"] for pair in pairs))}, ensure_ascii=False))


if __name__ == "__main__":
    if "--native" not in sys.argv:
        launch()
    main()
