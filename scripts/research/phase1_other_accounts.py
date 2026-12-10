"""Reconcile the fixed P1-08 native accounts and their P1-09 decision prefixes."""

import csv
import json
import sqlite3
from collections import Counter, defaultdict
from contextlib import closing
from dataclasses import replace
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

from app.backtest_center.bd_account import BDWitness
from app.backtest_center.bd_inputs import dated_costs, native_config
from app.backtest_center.codec import digest
from app.backtest_center.errors import BacktestError
from app.backtest_center.luyao_veto_replay import _signal_series
from app.backtest_center.native_plus import _input_identity
from app.backtest_center.native_signal_bars import execution_days
from app.backtest_center.plus_costs import DatedCosts
from app.backtest_center.plus_inputs import NativeConfig, preflight
from guiyi_quant.bd_strategy import BDStrategy
from guiyi_quant.luyao_mechanical import observations

ROOT = Path(__file__).resolve().parents[2]
BD_STORE = ROOT / "output/bd-center-research/research.sqlite3"
JM_STORE = ROOT / ".run/backtest-preview/runs.sqlite3"
BD_BUNDLE = ROOT / "output/bd-annual-study/plus-stage/bundle"
JM_BUNDLE = ROOT.parent / ".rqalpha-plus/bundle"
INDEX = ROOT / "docs/research/phase1-strategy-run-index.tsv"
CENT = Decimal("0.01")


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def cost_rates(raw):
    return {
        "scheme": raw["commission_type"].upper(),
        "OPEN": Decimal(raw["open_commission"]),
        "CLOSE": Decimal(raw["close_commission"]),
        "CLOSE_TODAY": Decimal(raw["close_commission_today"]),
        "margin": Decimal(raw["long_margin_ratio"]),
        "short_margin": Decimal(raw["short_margin_ratio"]),
    }


def load_inputs(config, snapshot, report, submission):
    if config["strategy_id"] == "bd_dual_tranche":
        terms = native_config(config)
        packet = preflight(terms, BD_BUNDLE)
        costs = dated_costs(terms.contract, packet.days)
        require(_input_identity(packet, costs) == snapshot["input_sha256"], "BD_INPUT_IDENTITY")
        yield terms, packet, costs, terms.end
        return

    roll = submission["selection_proof"]["rollover"]
    require(digest(roll) == snapshot["input_sha256"], "JM_INPUT_IDENTITY")
    require(roll["segments"] == snapshot["contract_segments"], "JM_SEGMENT_IDENTITY")
    for segment, expected in zip(roll["segments"], roll["legs"], strict=True):
        terms = NativeConfig.from_effective(expected["config"])
        packet = preflight(terms, JM_BUNDLE)
        costs = DatedCosts.load(None, terms.contract, execution_days(terms, packet),
                                signal_frequency=terms.signal_frequency)
        require(_input_identity(packet, costs) == expected["input_sha256"]
                and packet.dataset_revision == expected["data_revision"] == snapshot["data_revision"]
                and digest(costs.snapshot()) == digest(report["dated_cost_profiles"][terms.contract]),
                "JM_LEG_IDENTITY")
        yield terms, packet, costs, date.fromisoformat(segment["end"])


def check_clocks(report, inputs, multiplier, slip_ticks, tick, scale):
    attempts, orders = {}, {}
    for attempt in report["attempts"]:
        signal = attempt["signal_id"]
        bar_end = datetime.fromisoformat(attempt["signal_bar_end"])
        available = datetime.fromisoformat(attempt["signal_available_at"])
        require(signal not in attempts and bar_end < available, "SIGNAL_CLOCK")
        attempts[signal] = attempt
        for child in attempt["orders"]:
            if child.get("native_order_id") is None:
                continue
            ident = str(child["native_order_id"])
            require(ident not in orders and available < datetime.fromisoformat(child["candidate_open_at"]),
                    "ORDER_CLOCK")
            orders[ident] = (attempt, child)

    fills_by_order = Counter()
    fees = Decimal(0)
    for fill in report["native_fills"]:
        ident = str(fill["native_order_id"])
        attempt, child = orders[ident]
        opening = datetime.fromisoformat(fill["modeled_fill_at"])
        native_end = datetime.fromisoformat(fill["native_fill_at"])
        day = date.fromisoformat(fill["trading_day"])
        require(fill["signal_id"] == attempt["signal_id"] and fill["contract"] == attempt["contract"]
                and opening == datetime.fromisoformat(child["candidate_open_at"])
                and opening == datetime.fromisoformat(fill["native_order_at"]) < native_end
                and native_end == datetime.fromisoformat(child["candidate_bar_end"]), "FILL_CLOCK")
        _, packet, costs, _ = inputs[fill["contract"]]
        minute = packet.minutes[native_end]
        signed = 1 if fill["side"] == "BUY" else -1
        price = Decimal(fill["price"])
        qty = fill["quantity"]
        require(minute.session.day == day and 0 < qty <= minute.volume
                and minute.open + signed * tick * slip_ticks == price, "FILL_PRICE_OR_VOLUME")
        day_terms = costs.rows[day]
        rates = cost_rates(day_terms)
        effect = fill["position_effect"]
        # Non-SHFE contracts can carry today's quantity in a generic native CLOSE.
        today = min(qty, fill["native_close_today_amount"]) if effect == "CLOSE" else 0
        fee_amount = (qty - today) * rates[effect] + today * rates["CLOSE_TODAY"]
        expected_fee = fee_amount * scale * (price * multiplier if rates["scheme"] == "BY_MONEY" else 1)
        require(abs(expected_fee - Decimal(fill["fee"])) < Decimal("0.000001"), "FILL_FEE")
        fills_by_order[ident] += qty
        fees += expected_fee
    require(all(fills_by_order[i] == c["filled"] for i, (_, c) in orders.items()), "FILL_QUANTITY")
    return fees, len(orders)


def settle(report, rows, multiplier, contract, bd):
    initial = Decimal(report["evaluation_initial_equity"])
    require(report["evaluation_initial_position"] == "FLAT", "INITIAL_POSITION")
    native = defaultdict(list)
    ids = set()
    for fill in report["native_fills"]:
        ident = fill["contract"], fill["native_trade_id"]
        require(ident not in ids, "DUPLICATE_FILL")
        ids.add(ident)
        native[fill["trading_day"]].append(fill)

    eval_days = report["evaluation_trading_days"]
    curve = {row["trading_day"]: Decimal(row["equity"]) for row in rows["equity"]}
    require(eval_days == list(curve) and len(curve) == len(rows["equity"]), "EQUITY_CALENDAR")
    settlements = report["native_settlements"]
    dates = [s["trading_day"] for s in settlements]
    warmup = [d for d in dates if d not in curve]
    require(dates == warmup + eval_days and not set(warmup) & set(native)
            and set(native) <= set(eval_days), "SETTLEMENT_CALENDAR")

    witnesses = {}
    pending = {}
    lifecycles = []
    checked = []
    margins = []
    peak = initial
    max_drawdown = Decimal(0)
    for settlement in settlements:
        day = settlement["trading_day"]
        marks = ({contract: Decimal(settlement["settlement_price"])} if bd else
                 {m["contract"]: Decimal(m["settlement"]) for m in settlement["marks"]})
        for f in sorted(native[day], key=lambda row: (row["native_fill_at"], row["native_trade_id"])):
            c = f["contract"]
            witness = witnesses.setdefault(c, BDWitness(Decimal(0), c, multiplier))
            side = 1 if f["direction"] == "LONG" else -1
            opened = f["position_effect"] == "OPEN"
            require(f["side"] == ("BUY" if (side == 1) == opened else "SELL"), "FILL_DIRECTION")
            price, fee, sleeve = Decimal(f["price"]), Decimal(f["fee"]), f["sleeve"]
            if opened:
                if not witness.quantity():
                    pending[c] = (len(witness.trades), f)
                witness.open(f, date.fromisoformat(day), fee, price, sleeve, side)
            else:
                require(witness.side == side, "UNMATCHED_DIRECTION")
                witness.close(f, date.fromisoformat(day), fee, price, sleeve)
                if not witness.quantity():
                    first, entry = pending.pop(c)
                    legs = witness.trades[first:]
                    lifecycles.append({
                        "contract": c, "side": f["direction"], "entry_fill": entry["native_trade_id"],
                        "exit_fill": f["native_trade_id"], "entry_price": entry["price"], "exit_price": f["price"],
                        "entry_at": entry["modeled_fill_at"], "exit_at": f["modeled_fill_at"],
                        "net": sum((Decimal(x["net_pnl"]) for x in legs), Decimal(0)),
                    })
        active = {c: w.side * w.quantity() for c, w in witnesses.items() if w.quantity()}
        if bd:
            position = settlement["after"]["native_position"]
            require(sum(map(abs, active.values())) == (0 if position is None else position["quantity"]), "NATIVE_POSITION")
        else:
            require(active == settlement["positions"], "NATIVE_POSITION")
        require(active.keys() <= marks.keys(), "SETTLEMENT_PRICE")
        equity = initial + sum((w.equity(marks[c]) if w.quantity() else w.realized_cash
                                for c, w in witnesses.items()), Decimal(0))
        require(equity.quantize(CENT) == Decimal(settlement["after"]["native_equity"]["repr"]).quantize(CENT),
                "NATIVE_EQUITY")
        if day in curve:
            require(equity.quantize(CENT) == curve[day].quantize(CENT), "DISPLAY_EQUITY")
            checked.append((day, equity))
            peak = max(peak, equity)
            max_drawdown = max(max_drawdown, 1 - equity / peak)
            margin = Decimal(settlement["after"]["native_margin"]["repr"])
            margins.append(margin)
        else:
            require(equity == initial and not active, "WARMUP_ACCOUNT_CHANGED")

    realized = [leg for w in witnesses.values() for leg in w.trades]
    projected = [x for x in rows["trades"] if x["status"] == "CLOSED"]
    # Both sides of a native transaction carry the source IDs, quantities and sleeve.
    def signature(row):
        return (row["contract"], row["sleeve"], row["native_entry_id"], row["native_exit_id"],
                row["quantity"], Decimal(row["fees"]).quantize(CENT), Decimal(row["net_pnl"]).quantize(CENT))

    require(Counter(map(signature, realized)) == Counter(map(signature, projected)), "TRADE_PROJECTION")
    sleeve_totals = {}
    for sleeve in sorted({x["sleeve"] for x in realized}):
        parts = [x for x in realized if x["sleeve"] == sleeve]
        gain = sum(Decimal(x["net_pnl"]) for x in parts)
        fees = sum(Decimal(x["fees"]) for x in parts)
        sleeve_totals[sleeve] = {"closed_legs": len(parts), "closed_net": gain, "closed_gross": gain + fees, "fees": fees}
    final_day, final_equity = checked[-1]
    terminal_lots = [lot for w in witnesses.values() for lot in w.lots]
    gross_unrealized = sum((w.profit(lot, marks[c]) for c, w in witnesses.items() for lot in w.lots), Decimal(0))
    entry_fees = sum((lot.unit_fee * lot.quantity for lot in terminal_lots), Decimal(0))
    require(abs(final_equity - initial - sum(x["closed_net"] for x in sleeve_totals.values())
                - gross_unrealized + entry_fees) <= CENT, "FINAL_EQUITY_BRIDGE")
    fills = report["native_fills"]
    fees = sum(Decimal(f["fee"]) for f in fills)
    direction = Counter(x["side"] for x in lifecycles)
    wins = sum(x["net"] > 0 for x in lifecycles)
    losers = sum(x["net"] < 0 for x in lifecycles)
    return {
        "evaluation_days": len(checked), "warmup_settlements": len(warmup), "final_day": final_day,
        "initial_equity": initial, "final_equity": final_equity, "net": final_equity - initial,
        "gross": final_equity - initial + fees, "max_drawdown_pct": max_drawdown * 100, "max_end_margin": max(margins),
        "fills": len(fills), "fees": fees, "closed_lifecycles": len(lifecycles),
        "wins": wins, "losers": losers, "direction_counts": direction, "lifecycles": lifecycles,
        "sleeves": sleeve_totals, "terminal_quantity": active,
        "terminal_gross_unrealized": gross_unrealized, "terminal_entry_fees": entry_fees,
    }


def bd_prefix(inputs, report, multiplier):
    config, packet, costs, _ = next(iter(inputs.values()))
    witness = BDWitness(config.initial_capital, config.contract, multiplier)
    fills = iter(report["native_fills"])
    next_fill = next(fills, None)
    chunk, history = [], []
    for minute in packet.minutes.values():
        chunk.append(minute)
        if len(chunk) < 30 and minute.end != minute.session.end:
            continue
        day = minute.session.day
        while next_fill and datetime.fromisoformat(next_fill["native_fill_at"]) <= minute.end:
            f = next_fill
            fee, price, direction = Decimal(f["fee"]), Decimal(f["price"]), 1 if f["direction"] == "LONG" else -1
            fill_day = date.fromisoformat(f["trading_day"])
            if f["position_effect"] == "OPEN":
                witness.open(f, fill_day, fee, price, f["sleeve"], direction)
            else:
                witness.close(f, fill_day, fee, price, f["sleeve"])
            next_fill = next(fills, None)
        account = None if day < config.start else witness.strategy_account(
            day, minute.close, cost_rates(costs.rows[day]), config.commission_multiplier)
        history.append((minute.end, chunk[0].open, max(m.high for m in chunk),
                        min(m.low for m in chunk), minute.close, account))
        chunk.clear()

    def decisions(bars):
        engine = BDStrategy()
        return [engine.on_bar(*bar) for bar in bars]

    full = decisions(history)
    require(not chunk and next_fill is None, "BD_UNPROCESSED_INPUT")
    require(all(decisions(history[:i])[-1] == expected for i, expected in enumerate(full, 1)), "BD_PREFIX_DRIFT")
    calculated = {bar[0]: (result.reason, result.side, result.core_target, result.tactical_target)
                  for bar, result in zip(history, full, strict=True) if result}
    original = {datetime.fromisoformat(x["signal_bar_end"]):
                (x["action"], x["side"], x["core_target"], x["tactical_target"]) for x in report["attempts"]}
    require(calculated == original, "BD_ARCHIVE_SIGNAL_DRIFT")
    return {"bars": len(history), "signals": len(calculated), "mismatches": 0}


def jm_prefix(inputs, report):
    calculated = {}
    checks = Counter()
    for i, (config, packet, _, through) in enumerate(inputs.values()):
        series = _signal_series(config, packet, through)
        require(sum(b.trading_day < config.start for b in series.bars) == report["warmup_bars_by_leg"][i], "JM_WARMUP")
        full = tuple(observations(series, as_of=series.bars[-1].available_at))
        for index in sorted({o.bar_index for o in full} | {o.bar_index - 1 for o in full} | {0, len(series.bars) - 1}):
            prefix = replace(series, bars=series.bars[:index + 1])
            cutoff = prefix.bars[-1].available_at
            accepted = tuple(o for o in full if o.setup.available_at <= cutoff)
            require(tuple(observations(prefix, as_of=cutoff)) == accepted, "JM_PREFIX_DRIFT")
            checks["prefixes"] += 1
        for o in full:
            s = o.setup
            require(s.bar_end <= s.confirmed_at <= s.available_at, "JM_ANCHOR_CLOCK")
            calculated[(config.contract, s.bar_end.isoformat(), s.pattern_id, s.trigger)] = (
                s.input_prefix_digest, s.side, s.available_at.isoformat(), o.obstacle)
        checks.update(bars=len(series.bars), shape_events=len(full))
    for a in report["attempts"]:
        if a["role"] != "STRATEGY_OPEN":
            continue
        actual = calculated[a["contract"], a["signal_bar_end"], a["pattern_id"], a["trigger"]]
        obstacle = a["reference_obstacle"]
        require(actual == (a["input_prefix_digest"], a["direction"], a["signal_available_at"],
                           Decimal(obstacle) if obstacle is not None else None), "JM_ARCHIVE_SIGNAL_DRIFT")
        checks["archive_entries"] += 1
    return checks


def analyze(db, row):
    raw = db.execute("""
        SELECT config, snapshot, report, submission_identity, summary, result_digest, status, diagnostic
        FROM bt_runs WHERE run_id=?
    """, (row["run_id"],)).fetchone()
    require(raw is not None and raw[-2] == row["status"], "RUN_IDENTITY")
    if raw[-2] != "SUCCEEDED":
        return {"run_id": row["run_id"], "blocked": raw[-1]}
    require(raw[-3] == row["result_digest"], "RESULT_IDENTITY")
    config, snapshot, report, submission, summary = map(json.loads, raw[:5])
    rows = {}
    for kind in ("bars", "markers", "trades", "equity"):
        rows[kind] = [json.loads(s) for s, in db.execute(
            "SELECT payload FROM bt_rows WHERE run_id=? AND kind=? ORDER BY seq", (row["run_id"], kind))]
    require(digest(dict(**rows, summary=summary, report=report)) == raw[-3], "RESULT_DIGEST")
    bd = config["strategy_id"] == "bd_dual_tranche"
    multiplier, tick = int(snapshot["contract_multiplier"]), Decimal(snapshot["tick_size"])
    scale = Decimal(config["commission_multiplier"])
    facts = settle(report, rows, multiplier, config["contract"], bd)
    output = {"run_id": row["run_id"], "product": row["product"], "result_digest": raw[-3], "account": facts,
              "blocks": Counter(a["reason"] for a in report["attempts"] if a.get("reason"))}
    try:
        inputs = {terms.contract: (terms, packet, costs, through)
                  for terms, packet, costs, through in load_inputs(config, snapshot, report, submission)}
        fees, orders = check_clocks(report, inputs, multiplier, config["slippage_ticks"], tick, scale)
        require(abs(fees - facts["fees"]) <= CENT, "FILL_FEE_TOTAL")
        output["execution"] = {"orders": orders, "slippage_ticks": config["slippage_ticks"],
                               "fills": facts["fills"], "fees": fees}
        output["prefix"] = bd_prefix(inputs, report, multiplier) if bd else jm_prefix(inputs, report)
        for _, packet, costs, _ in inputs.values():
            packet.verify_unchanged()
            costs.verify_unchanged()
    except (BacktestError, ValueError, KeyError) as error:
        output["validation_blocked"] = str(error)
    return output


def main():
    with INDEX.open(encoding="utf-8", newline="") as source:
        rows = [r for r in csv.DictReader(source, delimiter="\t")
                if r["strategy_id"] in {"bd_dual_tranche", "luyao_mechanical"}]
    require(len(rows) == 7, "P1_ACCOUNT_SCOPE")
    results = []
    for path in (BD_STORE, JM_STORE):
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
            db.execute("BEGIN")
            for row in rows:
                if row["stores"] != str(path.relative_to(ROOT)):
                    continue
                try:
                    results.append(analyze(db, row))
                except (BacktestError, ValueError, KeyError) as error:
                    results.append({"run_id": row["run_id"], "account_blocked": str(error)})
    require(len(results) == 7, "P1_ACCOUNT_SCOPE")
    print(json.dumps(results, default=str, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
