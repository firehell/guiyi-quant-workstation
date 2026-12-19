"""Independent P1-10 reconciliation from an immutable Run and its market input."""

import argparse
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from decimal import Decimal as D
import gzip
import json
from pathlib import Path

from app.backtest_center.codec import digest
from app.backtest_center.native_products import GUIDED_PRODUCTS
from phase1_donchian_model import Bar, Channel


def require(ok, message):
    if not ok:
        raise ValueError(message)


def verify(run_file, input_file, bundle, *, trend_actions=None):
    data = run_file.read_bytes()
    run = json.loads(gzip.decompress(data) if run_file.suffix == ".gz" else data)
    source = json.loads(input_file.read_bytes())
    require(
        digest(source["payload"]) == source["sha256"] == run["input_manifest_sha256"],
        "input identity",
    )
    require(
        digest(run["result"]) == run["result_sha256"]
        and run_file.stem.split(".")[0] == run["run_id"],
        "result identity",
    )
    payload, result = source["payload"], run["result"]
    require("diagnostic" not in result, "incomplete native run")
    report, snapshot = result["report"], run["snapshot"]
    periods = snapshot["params"]
    eligible = {}
    prefixes = 0
    for part in payload["segments"]:
        code = part["contract"]
        if "signal_bars" in part:
            bars = [
                (datetime.fromisoformat(end), *map(D, (hi, lo, cl)))
                for end, _, hi, lo, cl in part["signal_bars"]
            ]
        else:
            bars = [
                (
                    datetime.fromisoformat(p["bar"]["bar_end"]),
                    *[D(p["bar"][k]) for k in ("high", "low", "close")],
                )
                for p in part["publications"]
            ]
        if "signal_bars" in part:
            known = [end + timedelta(seconds=2) for end, *_ in bars]
        else:
            known = [
                datetime.fromisoformat(p["available_at"]) for p in part["publications"]
            ]
        model = Channel(*periods)
        raw = [
            Bar(end, available, hi, lo, close)
            for (end, hi, lo, close), available in zip(bars, known, strict=True)
        ]
        incremental = [model.push(b) for b in raw]
        for i in range(max(*periods, 20), len(bars)):
            end, _, _, close = bars[i]
            head = bars[i - periods[0] : i]
            tail = bars[i - periods[1] : i]
            trs = [
                max(hi - lo, abs(hi - bars[j - 1][3]), abs(lo - bars[j - 1][3]))
                for j, (_, hi, lo, _) in enumerate(bars[i - 19 : i + 1], start=i - 19)
            ]
            eligible[code, end] = (
                int(close > max(b[1] for b in head))
                - int(close < min(b[2] for b in head)),
                close < min(b[2] for b in tail),
                close > max(b[1] for b in tail),
                sum(trs) / 20,
            )
            inc = incremental[i]
            require(
                (inc.entry, inc.exit_long, inc.exit_short, inc.atr)
                == eligible[code, end],
                "batch vs incremental",
            )
            if i in (max(*periods, 20), len(bars) // 2, len(bars) - 1):
                restarted = Channel(*periods)
                for previous in raw[max(0, i - max(*periods, 20)) : i + 1]:
                    last = restarted.push(previous)
                require(last == inc, "bounded history restart")
            prefixes += 1
    attempts = {}
    orders = {}
    for a in report["attempts"]:
        require(a["signal_id"] not in attempts, "duplicate strategy decision")
        attempts[a["signal_id"]] = a
        require(
            datetime.fromisoformat(a["signal_available_at"])
            <= datetime.fromisoformat(a["intent_created_at"]),
            "intent callback before signal",
        )
        if snapshot.get("execution_policy_version") == "donchian_physical_next_minute_v2":
            for prev, retry in zip(a["orders"], a["orders"][1:]):
                require(prev["position_effect"] != "OPEN" and
                        datetime.fromisoformat(prev["candidate_bar_end"]) + timedelta(seconds=2)
                        <= datetime.fromisoformat(retry["ready_after"])
                        < datetime.fromisoformat(retry["candidate_open_at"]), "exit retry clearance")
        for child in a["orders"]:
            require(
                datetime.fromisoformat(a["intent_created_at"])
                <= datetime.fromisoformat(child["ready_after"])
                < datetime.fromisoformat(child["candidate_open_at"]),
                "strict intent and fill clearance",
            )
            if oid := child.get("native_order_id"):
                require(oid not in orders, "duplicate order")
                orders[oid] = child
    fills_by_day = defaultdict(list)
    filled_qty = Counter()
    ids = set()
    multiplier = GUIDED_PRODUCTS[payload["product"]].multiplier
    from phase1_donchian_physical import verify_physical

    verify_physical(run, payload, bundle, multiplier)
    for f in report["native_fills"]:
        tid, oid = f["native_trade_id"], f["native_order_id"]
        require(tid not in ids and oid in orders, "native fill/order identity")
        ids.add(tid)
        a, order = attempts[f["signal_id"]], orders[oid]
        ref, decision, opening, received = [
            datetime.fromisoformat(t)
            for t in (
                order["reference_known_at"],
                a["signal_available_at"],
                f["modeled_fill_at"],
                f["native_fill_at"],
            )
        ]
        require(
            ref < opening
            and decision < opening < received
            and order["candidate_bar_end"] == f["native_fill_at"],
            "fill timing",
        )
        if a["role"] != "ROLL_CLOSE_OLD":
            side, ex_long, ex_short, atr = eligible[
                f["contract"], datetime.fromisoformat(a["signal_bar_end"])
            ]
            opening = f["position_effect"] == "OPEN"
            if trend_actions is not None:
                expected = "BUILD" if opening else "CLEAR"
                require(trend_actions.get((f["contract"], a["signal_bar_end"])) == expected,
                        "reference Newow action")
                require(not opening or D(a["atr20"]) == atr, "reference Newow ATR")
            elif opening:
                require(
                    side == a["side"] and D(a["atr20"]) == atr,
                    "reference channel entry/ATR",
                )
            else:
                require(
                    ex_long if a["side"] == 1 else ex_short, "reference channel exit"
                )
        filled_qty[oid] += f["quantity"]
        require(
            D(order["modeled_price"]) == D(f["price"]) and D(f["fee"]) >= 0,
            "native price/fee",
        )
        require(
            abs(D(f["native_amounts"]["fee"]["repr"]) - D(f["fee"])) < D(".00001"),
            "native fee",
        )
        fills_by_day[f["trading_day"]].append(f)
    for oid, o in orders.items():
        require(
            filled_qty[oid] == o["filled"] <= o["quantity"]
            and o["filled"] <= D(o["minute_volume"]),
            "order capacity",
        )
    cash, peak, maxdd = D(1000000), D(1000000), D(0)
    inventory = Counter()
    settlements = report["native_settlements"]
    days = [s["trading_day"] for s in settlements]
    require(
        days
        == [r["trading_day"] for r in payload["rank1"]]
        == [e["trading_day"] for e in result["equity"]],
        "settlement calendar",
    )
    for s, e in zip(settlements, result["equity"], strict=True):
        require(cash == D(s["previous_equity"]), "previous settled equity")
        today = fills_by_day.pop(s["trading_day"], [])
        consumed = 0
        for mark in s["marks"]:
            code = mark["contract"]
            require(mark["previous_quantity"] == inventory[code], "opening position")
            price = D(mark["settlement"])
            pnl = (
                inventory[code] * (price - D(mark["previous_settlement"])) * multiplier
            )
            for f in today:
                if f["contract"] != code:
                    continue
                signed = f["quantity"] * (1 if f["side"] == "BUY" else -1)
                inventory[code] += signed
                pnl += (price - D(f["price"])) * signed * multiplier - D(f["fee"])
                consumed += 1
            require(
                mark["quantity"] == inventory[code] and pnl == D(mark["net"]),
                "contract settlement",
            )
            cash += pnl
        require(
            consumed == len(today) and cash == D(s["equity"]) == D(e["equity"]),
            "daily equity",
        )
        after = s["after"]
        require(
            abs(cash - D(after["native_equity"]["repr"])) < D(".00001")
            and abs(
                cash
                - D(after["native_cash"]["repr"])
                - D(after["native_margin"]["repr"])
            )
            < D(".00001"),
            "native settled equity and cash",
        )
        peak = max(peak, cash)
        maxdd = max(maxdd, 1 - cash / peak)
    require(not fills_by_day, "unsettled fills")
    # A single non-pyramiding entry is a flat-to-flat lifecycle. A partial exit retains its ID.
    terminal = {t["native_entry_id"] for t in result["trades"] if t["status"] == "OPEN"}
    closed = defaultdict(D)
    direction = Counter()
    for trade in result["trades"]:
        side = trade["direction"]
        if trade["status"] == "CLOSED":
            amount = D(trade["net_pnl"])
            if trade["native_entry_id"] not in terminal:
                closed[side, trade["native_entry_id"]] += amount
        else:
            require(trade["status"] == "OPEN", "unexpected trade status")
            amount = D(trade["unrealized_pnl"]) - D(trade["fees"])
        direction[side] += amount
    net = cash - D(1000000)
    require(
        abs(sum(direction.values()) - net) < D(".01"),
        "closed and marked direction attribution",
    )
    return dict(
        run_id=run["run_id"],
        days=len(days),
        fills=len(ids),
        prefixes=prefixes,
        fees_cny=str(sum((D(f["fee"]) for f in report["native_fills"]), D(0))),
        net_cny=str(net),
        max_dd=str(maxdd),
        closed_long=sum(side == "LONG" for side, _ in closed),
        closed_short=sum(side == "SHORT" for side, _ in closed),
        net_long_cny=str(direction["LONG"]),
        net_short_cny=str(direction["SHORT"]),
        closed_expectancy_cny=str(sum(closed.values()) / len(closed)) if closed else "",
        terminal_open_entries=len(terminal),
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    parser.add_argument("input", type=Path)
    parser.add_argument("bundle", type=Path)
    args = parser.parse_args()
    print(json.dumps(verify(args.run, args.input, args.bundle)))
