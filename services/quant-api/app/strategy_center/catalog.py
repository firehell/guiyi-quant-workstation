"""Stable directory keys. Formulas, policies and runtime belong to the domains."""

from dataclasses import dataclass
from types import MappingProxyType

from guiyi_quant.bd_strategy import STRATEGY_ID as BD_STRATEGY
from guiyi_quant.luyao_mechanical import STRATEGY_ID as LUYAO_MECHANICAL
from guiyi_quant.luyao_strategy import STRATEGY_ID as LUYAO_STRATEGY

VERSION = "0.1.6"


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
        Strategy("newow_trend", "newow", "趋势", "BASE", "trend", "趋势参考动作与参考交易"),
        Strategy("newow_oscillation", "newow", "震荡", "BASE", "oscillation", "震荡参考动作与参考交易"),
        Strategy("newow_main_rise", "newow", "主升浪", "BASE", "main_rise", "主升浪参考动作与参考交易"),
        Strategy("newow_dual_fusion", "newow", "双策略融合", "COMPOSITE", "dual_fusion",
                 "组合趋势与震荡的领域结果", ("newow_trend", "newow_oscillation")),
        Strategy("htdy_60m", "htdy", "火天大有 60m", "DOMAIN_STRATEGY", "htdy",
                 "60m 原始观察与 SimNow 验证"),
        Strategy("subing_portfolio_16", "subing", "苏冰共享 Paper 组合", "PORTFOLIO", "portfolio",
                 "16 品种共享一个组合资金与账本"),
        Strategy(BD_STRATEGY, "bd", "BD 双仓趋势", "DOMAIN_STRATEGY", "bd",
                 "30 分钟 BDMA 突破与 BD 翻色加仓", lifecycle="RESEARCH"),
        Strategy(LUYAO_STRATEGY, "luyao", "路遥形态策略", "DOMAIN_STRATEGY", "luyao",
                 "以 30 分钟形态研究支撑、压力与入场空间", lifecycle="RESEARCH"),
        Strategy(LUYAO_MECHANICAL, "luyao", "路遥机械策略", "DOMAIN_STRATEGY", "luyao_mechanical",
                 "焦煤 30 分钟确认锚点与固定 1R 止损、2R 止盈", lifecycle="RESEARCH"),
    )
})
DOMAINS = tuple(dict.fromkeys(strategy.domain for strategy in CATALOG.values()))
