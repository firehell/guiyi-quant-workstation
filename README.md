# 归一量化

本地优先、单用户的国内期货研究工作站，提供行情、策略研究、回测、模拟账户观察和复盘。当前 `auto_order=false`。

## 日常入口

- `/market` 提供行情列表、扫描和合约视图，品种目录与分钟行情独立更新。
- `/market/chart` 查看行情、指标与牛哇四副图。
- `/workstation` 查看任务和异常，`/system#runtime` 核对服务版本、盘后归档及牛哇指标归档。
- `/strategies` 查看苏冰 V5 及 BD 路遥研究，`/backtests?view=htdy-portfolios` 和 `/research/statistics?view=htdy-portfolios` 共享[火天大有组合](docs/research/htdy-shared-study.md)。
- `/simulations?source=htdy-paper` 只读查看三组本地 Paper，`/trade-journal` 用于交易日志与复盘。
- 命令行入口为 `guiyi data ...` 和 `guiyi runtime ...`。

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
