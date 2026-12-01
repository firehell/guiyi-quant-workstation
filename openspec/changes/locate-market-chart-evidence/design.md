# 行情中心设计

## 功能归属

负责 `/market`、`/market/chart` 的行情内容与来源标签、策略图层在该品种上的呈现，以及目标 Bar 的定位。导航、布局、图层偏好和观察捕获交互归个人工作台；交易日志持久保存原图。

现行依据：[market-home-overview](../../../openspec/specs/market-home-overview/spec.md) · [market-series-query](../../../openspec/specs/market-series-query/spec.md) · [workstation-ui](../../../openspec/specs/workstation-ui/spec.md) · [chart-indicator-system](../../../openspec/specs/chart-indicator-system/spec.md)。

## 上下游依赖

行情来自 MDS 或标明来源的 Live；指标取 Quant Core、渲染用 Quant Chart，动作和参考价取策略所属领域。接收策略详情的证据定位，向数据中心传递缺口，向已有观察捕获流程提供当前图表上下文。

## 版本覆盖范围

`market-center/vX.Y.Z`。新增行情产品版本。仅行情详情定位或来源展示变化升本中心；全站偏好变化升 workstation-ui，渲染包或计算包分别升 quant-chart 或 quant-core。一个改动实际触及多项合同时分别记录版本。 整站采用与运行身份按[组件归属和发布规则](../../center-designs.md)核对。

## 第一批交付

复用现有行情深链接解析，从已归档牛哇参考交易切到入场或出场端点；展示原合约、周期、动作时间和来源，允许保存当前所见。历史不可核验时把查询条件传到数据质量详情。

## 盘中与休市交接

兼容的看板、详情定位和图层展示可盘中交接。变更若涉及实时协议、Feed、Live 或共享计算状态，按消费者兼容性与发布预检决定；需协调的整批休市切换。 以[现行部署合同](../../../deploy/README.md)的受影响服务、兼容性和现场预检为准。

## 真实业务验收

从一笔真实 CLOSED 牛哇参考交易分别打开 BUILD、CLEAR，核对归档端点与图表合约；保存一张观察，在复盘页重新打开。历史输入不齐时查质量详情，并核对原链接仍指向旧合约。 验收时保留所选原记录身份、实测结果及缺项。以下[验收场景](specs/market-center/spec.md)为待实现要求。
