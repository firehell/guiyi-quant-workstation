"""Stable directory keys. Formulas, policies and runtime belong to the domains."""

from dataclasses import dataclass
from types import MappingProxyType

RETIRED_STRATEGIES = frozenset({"bd_luyao", "bd_dual_tranche", "luyao_price_action", "luyao_mechanical", "subing_v5"})

VERSION = "0.1.18"
SUBING_PORTFOLIO = "subing_portfolio"


@dataclass(frozen=True, slots=True)
class Strategy:
    strategy_id: str
    domain: str
    name: str
    kind: str
    owner_key: str
    description: str
    dependencies: tuple[str, ...] = ()
    lifecycle: str = "ACTIVE"


CATALOG = MappingProxyType({
    item.strategy_id: item
    for item in (
        Strategy("newow_trend", "newow", "趋势", "BASE", "trend", "趋势历史复算与观察标记，回测单独核验成交"),
        Strategy("newow_oscillation", "newow", "震荡", "BASE", "oscillation", "震荡历史复算与观察标记，回测单独核验成交"),
        Strategy("newow_main_rise", "newow", "主升浪", "BASE", "main_rise", "主升浪历史复算与观察标记，回测单独核验成交"),
        Strategy("newow_dual_fusion", "newow", "双策略融合", "COMPOSITE", "dual_fusion",
                 "主图并列展示趋势和震荡，融合规则只用于独立回测", ("newow_trend", "newow_oscillation")),
        Strategy("htdy_60m", "htdy", "火天大有 60m", "DOMAIN_STRATEGY", "htdy",
                 "60m 完成线回看，原公式会重绘，未开放因果回测或自动下单"),
        Strategy(SUBING_PORTFOLIO, "subing", "苏冰", "DOMAIN_STRATEGY", SUBING_PORTFOLIO,
                 "15 个品种共用一个本地 Paper 账户，每个品种最多一手。按已完成行情决策，在后续合规的实月分钟线上模拟成交。"),
    )
})
DOMAINS = tuple(dict.fromkeys(strategy.domain for strategy in CATALOG.values()))
