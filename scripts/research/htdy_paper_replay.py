"""Replay four pinned native A and B ledgers into separate private Paper journals."""
from collections import defaultdict
from copy import deepcopy
from datetime import date, datetime
from decimal import Decimal as D, localcontext
from hashlib import sha256
import json
import os
from pathlib import Path
import sys
from tempfile import NamedTemporaryFile

from app.backtest_center.codec import digest
from app.backtest_center.execution_ticks import execution_tick
from app.backtest_center.native_products import GUIDED_PRODUCTS
from app.backtest_center.plus_reconcile import MONEY_CONTEXT, money
from app.backtest_center.rollover_trial import settlement_attribution
from app.research_result_files import read_result_file, safe_result_root
from app.research_center.htdy_portfolios import ARCHIVE, BASELINES, source_bytes, unpack
from guiyi_quant.htdy_paper import CAPITAL, VERSION, PRODUCTS, frequencies, product, require
from guiyi_quant.htdy_paper.journal import append, canonical, inspect, journal


ROOT = Path(__file__).resolve().parents[2] / "output"
DEST = ROOT / "htdy-stage2-20261216" / "paper"
MODE = "HISTORICAL_LEDGER_REPLAY"
RUNS = ("A1", "A2", "B1", "B2")


def archive(label):
    uid, checksum = BASELINES[label]
    data, stream = source_bytes(ROOT, label, uid, ARCHIVE)
    require(sha256(data).hexdigest() == checksum, "PAPER_SOURCE_DIVERGED")
    raw = json.loads(unpack(data))
    snap, result = raw["snapshot"], raw["result"]
    require(uid == raw["run_id"] == digest(snap) and raw["sha"] == digest(result)
            and sha256(stream).hexdigest() == result["minute_sha"], "PAPER_RESULT_DIVERGED")
    require(snap["policy"] == "shared_htdy_multiperiod_v1" and snap["group"] == label[0]
            and snap["frequencies"] == frequencies(label[0]) and D(snap["capital"]) == CAPITAL
            and snap["modes"] == dict.fromkeys(PRODUCTS, "both") and snap["slip"] == int(label[1])
            and len(result["daily"]) == 726, "PAPER_PROFILE_MISMATCH")
    return snap, result


def load(label):
    return archive(label)[1]


def events_from(result):
    attempts = {a["signal_id"]: a for a in result["attempts"]}
    require(len(attempts) == len(result["attempts"]), "PAPER_SIGNAL_DUPLICATE")
    orders = {}
    for attempt in attempts.values():
        for o in attempt["orders"]:
            if o["status"] == "FILLED":
                key = o["native_order_id"]
                require(key not in orders, "PAPER_DUPLICATE_ORDER")
                orders[key] = (attempt, o)
    by_day = defaultdict(list)
    for fill in result["fills"]:
        a, order = orders.pop(fill["native_order_id"])
        require(fill["signal_id"] == a["signal_id"] and fill["contract"] == a["contract"]
                and a["role"] == fill["role"] and order["side"] == fill["side"]
                and order["filled"] == order["quantity"] == fill["quantity"]
                and D(order["minute_volume"]) >= fill["quantity"] and not order.get("candidate_guard")
                and order["native_order_at"] == fill["native_order_at"]
                and order["candidate_bar_end"] == fill["native_fill_at"]
                and order["position_effect"] == fill["position_effect"]
                and fill["signal_available_at"] == a["signal_available_at"],
                "PAPER_ORDER_MISMATCH")
        by_day[fill["trading_day"]].append(dict(fill, bar_end=a["signal_bar_end"],
                                                      minimum=order["bounds"][0]))
    require(not orders, "PAPER_FILL_MISSING")
    entries = [(d["day"], {"settlement": d, "fills": by_day.pop(d["day"], [])}) for d in result["daily"]]
    require(not by_day, "PAPER_SETTLEMENT_MISSING")
    return entries


def rebuild(entries, slip, *, four=False):
    """Consume only the persisted physical fills and marks. Compare every native day."""
    from guiyi_quant.htdy_paper import FOUR_CAPS
    from guiyi_quant.htdy_paper.execution import slippage_cost

    products = tuple(FOUR_CAPS) if four else PRODUCTS
    equity, positions, opened, ids = CAPITAL, {}, {}, set()
    previous, cursor = "", None
    for trading_day, event in entries:
        d = event["settlement"]
        require(previous < trading_day == d["day"], "PAPER_DAY_REVERSED")
        previous = trading_day
        fills = event["fills"]
        prior = positions.copy()
        for q in fills:
            times = [datetime.fromisoformat(q[k]) for k in (
                "bar_end", "signal_available_at", "intent_created_at", "native_order_at", "native_fill_at")]
            require(all(t.utcoffset() is not None for t in times)
                    and times[0] <= times[1] <= times[2] < times[3] < times[4]
                    and (cursor is None or cursor <= times[4]), "PAPER_TIME_REVERSED")
            cursor = times[4]
            trade_id = q["native_trade_id"]
            require(trade_id and trade_id not in ids and q["trading_day"] == trading_day,
                    "PAPER_DUPLICATE_OR_MISDATED_FILL")
            ids.add(trade_id)
            c = q["contract"]
            p = product(c)
            signed = q["quantity"] * {"BUY": 1, "SELL": -1}[q["side"]]
            opening = q["position_effect"] == "OPEN"
            tick = execution_tick(p, date.fromisoformat(trading_day))
            shift = tick * (slip if signed > 0 else -slip)
            if four:
                shift = D(0)
                cost = slippage_cost(slip, tick, GUIDED_PRODUCTS[p].multiplier, abs(signed))
                require(cost == D(q["execution_cost"]) and D(q["commission"]) + cost == D(q["fee"]),
                        "PAPER_COST_DIVERGED")
            require(type(q["quantity"]) is int and q["quantity"] > 0 and D(q["fee"]) >= 0
                    and ((signed > 0) == (q["direction"] == "LONG")) == opening
                    and q["direction"] in ("LONG", "SHORT")
                    and D(q["price"]) == D(q["reference_open"]) + shift,
                    "PAPER_FILL_MISMATCH")
            if opening:
                require(q["role"] == "SIGNAL_OPEN" and abs(signed) == (q["checked_size"] if four else q["minimum"])
                        and all(product(k) != p for k in positions), "PAPER_STACK_OR_BAD_SIZE")
                positions[c], opened[c] = signed, trading_day
            else:
                require(q["role"] in ("ROLL_CLOSE_OLD", "REVERSE_CLOSE") and positions.get(c) == -signed
                        and q["position_effect"] == ("CLOSE_TODAY" if opened[c] == trading_day else "CLOSE"),
                        "PAPER_CLOSE_NOT_FLAT")
                del positions[c], opened[c]
        settled_at = datetime.fromisoformat(d["at"])
        require(settled_at.utcoffset() is not None and (cursor is None or cursor <= settled_at),
                "PAPER_SETTLEMENT_REVERSED")
        cursor = settled_at
        account = d["after"]
        checked, margin = set(), D(0)
        require(set(d["marks"]) == set(products), "PAPER_SCOPE_MISMATCH")
        for p in products:
            original = d["marks"][p]
            marks = deepcopy(original)
            multiplier = GUIDED_PRODUCTS[p].multiplier
            price, rate, quantity = account["prices"][p]
            require(D(price) > 0 and 0 < D(rate) <= 1, "PAPER_MARGIN_INPUT")
            for m in marks:
                c = m["contract"]
                require(product(c) == p and c not in checked and positions.get(c, 0) == m["quantity"],
                        "PAPER_MARK_MISMATCH")
                checked.add(c)
                if c in positions:
                    require(D(m["settlement"]) == D(price), "PAPER_SETTLEMENT_PRICE_MISMATCH")
            pnl = settlement_attribution(marks, fills, prior, multiplier=multiplier)
            require(marks == original and pnl == D(d["changes"][p]), "PAPER_ATTRIBUTION_MISMATCH")
            equity += pnl
            held = sum(positions.get(m["contract"], 0) for m in marks)
            amount = money(abs(held) * D(price) * multiplier * D(rate))
            require(held == int(quantity) and amount == D(account["per_margin"][p]), "PAPER_MARGIN_MISMATCH")
            margin += amount
        require((set(prior) | {q["contract"] for q in fills}) <= checked, "PAPER_UNMARKED")
        require(positions == account["positions"] and equity == D(account["equity"])
                and margin == D(account["margin"]) and equity - margin == D(account["cash"]) >= 0,
                "PAPER_ACCOUNT_DIVERGED")
    require(entries, "PAPER_EMPTY")
    return dict(days=len(entries), fills=len(ids), last_day=previous, positions=positions,
                equity=str(money(equity)), margin=str(money(margin)), available=str(money(equity-margin)))


def replay(label):
    uid = BASELINES[label][0]
    result = load(label)
    checksum = digest(result)
    identity = dict(mode=MODE, run_id=uid, result=checksum, capital=str(CAPITAL), label=label)
    entries = events_from(result)
    expected = rebuild(entries, int(label[1]))
    path = DEST / "journals" / f"{label}-{uid}.sqlite"
    with journal(path) as db:
        if not db.execute("SELECT 1 FROM events LIMIT 1").fetchone():
            append(db, identity, entries[:363])
    with journal(path) as db:
        tip = append(db, identity, entries)
    with journal(path) as db:
        require(tip == append(db, identity, entries), "PAPER_DUPLICATE_DIVERGED")
        read, restored = inspect(db, identity)
    require(restored == tip and rebuild(read, int(label[1])) == expected, "PAPER_RESTART_DIVERGED")
    return dict(**identity, **expected, restart_verified=True, ledger_sha256=tip)


def publish(path, report, conflict):
    """Expose a complete derived report only once, even after a crash or concurrent retry."""
    safe_result_root(path.parent)
    raw = (canonical(report) + "\n").encode()
    if not path.exists():
        with NamedTemporaryFile(dir=path.parent) as temp:
            temp.write(raw)
            temp.flush()
            os.fsync(temp.fileno())
            try:
                os.link(temp.name, path)
            except FileExistsError:
                pass
    require(read_result_file(path) == raw, conflict)


def main():
    with localcontext(MONEY_CONTEXT):
        safe_result_root(DEST)
        summary = dict(version=VERSION, mode=MODE, natural_days=0, account_enabled=False,
                       accounts=[replay(k) for k in RUNS])
        publish(DEST / "summary.json", summary, "PAPER_SUMMARY_DIVERGED")
        return summary


if __name__ == "__main__":
    try:
        for account in main()["accounts"]:
            print(*(account[k] for k in ("label", "days", "fills", "equity", "restart_verified")))
    except Exception as error:
        print("PAPER_REPLAY_UNVERIFIED", type(error).__name__, file=sys.stderr)
        sys.exit(1)
