"""Bounded RQData option subscriptions, separate from the futures minute feed."""

from datetime import datetime, timedelta
from decimal import Decimal as D
import json
import re

from app.market_data.option_observation import check, local, book_status

PROFILE = "oeb10-rq-l1-v1"
SYMBOL = re.compile(r"(?:MA\d{4}[CP]|P\d{4}C|AG\d{4}P)[1-9]\d*")


def channels(symbols):
    check(0 < len(symbols) <= 32 and all(SYMBOL.fullmatch(s) for s in symbols), "SCOPE")
    return sorted({"tick_" + c for c in symbols})


def subscribe(client, symbols):
    # Pinned 3.5.6.1 hides subscribe_reply in listen(). Never treat its local
    # subscriptions list as a server acknowledgement. Each reconnect starts empty.
    expected = channels(symbols)
    client.subscribe(expected)
    reply = json.loads(client._client.recv(timeout=5))
    check(
        reply.get("action") == "subscribe_reply"
        and sorted(reply["subscribed"]) == expected,
        "SUBSCRIPTION",
    )
    return expected


def decode(event, scope, received, previous=None):
    symbol = event["order_book_id"]
    day = scope["day"]
    check(
        event["action"] == "feed"
        and event["channel"] == "tick_" + symbol
        and symbol in scope["symbols"]
        and SYMBOL.fullmatch(symbol),
        "STREAM_SCOPE",
    )
    check(str(event["trading_date"]) == day.replace("-", ""), "STREAM_DAY")
    raw = str(event["datetime"])
    check(raw.isdigit() and len(raw) == 17, "STREAM_CLOCK")
    at = datetime.strptime(raw, "%Y%m%d%H%M%S%f")
    check(
        local(scope["start"]) <= at <= local(received) < local(scope["end"]),
        "STREAM_CLOCK",
    )
    bid, ask, bv, av = [
        D(str(event[k][0])) for k in ("bid", "ask", "bid_vol", "ask_vol")
    ]
    low, high = (D(str(event[k])) for k in ("limit_down", "limit_up"))
    check(low.is_finite() and high.is_finite() and 0 < low < high, "STREAM_LIMITS")
    age = D(str((local(received) - at).total_seconds()))
    row = dict(
        day=day,
        symbol=symbol,
        exchange_at=at.isoformat(),
        received_at=received.isoformat(),
        delay_ms=str(age * 1000),
        low=str(low),
        high=str(high),
        bid=str(bid),
        ask=str(ask),
        bv=str(bv),
        av=str(av),
        status=book_status(bid, ask, bv, av, low, high, age),
    )
    if previous:
        check(
            (previous["symbol"], previous["day"]) == (symbol, day)
            and local(previous["exchange_at"]) <= at
            and local(previous["received_at"]) <= local(received),
            "STREAM_REGRESSION",
        )
        check((low, high) == (D(previous["low"]), D(previous["high"])), "STREAM_LIMITS")
        if previous["exchange_at"] == row["exchange_at"]:
            if any(previous[k] != row[k] for k in ("bid", "ask", "bv", "av")):
                row["status"] = "AMBIGUOUS_QUOTE"
            else:
                return previous
    return row


def health(state, now, day, symbols):
    if not state or state.get("profile") != PROFILE or state.get("day") != day:
        return "NO_STREAM"
    if not local(state["start"]) <= local(now) < local(state["end"]):
        return "OUT_OF_SESSION"
    if (
        not timedelta(0)
        <= local(now) - local(state["updated_at"])
        <= timedelta(seconds=10)
    ):
        return "STREAM_TIMEOUT"
    if state["status"] != "SUBSCRIBED":
        return state["status"]
    if not set(symbols) <= set(state["confirmed"]):
        return "SUBSCRIPTION_PENDING"
    return "SUBSCRIBED"
