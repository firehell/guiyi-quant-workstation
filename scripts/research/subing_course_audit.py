"""Independent readback of one native, single-product account across physical contracts.

The caller supplies the same preflighted minutes, fees and rank-1 proof as the
engine. Terminal lots contribute settlement P&L but never a win or a loss.
"""
from collections import Counter, defaultdict
from datetime import date, datetime
from decimal import Decimal as D, localcontext

from app.backtest_center.execution_ticks import execution_tick
from app.backtest_center.native_products import GUIDED_PRODUCTS
from app.backtest_center.native_signal_bars import INTRADAY_AVAILABILITY
from app.backtest_center.plus_inputs import MINUTE
from app.backtest_center.plus_reconcile import ACCOUNT_BINARY_TOLERANCE, MONEY_CONTEXT, money

AT = datetime.fromisoformat
ZERO = D(0)


def _check(ok, reason):
    if not ok:
        raise ValueError("COURSE_AUDIT_" + reason)


def _price_fee(fill, submitted, spec, ticks, opened):
    cfg, packet, costs = spec
    stamp, modeled = AT(fill["native_fill_at"]), AT(fill["modeled_fill_at"])
    signal, known = AT(fill["signal_bar_end"]), AT(fill["signal_available_at"])
    minute = packet.minutes.get(stamp)
    _check(signal.utcoffset() is not None and known == signal + INTRADAY_AVAILABILITY
           and known < AT(fill["native_order_at"]) == modeled and stamp == modeled + MINUTE
           and minute and minute.end == stamp and minute.session.start <= modeled
           and minute.session.day.isoformat() == fill["trading_day"], "CLOCK")
    day, qty = minute.session.day, fill["quantity"]
    effect, side = fill["position_effect"], fill["direction"]
    opening = effect == "OPEN"
    # Settlement-only bars retain a raw native_volume for callback reconciliation.
    # Only Minute.volume is tradable. Admission applies to the submitted order,
    # while the position, daily opening budget consumed and fees use actual fills.
    _check(type(qty) is int and 0 < qty <= minute.volume and side in ("LONG", "SHORT")
           and costs.order_quantity_admitted(day, submitted, opening=opening, opened_today=opened), "QUANTITY")
    sign = 1 if (side == "LONG") == opening else -1
    tick = execution_tick(cfg.product, day)
    price = minute.open + sign * tick * ticks
    facts = packet.days[day]
    _check(fill["side"] == ("BUY" if sign > 0 else "SELL")
           and price == D(fill["price"]) and price % tick == 0
           and facts.limit_down <= price <= facts.limit_up, "PRICE")
    row = costs.rows[day]
    rate = D(row[{"OPEN": "open_commission", "CLOSE_TODAY": "close_commission_today",
                  "CLOSE": "close_commission"}[effect]])
    _check(row["commission_type"] in ("by_money", "by_volume") and rate >= 0, "TERMS")
    unit = price * GUIDED_PRODUCTS[cfg.product].multiplier if row["commission_type"] == "by_money" else 1
    _check(money(rate * unit * qty * cfg.commission_multiplier) == D(fill["fee"]), "FEE")


def _filled_orders(report):
    """One native trade per filled child. Only exits can retry an unfilled balance."""
    orders, seen, balances, openings = {}, set(), {}, set()
    for attempt in report["attempts"]:
        signal, role = attempt["signal_id"], attempt["role"]
        if role == "OPEN":
            _check(signal and signal not in openings and len(attempt["orders"]) <= 1, "ENTRY_RETRY")
            openings.add(signal)
        for order in attempt["orders"]:
            requested, filled = order["quantity"], order["filled"]
            _check(type(requested) is int and type(filled) is int and 0 <= filled <= requested
                   and requested > 0, "ORDER")
            if signal in balances:
                _check(role != "OPEN" and balances[signal] == (role, attempt["contract"], requested),
                       "RETRY_QUANTITY")
            key = order.get("native_order_id")
            if key is not None:
                _check(key not in seen, "ORDER_ID")
                seen.add(key)
            if not filled:
                # SubingLeg records NATIVE_ORDER_REJECTED only when the API returns
                # no order. Submitted children obtain their final state in verify_bar.
                status = order.get("status")
                _check((key and order.get("native_order_at") and status in ("CANCELLED", "REJECTED"))
                       or (key is None and order.get("native_order_at") is None and status == "NATIVE_ORDER_REJECTED"),
                       "ORDER_STATUS")
                continue
            partial = filled < requested
            _check(not partial or role != "ROLL_CLOSE_OLD", "PARTIAL_ROLL")
            _check(key and not order.get("candidate_guard")
                   and order.get("status") == ("CANCELLED" if partial else "FILLED"), "ORDER_STATUS")
            balances[signal] = role, attempt["contract"], requested - filled
            orders[key] = attempt, order
    return orders


def _fills(report, specs, owners, ticks):
    applications = {(a["contract"], AT(a["at"])): a for a in report["applications"]}
    _check(len(applications) == len(report["applications"]), "SIGNALS")
    orders = _filled_orders(report)
    entries, exits, by_day = {}, {}, defaultdict(list)
    quantity, current, last, pending = 0, None, None, None
    opened, used = Counter(), set()
    for f in report["native_fills"]:
        key, day, uid = f["contract"], f["trading_day"], f["native_trade_id"]
        _check(day in owners and key in specs and uid not in entries and uid not in exits
               and f["native_order_id"] in orders and (last is None or AT(f["native_fill_at"]) > last), "IDENTITY")
        last = AT(f["native_fill_at"])
        attempt, order = orders.pop(f["native_order_id"])
        _check(all(attempt[k] == f[k] for k in ("contract", "signal_id", "signal_bar_end", "role", "origin"))
               and all(order[k] == f[k] for k in ("side", "position_effect", "direction", "native_order_at"))
               and order["filled"] == f["quantity"]
               and order["candidate_bar_end"] == f["native_fill_at"], "ORDER_FILL")
        requested, qty = order["quantity"], f["quantity"]
        _price_fee(f, requested, specs[key], ticks, opened[key, day])
        sign = 1 if f["direction"] == "LONG" else -1
        _check(f["positions_before"] == ({key: sign * quantity} if quantity else {}), "POSITION_BEFORE")
        if f["position_effect"] == "OPEN":
            stamp = AT(f["signal_bar_end"])
            a = applications.get((key, stamp))
            _check(quantity == 0 and key == owners[day] and f["role"] == "OPEN"
                   and a and a["status"] == "QUEUED" and a["contract"] == key and a["side"] == f["direction"]
                   and a["origin"] == f["origin"] and (key, stamp) not in used, "ENTRY")
            current, quantity = f, qty
            entries[uid] = f, a
            used.add((key, stamp))
            opened[key, day] += qty
        else:
            role = f["role"]
            _check(requested <= quantity and current["contract"] == key and current["direction"] == f["direction"]
                   and f["position_effect"] == ("CLOSE_TODAY" if current["trading_day"] == day else "CLOSE")
                   and (role == "REDUCE" if requested < quantity else role in ("CLEAR", "ROLL_CLOSE_OLD"))
                   and (key == owners[day]) == (role != "ROLL_CLOSE_OLD"), "EXIT")
            # A stronger clear or a roll can supersede an unfinished reduction.
            _check(not pending or pending == (f["signal_id"], role, requested)
                   or role == "ROLL_CLOSE_OLD" or (pending[1] == "REDUCE" and role == "CLEAR"), "EXIT_RETRY")
            pending = (f["signal_id"], role, requested - qty) if requested > qty else None
            quantity -= qty
            exits[uid] = f, current["native_trade_id"]
        _check(f["positions_after"] == ({key: sign * quantity} if quantity else {}), "POSITION_AFTER")
        by_day[day].append(f)
    _check(not orders, "UNMATCHED_ORDER")
    return entries, exits, by_day


def _rounds(result, entries, exits, specs, multiplier):
    totals, quantities, marked = Counter(), Counter(), Counter()
    report = result["report"]
    terminal = report["terminal_position"]
    remaining = None
    for trade in result["trades"]:
        uid = trade["native_entry_id"]
        entry, _ = entries[uid]
        qty = trade["quantity"]
        _check(type(qty) is int and qty > 0 and trade["contract"] == entry["contract"]
               and trade["entry_signal_id"] == entry["signal_id"]
               and trade["direction"] == entry["direction"] and trade["entry_at"] == entry["modeled_fill_at"]
               and D(trade["entry_price"]) == D(entry["price"]), "TRADE")
        quantities[uid] += qty
        fees = D(entry["fee"]) * qty / entry["quantity"]
        if trade["status"] == "CLOSED":
            _check(trade["native_exit_id"] in exits, "MISSING_EXIT")
            close, owner = exits.pop(trade["native_exit_id"])
            _check(owner == uid and qty == close["quantity"] and trade["exit_signal_id"] == close["signal_id"]
                   and trade["exit_at"] == close["modeled_fill_at"]
                   and D(trade["exit_price"]) == D(close["price"]), "EXIT_PAIR")
            price = D(close["price"])
            fees += D(close["fee"])
        else:
            _check(remaining is None and trade == terminal and trade["status"] == "OPEN"
                   and trade["net_pnl"] is None and trade["marked_at"] == result["equity"][-1]["at"], "TERMINAL")
            remaining = trade
            marked[uid] = qty
            day = date.fromisoformat(result["equity"][-1]["trading_day"])
            price = specs[entry["contract"]][1].days[day].settlement
            _check(price == D(trade["mark_price"]), "MARK")
        gross = (price - D(entry["price"])) * qty * multiplier * (1 if entry["direction"] == "LONG" else -1)
        _check(money(fees) == D(trade["fees"]) and (
            money(gross - fees) == D(trade["net_pnl"]) if trade["status"] == "CLOSED"
            else money(gross) == D(trade["unrealized_pnl"])), "TRADE_PNL")
        totals[uid] += gross - fees
    _check(not exits and remaining == terminal, "COVERAGE")
    rows = []
    for uid, (entry, a) in entries.items():
        key = entry["contract"]
        _check(quantities[uid] == entry["quantity"], "TRADE_QUANTITY")
        rows.append(dict(contract=key, signal_at=a["at"], side=entry["direction"], entry_id=uid,
                         entry_at=entry["modeled_fill_at"], quantity=entry["quantity"],
                         frequency=a.get("frequency", specs[key][0].signal_frequency),
                         open_qty=marked[uid], closed=not marked[uid], net=str(money(totals[uid]))))
    return rows


def _rolls(report, rank, entries, by_day):
    changes = [(a["contract"], b) for a, b in zip(rank, rank[1:]) if a["contract"] != b["contract"]]
    _check(len(changes) == len(report["rollovers"]), "ROLL_COUNT")
    first = {}
    for row, _ in entries.values():
        first.setdefault(row["contract"], row)
    for (old, step), roll in zip(changes, report["rollovers"], strict=True):
        new, day = step["contract"], step["trading_day"]
        switch = AT(step["first_session_open"])
        close = [f for f in by_day[day] if f["contract"] != new]
        _check((roll["old_contract"], roll["new_contract"], roll["trading_day"]) == (old, new, day)
               and AT(roll["switch_at"]) == switch and len(close) <= 1
               and (not close or close[0]["contract"] == old and close[0]["role"] == "ROLL_CLOSE_OLD")
               and roll["old_close"] == (close[0] if close else None)
               and AT(roll["old_flat_at"]) == (AT(close[0]["native_fill_at"]) if close else switch)
               and roll["new_entry"] == first.get(new) and roll["outcome"] == ("REOPENED" if new in first else "FLAT")
               and (new not in first or AT(first[new]["modeled_fill_at"]) >= AT(roll["old_flat_at"])), "ROLL")


def _curve(result, specs, owners, by_day, initial, multiplier):
    report = result["report"]
    previous = peak = initial
    drawdown = total_fees = ZERO
    last_contract, positions, daily = None, {}, []
    for day, point, s in zip(owners, result["equity"], report["native_settlements"], strict=True):
        key = owners[day]
        dt = date.fromisoformat(day)
        marks = {m["contract"]: m for m in s["marks"]}
        _check(s["trading_day"] == day == point["trading_day"] and point["at"] == s["at"]
               and s["contract"] == key and D(s["previous_equity"]) == previous
               and set(marks) == {key, last_contract or key} and len(marks) == len(s["marks"])
               and D(s["settlement_price"]) == D(marks[key]["settlement"]), "DAY")
        after = {}
        delta = fees = ZERO
        for contract, mark in marks.items():
            facts = specs[contract][1].days[dt]
            before = positions.get(contract, 0)
            qty = before
            flow = -facts.previous_settlement * before
            paid = ZERO
            for f in by_day[day]:
                if f["contract"] == contract:
                    change = f["quantity"] * (1 if f["side"] == "BUY" else -1)
                    flow -= D(f["price"]) * change
                    qty += change
                    paid += D(f["fee"])
            gross = (flow + facts.settlement * qty) * multiplier
            _check(mark["previous_quantity"] == before and mark["quantity"] == qty
                   and D(mark["previous_settlement"]) == facts.previous_settlement
                   and D(mark["settlement"]) == facts.settlement and D(mark["fees"]) == paid
                   and D(mark["gross"]) == money(gross) and D(mark["net"]) == money(gross - paid), "DAY_MARK")
            if qty:
                after[contract] = qty
            delta += gross - paid
            fees += paid
        equity = previous + delta
        peak = max(peak, equity)
        dd = 1 - equity / peak
        _check(after == s["positions"] and set(after) <= {key} and fees == D(s["fees"])
               and equity == D(s["equity"]) == D(point["equity"])
               and abs(D(s["after"]["native_equity"]["repr"]) - equity) <= ACCOUNT_BINARY_TOLERANCE
               and abs(D(point["drawdown"]) - dd) < D("1e-15"), "EQUITY")
        total_fees += fees
        drawdown = max(drawdown, dd)
        previous, last_contract, positions = equity, key, after
        daily.append(delta)
    return daily, drawdown, total_fees, positions


def _stats(rows):
    closed = [D(r["net"]) for r in rows if r["closed"]]
    wins = sum(p > 0 for p in closed)
    return dict(net=str(sum((D(r["net"]) for r in rows), ZERO)), closed=len(closed), wins=wins,
                win_rate_pct=str(D(wins) * 100 / len(closed)) if closed else None,
                open_qty=sum(r["open_qty"] for r in rows))


def audit(result, specs, rank, ticks):
    """Check signed native receipts against preflighted rank, cost, price and settlement facts."""
    with localcontext(MONEY_CONTEXT):
        return _audit(result, specs, rank, ticks)


def _audit(result, specs, rank, ticks):
    report, metrics = result["report"], result["summary"]["metrics"]
    initial = D(report["evaluation_initial_equity"])
    owners = {r["trading_day"]: r["contract"] for r in rank}
    legs = {c.contract: (c, packet, costs) for c, packet, costs in specs}
    _check(ticks in (1, 2) and report["money_policy"]["slippage_ticks"] == ticks
           and report["initial_position"] == "FLAT" and initial > 0 and len(owners) == len(rank) > 0
           and report["evaluation_trading_days"] == list(owners) == sorted(owners)
           and len(legs) == len(specs) and set(legs) == set(owners.values()), "SCOPE")
    product = specs[0][0].product
    multiplier = GUIDED_PRODUCTS[product].multiplier
    for key, (cfg, packet, costs) in legs.items():
        _check(key == packet.paths[-1].stem == costs.contract and cfg.product == product
               and costs.rows_sha256 == report["dated_cost_profiles"][key]["cost_rows_sha256"], "INPUT")
    entries, exits, by_day = _fills(report, legs, owners, ticks)
    _rolls(report, rank, entries, by_day)
    rows = _rounds(result, entries, exits, legs, multiplier)
    daily, dd, fees, positions = _curve(result, legs, owners, by_day, initial, multiplier)
    stats = _stats(rows)
    rate = metrics["win_rate"]["value"]
    inventory = {r["contract"]: r["open_qty"] * (1 if r["side"] == "LONG" else -1)
                 for r in rows if not r["closed"]}
    _check(D(stats["net"]) == sum(daily) and inventory == positions
           and stats["closed"] == metrics["trade_count"]["value"]
           and abs(dd - D(metrics["max_drawdown"]["value"])) < D("1e-15")
           and abs(sum(daily) / initial - D(metrics["net_return"]["value"])) < D("1e-15")
           and ((rate is None and not stats["closed"]) or (stats["closed"] and rate is not None
                and abs(D(stats["wins"]) / stats["closed"] - D(rate)) < D("1e-15"))), "TOTAL")
    n = len(daily)
    cuts = (0, (n + 2) // 3, (2 * n + 2) // 3, n)
    by_frequency = {f: _stats([r for r in rows if r["frequency"] == f])
                    for f in sorted({r["frequency"] for r in rows})}
    return dict(**stats, drawdown_pct=str(dd * 100), fees=str(fees), rounds=rows,
                days=n, thirds=[str(sum(daily[a:b], ZERO)) for a, b in zip(cuts, cuts[1:])],
                by_frequency=by_frequency,
                by_side={s: _stats([r for r in rows if r["side"] == s]) for s in ("LONG", "SHORT")},
                applications=len(report["applications"]), fills=len(report["native_fills"]),
                statuses=dict(Counter(a["status"] for a in report["applications"])),
                reasons=dict(Counter(a["reason"] for a in report["attempts"] if a.get("reason"))),
                guards=dict(Counter(o["candidate_guard"] for a in report["attempts"] for o in a["orders"]
                                    if o.get("candidate_guard"))),
                exits=dict(Counter(r for a in report["attempts"] if a["role"] != "OPEN" for r in a["reasons"])))
