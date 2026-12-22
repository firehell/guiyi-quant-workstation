"""Read-only checks on the archived shared account. No engine, matching or account writes."""
from collections import defaultdict
from datetime import date, datetime, timedelta
from decimal import Decimal as D, localcontext
from hashlib import sha256
import json
from pathlib import Path
import re
import sys

from app.backtest_center.codec import digest, encode
from app.backtest_center.execution_ticks import execution_tick
from app.backtest_center.native_products import GUIDED_PRODUCTS
from app.backtest_center.plus_costs import _minimum_order_bounds, reviewed_cost_path
from app.backtest_center.plus_reconcile import MONEY_CONTEXT, money
from guiyi_quant import subing_original_risk22 as p6
from scripts.research import subing_course_forward as forward, subing_dynamic_behavior as behavior
from scripts.research.subing_atr_breadth import PRODUCTS
from scripts.research.subing_focus import PINS, focus

AT, DAY = datetime.fromisoformat, date.fromisoformat
BUDGET = D("0.005")
ARMS = {"portfolio": "portfolio", "portfolio_staged": "focus"}


def check(ok, code):
    if not ok:
        raise ValueError("SHARED_CHECK_" + code)


def _reason(start, equity, margin):
    if equity <= start * D(".95"):
        return "PORTFOLIO_DAY_LOSS"
    if margin > equity * D(".70"):
        return "PORTFOLIO_MARGIN_BREACH"
    return None


def _timeline(snap, result):
    """Native receipts precede the completed mark, then new dispatches. A stop persists
    through settlement until every protected contract has an actual flat receipt.
    """
    days = [d["day"] for d in result["daily"]]
    check(days == sorted(set(days)) == list(snap["rank"]), "DAYS")
    starts, inventory, protected = {}, {}, {}
    equity = D(snap["capital"])
    events = defaultdict(list)
    for f in result["fills"]:
        events[f["trading_day"]].append((AT(f["native_fill_at"]), 0, f))
    for s in result["stops"]:
        events[s["day"]].append((AT(s["at"]), 1, s))
    for a in result["attempts"]:
        if a["role"] == "OPEN" and a["orders"]:
            events[a["trading_day"]].append((AT(a["portfolio_at"]), 2, a))
    admissions = []
    peak = settlements = protected_exits = 0
    last = None
    for row in result["daily"]:
        day, end = row["day"], AT(row["at"])
        starts[day] = equity
        halted = False
        dispatch = defaultdict(list)
        check(last is None or last < end, "CLOSE_CLOCK")
        for at, kind, item in sorted(events.pop(day, []), key=lambda e: e[:2]):
            check((last is None or last < at) and at <= end, "DAY_CLOCK")
            if kind == 0:
                key = item["contract"]
                if item["position_effect"] == "OPEN":
                    check(not halted and not protected, "OPEN_DURING_HALT")
                elif key in protected:
                    # An already submitted reduction can receive a partial fill. Subsequent
                    # orders must cover the remaining position, including any roll-close.
                    check(item["role"] in ("CLEAR", "ROLL_CLOSE_OLD") or (
                        item["role"] == "REDUCE" and AT(item["native_order_at"]) <= protected[key]),
                        "EXIT_DURING_HALT")
                    protected_exits += 1
                signed = item["quantity"] if item["side"] == "BUY" else -item["quantity"]
                inventory[key] = inventory.get(key, 0) + signed
                if not inventory[key]:
                    del inventory[key]
                    protected.pop(key, None)
                peak = max(peak, len(inventory))
            elif kind == 1:
                check(not halted and D(item["start"]) == equity and item["positions"] == inventory
                      and item["reason"] == _reason(equity, D(item["equity"]), D(item["margin"]))
                      and item["reason"] is not None, "STOP")
                halted = True
                for key in inventory:
                    protected.setdefault(key, at)
                if at == end:
                    check(all(D(item[k]) == D(row["after"][k]) for k in ("equity", "margin")), "CLOSE_STOP")
            else:
                check(not halted and not protected, "ORDER_DURING_HALT")
                product = item["contract"][:-4].lower()
                check(len(item["orders"]) == 1 and item["priority_day"] == day
                      and item["priority"] == snap["rank"][day][product], "RANK")
                dispatch[at].append((product, item, set(k[:-4].lower() for k in inventory)))
        for at, group in dispatch.items():
            occupied = group[0][2]
            previous = None
            for p, a, _ in sorted(group, key=lambda x: (x[1]["priority"] is None, x[1]["priority"] or 0, x[0])):
                child, = a["orders"]
                check(sorted(occupied) == a["occupied"] and (p in occupied) == bool(a.get("add_to"))
                      and (p in occupied or len(occupied) < 5) and AT(a["signal_available_at"]) < at
                      and AT(child["candidate_open_at"]) == at
                      and AT(child["candidate_bar_end"]) == at + timedelta(minutes=1), "DISPATCH")
                committed = D(a["committed"])
                if previous is not None:
                    check(previous == (committed, D(a["available_equity"])), "RESERVATION")
                if child.get("native_order_id"):
                    check(AT(child["native_order_at"]) == at, "ORDER_CLOCK")
                    occupied.add(p)
                    committed += D(a["estimated_margin"])
                previous = committed, D(a["available_equity"])
                admissions.append((p, a, child))
        after = row["after"]
        equity, margin = D(after["equity"]), D(after["margin"])
        check(equity == starts[day] + sum(D(v) for v in row["changes"].values())
              and inventory == after["positions"] and equity >= margin >= 0, "DAILY")
        if _reason(starts[day], equity, margin):
            check(halted, "MISSING_CLOSE_STOP")
            settlements += 1
        last = end
    check(not events and peak == result["peak_positions"] <= 5, "COVERAGE")
    return starts, admissions, dict(days=len(days), stops=len(result["stops"]), settlement_breaches=settlements,
                                   peak_positions=peak, protected_at_end=sorted(protected),
                                   protective_exit_receipts=protected_exits)


def _terms(product, contract, pin):
    check(re.fullmatch(product.upper() + r"[0-9]{4}", contract) and re.fullmatch("[0-9a-f]{64}", pin), "IDENTITY")
    for path in (forward.OUTPUT / "terms" / (pin + ".json"), reviewed_cost_path(contract),
                 reviewed_cost_path(contract, minimum_order_size=True)):
        if not path or not path.is_file():
            continue
        check(path == path.resolve(), "COST_PATH")
        data = path.read_bytes()
        if sha256(data).hexdigest() == pin:
            raw = json.loads(data)
            rows = [r for r in raw["rows"] if r["contract"] == contract]
            table = {r["trading_date"]: r for r in rows}
            check(table and len(table) == len(rows), "COST_DAYS")
            ex = GUIDED_PRODUCTS[product].exchange.lower()
            return table, raw["evidence"][ex + "_market_order_quantity"]
    raise ValueError("SHARED_CHECK_COST_PIN_" + contract)


def _fee(row, kind, price, multiplier):
    check(row["commission_type"] in ("by_money", "by_volume"), "FEE_TYPE")
    return D(row[kind]) * (price * multiplier if row["commission_type"] == "by_money" else 1)


def _risk(row, price, stop, sign, multiplier, slip):
    """Per lot, both fees and adverse exit slippage. The native entry price includes slippage."""
    exit_price = stop - sign * slip
    check(exit_price > 0 and sign * (price - stop) > 0, "STOP_SIDE")
    return (sign * (price - exit_price) * multiplier + _fee(row, "open_commission", price, multiplier)
            + max(_fee(row, kind, exit_price, multiplier) for kind in ("close_commission", "close_commission_today")))


def _basis(physical, app, attempt):
    at = AT(attempt["signal_bar_end"])
    series = physical["frequencies"][app["frequency"]]
    rows = [r for r in series["bars"] if AT(r["bar_end"]) == at]
    check(series["owned_status"] == "VERIFIED" and len(rows) == 1, "BASIS")
    bar, = rows
    check(bar["completed"] and bar["quality"] == "VERIFIED" and bar["phase"] == "OWNED"
          and bar["factor_ready"] and bar["source"] == app["source"]
          and at <= AT(bar["confirmed_at"]) <= AT(attempt["signal_available_at"])
          and D(bar["close"]) == D(attempt["order_reference_price"]), "ENTRY_BAR")
    return bar


def _orders(snap, result, starts, admissions, manifests):
    grouped, costs = defaultdict(list), defaultdict(D)
    receipts = {f["native_order_id"]: f for f in result["fills"] if f["position_effect"] == "OPEN"}
    apps = {(a["contract"], AT(a["at"])): a for group in result["applications"].values()
            for a in group if a["status"] == "QUEUED"}
    staged = snap["variant"] == "portfolio_staged"
    ticks = snap["slip"]
    for p, a, child in admissions:
        grouped[p, a["contract"]].append((a, child))
    charges, risks = {}, []
    additions = filled = 0
    for (p, key), items in grouped.items():
        sleeve = snap["sleeves"][p]
        pin, = [f[2] for f in sleeve["files"] if f[0] == key]
        terms, bounds = _terms(p, key, pin)
        multiplier = GUIDED_PRODUCTS[p].multiplier
        physical = behavior._physical(forward.OUTPUT, p, key, manifests[p]["pins"][key])
        parents = {}
        for attempt, order in items:
            day = attempt["trading_day"]
            row = terms[day]
            side = order["direction"]
            sign = 1 if side == "LONG" else -1
            slip = execution_tick(p, DAY(day)) * ticks
            qty = order["quantity"]
            reference = D(attempt["order_reference_price"])
            price = reference + sign * slip
            rate = D(row["long_margin_ratio" if sign == 1 else "short_margin_ratio"])
            check(D(attempt["estimated_margin"]) == qty * max(reference, price) * multiplier * rate, "MARGIN")
            check(attempt["signal_id"] not in charges, "DUPLICATE_SIGNAL")
            charges[attempt["signal_id"]] = qty * (_fee(row, "open_commission", price, multiplier) + slip * multiplier)
            if not order["filled"]:
                continue
            fill = receipts.pop(order["native_order_id"])
            filled += 1
            check(fill["contract"] == key and fill["quantity"] == order["filled"] <= qty
                  and fill["trading_day"] == day and fill["direction"] == side
                  and fill["signal_id"] == attempt["signal_id"] and fill["native_fill_at"] == order["candidate_bar_end"],
                  "RECEIPT")
            actual = D(fill["price"])
            check(money(_fee(row, "open_commission", actual, multiplier) * fill["quantity"]) == D(fill["fee"]), "FEE")
            owner = attempt.get("add_to")
            if not owner:
                app = apps[key, AT(attempt["signal_bar_end"])]
                check(app["side"] == side and fill["positions_before"] == {}, "ENTRY")
                bar = _basis(physical, app, attempt)
                signal_day = bar["trading_day"]
                signal_row = terms[signal_day]
                minimum, _, _ = _minimum_order_bounds(signal_row, bounds, key, DAY(signal_day))
                target = minimum * p6.MINIMUM_MULTIPLE
                grid = execution_tick(p, DAY(signal_day))
                stop = p6._adverse_tick(D(str(bar["ema"])) - sign * p6.OFFSET, grid, side)
                if staged:
                    loss = _risk(signal_row, reference + sign * grid * ticks, stop, sign, multiplier, grid * ticks)
                    capacity = min(target, int(starts[signal_day] * BUDGET / loss))
                    check(capacity >= minimum, "SIGNAL_BUDGET")
                    target = max(minimum, capacity // 2)
                check(qty == target, "TARGET")
                parents[attempt["decision"]] = fill, stop, qty
                base = D(0)
            else:
                check(staged and owner in parents, "ADD_OWNER")
                first, stop, desired = parents.pop(owner)
                initial = D(first["price"])
                check(first["trading_day"] == day and first["direction"] == side
                      and first["quantity"] == desired == qty and fill["positions_before"] == {key: sign * qty}
                      and AT(first["native_fill_at"]) < AT(attempt["signal_bar_end"])
                      and sign * (reference - initial) > 0 and sign * (actual - initial) > slip, "ADD_SCOPE")
                base = _risk(row, initial, stop, sign, multiplier, slip)
                additions += 1
            if staged:
                exposure = (base + _risk(row, actual, stop, sign, multiplier, slip)) * qty
                check(D(attempt["budget_start"]) == starts[day] and D(attempt["risk_budget"]) == starts[day] * BUDGET
                      and exposure <= starts[day] * BUDGET, "TRADE_BUDGET")
                risks.append(exposure / starts[day])
    check(not receipts, "RECEIPT_COVERAGE")
    for _, a, child in admissions:
        at = AT(a["portfolio_at"])
        total = costs[at] + charges[a["signal_id"]]
        check(D(a["committed"]) >= 0 and D(a["committed"]) + D(a["estimated_margin"])
              <= (D(a["available_equity"]) - total) * D(".70"), "DISPATCH_LIMIT")
        if child.get("native_order_id"):
            costs[at] = total
    return dict(dispatches=len(admissions), filled_openings=filled, additions=additions,
                budget_checks=len(risks), max_planned_risk_pct=str(max(risks) * 100) if risks else None)


def verify(record) -> dict:
    snap, result = record["snapshot"], record["result"]
    check(digest(snap) == record["run_id"] and digest(result) == record["result_sha256"], "HASH")
    arm = snap["variant"]
    check(arm in ARMS and snap["study"] == behavior.STUDY and snap["window"] == "forward"
          and snap["slip"] in (1, 2) and snap["capital"] == 1000000 and snap["delay"] == 2
          and snap["entry_budget"] == (str(BUDGET) if arm == "portfolio_staged" else None)
          and (snap["max_positions"], snap["max_margin"], snap["day_loss"]) == (5, "0.70", "0.05")
          and snap["preopen"] == PINS["forward"] and len(result["daily"]) == forward.N
          and (snap["start"], snap["end"]) == (forward.START, forward.END)
          and set(snap["products"]) == set(PRODUCTS) == set(snap["sleeves"]), "SCOPE")
    manifests = forward.manifests(PRODUCTS)
    labels = focus("forward")
    check(digest(manifests) == forward.FACTORS_PIN, "MANIFEST")
    for p, s in snap["sleeves"].items():
        check((s["product"], s["ticks"], s["variant"]) == (p, snap["slip"], ARMS[arm])
              and s["rank"] == manifests[p]["rank"] and s["factors"] == manifests[p]["pins"]
              and s["preopen"] == digest(labels[p]) and list(labels[p]) == list(snap["rank"])
              and all(v["rank"] == snap["rank"][d][p] for d, v in labels[p].items()), "SLEEVE")
    with localcontext(MONEY_CONTEXT):
        starts, admissions, daily = _timeline(snap, result)
        entries = _orders(snap, result, starts, admissions, manifests)
    return dict(**daily, **entries, scope="SETTLEMENT_RECORDED_STOPS_DISPATCH_AND_FILLED_RISK",
                unverified=["INTRADAY_EQUITY_MARGIN_AND_CASH_PATH", "UNRECORDED_INTRADAY_BREACHES",
                            "NATIVE_INTRADAY_PEAK_MARGIN_AND_MIN_CASH"])


if __name__ == "__main__":
    # Use only explicitly identified archives. Never dispatch a run or select the newest directory.
    root = Path(__file__).resolve().parents[2] / "output/subing-dynamic-20261222"
    for item in sys.argv[1:]:
        variant, uid = item.split("/")
        check(variant in ARMS and re.fullmatch("[0-9a-f]{64}", uid), "ARG")
        path = root / variant / (uid + ".json")
        check(path.resolve() == path, "PATH")
        data = json.loads(path.read_bytes())
        check(data["run_id"] == uid and data["snapshot"]["variant"] == variant, "RUN")
        print(uid, encode(verify(data)), flush=True)
