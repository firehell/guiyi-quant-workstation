from datetime import datetime, timedelta
from decimal import Decimal as D
from types import SimpleNamespace

import pytest
from lxj_stop_paths import path_metrics
from lxj_stop_report import LABELS, describe, metrics, route, samples, order


def scenario(side=1, **changes):
    start = datetime(2025, 1, 3, 11, 27)

    def price(delta):
        return D(100 + side * delta)

    def bar(n, best, worst, end):
        t = start + timedelta(minutes=n + (120 if n > 3 else 0))
        return SimpleNamespace(
            open=D(100),
            end=t,
            high=max(price(best), price(worst)),
            low=min(price(best), price(worst)),
            close=price(end),
        )

    bars = [bar(i, 2, -1, 1) for i in range(1, 6)] + [bar(6, 6, -2, 2)]
    path = path_metrics(bars, side, price(2), price(6), D(2))
    v = dict(
        方向="多" if side == 1 else "空",
        入场价=price(2),
        信号价=price(2),
        初始止损=price(0),
        第一目标=price(6),
        最小变动=1,
        平仓参考价=100,
        首次碰止损分钟末="2025-01-03T11:25",
        止损决策线末="2025-01-03T11:26",
        终结时刻=start.isoformat(),
        净额="-5",
        策略="1",
        开仓前已触止损=0,
        开仓前已触目标=0,
        首笔参考开盘=price(1),
        最高=103,
        最低=97,
        持有分钟=2,
    )
    return describe(v | path | changes)


@pytest.mark.parametrize("side", [1, -1])
def test_execution_minute_is_one_with_break_and_future_touch(side):
    r = scenario(side)
    assert r["时刻5"] == "2025-01-03T13:32:00"
    assert r["5相对平仓开盘跳"] == 1 and r["场末相对入场跳"] == 0
    assert metrics(r, 15) is None and r["收盘60"] == ""
    before = dict(zip(LABELS, metrics(r, 5)[1:], strict=True))
    end = dict(zip(LABELS, metrics(r, "场末")[1:], strict=True))
    assert before["曾触入场"] and not before["曾收复入场"]
    assert not before["曾触目标"] and not before["曾逆行一R"]
    assert end["曾触目标"] and end["期末收复入场"] and not end["期末达到目标"]
    assert end["目标逆行同分钟"] and not end["先到目标"] and end["先触入场"]
    assert list(samples(r)) == ["全部止损", "净亏损", "可判别"]
    assert len(list(samples(r | {"剩余分钟": 60}))) == 6


@pytest.mark.parametrize(
    "change",
    [
        dict(开仓前已触目标=1),
        dict(开仓前已触止损=1),
        dict(最高=106),
        dict(首笔参考开盘=100),
        dict(净额=0),
    ],
)
def test_diagnostic_exclusions_do_not_remove_stops(change):
    r = scenario(**change)
    assert not r["可判别"] and "全部止损" in samples(r)


def test_clock_and_join_checks_reject_bad_inputs():
    with pytest.raises(ValueError, match="PRICE_CLOCK"):
        scenario(平仓参考价=99)
    with pytest.raises(ValueError, match="HORIZON"):
        scenario(收盘15=99)
    with pytest.raises(ValueError, match="HIT_CLOCK"):
        scenario(触入场=7)


def test_unresolved_sequences():
    assert order(None, None) == "未触及"
    assert order(2, 2) == "同分钟"
    assert order(None, 2) == "逆向先到"
    assert order(3, 4) == "顺向先到"
    assert route(1, 4, 2) == "先逆行一R后到目标"
    assert route(1, 4, 4) == "目标与逆行一R同分钟"
    assert route(1, 4, None) == "目标先于额外逆行一R"
    assert route(None, None, 3) == "未触入场与目标"
