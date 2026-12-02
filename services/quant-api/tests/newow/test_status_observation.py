from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest
from app.market_data.aggregation import SessionWindow
from app.market_data.domain import CanonicalBar
from app.market_data.newow.status_observation import _cross


def bar(at, value, *, low=None, high=None):
    value = Decimal(value)
    return CanonicalBar(at, at.date(), value, Decimal(high) if high is not None else value,
                        Decimal(low) if low is not None else value, value, Decimal(1), None, None)


def sample(closes, phase, *, skip=None, previous_on_line=False):
    opened = datetime(2026, 10, 20, 1, tzinfo=UTC)
    windows = (SessionWindow(opened, opened + timedelta(hours=2)),)
    days = tuple(bar(opened - timedelta(days=i), 100) for i in range(10, 0, -1))
    # Previous typical price is 100; its close can be below or exactly on the fixed B.
    if not previous_on_line:
        days = (*days[:-1], bar(days[-1].bar_end, 99, low=99, high=102))
    minutes = tuple(bar(opened + timedelta(minutes=i + 1), p) for i, p in enumerate(closes) if i != skip)
    market = SimpleNamespace(previous_trading_day=lambda *_: days[-1].trading_day,
        query_physical_daily_quality_as_of=lambda **_: (days, ()), query=lambda _: SimpleNamespace(bars=minutes))
    return _cross(market, "ag", "AG2612", opened.date(), opened + timedelta(minutes=len(closes)),
                  windows, SimpleNamespace(start_trading_day=date(2026, 1, 1)), phase)


@pytest.mark.parametrize(("phase", "closes", "signal", "crossed"), [
    ("open", [100], "buy", True),               # below -> equal touches the line
    ("open", [103, 98], "wait", True),          # trigger stays on after the price returns below
    ("near_close", [100, 103], "buy", True),
    ("near_close", [103, 98], "wait", True),
    ("open", [98], "wait", False),
])
def test_confirmed_minute_prefix_and_provisional_daily_kernel(phase, closes, signal, crossed):
    result = sample(closes, phase)
    assert result["buyToday"] is crossed and result["previewDailySignal"] == signal
    assert Decimal(result["trendLine"]) == Decimal(100)
    assert result["price"] == str(closes[-1])


def test_prior_close_on_line_does_not_retrigger_and_holes_never_mean_false():
    result = sample([101], "open", previous_on_line=True)
    assert result["buyToday"] is False and result["previewDailySignal"] == "hold"
    gap = sample([99, 101, 98], "open", skip=1)
    assert gap["missingMinuteEnds"] == [datetime(2026, 10, 20, 1, 2, tzinfo=UTC)]
    assert gap["buyToday"] is None and gap["reason"] == "STATUS_MINUTE_COVERAGE_MISSING"


@pytest.mark.parametrize("mismatch", [None, "contract", "date", "gap", "source"])
def test_live_prefix_preserves_gaps_only_from_same_owner_snapshot(monkeypatch, mismatch):
    from contextlib import nullcontext
    from app.market_data.newow import status_live_prefix as live

    at = datetime(2026, 11, 27, 2, 5, tzinfo=UTC)
    ends = (at - timedelta(minutes=1), at)
    bars = tuple(bar(end, 100) for end in ends)
    snapshot = SimpleNamespace(source="none" if mismatch == "source" else "realtime",
        contract="JM2705" if mismatch == "contract" else "JM2701",
        trading_day=at.date() - timedelta(days=mismatch == "date"), bars=bars[:1] if mismatch == "gap" else bars)
    reader = SimpleNamespace(observation_snapshot=lambda *_: snapshot)
    monkeypatch.setattr(live, "open_market_read_service", lambda: nullcontext(reader))
    expected_bars = bars[:1] if mismatch == "gap" else bars
    assert live.read_status_live_prefix(symbol="jm", contract="JM2701", trading_day=at.date(),
                                        at=at, expected=ends) == (expected_bars if mismatch in (None, "gap") else None)
