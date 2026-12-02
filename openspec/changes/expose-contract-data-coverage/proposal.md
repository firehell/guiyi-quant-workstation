# 数据中心增量提案

## Why

现有质量页能提示某品种首个缺失 Bar。从图表或系统异常进入时，还需要复核该物理合约在指定窗口到底缺了哪些输入。

## What Changes

在 `/system#quality` 增加精确窗口查询和可复制的定位链接。先支持从一个 60m 端点追到应有的 1m 输入，给出日历归属、应有/已验端点、首缺、来源和截止点；由计算方解释指标预热。

## Impact

组件版本线为 `market-foundation/vX.Y.Z`。本提案在现行合同上增加验收场景。详见[设计与交接边界](design.md)、[增量要求](specs/historical-data-maintenance/spec.md)和[八中心归属复核](../../center-designs.md)。
