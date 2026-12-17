from zoneinfo import ZoneInfo
from dataclasses import replace
from datetime import datetime, timedelta
from decimal import Decimal as D
import pickle
import pytest
from app.backtest_center.plus_inputs import Minute, Session
from app.backtest_center.native_signal_bars import intraday_endpoints
from lxj_five import Five, aggregate, bars, exposure, MINUTE


def sample(start, n=5):
    start = start.replace(tzinfo=ZoneInfo("Asia/Shanghai"))
    w = Session(start.date(), start, start + n * MINUTE)
    return [
        Minute(
            start + (i + 1) * MINUTE,
            w,
            D(100 + i),
            D(102 + i),
            D(99 + i),
            D(101 + i),
            i + 1,
            D(1000 + i),
            200,
        )
        for i in range(n)
    ]


def test_no_early_or_cross_break_bar():
    rows = sample(datetime(2026, 1, 5, 9))
    end = rows[-1].end
    (result,) = list(bars(rows, {end}))
    assert (
        result.open,
        result.high,
        result.low,
        result.close,
        result.volume,
        result.turnover,
    ) == (100, 106, 99, 105, 15, 5010)
    with pytest.raises(ValueError):
        list(bars(rows[:-1], {end}))
    with pytest.raises(ValueError):
        list(bars(rows[1:], {end}))
    with pytest.raises(ValueError):
        aggregate(rows[:2] + rows[3:])
    with pytest.raises(ValueError):
        aggregate(rows[:2] + sample(datetime(2026, 1, 5, 9, 2), 3))


def test_entry_minute_precedes_first_exposed_bar():
    rows = sample(datetime(2026, 1, 5, 9))
    rows[0] = replace(rows[0], low=D(1), high=D(999))
    bar = aggregate(rows)
    lookup = {m.end: m for m in rows}
    # A 09:00 decision can fill at 09:01, reported at 09:02.
    after = exposure(bar, rows[1].end, lookup)
    assert (after.open, after.low, after.high, after.volume) == (101, 100, 106, 14)
    assert exposure(bar, rows[-1].end, lookup) == rows[-1]
    assert exposure(bar, rows[0].end, lookup) == bar
    with pytest.raises(ValueError):
        exposure(bar, bar.end + MINUTE, lookup)


def test_fixed_clock_and_swing():
    f = Five(10)
    f.seconds = {}
    rows = sample(datetime(2026, 1, 5, 9), 100)
    for i, bar in enumerate(
        bars(rows, intraday_endpoints((rows[0].session,), "5m")), 1
    ):
        f.step(bar, D(1), False)
        if i == 1:
            f.gap = 1
        if i == 2:
            assert not f.levels
        if i >= 3:
            assert f.levels == {D(99), D(116)}
        if i >= 2:
            assert f.gap == int(i < 6)
    assert len(f.rows) == 20
    assert f.sums[20] / 20 == D("152.5")
    assert f.vwap == sum(m.turnover for m in rows) / sum(m.volume for m in rows) / 10


def test_abc_cutoff(monkeypatch):
    from lxj_management import Context

    monkeypatch.setattr(Context, "abc", lambda *args: args[-1].append(True))
    calls = []
    f = Five(10)
    for i in (17, 18, 19, 89):
        f.rows = [None] * i
        f.abc(calls)
    assert calls == [True]


def test_restart_completed_five():
    f = Five(10)
    model = None
    for day in range(18):
        rows = sample(datetime(2026, 1, 5, 9) + timedelta(days=day), 100)
        for i, bar in enumerate(
            bars(rows, intraday_endpoints((rows[0].session,), "5m"))
        ):
            if day == 15 and i == 4:
                model = pickle.loads(pickle.dumps(f))
            result = f.step(bar, D(1), day >= 15)
            if model is not None:
                assert result == model.step(bar, D(1), True)
    assert f.stats == model.stats and f.seconds == model.seconds


def test_comparison_requires_both_periods():
    from lxj_five_report import full

    rows = {
        ("ag", 7, 1, "managed", "5m"): {"净额": D(0)},
        ("ag", 7, 1, "managed", "1m"): {"状态": "SESSION_CLOSE_UNFILLED"},
    }
    assert not full(rows, "ag", 7, 1, "managed")
    rows["ag", 7, 1, "managed", "1m"] = {"净额": D(-1)}
    assert full(rows, "ag", 7, 1, "managed")


def test_elapsed_clock_excludes_breaks():
    start = datetime(2026, 1, 5, 9)
    first = sample(start, 75)
    second = sample(start + timedelta(minutes=90), 15)
    f = Five(10)
    times = intraday_endpoints((first[0].session, second[0].session), "5m")
    for bar in bars(first + second, times):
        f.step(bar, D(1), False)
    assert len(f.rows) == 18 and len(f.fives) == 18
    assert f.rows[15].open == second[0].open
    assert f.rows[15].volume == sum(x.volume for x in second[:5])
