"""Time-bound tests for the unchanged LXJ rules on slower decision clocks."""

from datetime import datetime, timedelta
from decimal import Decimal as D
from dataclasses import replace
import pickle
import pytest
from app.backtest_center.native_signal_bars import intraday_endpoints
from lxj_five import Five, MINUTE
from lxj_period import candles, exposure, Period, warmup
from test_lxj_five import sample

START = datetime(2026, 1, 5, 9)


def stream(rows, width):
    sessions = tuple(dict.fromkeys(m.session for m in rows))
    return candles(
        rows,
        intraday_endpoints(sessions, "5m"),
        intraday_endpoints(sessions, f"{width}m"),
        width,
    )


@pytest.mark.parametrize(
    ("width", "expected"),
    [
        (15, [15, 30, 45, 60, 75, 90, 105, 120, 135]),
        (30, [30, 60, 75, 105, 135]),
        (60, [60, 75, 135]),
    ],
)
def test_legal_tail_excludes_rest(width, expected):
    rows = sample(START, 75) + sample(START + 90 * MINUTE, 60)
    model = Period(10)
    seen = []
    for bar, block in stream(rows, width):
        model.step(bar, block, D(1), False)
        seen.append(model.elapsed)
        if model.elapsed == 75:
            assert bar.open == rows[60].open and bar.close == rows[74].close
            assert (
                exposure(bar, rows[61].end, {m.end: m for m in rows}, width).open
                == rows[61].open
            )
    assert seen == expected
    assert model.qty == sum(r.volume for r in rows)
    assert model.value == sum(r.turnover for r in rows)
    for broken in [rows[5:], rows[:-1], rows[:30] + rows[35:]]:
        with pytest.raises(ValueError):
            list(stream(broken, width))


def test_open_range_and_confirmed_five_background():
    rows = sample(START, 75)
    rows[18] = replace(rows[18], high=D(900))
    m = Period(10)
    for bar, block in stream(rows, 15):
        m.step(bar, block, D(1), False)
        assert {D(99), D(116)} <= m.levels
        assert (D(900) in m.levels) == (m.elapsed >= 30)
        if m.elapsed == 15:
            m.gap = 1
        assert m.gap == int(m.elapsed <= 30)
    assert len(m.fives) == 15


def test_abc_clock(monkeypatch):
    from lxj_management import Context

    calls = []
    monkeypatch.setattr(Context, "abc", lambda self, *args: calls.append(self.elapsed))
    m = Period(10)
    for m.elapsed in (75, 90, 105):
        m.abc()
    assert calls == [75, 90]


def test_daily_warmup_and_prior_only():
    sessions = {}
    for i in range(42):
        d = START + timedelta(days=i)
        sessions[str(d.date())] = [
            (d.isoformat(), (d + 75 * MINUTE).isoformat()),
            ((d + 90 * MINUTE).isoformat(), (d + 150 * MINUTE).isoformat()),
            ((d + 270 * MINUTE).isoformat(), (d + 360 * MINUTE).isoformat()),
        ]
    dates = list(sessions)
    for width, count in [(15, 15), (30, 25), (60, 40)]:
        assert warmup(sessions, dates[40], width) == dates[40 - count]
    with pytest.raises(ValueError):
        warmup(sessions, dates[39], 60)


@pytest.mark.parametrize("width", [5, 15, 30, 60])
def test_restart_and_five_minute_parity(width):
    m = Period(10)
    previous = Five(10)
    resumed = None
    for i in range(43):
        rows = sample(START + timedelta(days=i), 300)
        for bar, block in stream(rows, width):
            live = i >= 40
            result = m.step(bar, block, D(1), live)
            if width == 5:
                assert previous.step(bar, D(1), live) == result
                assert previous.levels == m.levels
            if resumed is not None:
                assert resumed.step(bar, block, D(1), live) == result
            elif live:
                resumed = pickle.loads(pickle.dumps(m))
    assert m.seconds == resumed.seconds and m.stats == resumed.stats


def test_five_way_intersection_includes_flat_but_drops_interruption():
    from lxj_period_report import intersection, PERIODS

    scenarios = [(1, "managed", f) for f in PERIODS]
    complete = {("au", 1, *case): [] for case in scenarios}
    incomplete = {("au", 7, *case): [] for case in scenarios[:-1]}
    assert intersection(complete | incomplete, scenarios, ["au"]) == [("au", 1)]
    assert intersection(complete | incomplete, scenarios[:-1], ["au"]) == [
        ("au", 1),
        ("au", 7),
    ]


def test_summary_drops_only_the_failed_pair_and_separates_costs():
    from lxj_period_report import summarize, PERIODS, render

    cycles = {}
    audit = {}
    for f in PERIODS:
        for p, pnl in (("au", D(10)), ("sc", D(-3)), ("ag", D(5))):
            if f == "30m" and p == "ag":
                continue
            key = (p, 1, 1, "managed", f)
            cycles[key] = [
                dict(
                    净额=pnl,
                    交易日="2026-01-05",
                    手续费=D(1),
                    首次减仓=0,
                    首次减仓价差为正=0,
                    二次减仓=0,
                    首次加仓=0,
                    二次加仓=0,
                    成本退出=0,
                )
            ]
            audit[key] = dict(代码=p.upper(), 净额=pnl, 状态="完整", 计划数=2)
    overview, products, _ = summarize(audit, cycles)
    r = overview[0]
    assert r["配对数"] == 2 and r["净额"] == 7 and r["剔除黄金净额"] == -3
    assert r["手续费"] == 2 and r["盈利品种"] == 1
    assert next(x for x in overview if x["样本"] == "单周期")["净额"] == 12
    assert next(x for x in overview if x["样本"] == "二十组")["配对数"] == 0
    assert "日内高低突破" in render(overview, products, audit)
    assert "4 / 2" in render(overview, products, audit)


def test_ec_warmup_originals_fail_closed(tmp_path):
    import lxj_ec_warmup as bridge

    (tmp_path / "kx20260508.dat").write_text("{}")
    with pytest.raises(bridge.BacktestError, match="EC2608_WARMUP_UNVERIFIED"):
        bridge.daily_evidence(tmp_path)


def test_ec_proof_is_scoped_and_rejects_changes(monkeypatch, tmp_path):
    import lxj_ec_warmup as bridge
    from app.backtest_center.plus_inputs import Day

    ec = bridge.ec
    original = bridge.plus_inputs.confirmed_physical_close
    monkeypatch.setattr(bridge, "daily_evidence", lambda _: {})
    assert bridge.CONTRACT not in ec._BRIDGES
    day = Day(ec.FRIDAY, D("2795.6"), D("1863.7"), D("2365"), D("2329.7"), D("2373"))
    with pytest.raises(bridge.BacktestError, match="EC2608_WARMUP_UNVERIFIED"):
        with bridge.warmup_only(tmp_path):
            assert ec.project_day(bridge.CONTRACT, day).settlement == D(2365)
            with pytest.raises(ec.TransitionBlocked):
                ec.project_day(bridge.CONTRACT, replace(day, settlement=D(2366)))
            with pytest.raises(ec.TransitionBlocked):
                ec.project_day("EC2610", day)
            # No two verified minute blocks were observed. Cannot return successfully.
    assert bridge.CONTRACT not in ec._BRIDGES
    assert bridge.plus_inputs.confirmed_physical_close is original


def test_attribution_distinguishes_costs_from_changed_entry_size():
    from lxj_period_report import attribution, PERIODS, MODES

    cycles = {}
    for mode in MODES:
        for t in (1, 2):
            for f in PERIODS:
                cycles["au", 1, t, mode, f] = [
                    dict(
                        合约="AU2602",
                        初始信号=at,
                        方向="多",
                        入场时刻=at,
                        起始手数=q,
                        入场价=D(100 + t),
                        净额=pnl,
                    )
                    for at, q, pnl in (("a", 1, D(10 - t)), ("b", t, D(20 * t)))
                ]
    rows = attribution(cycles)
    assert len(rows) == 20
    assert rows[0]["匹配轮数"] == 1 and rows[0]["匹配净额差"] == -1
    assert rows[0]["未匹配净额差"] == 20 and rows[0]["总净额差"] == 19
    assert rows[2]["匹配轮数"] == 2 and rows[2]["总净额差"] == 0
