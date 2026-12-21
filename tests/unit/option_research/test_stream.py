import json
from datetime import datetime, timedelta
from types import SimpleNamespace
import pytest
from app.market_data.option_observation import TZ
from app.market_data.option_stream import PROFILE, channels, decode, health, subscribe

C = "AG2701P10300"
DAY = "2026-12-21"
AT = datetime(2026, 12, 19, 0, 10, 0, 250000, tzinfo=TZ)
SCOPE = dict(
    start="2026-12-18T21:00:00+08:00",
    end="2026-12-19T02:30:00+08:00",
    day=DAY,
    symbols=[C],
    profile=PROFILE,
)
MSG = dict(
    action="feed",
    order_book_id=C,
    channel="tick_" + C,
    trading_date=20261221,
    datetime=20261219001000100,
    ask=[369.5],
    bid=[364],
    ask_vol=[2],
    bid_vol=[1],
    limit_down=0.5,
    limit_up=1000,
)


def test_clock_duplicate_and_stale():
    row = decode(MSG, SCOPE, AT)
    assert row["status"] == "OK" and row["delay_ms"] == "150.00"
    assert decode(MSG, SCOPE, AT, row) is row
    assert decode(dict(MSG, bid=[363]), SCOPE, AT, row)["status"] == "AMBIGUOUS_QUOTE"
    assert decode(MSG, SCOPE, AT + timedelta(seconds=60))["status"] == "STALE"
    assert decode(dict(MSG, bid_vol=[0]), SCOPE, AT)["status"] == "INVALID_BOOK"
    with pytest.raises(ValueError, match="REGRESSION"):
        decode(dict(MSG, datetime=20261219001000000), SCOPE, AT, row)


@pytest.mark.parametrize(
    "patch",
    [
        dict(trading_date=20261219),
        dict(channel="tick_AG2702P10300"),
        dict(datetime=20261219001000450),
        dict(limit_up=0),
    ],
)
def test_foreign_or_future(patch):
    with pytest.raises(ValueError):
        decode(dict(MSG, **patch), SCOPE, AT)


def test_ack_required():
    for bad in ["MA2701", "P2702P8500", "AG2701C10000", "AG2701P10300\n"]:
        with pytest.raises(ValueError):
            channels([bad])

    def ws(reply):
        return SimpleNamespace(
            subscribe=lambda _: None,
            _client=SimpleNamespace(
                recv=lambda timeout: json.dumps(
                    dict(action="subscribe_reply", subscribed=reply)
                )
            ),
        )

    assert subscribe(ws(["tick_" + C]), [C]) == ["tick_" + C]
    with pytest.raises(ValueError, match="SUBSCRIPTION"):
        subscribe(ws([]), [C])
    state = dict(SCOPE, updated_at=AT.isoformat(), confirmed=[C], status="SUBSCRIBED")
    assert health(state, AT, DAY, [C]) == "SUBSCRIBED"
    assert health(state, AT + timedelta(seconds=11), DAY, [C]) == "STREAM_TIMEOUT"
    assert health(state, AT, DAY, [C, "AG2701P10500"]) == "SUBSCRIPTION_PENDING"
