from decimal import Decimal as D
from types import SimpleNamespace

import pytest
from lxj_loss_context import regime, first_touch
from lxj_loss_report import loss_bucket, paired, stats
from lxj_loss_fills import bridge, reward


def test_environment_requires_context_and_side():
    trend = list(map(D, range(31)))
    assert regime(trend[:30], 1) == ("开场不足31根", None)
    assert regime(trend, 1) == ("顺势", 1)
    assert regime(trend, -1) == ("逆势", 1)
    assert regime([D(8)] * 31, 1) == ("震荡", 0)
    assert regime([D(10), D(9)] * 15 + [D(10)], 1) == ("震荡", 0)


def test_dont_guess_intraminute_order():
    a = SimpleNamespace(low=98, high=103)
    b = SimpleNamespace(low=99, high=105)
    assert first_touch([a, b], 1, 98, 104) == "先到止损"
    assert first_touch([b, a], -1, 104, 98) == "先到止损"
    assert first_touch([a, b], -1, 104, 98) == "先到目标"
    assert first_touch([b], 1, 99, 104) == "同分钟双触"
    assert first_touch([b], 1, 98, 106) == "均未到"


def test_cost_order_and_break_even():
    assert loss_bucket(-1, -2, -3) == "参考价差已亏"
    assert loss_bucket(0, -2, -3) == "扣滑点转亏"
    assert loss_bucket(1, 0, -2) == "扣手续费转亏"
    assert loss_bucket(3, 2, 0) == "盈利或持平"
    assert stats([])["胜率"] is None
    assert stats([])["净额"] == 0


@pytest.mark.parametrize("side", [-1, 1])
def test_all_legs_and_exact_slippage(side):
    legs = []
    for role, opening, q, offset in [
        ("SIGNAL_OPEN", 1, 10, 0),
        ("FIRST", -1, 4, 4),
        ("ADD_1", 1, 1, 5),
        ("COST_STOP", -1, 7, 1),
    ]:
        sign = side * opening
        base = 100 + side * offset
        legs.append(
            dict(
                signal_id="a",
                role=role,
                side="BUY" if sign > 0 else "SELL",
                quantity=q,
                reference_open=base,
                price=base + sign,
                fee="1.5",
            )
        )
    a = dict(
        branch="LEVEL",
        side=side,
        reference=100,
        stop=100 - side * 2,
        target=100 + side * 4,
    )
    v = bridge(legs, {"a": a}, D(5), D(1))
    assert v["参考开盘毛额"] == 90 and v["滑点折额"] == 110 and v["净额"] == -26
    assert v["入场后盈亏比"] == "不足2倍"
    assert reward(side, 100 - side * 2, a["stop"], a["target"]) == "已到止损外"
    assert reward(side, 100 + side * 4, a["stop"], a["target"]) == "已到目标外"
    with pytest.raises(ValueError, match="SLIPPAGE"):
        bridge(legs, {"a": a}, D(5), D(2))


def test_match_requires_price_for_management():
    left = {("A",): (10, 2), ("B",): (12, 10)}
    right = {("A",): (11, -1), ("C",): (10, 5)}
    assert paired(left, right, True)["匹配轮数"] == 0
    diff = paired(left, right, False)
    assert (
        diff["匹配净额差"] == -3
        and diff["未匹配净额差"] == -5
        and diff["总净额差"] == -8
    )
