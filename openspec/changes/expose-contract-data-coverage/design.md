# 数据中心设计

## 功能归属

负责合约、Calendar/Session、rank1 映射、Canonical 分区、历史质量与修订的查询解释。数据维护仍由既有维护器执行。诊断范围以调用方给出的合约、交易日、周期和窗口为界。

现行依据：[historical-data-maintenance](../../../openspec/specs/historical-data-maintenance/spec.md) · [DATA_CENTER.md](../../../docs/DATA_CENTER.md) · [market-series-query](../../../openspec/specs/market-series-query/spec.md)。

## 上下游依赖

从 Catalog、MainContractMap、MarketDataService 和已有质量、修订证据读取。系统总览、行情图及研究可引用同一诊断。Plus 原生执行数据包由回测中心独立核验。

## 版本覆盖范围

`market-foundation/vX.Y.Z`。沿用 Market Foundation；数据中心新增查询合同和质量详情随该组件记录，Web 消费端随应用构建。Canonical 修订、聚合规则版本和运行中 Feed 的部署身份各自保留。 整站采用与运行身份按[组件归属和发布规则](../../center-designs.md)核对。

## 第一批交付

在 `/system#quality` 增加精确窗口查询和可复制的定位链接。先支持从一个 60m 端点追到应有的 1m 输入，给出日历归属、应有/已验端点、首缺、来源和截止点；由计算方解释指标预热。

## 盘中与休市交接

只读查询或展示可在 API/Web 兼容预检后盘中交接。Feed、Live、归档或共享读写合同改变时，按所涉服务的原生交接规则处理；不兼容的整批等休市预检。数据修复另走维护锁与原子发布。 以[现行部署合同](../../../deploy/README.md)的受影响服务、兼容性和现场预检为准。

## 真实业务验收

在既有历史质量记录上选一个有首缺证明的合约、交易日和 60m 端点，从总览进入质量页，再核对 MDS 与日历证明；选同段完整窗口作对照。若历史已修订，分别查看当时观察和当前历史修订。 验收时保留所选原记录身份、实测结果及缺项。以下[验收场景](specs/historical-data-maintenance/spec.md)为待实现要求。
