from decimal import Decimal as D
from datetime import date, timedelta
import pytest
from lxj_annual_calendar import DAYS, verify, window
from lxj_annual_report import (
    YEARS,
    SCENARIOS,
    PERIODS,
    annual_effects,
    intersection,
    compare,
    details,
    render,
)


def test_fixed_years():
    assert list(DAYS.values()) == [241, 243, 242] and sum(DAYS.values()) == 726
    assert window(2024)[0] == "2023-12-03" and window(2026)[1] == "2026-12-02"
    for a, b in zip(YEARS, YEARS[1:]):
        assert date.fromisoformat(window(a)[1]) + timedelta(
            days=1
        ) == date.fromisoformat(window(b)[0])
    with pytest.raises(ValueError, match="ANNUAL_CALENDAR"):
        verify(
            dict(
                product="au",
                since="2023-12-03",
                through="2024-12-02",
                rank1=[],
                sessions={},
            ),
            "au",
            2024,
        )


def sample():
    panels = {}
    for y in YEARS:
        a, c = {}, {}
        for p in ["au", "ag", "sc"]:
            for f in PERIODS:
                for t, m in SCENARIOS:
                    key = p, 1, t, m, f
                    if (y == 2024 and p == "ag" and f == "30m") or (
                        p == "sc" and t == 2 and y == 2025
                    ):
                        a[key] = dict(状态="SESSION_CLOSE_UNFILLED")
                        continue
                    v = D(y - 2025) * 100 if p == "au" else D(0)
                    a[key] = dict(
                        状态="完整" if v else "无成交",
                        计划数=1,
                        净额=v,
                        日结回撤百分比=D("0.1") if v < 0 else D(0),
                        账户ID=str(key),
                    )
                    c[key] = (
                        [
                            dict(
                                净额=v,
                                手续费=D(1),
                                首次减仓=0,
                                首次减仓价差为正=0,
                                二次减仓=0,
                                首次加仓=0,
                                二次加仓=0,
                                成本退出=0,
                            )
                        ]
                        if v
                        else []
                    )
        panels[y] = a, c, []
    return panels


def test_matched_years_and_scenarios():
    ps = sample()
    assert intersection(ps, YEARS, SCENARIOS, PERIODS) == [("au", 1)]
    assert intersection(ps, YEARS, [(1, "managed")], PERIODS) == [("au", 1), ("sc", 1)]
    assert len(intersection(ps, [2026], SCENARIOS, PERIODS)) == 3
    assert len(intersection(ps, YEARS, [(1, "managed")], ["1m"])) == 3


def test_annual_cash_flows_are_pooled_without_compounding():
    ps = sample()
    summary, products = compare(ps)
    assert len(summary) == 3000 and len(products) == 123000
    total = next(
        r
        for r in summary
        if r["年度"] == "三年合计"
        and r["样本"] == "三年五周期"
        and r["策略"] == 0
        and r["每边跳数"] == 1
    )
    assert total["配对数"] == 2 and total["净额"] == 0 and total["利润因子"] == 1
    assert total["最差账户回撤百分比"] == D("0.1")
    assert total["轮数"] == 2 and total["盈利年度"] == 1
    audit, inputs, trades = details(ps)
    assert len(trades) == 40
    assert "__DATA__" not in render(summary, products, audit, inputs, [])


def test_effects_match_common_pairs_and_keep_unmatched_cash_flows():
    ps = sample()
    for year, (_, cycles, _) in ps.items():
        for (p, k, t, m, f), entries in cycles.items():
            for e in entries:
                e.update(
                    合约=p,
                    初始信号=str(year),
                    方向="多",
                    入场时刻=str(year),
                    起始手数=1,
                    入场价=D(99 + t),
                )
                if t == 2:
                    e["净额"] -= D(10)
                    if year == 2024:
                        e["起始手数"] = 2
    rows = annual_effects(ps)
    assert len(rows) == 80
    selected = [r for r in rows if r["对照"] == "分批 1→2 跳" and r["周期"] == "5m"]
    total = selected[-1]
    assert total["共同账户数"] == 1
    assert total["匹配轮数"] == total["前组未匹配轮数"] == total["后组未匹配轮数"] == 1
    assert total["匹配净额差"] == total["未匹配净额差"] == D(-10)
    assert total["总净额差"] == sum(r["总净额差"] for r in selected[:-1]) == D(-20)
