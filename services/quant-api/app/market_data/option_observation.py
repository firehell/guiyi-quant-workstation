"""RQData L1 observations for the isolated MA/P/AG forward study. Never Canonical."""

from datetime import date, datetime, timedelta
from decimal import Decimal as D
from hashlib import sha256
import re
from zoneinfo import ZoneInfo

import pandas as pd

TZ = ZoneInfo("Asia/Shanghai")
FIELDS = (
    "a1",
    "b1",
    "a1_v",
    "b1_v",
    "trading_date",
    "volume",
    "last",
    "limit_up",
    "limit_down",
)
PRODUCTS = {"ma": 10, "p": 10, "ag": 15}


def check(value, reason):
    if not value:
        raise ValueError("OPTION_" + reason)


def local(value):
    t = datetime.fromisoformat(value) if isinstance(value, str) else value
    check(t.utcoffset() in (None, timedelta(hours=8)), "CLOCK")
    return t.replace(tzinfo=None)


def itm(chain, product, underlying, expiry, day, cp, spot):
    """Verify the unique active strike ladder using listed physical contracts only."""
    check(product in PRODUCTS and cp in ("C", "P") and D(str(spot)) > 0, "SERIES")
    check(
        re.fullmatch(product.upper() + r"\d{4}", underlying)
        and date.fromisoformat(day) <= date.fromisoformat(expiry),
        "UNDERLYING",
    )
    ladder = {}
    for row in chain:
        if not row["listed_date"] <= day <= row["de_listed_date"]:
            continue
        strike = D(str(row["strike_price"]))
        check(
            row["underlying_order_book_id"].upper() == underlying
            and row["option_type"] == cp
            and row["maturity_date"] == expiry
            and row["underlying_symbol"].lower() == product
            and D(str(row["contract_multiplier"])) == PRODUCTS[product],
            "IDENTITY",
        )
        check(
            strike > 0
            and strike == int(strike)
            and strike not in ladder
            and row["order_book_id"] == f"{underlying}{cp}{int(strike)}",
            "STRIKE",
        )
        ladder[strike] = row["order_book_id"]
    check(ladder, "EMPTY_CHAIN")
    strikes = sorted(ladder)
    near = min(strikes, key=lambda k: (abs(k - D(str(spot))), ladder[k]))
    ix = strikes.index(near) + (-1 if cp == "C" else 1)
    check(0 <= ix < len(strikes), "MISSING_ITM")
    return ladder[strikes[ix]]


def prefix(frame, n):
    return sha256(
        pd.util.hash_pandas_object(frame.iloc[:n], index=False).values.tobytes()
    ).hexdigest()


def observe(q, symbol, day, spans, asof, previous=None):
    """Accept only a growing exchange-time prefix. Never fall back past a bad last quote."""
    at = local(asof)
    check(re.fullmatch(r"(?:MA|P|AG)\d{4}[CP][1-9]\d*", symbol), "SYMBOL")
    windows = [(local(a), local(b)) for a, b in spans]
    check(
        windows
        and str(windows[-1][1].date()) == day
        and all(a < b for a, b in windows)
        and all(a[1] <= b[0] for a, b in zip(windows, windows[1:])),
        "SESSION",
    )
    q = q.loc[:, ["order_book_id", "datetime", *FIELDS]].copy()
    check(
        len(q)
        and q.datetime.is_monotonic_increasing
        and q.datetime.dt.tz is None
        and set(q.order_book_id) == {symbol},
        "TAPE",
    )
    q.trading_date = q.trading_date.astype(str).str[:10]
    check(set(q.trading_date) == {day}, "DAY")
    q = q[q.datetime <= at].reset_index(drop=True)
    check(len(q), "EMPTY_PREFIX")
    if previous is not None:
        check(
            (previous["day"], previous["symbol"]) == (day, symbol)
            and local(previous["asof"]) <= at
            and previous["n"] <= len(q)
            and prefix(q, previous["n"]) == previous["sha"],
            "PREFIX_CHANGED",
        )
    check(
        q.limit_down.nunique() == q.limit_up.nunique() == 1
        and not q[["limit_down", "limit_up"]].isna().any().any()
        and q.limit_up.iloc[0] > q.limit_down.iloc[0] > 0,
        "LIMIT",
    )
    window = next(((a, b) for a, b in windows if a <= at < b), None)
    info = dict(
        day=day,
        symbol=symbol,
        n=len(q),
        sha=prefix(q, len(q)),
        asof=at.isoformat(),
        status="OUT_OF_SESSION",
    )
    if not window:
        return info
    if q.datetime.iloc[-1] < window[0]:
        return dict(info, status="NO_CURRENT_QUOTE")
    z = q.iloc[-1]
    age = D(str((at - z.datetime).total_seconds()))
    info.update(exchange_at=z.datetime.isoformat(), age=str(age))
    if len(q) > 1 and q.datetime.iloc[-2] == z.datetime and not q.iloc[-2].equals(z):
        return dict(info, status="AMBIGUOUS_QUOTE")
    bid, ask, bv, av, low, high = [
        D(str(z[k])) for k in ["b1", "a1", "b1_v", "a1_v", "limit_down", "limit_up"]
    ]
    status = book_status(bid, ask, bv, av, low, high, age)
    if status == "INVALID_BOOK":
        return dict(info, status=status)
    return dict(
        info,
        status=status,
        bid=str(bid),
        ask=str(ask),
        bv=int(bv),
        av=int(av),
        spread_ticks=str((ask - bid) * 2),
    )


def fetch_live(api, quota, symbol, day, spans, asof, previous=None):
    # Small observational sample, not a second signal source.
    check(quota() > 100 * 1024**2, "QUOTA")
    q = api.get_live_ticks(symbol, fields=list(FIELDS))
    check(q is not None and not q.empty, "NO_TICKS")
    return observe(q.reset_index(), symbol, day, spans, asof, previous)


def book_status(bid, ask, bv, av, low, high, age):
    if (
        not all(x.is_finite() and x > 0 for x in (bid, ask, bv, av, low, high))
        or not (low <= bid <= ask <= high)
        or bv != int(bv)
        or av != int(av)
        or bid % D(".5")
        or ask % D(".5")
    ):
        return "INVALID_BOOK"
    return "STALE" if age > 60 else "LIMIT" if bid == low or ask == high else "OK"
