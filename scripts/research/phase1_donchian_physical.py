"""Check native fills against pinned physical files, original fees, cash and capacity."""

from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from decimal import Decimal as D
from functools import lru_cache
from hashlib import file_digest, sha256
import json

import h5py
from app.backtest_center.execution_ticks import execution_tick
from app.backtest_center.plus_costs import reviewed_cost_path


def check(ok, msg):
    if not ok:
        raise ValueError(msg)


@lru_cache(maxsize=128)
def file_sha(path, mtime, byte_size):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def pinned(path, expected):
    stat = path.stat()
    check(
        file_sha(path, stat.st_mtime_ns, stat.st_size) == expected,
        "original bundle digest",
    )
    return path


@lru_cache(maxsize=8)
def physical(bundle, contract, minute_sha, daily_sha, cost_sha):
    path = pinned(bundle / "h5" / "future" / (contract + ".h5"), minute_sha)
    with h5py.File(path, "r") as file:
        data = file["data"][:]
        # Search the sorted native minute clock on demand. Avoid decoding the entire bundle to Decimal.
        times = data["datetime"].copy()
    with h5py.File(pinned(bundle / "futures.h5", daily_sha), "r") as file:
        days = {int(r["datetime"]) // 1000000: r for r in file[contract][:]}
    terms = reviewed_cost_path(contract)
    check(terms is not None, "dated terms")
    raw = terms.read_bytes()
    check(sha256(raw).hexdigest() == cost_sha, "fee/quantity file digest")
    rows = {
        r["trading_date"]: r
        for r in json.loads(raw)["rows"]
        if r["contract"] == contract
    }
    return times, data, days, rows


def minute_at(times, data, at):
    time = int(at.strftime("%Y%m%d%H%M%S"))
    idx = times.searchsorted(time)
    check(
        idx < len(times)
        and times[idx] == time
        and (idx + 1 == len(times) or times[idx + 1] != time),
        "unique physical minute",
    )
    return data[idx]


def fee_per_lot(r, scale, field, price, multiplier):
    rate = D(r[field]) * scale
    return rate * price * multiplier if r["commission_type"] == "by_money" else rate


def verify_physical(run, payload, bundle, multiplier):
    report = run["result"]["report"]
    snapshot = run["snapshot"]
    tapes = {
        item["contract"]: physical(
            bundle,
            item["contract"],
            item["files"][item["contract"] + ".h5"],
            item["files"]["futures.h5"],
            item["cost_file"],
        )
        for item in snapshot["inputs"]
    }
    stress = snapshot["stress"]
    check(type(stress) is int and 0 <= stress <= 3, "stress identity")
    slip, scale = ((1, D(1)), (2, D("1.5")), (3, D(2)), (2, D(1)))[stress]
    orders = {
        o["native_order_id"]: (a, o)
        for a in report["attempts"]
        for o in a["orders"]
        if "native_order_id" in o
    }
    used, opened = Counter(), Counter()
    lots = defaultdict(Counter)
    flat_at = None
    prev_equity = {
        s["trading_day"]: D(s["previous_equity"]) for s in report["native_settlements"]
    }
    for f in report["native_fills"]:
        code, day = f["contract"], f["trading_day"]
        datestr = int(day.replace("-", ""))
        t, data, days, terms = tapes[code]
        a, o = orders[f["native_order_id"]]
        at = datetime.fromisoformat(f["native_fill_at"])
        start = datetime.fromisoformat(f["modeled_fill_at"])
        check(at - start == timedelta(minutes=1), "modeled fill minute")
        bar = minute_at(t, data, at)
        previous = minute_at(
            t,
            data,
            datetime.fromisoformat(o["reference_known_at"]) - timedelta(seconds=2),
        )
        reference = D(str(previous["close"]))
        check(
            reference == D(o["order_reference_price"]), "pre-submit physical reference"
        )
        daily = days[datestr]
        rules = terms[day]
        tick = execution_tick(payload["product"], date.fromisoformat(day))
        buying = f["side"] == "BUY"
        opening = D(str(bar["open"]))
        price = opening + (slip * tick if buying else -slip * tick)
        low, high = D(str(bar["low"])), D(str(bar["high"]))
        lower, upper = D(str(daily["limit_down"])), D(str(daily["limit_up"]))
        check(
            (opening < upper if buying else opening > lower)
            and lower <= opening <= upper
            and low <= price <= high
            and lower <= price <= upper
            and not opening % tick
            and not price % tick
            and price == D(f["price"])
            and opening == D(f["reference_open"]),
            "physical price, tick or limits",
        )
        qty = f["quantity"]
        used[code, at] += qty
        check(
            used[code, at] <= int(bar["volume"])
            and int(bar["trading_date"]) in (0, datestr),
            "minute capacity/day",
        )
        effect = f["position_effect"]
        long = f["direction"] == "LONG"
        check(buying == (long == (effect == "OPEN")), "fill direction")
        if effect == "OPEN":
            if flat_at is not None:
                check(start > flat_at, "same-minute reversal")
            free = D(o["free_cash_before"])
            margin = D(rules["long_margin_ratio" if long else "short_margin_ratio"])
            reserve_price = reference + slip * tick

            def unit(p):
                return p * multiplier * margin + fee_per_lot(
                    rules, scale, "open_commission", p, multiplier
                )

            equity = prev_equity[day]
            lower_q, upper_q, daily_limit = a["dated_limits"]
            max_qty = min(
                int(equity * D(".005") / (2 * D(a["atr20"]) * multiplier)),
                int(free / unit(reserve_price)),
                upper_q,
                daily_limit - opened[code, day],
            )
            check(
                D(a["prior_equity"]) == equity
                and abs(D(a["reserve_per_lot"]) - unit(reserve_price)) < D(".00000001")
                and lower_q <= o["quantity"] == max_qty
                and free >= unit(price) * o["quantity"],
                "entry budget",
            )
            opened[code, day] += qty
            lots[code][day] += qty
            fee_field = "open_commission"
        else:
            close_today = effect == "CLOSE_TODAY"
            eligible = [d for d in sorted(lots[code]) if (d == day) == close_today]
            left = qty
            for opened_day in eligible:
                take = min(left, lots[code][opened_day])
                left -= take
                lots[code][opened_day] -= take
            check(left == 0, "unmatched closing lot or fee type")
            if not sum(lots[code].values()):
                flat_at = at
            fee_field = "close_commission_today" if close_today else "close_commission"
        fee = qty * fee_per_lot(rules, scale, fee_field, price, multiplier)
        check(abs(D(f["fee"]) - fee) <= D(".000000005"), "physical fee")
    for s in report["native_settlements"]:
        for m in s["marks"]:
            daily = tapes[m["contract"]][2][int(s["trading_day"].replace("-", ""))]
            check(
                D(str(daily["settlement"])) == D(m["settlement"])
                and D(str(daily["prev_settlement"])) == D(m["previous_settlement"]),
                "physical settlement marks",
            )
