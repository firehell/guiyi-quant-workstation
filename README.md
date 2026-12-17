# 归一量化

本地优先、单用户的国内期货研究观察工作站。它围绕可信行情、Newow 只读策略与参考交易、通用指标、火天大有与苏冰研究、账户观察和人工复盘构建，独立 SimNow 提供只读账户监控与 observe 宿主，页面不提供交易操作，当前 `auto_order=false`；执行模块与未来阶段边界见稳定产品文档。

## 正式工作站

`/strategies` 查看苏冰 V5 与 BD 路遥，`/backtests?view=htdy-portfolios` 和 `/research/statistics?view=htdy-portfolios` 查看[火天大有共享资金研究](docs/research/htdy-shared-study.md)。`/simulations?source=htdy-paper` 只读查看独立的三组本地 Paper。

服务运行与发布版本见 [当前状态](STATUS.md)。在 `/system#runtime` 查看牛哇指标归档。正式工作站已撤下首页投影和日志轮转。
本分支仍包含独立开发预览，正式部署以[对应发布版本](https://github.com/firehell/guiyi-quant-workstation/releases)的代码和文档为准。

## 开发分支入口

- `/market`：Runtime 健康、completed D1/W1 市场概览与数据状态。
- `/market/chart`：主力连续 K 线、当日 Live、Newow/HTDY/苏冰/Free 四视角、通用 EMA/MACD/Range 与只读参考交易。
- `/research/subing-decision` 保留苏冰历史研究入口。原 Paper 与 SimNow 账户按原账本和范围查询。
- CLI：`guiyi data ...`、`guiyi runtime ...`。开发首页的独立联调见[开发说明](docs/DEVELOPMENT.md)。

各视角、指标及参考交易的身份与开放边界统一见 [稳定产品面](PROJECT_SOURCE.md)。

## 工程入口

- [执行规则](AGENTS.md)
- [开发与版本维护](docs/DEVELOPMENT.md)
- [子代理角色与交付](docs/AGENT_ROLES.md)
- [当前状态](STATUS.md)
- [稳定产品边界](PROJECT_SOURCE.md)
- [架构决策](DECISIONS.md)
- [Active Architecture](docs/ARCHITECTURE.md)
- [测试命令](TESTING.md)
- [牛哇完整手册](docs/research/newow-v3.2.82/REPLICATION_MANUAL.md)
- [数据合同](docs/DATA_CENTER.md)
- [部署与运行检查](deploy/README.md)

任务授权与真实操作边界统一见 [AGENTS.md](AGENTS.md)。所有研究观察 `auto_order=false`。
