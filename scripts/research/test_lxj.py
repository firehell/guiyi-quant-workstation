from datetime import date, datetime, timedelta
from decimal import Decimal as D
from types import SimpleNamespace as NS
import pickle
import pytest
from lxj_model import Model, Plan, pivots, admissible, exit_reason, turns, group
from app.backtest_center.plus_inputs import Minute, Session
from app.backtest_center.native_signal_bars import next_intraday_open
from app.backtest_center.native_plus import AVAILABILITY


def row(o=95, h=100, low=91, c=95, vol=100):
    return NS(open=D(o), high=D(h), low=D(low), close=D(c), volume=vol)


def ready():
    f = Model(10)
    f.night = None
    f.daily.extend([(D(120), D(80), D(100))] * 15)
    f.closes.extend([D(95)] * 200)
    f.last = D(95)
    f.reset(
        NS(session=NS(day=date(2025, 1, 1), start=datetime(2025, 1, 1, 9)), open=D(95)),
        D(1),
    )
    f.levels.discard(D(100))
    f.rows = [row() for _ in range(15)] + [row(vol=50) for _ in range(5)]
    f.ranges.extend([D(4)] * 14)
    f.vol.extend([100] * 15 + [50] * 5)
    f.hi, f.lo = D(100), D(91)
    f.vwap = D(94)
    f.use_pivot = False
    f.sums = {n: D(95 * n) for n in f.sums}
    return f


def fire(f, m=None, v=94, ma=95):
    return f.signals(m or row(98, 102, 98, 101, 190), D(v), D(95), D(95), D(ma))


def test_key_and_nearest_obstacle_and_no_volume():
    f = ready()
    f.levels.add(D(100))
    assert 1 not in fire(f, row(98, 102, 98, 101, 90))
    plan = fire(f)[1]
    assert plan == Plan(1, D(98), D(120), "LEVEL", D(101))
    f.levels.add(D(105))
    assert 1 not in fire(f)
    assert admissible(1, D(101), D(98), D(107))
    assert not admissible(-1, D(101), D(104), D(96))


def test_box_triangle_and_current_extreme():
    f = ready()
    f.highs = [(5, D(100)), (13, D(100))]
    f.lows = [(2, D(91)), (8, D(93)), (16, D(95))]
    assert set(fire(f)) == {2, 3, 7}
    f.lows.reverse()
    f.atrday = D(9)
    assert set(fire(f)) == {2}
    f.vol.extend([100] * 20)
    f.rows[-5:] = [row() for _ in range(5)]
    assert 2 not in fire(f)


def test_short_and_no_future_pivot():
    f = ready()
    f.levels.add(D(91))
    f.levels.add(D(70))
    assert fire(f, row(93, 94, 89, 90, 200))[1].side == -1
    assert turns([row(h=i) for i in [100, 101, 103, 102, 102]])[0]
    assert not turns([row(h=i) for i in [100, 101, 103, 102, 104]])[0]


def test_vwap_excursion_then_revisit_and_trap():
    f = ready()
    f.hi = D(120)
    f.last = D(101)
    fire(f, row(101, 102, 95, 96, 60), v=95)
    f.last = D(95)
    f.vwap = D(95)
    f.gap = 1
    f.op = D(104)
    fire(f, row(98, 99, 94, 94, 70), v=95)
    f.last = D(94)
    plans = fire(f, row(94, 96, 94, 96, 200), v=95)
    assert plans[4].branch == "VWAP" and plans[8].branch == "TRAP"
    assert not f.traps and not f.excursion


def test_ma_cross_then_retest_and_exit():
    f = ready()
    f.sums[10] = D(960)
    f.hi = D(120)
    plan = fire(f, row(95, 96, 94, 96, 180))[5]
    assert plan.branch == "MA_BREAK"
    f.last = D(96)
    assert fire(f, row(95, 98, 95, 97, 180))[5].branch == "MA_RETEST"
    assert exit_reason(plan, row(95, 97, 95, 95), D(96)) == "MA_EXIT"
    assert exit_reason(plan, row(95, 121, 90, 100), D(95)) == "STOP"
    assert exit_reason(plan, row(95, 121, 95, 100), D(95)) == "TARGET"


def test_abc():
    f = ready()
    f.rows = [
        row(90, 95, 89, 94, 200),
        row(94, 115, 92, 112, 240),
        row(102, 103, 99, 100, 60),
        row(100, 101, 99, 100, 50),
    ]
    f.hi = D(115)
    f.last = D(100)
    assert fire(f, row(100, 103, 99, 102, 200), v=99, ma=99)[6].stop == 98
    f.rows[-1].volume = 500
    assert 6 not in fire(f, row(100, 103, 99, 102, 200), v=99, ma=99)


def test_pivot_print_conflict_and_verified_retest():
    r, low = pivots(D(102), D(100), D(101))
    assert r[3] == 104 and r[5] == D("103.02") and low[3] == 98 and low[5] == D("98.98")
    f = ready()
    r, low = pivots(D(104), D(100), D(103))
    f.pivot = (r, low)
    f.use_pivot = True
    f.last = D(98)
    m = row(98, 100, 98, 99, 200)
    assert 9 not in fire(f, m)
    f.rows.extend([row()] * 3)
    assert fire(f, m)[9].target == r[2]
    f.last = D(109)
    assert 9 not in fire(f, row(109, 111, 109, 110, 200))
    assert f.stats["pivot_bad_target"] == 1


def test_next_execution_and_night():
    d = datetime(2025, 12, 5, 21, 1)
    w = Session(date(2025, 12, 8), d - timedelta(minutes=1), d + timedelta(minutes=5))
    assert group(NS(session=w)) == (w.day, True)
    assert next_intraday_open(d + AVAILABILITY, w.end) == d + timedelta(minutes=1)
    assert (
        next_intraday_open(w.end - timedelta(minutes=1) + AVAILABILITY, w.end) is None
    )


def test_restart_and_completed_warmup():
    f = Model(10)
    f.night = None

    def feed(model, i):
        at = datetime(2025, 1, 1, 9) + timedelta(days=i // 25)
        session = Session(at.date(), at, at + timedelta(minutes=25))
        price = D(100 + i % 7)
        m = Minute(
            at + timedelta(minutes=i % 25 + 1),
            session,
            price,
            price + 2,
            price - 2,
            price,
            100,
            price * 1000,
            None,
        )
        return model.step(m, i % 5 == 4, D(1), i >= 375)

    with pytest.raises(ValueError):
        feed(Model(10), 375)
    for i in range(389):
        feed(f, i)
    resumed = pickle.loads(pickle.dumps(f))
    for i in range(389, 450):
        assert feed(f, i) == feed(resumed, i)
    assert f.stats == resumed.stats


def test_incomplete_accounts_are_never_cash_controls():
    from lxj_report import summary, require

    rows = [dict(状态="中断", 净盈亏=D("12345")), dict(状态="缺报单依据")]
    z = summary(rows)
    assert z["完成含无成交"] == 0 and z["中断"] == 1 and z["规则缺失"] == 1
    assert z["胜率百分比"] is None and z["单笔净额"] is None
    assert z["独立净额合计"] == 0
    with pytest.raises(ValueError):
        require(False, "TRUNCATED")
