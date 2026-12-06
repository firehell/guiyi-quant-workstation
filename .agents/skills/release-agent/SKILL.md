---
name: release-agent
description: Use when the user asks to publish a Guiyi Quant release, deploy its local services, or assess and clean release and development worktrees.
---

# 归一量化发布与运行

按 [AGENTS.md](../../../AGENTS.md) 的目标连续交付，默认向前修复；不设候选冻结、版本收尾或逐阶段批准。

## 实施

- 从任务与 [STATUS.md](../../../STATUS.md) 确定目标工作站、待发布代码与实际启用服务；只读取本次相关的
  [开发规则](../../../docs/DEVELOPMENT.md)、[测试入口](../../../TESTING.md)和[部署合同](../../../deploy/README.md)。
  核对工作区、远端正式发布、运行绑定和已有完成项，保留其他修改。遇到分支版本声明与发布记录分歧，查清选定源码和范围再定版本。
- 工作站发布按交办范围连续完成 GitHub 发布、必要的本机交接与读回。仅 GitHub 发布时做到 Release 读回，仅预检时只读检查。
  应用编号、annotated tag 和精确 commit 由执行者按当次事实确定。
- 先运行受影响的组件和跨中心验证、Web/API 发布构建及必要自审；高风险变化追加针对性独立 Review。
  核对实际发布提交与受测源码及消费锁一致，完成组件发布和工作站 Release 后读回精确 tag、commit 与清单附件。
- 本机交接从精确发布树执行适用的原生流程。共享合同变更时，先停止所有使用旧合同的受影响服务并确认退出，再依赖顺序启动新版。
  第一个新版进程启动前完成新旧运行边界核验。用 `service-bindings.json` 和运行状态核对受影响服务的
  tag、commit、generation 与实际功能。保留未受影响服务的现场绑定。
- 普通发布确认新代码、受影响功能和必要服务实际生效即可交付，不机械等待所有自然行情、推送或盘后场景。
  本任务明确要求的自然闭环仍须实际发生；未发生项如实注明，不能拿 health、fixture 或旧记录冒充。
- 有问题在当前代码向前修复再发布，不维护旧版兼容矩阵或常驻回滚树，不移动旧 tag、不在运行树临时改源码冒充原版本。
  结果未知先只读查清，保留安装器原子失败恢复、锁、幂等与禁重试条件，不补发、不擅改 Scope。

## 工作站版本与清单

- 每次发布整套工作站并锁定已验证的八中心版本组合。对照当次源码版本声明、正式组件 tag/Release 和消费锁检查版本归属。
  应用及各独立组件各按自身变更确定 SemVer。发生独立版本变更的组件按自身合同验证并发布；其余沿用最近已发布且与本次构建相符的版本。
  无法证明相符时先查清，禁止按最新 tag 猜配。
  策略公式、数据 Schema 和风险政策按各自合同管理语义版本。
- 按项目现役合同归属八个中心。当前映射为 `market` 行情中心（引用 `workstation-ui` 与 `market-foundation`）、`data` 数据中心
  （`market-foundation`）、`strategy` 策略中心（`strategy-center`）、`backtest` 回测中心（`backtest-center`）、
  `trading` 交易中心（`simulation-center`）、`trade_journal` 交易日志与复盘（`trade-journal-center`）、
  `research` 统计与研究（`statistics-research-center`）、`system` 系统运行（`system-operations-center`）。
  公共 UI 与共享包 Quant Core、Quant Chart 各记录一次发布身份，中心可引用同一身份。
- 从精确发布源码、组件 tag、消费锁、实际构建产物和现役合同生成 `release-manifest.json`，作为该次 GitHub Release 的附件。
  清单记录工作站版本、tag 和 commit、八中心映射、各采用组件和共享包的版本、tag 和 commit，以及适用制品的 SHA-256、迁移版本、接口及 Schema 兼容版本。
  同仓源码组件使用组件 tag/commit 和所入应用制品的身份，独立包记录消费锁对应的制品和校验值。
  从构建输入和产物机械汇总并对照实际构建复验，避免另维护一套手填版本常量。跨会话续接时先核对现有 tag、附件与构建事实。

## 清理与交付

旧发布树检查实际运行、进程与可启动配置引用，通过后 non-force 清理。历史部署记录留在原处供现场排查。
精确入口见 [发布工作树存储](../../../deploy/README.md#发布工作树存储)，保留开发树、数据、账本和安全配置。

一次简短说明关键改动、实际验证、发布/运行是否发生及剩余问题；引用已有工具结果，不重复制作报告或收尾材料。
