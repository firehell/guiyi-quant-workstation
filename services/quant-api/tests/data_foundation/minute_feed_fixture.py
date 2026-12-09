"""A completed-minute source for isolated Market integration tests."""
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace


DAY = date(2026, 11, 26)
MINUTE = timedelta(minutes=1)
OPEN = datetime(2026, 11, 25, 13, 0, tzinfo=UTC)


def raw_minute(contract, end, day, *, price, volume=1, turnover=None):
    return {
        "action": "feed", "channel": f"bar_{contract}", "order_book_id": contract,
        "datetime": end, "trading_date": day.strftime("%Y%m%d"),
        "open": price, "high": price, "low": price, "close": price,
        "volume": volume, "total_turnover": turnover, "open_interest": 51,
    }


class MinuteTestClient:
    def __init__(self, *contracts):
        self.contracts = set(contracts)
        self._listening = False
        self._client = SimpleNamespace(market_source_generation="rqdata-minute:" + "a" * 32 + ":1")

    def subscribe(self, channels):
        assert set(channels) == {f"bar_{contract}" for contract in self.contracts}

    def unsubscribe(self, channels):
        assert set(channels) <= {f"bar_{contract}" for contract in self.contracts}

    def listen(self, *, handler):
        self.handler = handler
        self._listening = True
        return SimpleNamespace(is_alive=lambda: self._listening)

    def close(self):
        self._listening = False
