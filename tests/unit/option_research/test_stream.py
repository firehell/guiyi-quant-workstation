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


def test_collector_reconnects_without_inheriting_quotes(tmp_path, monkeypatch):
    from scripts import option_forward, option_stream

    folder = tmp_path / "订阅/ag"
    monkeypatch.setattr(option_stream, "ROOT", tmp_path)
    monkeypatch.setattr(option_stream, "DIR", folder.parent)
    monkeypatch.setattr(option_forward, "ROOT", tmp_path)
    now = [AT]
    monkeypatch.setattr(
        option_stream, "datetime", SimpleNamespace(now=lambda _: now[0])
    )
    monkeypatch.setattr(
        option_stream,
        "time",
        SimpleNamespace(monotonic=lambda: now[0].timestamp(), sleep=lambda _: None),
    )
    req = dict(
        SCOPE, lock=option_forward.LOCK, until=(AT + timedelta(seconds=10)).isoformat()
    )
    option_forward.save(folder / "request.json", req)
    events = iter([MSG, ConnectionError(), None])
    closed = []

    class Socket:
        def __init__(self):
            self._client = self
            self.ack = False

        def subscribe(self, expected):
            self.ack = True

        def close(self):
            closed.append(True)

        def recv(self, timeout):
            if self.ack:
                self.ack = False
                return json.dumps(
                    dict(action="subscribe_reply", subscribed=["tick_" + C])
                )
            now[0] += timedelta(seconds=1)
            e = next(events, None)
            if isinstance(e, Exception):
                raise e
            if e is None:
                raise TimeoutError()
            return json.dumps(e)

    monkeypatch.setattr(option_stream, "provider", lambda: None)
    monkeypatch.setattr(option_stream, "create_minute_client", lambda _: Socket())
    option_stream.run("ag")
    r = option_stream.read(folder / "status.json")
    assert r["status"] == "ENDED" and r["quotes"] == {} and len(closed) == 2
    assert sorted(len(p.read_text().splitlines()) for p in folder.glob("*.jsonl")) == [
        1,
        2,
    ]
