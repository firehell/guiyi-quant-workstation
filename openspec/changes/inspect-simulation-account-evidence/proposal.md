# 模拟交易中心增量提案

## Why

策略页与运行总览已分别读到苏冰 Paper 或 SimNow 证据。用户需要能从摘要进入对应的账户、快照与明细，核对某次权益或持仓变化。

## What Changes

增加按源打开账户证据的入口。SimNow 看交易日、采样代次、资金/持仓/委托/成交完成状态和最近完整记录；Paper 直接定位原组合、run 和最后提交序号。可证明变化时展示其原生关联。

## Impact

组件版本线为 `simulation-center/vX.Y.Z`。本提案在现行合同上增加验收场景。详见[设计与交接边界](design.md)、[增量要求](specs/simulation-center/spec.md)和[八中心归属复核](../../center-designs.md)。
