"""Read-only P1-07 Native Run reconciliation and description."""

import argparse
import csv
import json
import math
import sqlite3
from collections import Counter, defaultdict
from contextlib import ExitStack, closing
from datetime import datetime
from decimal import Decimal
from hashlib import sha256
from itertools import product
from pathlib import Path
from statistics import correlation, mean, median, stdev

from phase1_registered_settlements import CENT, INDEX, ROOT, STORES, reconcile, reporting_charge, require, samples

MODES = ("newow_trend", "newow_oscillation", "newow_dual_fusion", "newow_main_rise")
PERIODS = ("5m", "15m", "30m", "60m", "1d", "1w")
FOCAL = (
    "05cd623f11a848ffa029eddf2738a9d5", "0faaab3d59504c249759f24ed6c04b64",
    "e0d00f5c912149b8892eb8be80f2b759", "44e66a645ee347a0be0a13902f23cd1a",
)
ZERO = Decimal(0)
NATIVE_ACCOUNT_BINARY_TOLERANCE = Decimal("0.00001")
FOLDS = tuple(f"{year}Q{quarter}" for year in (2024, 2025, 2026)
              for quarter in range(1, 5) if (year, quarter) <= (2026, 2))


def get_index():
    with INDEX.open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream, delimiter="\t"))


def select_candidates(rows):
    active = set((ROOT / "data/universe/active_products.txt").read_text().split())
    require(len(active) == 43, "ACTIVE_SCOPE_CHANGED")
    cells = defaultdict(list)
    for row in rows:
        if (row["strategy_id"] in MODES and row["product"] in active and row["status"] == "SUCCEEDED"
                and row["settlement_dates"] == "EXACT" and row["qualification"] == "TRIAL"
                and row["sample_type"] == "historical"):
            cells[row["product"], row["strategy_id"], row["frequency"]].append(row)
    return {(p, s, f): sorted(cells[p, s, f],
                               key=lambda r: (-int(r["evaluation_days"]), r["submitted_at"], r["run_id"]))
            for p, s, f in product(sorted(active), MODES, PERIODS)}


def source_stamp(path):
    stat = path.stat()
    wal = path.with_name(path.name + "-wal")
    return stat.st_ino, stat.st_size, stat.st_mtime_ns, wal.stat().st_size if wal.exists() else 0


def reader(stack, readers, source):
    if source in readers:
        return readers[source]
    path = STORES.get(source)
    if path is None:
        relative = Path(source)
        require(relative.parts[0] == "output" and relative.suffix == ".sqlite3"
                and (ROOT / relative).resolve().is_relative_to(ROOT / "output"), "UNKNOWN_SQLITE_SOURCE")
        path = ROOT / relative
    stamp = source_stamp(path)
    require(stamp[-1] == 0, "SQLITE_NONEMPTY_WAL")
    db = stack.enter_context(closing(sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True)))
    stack.callback(lambda: require(source_stamp(path) == stamp, "SQLITE_SOURCE_CHANGED"))
    readers[source] = db
    return db


def read_run(db, row):
    result = db.execute("SELECT config,report,snapshot,result_digest FROM bt_runs WHERE run_id=?",
                        (row["run_id"],)).fetchone()
    require(result and result[-1] == row["result_digest"], "RESULT_IDENTITY_MISMATCH")
    return tuple(map(json.loads, result[:3]))


def divide(num, den):
    return num / den if den else None


def same_cent(expected, recorded):
    return expected.quantize(CENT) == Decimal(recorded).quantize(CENT)


def native_amount_matches(expected, recorded):
    return abs(expected - Decimal(recorded["repr"])) <= NATIVE_ACCOUNT_BINARY_TOLERANCE


def percentile_nearest(values, probability):
    return sorted(values)[math.ceil(len(values) * probability) - 1] if values else None


def cycles(fills, multiplier):
    result, entries = [], {}
    for fill in sorted(fills, key=lambda item: datetime.fromisoformat(item["modeled_fill_at"])):
        contract = fill["contract"]
        if fill["position_effect"] == "OPEN":
            require(contract not in entries, "OVERLAPPING_NATIVE_TRADE")
            entries[contract] = fill
        else:
            require(contract in entries, "UNMATCHED_NATIVE_CLOSE")
            entry = entries.pop(contract)
            require(entry["quantity"] == fill["quantity"], "UNVERIFIED_PARTIAL_CLOSE")
            unit = multiplier * fill["quantity"]
            gross = (Decimal(fill["price"]) - Decimal(entry["price"])) * unit
            fees = Decimal(entry["fee"]) + Decimal(fill["fee"])
            result.append({"contract": contract, "entry": entry, "exit": fill, "gross": gross,
                           "fee": fees, "net": gross - fees})
    return result, entries


def trade_metrics(trades, trading_days):
    nets = [item["net"] for item in trades]
    gains = [v for v in nets if v > 0]
    losses = [v for v in nets if v < 0]
    elapsed = [(datetime.fromisoformat(item["exit"]["modeled_fill_at"])
                - datetime.fromisoformat(item["entry"]["modeled_fill_at"])).total_seconds() / 60 for item in trades]
    day_index = {day: idx for idx, day in enumerate(trading_days)}
    trading_elapsed = [day_index[t["exit"]["trading_day"]] - day_index[t["entry"]["trading_day"]] for t in trades]
    worst_run = run = 0
    for net in nets:
        run = run + 1 if net < 0 else 0
        worst_run = max(worst_run, run)
    # A native fill ID is stable inside this account and contract.
    ranked = sorted(trades, key=lambda t: (-t["net"], t["contract"], str(t["exit"]["native_trade_id"])))
    tail_count = min(3, math.ceil(0.05 * len(nets)), len(gains))
    removed = sum((t["net"] for t in ranked[:tail_count]), ZERO)
    return {
        "closed": len(nets), "wins": len(gains), "losses": len(losses), "flat": nets.count(ZERO),
        "closed_gross": sum((t["gross"] for t in trades), ZERO),
        "closed_net_before_unallocated_reporting_fee": sum(nets, ZERO),
        "win_rate": divide(len(gains), len(nets)), "expectancy": divide(sum(nets, ZERO), len(nets)),
        "average_win": mean(gains) if gains else None, "average_loss_abs": -mean(losses) if losses else None,
        "payoff_ratio": divide(mean(gains), -mean(losses)) if gains and losses else None,
        "profit_factor": divide(sum(gains, ZERO), -sum(losses, ZERO)),
        "max_loss": max(ZERO, -min(nets)) if nets else None,
        "consecutive_losses": worst_run if nets else None,
        "median_hold_minutes": median(elapsed) if elapsed else None, "p90_hold_minutes": percentile_nearest(elapsed, .9),
        "median_hold_trading_days": median(trading_elapsed) if trading_elapsed else None,
        "p90_hold_trading_days": percentile_nearest(trading_elapsed, .9),
        "top_trades_removed": tail_count,
        "removed_share_of_gains": divide(removed, sum(gains, ZERO)),
        "expectancy_without_top_trades": divide(sum(nets, ZERO) - removed, len(nets) - tail_count),
        "profit_factor_without_top_trades": divide(sum(gains, ZERO) - removed, -sum(losses, ZERO)),
    }


def account_metrics(initial, values):
    require(initial > 0 and values and all(value > 0 for _, value in values), "NONPOSITIVE_OR_MISSING_EQUITY")
    previous = peak = initial
    peak_day = None
    drawdown = ZERO
    dd_peak = dd_trough = dd_peak_idx = None
    peak_idx = -1
    daily = []
    for idx, (day, value) in enumerate(values):
        daily.append(value / previous - 1)
        previous = value
        if value > peak:
            peak, peak_day, peak_idx = value, day, idx
        gap = 1 - value / peak
        if gap > drawdown:
            drawdown, dd_peak, dd_trough, dd_peak_idx = gap, peak_day, idx, peak_idx
    net_return = values[-1][1] / initial - 1
    annual = (1 + net_return) ** (Decimal(252) / len(daily)) - 1 if len(daily) >= 60 else None
    deviation = stdev(daily) if len(daily) > 1 else ZERO
    downside = mean(min(ZERO, value) ** 2 for value in daily).sqrt()
    recovered = None
    if dd_trough is not None:
        previous_peak = initial if dd_peak_idx < 0 else values[dd_peak_idx][1]
        recovered = next((idx for idx in range(dd_trough + 1, len(values)) if values[idx][1] >= previous_peak), None)
    return {"days": len(daily), "initial": initial, "final": values[-1][1],
            "net_account_pnl": values[-1][1] - initial, "net_return": net_return, "annual_return": annual,
            "drawdown": drawdown, "drawdown_peak_day": dd_peak,
            "drawdown_trough_day": values[dd_trough][0] if dd_trough is not None else None,
            "drawdown_recovery_day": values[recovered][0] if recovered is not None else None,
            "drawdown_duration_days": ((recovered if recovered is not None else len(values) - 1) - dd_peak_idx)
            if dd_peak_idx is not None else 0,
            "drawdown_unrecovered": dd_trough is not None and recovered is None,
            "worst_day_return": min(daily), "day_win_rate": sum(value > 0 for value in daily) / len(daily),
            "day_return_std": deviation if len(daily) > 1 else None,
            "sharpe": divide(Decimal(252).sqrt() * mean(daily), deviation),
            "sortino": divide(Decimal(252).sqrt() * mean(daily), downside),
            "calmar": divide(annual, drawdown) if annual is not None else None}, daily


def timing_audit(report, multiplier):
    attempts = report["attempts"]
    fills = report["native_fills"]
    orders = defaultdict(list)
    timing = Counter()
    delays = []
    for attempt in attempts:
        timing["attempts"] += 1
        if "signal_id" in attempt and all(attempt.get(k) for k in (
            "signal_bar_end", "signal_observed_at", "signal_confirmed_at", "signal_available_at", "effective_after"
        )):
            bar, observed, confirmed, available, effective = map(datetime.fromisoformat, (
                attempt["signal_bar_end"], attempt["signal_observed_at"], attempt["signal_confirmed_at"],
                attempt["signal_available_at"], attempt["effective_after"],
            ))
            timing["complete_signal_clock"] += 1
            if not bar <= observed <= confirmed <= available <= effective:
                timing["signal_clock_error"] += 1
        if attempt.get("native_order_id") is not None:
            orders[(str(attempt["native_order_id"]), attempt["contract"])].append(attempt)
    nominal = ZERO
    for fill in fills:
        size = fill["quantity"] * multiplier
        nominal += Decimal(fill["price"]) * size
        matched = [a for a in orders[(str(fill["native_order_id"]), fill["contract"])]
                   if a.get("signal_id") == fill.get("signal_id")]
        if len(matched) != 1:
            timing["fill_order_link_unverified"] += 1
        if all(fill.get(k) for k in ("signal_available_at", "modeled_fill_at", "native_order_at")):
            available, filled_at, ordered_at = map(datetime.fromisoformat, (
                fill["signal_available_at"], fill["modeled_fill_at"], fill["native_order_at"],
            ))
            timing["complete_fill_clock"] += 1
            if not available < ordered_at <= filled_at:
                timing["fill_clock_error"] += 1
            delays.append((filled_at - available).total_seconds())
    timing["distinct_order_ids"] = len(orders)
    return {"clocks": dict(timing), "reason_counts": dict(Counter(a["reason"] for a in attempts)),
            "role_counts": dict(Counter(f.get("role", "UNKNOWN") for f in fills)),
            "day_trade_seconds_median": median(delays) if delays else None,
            "day_trade_seconds_p90": percentile_nearest(delays, .9),
            "native_turnover": nominal, "native_slippage_unverified_fills": len(fills)}


def risk_slices(initial, values):
    annual, quarters = defaultdict(list), defaultdict(list)
    previous = initial
    starts = {}
    for day, value in values:
        year, month = day[:4], int(day[5:7])
        quarter = f"{year}Q{(month - 1) // 3 + 1}"
        for group, target in ((year, annual), (quarter, quarters)):
            starts.setdefault(group, previous)
            target[group].append(value)
        previous = value
    return {
        "years": {key: {"days": len(seq), "net_return": seq[-1] / starts[key] - 1}
                  for key, seq in annual.items()},
        "historical_quarters": {key: {"days": len(quarters[key]),
                                     "net_return": quarters[key][-1] / starts[key] - 1}
                                if quarters[key] else None for key in FOLDS},
    }


def single_contract_settlements(db, row, report, snap):
    """Verify the original single-leg account format directly."""
    settlements = report["native_settlements"]
    calendar = [day["trading_day"] for day in settlements]
    require(calendar == sorted(set(calendar)) == report["evaluation_trading_days"], "SINGLE_CALENDAR_MISMATCH")
    marks = [Decimal(day["settlement_price"]) for day in settlements]
    equity_rows = [json.loads(raw) for raw, in db.execute(
        "SELECT payload FROM bt_rows WHERE run_id=? AND kind='equity' ORDER BY seq", (row["run_id"],),
    )]
    require(calendar == [e["trading_day"] for e in equity_rows], "SINGLE_EQUITY_CALENDAR_MISMATCH")
    require(report["evaluation_initial_position"] == "FLAT", "OPENING_POSITION_UNKNOWN")
    capital = Decimal(report["evaluation_initial_equity"])
    value = capital
    position = 0
    prior = ZERO
    contract = snap["physical_contract"]
    multiplier = Decimal(snap["contract_multiplier"])
    fills = defaultdict(list)
    fill_ids = set()
    for f in report["native_fills"]:
        require(f["contract"] == contract and f["native_trade_id"] not in fill_ids, "SINGLE_FILL_IDENTITY")
        fill_ids.add(f["native_trade_id"])
        fills[f["trading_day"]].append(f)
    require(set(fills) <= set(calendar) and len(fill_ids) == int(row["native_fills"]), "SINGLE_FILL_COVERAGE")
    normalized = []
    for day, mark, equity in zip(settlements, marks, equity_rows, strict=True):
        value += position * (mark - prior) * multiplier
        day_fills = fills[day["trading_day"]]
        value -= reporting_charge(day, day_fills)
        for fill in day_fills:
            require(type(fill["quantity"]) is int and fill["quantity"] > 0, "SINGLE_FILL_QUANTITY")
            side = fill["side"], fill["position_effect"]
            require(side in {("BUY", "OPEN"), ("SELL", "CLOSE"), ("SELL", "CLOSE_TODAY")}, "SINGLE_FILL_SIDE")
            quantity = fill["quantity"] * (1 if side[0] == "BUY" else -1)
            position += quantity
            require(position >= 0, "SINGLE_NEGATIVE_POSITION")
            value += quantity * (mark - Decimal(fill["price"])) * multiplier - Decimal(fill["fee"])
        post = day["after"]
        margin = position * mark * multiplier * Decimal(day["settlement_long_margin"])
        require(bool(position) == bool(post["native_position"])
                and same_cent(value, equity["equity"]) and native_amount_matches(value, post["native_equity"])
                and native_amount_matches(margin, post["native_margin"])
                and native_amount_matches(value - margin, post["native_cash"]), "SINGLE_DAILY_RECONCILIATION")
        prior = mark
        normalized.append({**day, "equity": str(value), "positions": {contract: position} if position else {}})
    return normalized


def evaluate(db, row):
    cfg, report, snap = read_run(db, row)
    fills = report["native_fills"]
    settlements = report["native_settlements"]
    if settlements and all("marks" not in s for s in settlements):
        settlements = single_contract_settlements(db, row, report, snap)
    else:
        reconcile(db, row)
    multiplier = Decimal(snap["contract_multiplier"])
    tick = Decimal(snap["tick_size"])
    initial = Decimal(report["evaluation_initial_equity"])
    values = [(s["trading_day"], Decimal(s["equity"])) for s in settlements]
    days = [day for day, _ in values]
    trades, open_trades = cycles(fills, multiplier)
    all_equities_positive = all(value > 0 for _, value in values)
    if all_equities_positive:
        account, daily = account_metrics(initial, values)
        slices = risk_slices(initial, values)
    else:
        account = {"initial": initial, "final": values[-1][1], "days": len(values),
                   "lowest_equity": min(value for _, value in values),
                   "nonpositive_equity_days": sum(value <= 0 for _, value in values)}
        daily, slices = [], {}
    timing = timing_audit(report, multiplier)
    fees = sum((Decimal(f["fee"]) for f in fills), ZERO)
    reported = sum((Decimal(s.get("order_reporting_fees", 0)) for s in settlements), ZERO)
    margins = [s["after"].get("native_margin") for s in settlements]
    margin_ratios = [Decimal(str(m["repr"])) / value for m, (_, value) in zip(margins, values, strict=True)
                     if m is not None and value > 0]
    result = {
        "status": "RECONCILED" if all_equities_positive else "RECONCILED_NONPOSITIVE_EQUITY",
        **account, **trade_metrics(trades, days), **slices, **timing,
        "native_fills": len(fills), "ending_open_cycles": len(open_trades),
        "fills_on_rollovers": sum(f.get("role", "").startswith("ROLL_") for f in fills),
        "native_commission": fees, "close_today_fees": sum((Decimal(f["fee"]) for f in fills
                                                           if f["position_effect"] == "CLOSE_TODAY"), ZERO),
        "account_reporting_fees": reported, "turnover_ratio": timing["native_turnover"] / mean(v for _, v in values)
        if all_equities_positive else None,
        "margin_ratio_mean": mean(margin_ratios) if len(margin_ratios) == len(days) else None,
        "margin_ratio_p95": percentile_nearest(margin_ratios, .95) if len(margin_ratios) == len(days) else None,
        "native_slippage_ticks": cfg["slippage_ticks"], "native_fee_multiplier": cfg["commission_multiplier"],
        "warmup_start": cfg["warmup_start"],
        "native_comparison_identity": sha256(json.dumps({
            "contracts": snap.get("contract_segments", [snap["physical_contract"]]),
            "calendar": days, "code_revision": snap["code_revision"], "data_revision": snap["data_revision"],
            "execution_policy": snap["execution_policy"], "data_files": snap["data_files"],
            "capital": initial.to_eng_string(), "currency": "CNY",
            "execution_delay": report.get("execution_delay_minutes"),
            "fee": cfg["commission_multiplier"], "ticks": cfg["slippage_ticks"],
        }, sort_keys=True).encode()).hexdigest(),
        "hold_day_count": sum(bool(s["positions"]) for s in settlements),
        "strategy_hint_counts": dict(Counter(h["kind"] for h in report.get("strategy_hints", []))),
    }
    # Stress is confined to the realised path and applies an explicit linear commission
    # surcharge on recorded Fill fees, using the matching fixed one-lot turnover.
    if not all_equities_positive:
        result["stress_ineligible"] = "NONPOSITIVE_EQUITY"
    elif not (cfg["slippage_ticks"] == 0 and Decimal(cfg["commission_multiplier"]) == 1):
        result["stress_ineligible"] = "BASELINE_NATIVE_COST_NOT_ZERO_TICK_1X"
    else:
        result["stress_fixed_path"] = fixed_path_stress(initial, values, fills, trades, multiplier, tick)
    return result, cfg, report, snap, daily, trades


def fixed_path_stress(initial, values, fills, trades, multiplier, tick, money_rate=False):
    output = {}
    for fee_scale, ticks in ((Decimal(1), 1), (Decimal("1.5"), 2), (Decimal(2), 3)):
        incremental = defaultdict(lambda: ZERO)
        leg_surcharges = {}
        for fill in fills:
            quote_delta = tick * ticks
            extra_slippage = quote_delta * multiplier * fill["quantity"]
            fee = Decimal(fill["fee"])
            repriced_fee = fee
            if money_rate:
                original = Decimal(fill["price"])
                new_price = original + quote_delta * (1 if fill["side"] == "BUY" else -1)
                repriced_fee = fee * new_price / original
            extra = extra_slippage + repriced_fee * fee_scale - fee
            incremental[fill["trading_day"]] += extra
            leg_surcharges[fill["contract"], str(fill["native_trade_id"])] = extra
        total = ZERO
        adjusted = []
        for day, value in values:
            total += incremental[day]
            adjusted.append((day, value - total))
        closed = [
            t["net"] - sum(leg_surcharges[t["contract"], str(t[leg]["native_trade_id"])] for leg in ("entry", "exit"))
            for t in trades
        ]
        if min(value for _, value in adjusted) <= 0:
            account = {"net_account_pnl": adjusted[-1][1] - initial,
                       "net_return": adjusted[-1][1] / initial - 1, "drawdown": None}
        else:
            peak, drawdown = initial, ZERO
            for _, current in adjusted:
                peak = max(peak, current)
                drawdown = max(drawdown, 1 - current / peak)
            account = {"net_account_pnl": adjusted[-1][1] - initial,
                       "net_return": adjusted[-1][1] / initial - 1, "drawdown": drawdown}
        output[str(ticks)] = {
            "net_account_pnl": account["net_account_pnl"], "net_return": account["net_return"],
            "drawdown": account["drawdown"], "closed_expectancy": divide(sum(closed, ZERO), len(closed)),
            "fills": len(fills),
        }
    return output


def compare(focal):
    baseline = focal[FOCAL[0]]
    result = {}
    base_report, base_snap, base_daily = baseline[2:5]
    for run_id in FOCAL[1:]:
        metrics, cfg, report, snap, daily, _ = focal[run_id]
        equal_facts = {
            "daily_calendar": report["evaluation_trading_days"] == base_report["evaluation_trading_days"],
            "physical_segments": snap["contract_segments"] == base_snap["contract_segments"],
            "data_revision": snap["data_revision"] == base_snap["data_revision"],
            "minute_daily_and_cost_file_hashes": snap["data_files"] == base_snap["data_files"],
            "native_execution_policy": snap["execution_policy"] == base_snap["execution_policy"],
            "opening_equity": report["evaluation_initial_equity"] == base_report["evaluation_initial_equity"],
            "code_revision": snap["code_revision"] == base_snap["code_revision"],
            "warmup_requested_start": cfg["warmup_start"] == baseline[1]["warmup_start"],
        }
        item = {"matching_facts": equal_facts}
        if all(equal_facts[k] for k in ("daily_calendar", "physical_segments", "data_revision",
                                       "minute_daily_and_cost_file_hashes", "native_execution_policy", "opening_equity")):
            base_held = [bool(s["positions"]) for s in base_report["native_settlements"]]
            held = [bool(s["positions"]) for s in report["native_settlements"]]
            item.update({
                "mean_daily_return_diff": mean(x - y for x, y in zip(daily, base_daily, strict=True)),
                "cumulative_return_diff": metrics["net_return"] - baseline[0]["net_return"],
                "max_drawdown_diff": metrics["drawdown"] - baseline[0]["drawdown"],
                "days": len(daily), "daily_return_corr": correlation(list(map(float, daily)), list(map(float, base_daily)))
                if len(set(daily)) > 1 and len(set(base_daily)) > 1 else None,
                "both_held": sum(x and y for x, y in zip(held, base_held, strict=True)),
                "either_held": sum(x or y for x, y in zip(held, base_held, strict=True)),
                "positive_quarters": sum(value is not None and value["net_return"] > 0
                                         for value in metrics["historical_quarters"].values()),
            })
        result[cfg["strategy_id"]] = item
    return result


def select_store(row):
    for source in row["stores"].split(" | "):
        path = STORES.get(source, ROOT / source)
        if path.is_file():
            return source
    raise ValueError("SQLITE_SOURCE_MISSING")


def matrix_comparisons(results):
    available = {(r["product"], r["frequency"], r["strategy_id"]): r for r in results
                 if "active" in r["cohort"] and r["status"] == "RECONCILED"}
    pairs = []
    for (product_id, frequency, strategy_id), row in available.items():
        if strategy_id == MODES[0]:
            continue
        trend = available.get((product_id, frequency, MODES[0]))
        if trend is None or trend["native_comparison_identity"] != row["native_comparison_identity"]:
            continue
        pairs.append({
            "product": product_id, "frequency": frequency, "strategy_id": strategy_id,
            "run_id": row["run_id"], "trend_run_id": trend["run_id"], "days": row["days"],
            "match_code_files_costs_policy": row["native_comparison_identity"],
            "warmup_same_start": row["warmup_start"] == trend["warmup_start"],
            "net_return_diff": row["net_return"] - trend["net_return"],
            "drawdown_diff": row["drawdown"] - trend["drawdown"],
            "closed": row["closed"], "trend_closed": trend["closed"],
        })
    return pairs


def write_matrix(path, results, absent):
    fields = ("product", "strategy_id", "frequency", "cohort", "run_id", "result_digest",
              "evaluation_first", "evaluation_last", "days", "native_fills", "closed", "wins", "losses",
              "ending_open_cycles", "initial", "final", "net_return", "drawdown", "expectancy",
              "expectancy_without_top_trades", "native_commission", "account_reporting_fees",
              "native_slippage_ticks", "native_fee_multiplier", "historical_positive_quarters",
              "year_2023", "year_2024", "year_2025", "year_2026", "stress_1tick", "stress_2ticks", "stress_3ticks",
              "status")
    with path.open("w", encoding="utf-8", newline="") as stream:
        out = csv.DictWriter(stream, fields, delimiter="\t", lineterminator="\n", extrasaction="ignore")
        out.writeheader()
        for row in sorted(results, key=lambda r: (r["product"], r["strategy_id"], r["frequency"], r["run_id"])):
            out.writerow({**row, "cohort": ",".join(row["cohort"]),
                          "historical_positive_quarters": sum(
                              item and item["net_return"] > 0
                              for item in row.get("historical_quarters", {}).values() if item is not None
                          ) if row.get("historical_quarters") else None,
                          **{f"year_{year}": item["net_return"] for year, item in row.get("years", {}).items()},
                          **{f"stress_{n}{'tick' if n == '1' else 'ticks'}": item["net_return"]
                             for n, item in row.get("stress_fixed_path", {}).items()}})
        for p, s, f in absent:
            out.writerow({"product": p, "strategy_id": s, "frequency": f,
                          "cohort": "active", "status": "NO_EXACT_HISTORICAL_TRIAL"})


def output_rows(path, matrix_path=None):
    rows = get_index()
    keyed = {row["run_id"]: row for row in rows}
    selected = {row["run_id"]: {"registered": row} for row in samples()}
    cells = select_candidates(rows)
    absent = [cell for cell, group in cells.items() if not group]
    requirements = {items[0]["run_id"]: cell for cell, items in cells.items() if items}
    for run_id, cell in requirements.items():
        selected.setdefault(run_id, {})["active"] = cell
    for run_id in FOCAL:
        selected.setdefault(run_id, {})["focal"] = True

    focal = {}
    results = []
    with ExitStack() as stack:
        readers = {}
        for run_id, assignments in selected.items():
            row = keyed[run_id]
            basic = {k: row[k] for k in ("product", "strategy_id", "frequency", "scope", "run_id", "result_digest",
                                         "evaluation_first", "evaluation_last", "requested_start", "requested_end",
                                         "code_revision", "data_revision", "input_sha256", "execution_policy")}
            cohort = [key for key, selected_value in assignments.items() if selected_value]
            source = None
            try:
                source = select_store(row)
                db = reader(stack, readers, source)
                calculated = evaluate(db, row)
            except (ValueError, KeyError, sqlite3.Error) as exc:
                results.append({**basic, "cohort": cohort, "source": source, "status": str(exc)})
            else:
                results.append({**basic, "cohort": cohort, "source": source, **calculated[0]})
                if run_id in FOCAL:
                    focal[run_id] = calculated
        require(focal.keys() == set(FOCAL), "FOCAL_RECONCILIATION_FAILED")
        comparisons = compare(focal)
        leases = {
            "focal": {run_id: focal[run_id][0] for run_id in FOCAL}, "comparisons_to_trend": comparisons,
            "active_unavailable_cells": absent, "runs": results, "matrix_native_pairs": matrix_comparisons(results),
        }
    path.write_text(json.dumps(leases, default=str, ensure_ascii=False, separators=(",", ":")) + "\n")
    if matrix_path:
        write_matrix(matrix_path, results, absent)
    print("selected unique:", len(results), "unavailable active cells:", len(absent))
    for scope in ("registered", "active", "focal"):
        print(scope, Counter(r["status"] for r in results if scope in r["cohort"]))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--matrix", type=Path)
    args = parser.parse_args()
    output_rows(args.output, args.matrix)
