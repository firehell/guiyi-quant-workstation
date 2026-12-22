"""Retrospective JM V5 + ATR diagnostics. Never use these observations as entry or exit signals.

Read preflighted native minutes under the same bundle lock as the parent study. Observe
only traded closes strictly between the modeled opening and first exit. An entry fill
already includes adverse slippage. A cost-adjusted mark deducts its opening fee, another
side of slippage and the dated closing fee. It is not an executable or simulated fill.
"""
from collections import defaultdict
from datetime import datetime
from decimal import Decimal as D

from app.backtest_center.execution_ticks import execution_tick
from app.backtest_center.native_products import GUIDED_PRODUCTS
from app.backtest_center.plus_inputs import MINUTE
from app.backtest_center.plus_reconcile import candidate_quote

MULTIPLIER = GUIDED_PRODUCTS["jm"].multiplier
at = datetime.fromisoformat


def _require(ok, reason):
    if not ok:
        raise ValueError("ATR_OUTCOME_" + reason)


def _check_fill(fill, packet, ticks):
    stamp = at(fill["native_fill_at"])
    minute = packet.minutes.get(stamp)
    _require(minute and minute.end == stamp == at(fill["modeled_fill_at"]) + MINUTE
             and minute.session.day.isoformat() == fill["trading_day"]
             and at(fill["signal_bar_end"]) < at(fill["signal_available_at"]) < at(fill["native_order_at"])
             <= at(fill["modeled_fill_at"]), "FILL_CLOCK")
    buying = (fill["direction"] == "LONG") == (fill["position_effect"] == "OPEN")
    day = minute.session.day
    quote, blocked = candidate_quote(minute, packet.days[day], execution_tick("jm", day), ticks, buying=buying)
    _require(not blocked and quote == D(fill["price"]) and fill["side"] == ("BUY" if buying else "SELL")
             and fill["direction"] in ("LONG", "SHORT") and fill["quantity"] > 0, "FILL")


def _marks(entry, stop, packet, costs, ticks, sign):
    start = at(entry["modeled_fill_at"])
    price, qty = D(entry["price"]), entry["quantity"]
    best = adjusted = None
    count = 0
    for session in packet.sessions:
        if session.end <= start or session.start >= stop:
            continue
        day = session.day
        terms = costs.rows[day]
        _require(terms["commission_type"] == "by_money", "FEES")
        today = day.isoformat() == entry["trading_day"]
        rate = D(terms["close_commission_today" if today else "close_commission"])
        slip = execution_tick("jm", day) * ticks
        for end in session.minute_ends():
            if not start < end < stop:
                continue
            m = packet.minutes.get(end)
            _require(m and m.end == end and m.session == session and m.close > 0, "MINUTE")
            if not m.volume:
                continue
            gross = (m.close - price) * sign * qty * MULTIPLIER
            expense = (slip + (m.close - slip * sign) * rate) * qty * MULTIPLIER
            net_mark = gross - D(entry["fee"]) - expense
            best = gross if best is None else max(best, gross)
            adjusted = net_mark if adjusted is None else max(adjusted, net_mark)
            count += 1
    return dict(marks=count, best_gross=str(best) if count else None, best_cost=str(adjusted) if count else None,
                gross_favorable=best > 0 if count else None, cost_favorable=adjusted > 0 if count else None)


def _round(entry, legs, packet, costs, ticks):
    legs.sort(key=lambda pair: at(pair[0]["modeled_fill_at"]))
    first, initial_trade = legs[0]
    direction, contract = entry["direction"], entry["contract"]
    sign = 1 if direction == "LONG" else -1
    remaining = entry["quantity"]
    net = D(0)
    last = entry
    for close, trade in legs:
        qty = close["quantity"]
        remaining -= qty
        same_day = close["trading_day"] == entry["trading_day"]
        _require(at(last["modeled_fill_at"]) < at(close["modeled_fill_at"])
                 and close["contract"] == trade["contract"] == contract
                 and close["direction"] == trade["direction"] == direction
                 and close["position_effect"] == ("CLOSE_TODAY" if same_day else "CLOSE")
                 and close["role"] == ("REDUCE" if remaining else "CLEAR")
                 and trade["status"] == "CLOSED" and qty == trade["quantity"] and remaining >= 0
                 and all(trade[prefix + "_at"] == fill["modeled_fill_at"]
                         and D(trade[prefix + "_price"]) == D(fill["price"])
                         for prefix, fill in (("entry", entry), ("exit", close))), "TRADE")
        fees = D(entry["fee"]) * qty / entry["quantity"] + D(close["fee"])
        pnl = (D(close["price"]) - D(entry["price"])) * sign * MULTIPLIER * qty - fees
        _require(fees == D(trade["fees"]) and pnl == D(trade["net_pnl"]), "PNL")
        net += pnl
        last = close
    _require(not remaining, "INCOMPLETE")
    return dict(contract=contract, direction=direction, entry_id=entry["native_trade_id"],
                signal_at=entry["signal_bar_end"], entry_at=entry["modeled_fill_at"], entry_price=entry["price"],
                first_exit_at=first["modeled_fill_at"], first_role=first["role"], first_qty=first["quantity"],
                first_net=initial_trade["net_pnl"], exit_at=last["modeled_fill_at"], net=str(net),
                **_marks(entry, at(first["modeled_fill_at"]), packet, costs, ticks, sign))


def _summary(rows):
    pnl = [D(row["net"]) for row in rows]
    top3 = sum(sorted((p for p in pnl if p > 0), reverse=True)[:3], D(0))
    losses = [row for row in rows if D(row["net"]) < 0]
    reductions = [row for row in rows if row["first_role"] == "REDUCE"]
    winners = [row for row in reductions if D(row["first_net"]) > 0]
    return dict(closed=len(rows), wins=sum(p > 0 for p in pnl), losses=len(losses), net=str(sum(pnl, D(0))),
                observed=sum(r["marks"] > 0 for r in rows),
                gross_favorable=sum(r["gross_favorable"] is True for r in rows),
                cost_favorable=sum(r["cost_favorable"] is True for r in rows),
                losses_after_gross=sum(r["gross_favorable"] is True for r in losses),
                losses_after_cost=sum(r["cost_favorable"] is True for r in losses),
                first_reductions=len(reductions), winning_first_reductions=len(winners),
                losses_after_winning_reduction=sum(D(r["net"]) < 0 for r in winners),
                top3=str(top3), net_ex_top3=str(sum(pnl, D(0)) - top3))


def diagnose(window, ticks, result, specs):
    """Diagnose one flat-to-flat native account with its pinned, preflighted physical inputs."""
    report = result["report"]
    _require(ticks in (1, 2) and report["money_policy"]["slippage_ticks"] == ticks
             and report["initial_position"] == "FLAT" and report["terminal_position"] is None, "ACCOUNT")
    packets = {}
    for cfg, packet, costs in specs:
        pin = report["dated_cost_profiles"][cfg.contract]
        _require(cfg.product == "jm" and cfg.contract == costs.contract == packet.paths[-1].stem
                 and cfg.contract not in packets and cfg.commission_multiplier == 1
                 and costs.rows_sha256 == pin["cost_rows_sha256"], "INPUT")
        packets[cfg.contract] = (packet, costs)
    fills = {}
    for fill in report["native_fills"]:
        _require(fill["native_trade_id"] not in fills and fill["contract"] in packets, "IDENTITY")
        _check_fill(fill, packets[fill["contract"]][0], ticks)
        fills[fill["native_trade_id"]] = fill
    groups = defaultdict(list)
    used = set()
    for trade in result["trades"]:
        opened, closed = trade["native_entry_id"], trade["native_exit_id"]
        _require(opened in fills and fills[opened]["position_effect"] == "OPEN"
                 and closed in fills and closed not in used, "PAIR")
        groups[opened].append((fills[closed], trade))
        used.add(closed)
    _require(set(groups) | used == set(fills), "UNPAIRED")
    rows = [_round(fills[key], legs, *packets[fills[key]["contract"]], ticks) for key, legs in groups.items()]
    rows.sort(key=lambda row: at(row["entry_at"]))
    summary = _summary(rows)
    _require(summary["closed"] == result["summary"]["metrics"]["trade_count"]["value"]
             and D(summary["net"]) == D(result["equity"][-1]["equity"]) - D(report["evaluation_initial_equity"]),
             "EQUITY")
    return dict(window=window, ticks=ticks, summary=summary, rows=rows,
                directions={s: _summary([r for r in rows if r["direction"] == s]) for s in ("LONG", "SHORT")})
