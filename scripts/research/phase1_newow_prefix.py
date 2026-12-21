"""P1-09 isolation checks over the four preselected JM 60m Native Runs."""

import argparse
import gzip
import json
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from contextlib import ExitStack
from dataclasses import replace
from datetime import date, datetime, timedelta
from decimal import Decimal
from hashlib import file_digest
from pathlib import Path
from statistics import mean, median

import h5py
import numpy as np

from app.backtest_center.native_plus import _bar_input
from app.backtest_center.native_signal_bars import intraday_endpoints, next_intraday_open
from app.backtest_center.native_strategy import decode_strategy_state, encode_strategy_state, strategy_for
from app.backtest_center.plus_inputs import (
    MINUTE,
    NativeConfig,
    _calendar_days,
    _cash_day,
    _day,
    _input_sessions,
    _minute,
    local,
)
from app.backtest_center.plus_reconcile import candidate_quote

from phase1_newow_history import (
    FOCAL, ROOT, ZERO, cycles, fixed_path_stress, get_index, read_run, reader, require, select_store,
)


def fingerprint(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def prices(bundle, run_files, contract, lo, hi, daily_rows, cfg):
    minute_path = bundle / f"h5/future/{contract}.h5"
    require(fingerprint(minute_path) == run_files[minute_path.name], "MINUTE_FILE_HASH_MISMATCH")
    dates = _calendar_days(bundle / "trading_dates.npy", lo, hi, np)
    sessions = _input_sessions(cfg, dates, None)
    results = {}
    with h5py.File(minute_path, "r") as stream:
        index = stream["index"][:]
        chronology = {day: i for i, day in enumerate(map(_day, index["date"]))}
        require(len(chronology) == len(index), "MINUTE_DATE_DUPLICATION")
        table = stream["data"]
        for day, windows in sessions.items():
            if day not in chronology or day not in daily_rows:
                raise ValueError(f"PHYSICAL_DAY_MISSING:{contract}:{day}")
            item = chronology[day]
            start = int(index[item]["line_no"])
            end = int(index[item + 1]["line_no"]) if item + 1 < len(index) else len(table)
            rows = table[start:end]
            marks = _cash_day(day, daily_rows[day])
            bounds = [(session, stamp) for session in windows for stamp in session.minute_ends()]
            require(len(bounds) == len(rows), f"SESSION_COVERAGE_MISMATCH:{contract}:{day}")
            for (window, stamp), row in zip(bounds, rows, strict=True):
                results[stamp] = _minute(stamp, window, row, marks)
    return results


def load_bar_rows(db, run_id):
    return [json.loads(raw) for raw, in db.execute(
        "SELECT payload FROM bt_rows WHERE run_id=? AND kind='bars' ORDER BY seq", (run_id,),
    )]


def group_signal_bars(minutes, cfg, source):
    owner = f"research-only:{cfg.contract}"
    windows = tuple(dict.fromkeys(minute.session for minute in minutes.values()))
    endpoints = intraday_endpoints(windows, cfg.signal_frequency)
    minute_rows = []
    for stamp, minute in minutes.items():
        minute_rows.append(minute)
        if stamp in endpoints:
            yield _bar_input(minute_rows, source, cfg, owner)
            minute_rows.clear()
    require(not minute_rows, "INCOMPLETE_SIGNAL_BAR")


def shape(payload):
    item = payload.bar.bar
    return (local(item.bar_end).isoformat(), str(item.trading_day), item.physical_contract,
            item.open, item.high, item.low, item.close)


def native_shape(item):
    return (item["at"], item["trading_day"], item["contract"],
            *(Decimal(item[key]) for key in ("open", "high", "low", "close")))


def check_fill_clocks(report, files, daily, cfg):
    attempts = {a["signal_id"]: a for a in report["attempts"] if a.get("signal_id")}
    result = Counter()
    failures = []
    for fill in report["native_fills"]:
        result["all_fills"] += 1
        src = files[fill["contract"]]
        opened = datetime.fromisoformat(fill["modeled_fill_at"])
        actual = datetime.fromisoformat(fill["native_fill_at"])
        signal_at = datetime.fromisoformat(fill["signal_available_at"])
        ordered = datetime.fromisoformat(fill["native_order_at"])
        quote = src.get(actual)
        attempt = attempts.get(fill["signal_id"])
        if quote is None or actual != opened + MINUTE or ordered != opened or not signal_at < opened:
            failures.append((fill["native_trade_id"], "FILL_CLOCK_OR_MINUTE_MISMATCH"))
            continue
        if quote.session.day.isoformat() != fill["trading_day"]:
            failures.append((fill["native_trade_id"], "FILL_TRADING_DAY_MISMATCH"))
            continue
        price, blocked = candidate_quote(
            quote, _cash_day(quote.session.day, daily[fill["contract"]][quote.session.day]),
            Decimal("0.5"), cfg.slippage_ticks, buying=fill["side"] == "BUY",
        )
        if blocked or price != Decimal(fill["price"]):
            failures.append((fill["native_trade_id"], blocked or "FILL_PRICE_MISMATCH"))
            continue
        if fill["role"] == "ROLL_CLOSE_OLD":
            result["roll_close_next_minute_quote"] += 1
            continue
        if attempt is None or attempt.get("native_order_id") != fill["native_order_id"]:
            failures.append((fill["native_trade_id"], "SIGNAL_ATTEMPT_MISSING"))
            continue
        signal_bar = datetime.fromisoformat(fill["signal_bar_end"])
        signal_minute = src.get(signal_bar)
        if (signal_minute is None or signal_minute.session != quote.session
                or signal_at != signal_bar + timedelta(seconds=2)
                or next_intraday_open(signal_at, quote.session.end, cfg.execution_delay_minutes) != opened
                or attempt.get("candidate_bar_end") != actual.isoformat()):
            failures.append((fill["native_trade_id"], "DECISION_OR_FIRST_SAME_SESSION_MISMATCH"))
            continue
        result["same_session_next_minute_quote"] += 1
    return {**dict(result), "failures": failures}


def position_prefix(fills, payloads):
    own = sorted((datetime.fromisoformat(f["modeled_fill_at"]), f["position_effect"])
                 for f in fills if f["contract"] == payloads[0].bar.bar.physical_contract)
    times = [item[0] for item in own]
    positions = [ZERO]
    for _, effect in own:
        positions.append(positions[-1] + (1 if effect == "OPEN" else -1))
        require(positions[-1] in (0, 1), "POSITION_PREFIX_INVALID")
    return [positions[bisect_left(times, p.available_at)] for p in payloads]


def decisions(strategy, payloads, positions, *, checkpoint=None):
    state = strategy.seed()
    outcomes = []
    for i, (payload, position) in enumerate(zip(payloads, positions, strict=True)):
        if i == checkpoint:
            state = decode_strategy_state(encode_strategy_state(state))
        state, decision = strategy.advance(
            state, payload, scope_id="phase1-jm-isolation", config_revision=strategy.profile_id,
            account_as_of=payload.available_at, fill_prefix_ref=f"recorded-positions-through-{i}",
            position=position, position_contract=payload.bar.bar.physical_contract,
        )
        outcomes.append(decision)
    return outcomes


def prefix_audit(config, payloads, report):
    strategy = strategy_for(config.strategy_id)
    positions = position_prefix(report["native_fills"], payloads)
    evaluation_cut = len(payloads) // 2
    full = decisions(strategy, payloads, positions)
    independently_truncated = decisions(strategy, payloads[:evaluation_cut], positions[:evaluation_cut])
    resumed = decisions(strategy, payloads, positions, checkpoint=evaluation_cut)

    altered = payloads[:evaluation_cut]
    for suffix_index, payload in enumerate(payloads[evaluation_cut:]):
        bar = payload.bar.bar
        shift = Decimal(20 if suffix_index % 3 else -20)
        altered.append(replace(payload, bar=replace(payload.bar, bar=replace(
            bar, open=bar.open + shift, high=bar.high + shift, low=bar.low + shift, close=bar.close + shift,
        ))))
    mutated = decisions(strategy, altered, positions)
    original_actions = {
        (a["signal_bar_end"], a["action"]) for a in report["attempts"]
        if a["contract"] == config.contract and a.get("signal_bar_end") and a.get("role") != "ROLL_CLOSE_OLD"
    }
    local_actions = {
        (local(p.bar.bar.bar_end).isoformat(), d.main_action.value) for p, d in zip(payloads, full, strict=True)
        if d.main_action is not None and p.bar.bar.observation_eligible
    }
    return {
        "bars": len(payloads), "evaluation_bars": sum(p.bar.bar.observation_eligible for p in payloads),
        "truncated_prefix_bars": evaluation_cut,
        "prefix_differences": sum(x != y for x, y in zip(independently_truncated, full[:evaluation_cut], strict=True)),
        "perturb_future_prefix_differences": sum(x != y for x, y in zip(
            mutated[:evaluation_cut], full[:evaluation_cut], strict=True,
        )),
        "checkpoint_resume_differences": sum(x != y for x, y in zip(full, resumed, strict=True)),
        "perturbed_suffix_action_state_differences": sum(
            (x.state, x.main_action) != (y.state, y.main_action)
            for x, y in zip(full[evaluation_cut:], mutated[evaluation_cut:], strict=True)
        ),
        "native_actions": len(original_actions), "isolated_actions": len(local_actions),
        "matching_bar_and_action": len(original_actions & local_actions),
        "only_native_action": sorted(original_actions - local_actions),
        "only_isolated_action": sorted(local_actions - original_actions),
    }


def event_study(report, bars):
    by_contract = defaultdict(list)
    for bar in bars:
        by_contract[bar["contract"]].append(bar)
    hints = report["strategy_hints"]
    actions = [dict(kind=a["action"], contract=a["contract"], bar_end=a["signal_bar_end"],
                    known_at=a["signal_available_at"], quantity_effect="signal")
               for a in report["attempts"] if a.get("signal_bar_end") and a["action"] in ("BUILD", "CLEAR")]
    event_parts = defaultdict(list)
    for e in hints + actions:
        event_parts[e["kind"], e["contract"]].append(e)
    by_kind = defaultdict(lambda: defaultdict(lambda: [Counter(), []]))
    for (kind, contract), events in event_parts.items():
        rows = by_contract[contract]
        labels = {b["at"]: idx for idx, b in enumerate(rows)}
        events.sort(key=lambda e: (e["known_at"], e["bar_end"]))
        for horizon in (3, 5, 8):
            current = -1
            counters, outcomes = by_kind[kind][horizon]
            counters["raw"] += len(events)
            for event in events:
                idx = labels.get(event["bar_end"])
                if idx is None or not event["bar_end"] <= event["known_at"]:
                    counters["unverified"] += 1
                    continue
                if idx <= current:
                    counters["overlap"] += 1
                    continue
                if idx + horizon >= len(rows):
                    counters["segment_end"] += 1
                    continue
                last = rows[idx + horizon]
                if last["at"] <= event["known_at"]:
                    counters["unverified"] += 1
                    continue
                outcomes.append(Decimal(last["close"]) / Decimal(rows[idx]["close"]) - 1)
                current = idx + horizon
    return {kind: {h: {**dict(count), "n": len(vals),
                       "mean_return": mean(vals) if vals else None, "median_return": median(vals) if vals else None,
                       "positive": sum(value > 0 for value in vals)}
                   for h, (count, vals) in values.items()} for kind, values in sorted(by_kind.items())}


def build_lags(report, trend_report, bars):
    sequence_by_contract = defaultdict(dict)
    for bar in bars:
        sequence = sequence_by_contract[bar["contract"]]
        sequence[bar["at"]] = len(sequence)

    trend = defaultdict(list)
    for attempt in trend_report["attempts"]:
        if attempt["action"] == "BUILD" and attempt.get("signal_bar_end"):
            trend[attempt["contract"]].append(attempt)
    lags = []
    missing = 0
    for attempt in report["attempts"]:
        if attempt["action"] != "BUILD" or not attempt.get("signal_bar_end"):
            continue
        sequence = sequence_by_contract[attempt["contract"]]
        before = [signal for signal in trend[attempt["contract"]]
                  if signal["signal_available_at"] <= attempt["signal_available_at"]]
        if not before or before[-1]["signal_bar_end"] not in sequence or attempt["signal_bar_end"] not in sequence:
            missing += 1
            continue
        lags.append(sequence[attempt["signal_bar_end"]] - sequence[before[-1]["signal_bar_end"]])
    return {"raw_build_events": len(lags) + missing, "no_prior_trend_build": missing,
            "same_completed_bar": lags.count(0), "within_3_bars": sum(0 <= n <= 3 for n in lags),
            "within_5_bars": sum(0 <= n <= 5 for n in lags), "within_8_bars": sum(0 <= n <= 8 for n in lags),
            "median_bars": median(lags) if lags else None}


def path_and_regimes(report, minutes, daily, multiplier):
    # Daily H5 has no first-readback timestamp. Require a prior civil date and
    # keep these labels separate from the genuine point-in-time C3 population.
    daily_rows = {}
    for contract, dates in daily.items():
        state = []
        ema = atr = prior = None
        for index, (day, row) in enumerate(sorted(dates.items())):
            close = Decimal(str(row["close"]))
            if close <= 0:
                continue
            high, low = Decimal(str(row["high"])), Decimal(str(row["low"]))
            true_range = high - low if prior is None else max(high - low, abs(high - prior), abs(low - prior))
            prior = close
            if index == 20:
                ema = sum(row[1] for row in state[-20:]) / 21 + close / 21
            elif ema is not None:
                previous = ema
                ema += (close - ema) / 11
            if index == 13:
                atr = (sum(row[2] for row in state[-13:]) + true_range) / 14
            elif atr is not None:
                atr = (13 * atr + true_range) / 14
            trend = "UNKNOWN"
            if index > 20 and ema is not None:
                trend = ("UP" if close > ema > previous else
                         "DOWN" if close < ema < previous else "NEUTRAL")
            normalized = atr / close if atr is not None else None
            month_history = [row[3] for row in state[-252:]]
            vol = "UNKNOWN"
            if normalized is not None and len(month_history) == 252 and all(v is not None for v in month_history):
                rank = sum(value <= normalized for value in month_history)
                vol = "LOW" if rank <= 84 else "HIGH" if rank > 168 else "MEDIUM"
            state.append((day, close, true_range, normalized, trend, vol))
        daily_rows[contract] = state

    groups = defaultdict(list)
    trades, _ = cycles(report["native_fills"], multiplier)
    keys = {contract: sorted(series) for contract, series in minutes.items()}
    path = []
    for trade in trades:
        entry, exit_ = trade["entry"], trade["exit"]
        contract = trade["contract"]
        t1, t2 = [datetime.fromisoformat(f["modeled_fill_at"]) for f in (entry, exit_)]
        stamp = datetime.fromisoformat(entry["signal_available_at"])
        series = daily_rows[contract]
        eligible = [b for b in series if b[0] < stamp.date()]
        trend, vol = eligible[-1][-2:] if eligible else ("UNKNOWN", "UNKNOWN")
        groups["trend_historical_bar_proxy", trend].append(trade["net"])
        groups["volatility_historical_bar_proxy", vol].append(trade["net"])
        session = minutes[contract][t1 + MINUTE].session
        groups["entry_session", "NIGHT" if session.start.hour >= 21 else "DAY"].append(trade["net"])
        selected = keys[contract][bisect_left(keys[contract], t1 + MINUTE):bisect_right(keys[contract], t2)]
        quote = Decimal(entry["price"])
        unit = entry["quantity"] * multiplier
        high = max((minutes[contract][m].high for m in selected), default=quote)
        low = min((minutes[contract][m].low for m in selected), default=quote)
        mfe = max(ZERO, trade["gross"], (high - quote) * unit)
        mae = min(ZERO, trade["gross"], (low - quote) * unit)
        path.append((mfe, mae, max(ZERO, mfe - trade["gross"])))
    return {
        "groups": {"/".join(key): {"n": len(vals), "expectancy": mean(vals) if len(vals) >= 20 else None}
                   for key, vals in sorted(groups.items())},
        "path": {"covered": len(path), "median_mfe": median(p[0] for p in path) if path else None,
                 "median_mae": median(p[1] for p in path) if path else None,
                 "median_giveback": median(p[2] for p in path if p[0] > 0) if any(p[0] > 0 for p in path) else None},
    }


def provider_terms():
    terms = {}
    paths = sorted((ROOT / "output/newow-full-execution-inputs-20261202/rqdata-trading-parameters").glob("jm-*.json.gz"))
    for path in paths:
        with gzip.open(path, "rt") as stream:
            rows = json.load(stream)["rows"]
        for row in rows:
            terms[row["contract"], row["trading_day"]] = row
    return terms


def costs_audit(report, terms, multiplier):
    keys = {"OPEN": "open_commission", "CLOSE": "close_commission", "CLOSE_TODAY": "close_commission_today"}
    result = Counter()
    differences = []
    for fill in report["native_fills"]:
        price, fee = Decimal(fill["price"]), Decimal(fill["fee"])
        row = terms.get((fill["contract"], fill["trading_day"]))
        if row is None:
            result["unavailable"] += 1
            continue
        by_money = row["commission_type"] == "by_money"
        require(by_money or row["commission_type"] == "by_volume", "COMMISSION_SCHEME_UNKNOWN")
        result[row["commission_type"]] += 1
        amount = Decimal(row[keys[fill["position_effect"]]]) * fill["quantity"]
        if by_money:
            amount *= price * multiplier
        if amount == fee:
            result["matches_raw_provider"] += 1
        else:
            result["different_from_raw_provider"] += 1
            differences.append((fill["contract"], fill["trading_day"], fill["position_effect"], str(amount), str(fee)))
    return {"counts": dict(result), "differences": differences}


def run(bundle, out):
    rows = {r["run_id"]: r for r in get_index()}
    results = {}
    with ExitStack() as stack:
        db = reader(stack, {}, select_store(rows[FOCAL[0]]))
        runs = {run_id: read_run(db, rows[run_id]) for run_id in FOCAL}
        cfg, _, snap = runs[FOCAL[0]]
        run_files = snap["data_files"]
        require(all(other[2]["data_files"] == run_files for other in runs.values()), "INPUT_FILE_MAP_DIFFERS")
        for name in ("futures.h5", "trading_dates.npy"):
            require(fingerprint(bundle / name) == run_files[name], "BUNDLE_BASE_FILE_HASH_MISMATCH")
        contract_minutes = {}
        daily = {}
        with h5py.File(bundle / "futures.h5", "r") as h5:
            for idx, segment in enumerate(snap["contract_segments"]):
                contract = segment["contract"]
                daily[contract] = {_day(int(item["datetime"]) // 1_000_000): item for item in h5[contract][:]}
                lo = date.fromisoformat(min(v[0]["warmup_start"] for v in runs.values()) if idx == 0 else segment["start"])
                hi = date.fromisoformat(snap["contract_segments"][idx + 1]["start"]
                                        if idx + 1 < len(snap["contract_segments"]) else segment["end"])
                config = replace(NativeConfig.from_effective(cfg, logical=True), contract=contract)
                contract_minutes[contract] = prices(bundle, run_files, contract, lo, hi, daily[contract], config)
        multiplier = Decimal(snap["contract_multiplier"])
        terms = provider_terms()
        for run_id, (cfg, report, _snapshot) in runs.items():
            native = NativeConfig.from_effective(cfg, logical=True)
            stop = date.fromisoformat(snap["contract_segments"][0]["end"])
            minutes = {stamp: minute for stamp, minute in contract_minutes[native.contract].items()
                       if native.warmup_start <= minute.session.day <= stop}
            payloads = list(group_signal_bars(minutes, native, run_files[f"{native.contract}.h5"]))
            native_rows = load_bar_rows(db, run_id)
            segment_rows = [native_shape(i) for i in native_rows if i["contract"] == native.contract
                            and date.fromisoformat(i["trading_day"]) <= stop]
            computed = [shape(p) for p in payloads if p.bar.bar.observation_eligible]
            cost_audit = costs_audit(report, terms, multiplier)
            result = {
                "strategy_id": cfg["strategy_id"], "historical_source_code": _snapshot["code_revision"],
                "physical_minute_hashes": {c: run_files[f"{c}.h5"] for c in contract_minutes},
                "bundle_daily_hash": run_files["futures.h5"],
                "bars_equal_native_first_segment": computed == segment_rows,
                "first_segment_native_bars": len(segment_rows),
                "fill_execution": check_fill_clocks(report, contract_minutes, daily, native),
                "cost_provider_crosscheck": cost_audit,
                "causality": prefix_audit(native, payloads, report),
                **path_and_regimes(report, contract_minutes, daily, multiplier),
            }
            fills = report["native_fills"]
            if all(cost_audit["counts"].get(key) == len(fills) for key in ("by_money", "matches_raw_provider")):
                result["stress_fixed_path_repriced_fees"] = fixed_path_stress(
                    Decimal(report["evaluation_initial_equity"]),
                    [(day["trading_day"], Decimal(day["equity"])) for day in report["native_settlements"]],
                    fills, cycles(fills, multiplier)[0], multiplier, Decimal("0.5"), money_rate=True,
                )
            if cfg["strategy_id"] == "newow_main_rise":
                owner = {item["contract"]: (item["start"], item["end"]) for item in snap["contract_segments"]}
                active_rows = [row for row in native_rows if owner[row["contract"]][0]
                               <= row["trading_day"] <= owner[row["contract"]][1]]
                result["event_study"] = event_study(report, active_rows)
                result["build_lag_from_last_trend_build"] = build_lags(report, runs[FOCAL[0]][1], active_rows)
            results[run_id] = result
    out.write_text(json.dumps(results, ensure_ascii=False, default=str, indent=2) + "\n")
    for item in results.values():
        print(item["strategy_id"], item["bars_equal_native_first_segment"],
              item["fill_execution"], {k: v for k, v in item["causality"].items() if not isinstance(v, list)})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bundle", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    run(args.bundle, args.output)
