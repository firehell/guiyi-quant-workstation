# Market Foundation 独立运行与发布

> 历史候选方案。Tick 复演和切换部分已由[完成分钟来源合同](../../specs/market-series-query/spec.md#requirement-live-market-display-consumes-completed-rqdata-minutes)取代，独立环境的现行入口见 [Market Foundation](../../../services/market-foundation/README.md)。

## Why

已有独立 Market tag、服务绑定、行情写入者和历史查询入口。当前数据构建仍安装整套 API 依赖，启动、预热和部分恢复代码也指定 API 的解释器。业务应用的依赖更新与行情运行之间还缺少一条可验证的边界。

## What Changes

1. 在同仓的非现役目录构建独立 Market 环境，以相同源码和输入验证行为，不接管任何正式服务。
2. 将已验证环境接入五类数据服务的启动、预热、恢复与发布流程，在合法窗口完成首次采用。
3. 以现有只读接口与合同区分可单独升级的实现和需要协调升级的共享语义，实际验证应用升级与数据升级两个方向。
4. 将覆盖异常追到具体物理合约、交易日、阶段和进度，验证既有恢复入口能够安全续接。

## Capabilities

### New Capabilities

- `market-foundation-runtime-isolation`：同仓独立构建、服务交接、消费者兼容和行情连续性验收。可测试条款见[规格增量](specs/market-foundation-runtime-isolation/spec.md)。

### Modified Capabilities

本变更沿用现行行情、查询、账本和部署业务语义。原 [V2 Market Foundation 变更](../guiyi-v2-market-foundation/tasks.md)中的自然验收按原口径保留。

## Impact

涉及 Market 构建与受监督的数据进程，以及直接消费共享合同的应用。工作站继续按整套应用发布、锁定八中心采用的精确版本；组件发布、服务实际采用和历史数据修订分别核验。继续使用同一仓库、Canonical、Catalog、Redis 和行情源。第一步交付不涉及重新下载历史、迁移数据、改公式、改订阅范围或正式运行切换。

从[任务清单](tasks.md)的第 1 项开始实施。具体改动位置、操作边界及失败恢复见[设计](design.md)。清单中的勾选代表届时取得相应证据，本提案只交付开发文档。
