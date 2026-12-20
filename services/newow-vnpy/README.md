# 模拟交易中心 · SimNow 账户观察

`simulation_observer.py` 以一个独立进程绑定一个明确授权的 SimNow 账户。它复用锁定版原生 TD 登录与查询，
将成功资金、持仓、委托和成交读回写入专用 PostgreSQL schema。它跳过默认结算确认，不连接 MD，报撤单入口拒绝调用。
Web API 通过只读事务查询数据库，连接柜台由宿主负责。

仅在获得相应环境和账户的连接授权后，使用私有账户目录与权限 0600 的 JSON。配置字段为
`alias`、`environment`（`SIMNOW_FIRST`）、`account_id`（已登记的钥匙串账户指纹），以及可选的
`deployment`（策略 ID、公式版本、参数 Profile、风险政策与物理合约）。宿主沿用已有 SimNow 第一套前置、
钥匙串凭据加载器和跨宿主账户锁。首次现场验收使用 `--verify`，要求同一连接内两轮四段读回一致，完成或失败后退出。
持续观察模式收到柜台认证错误 `NOT_INITED`（CTP 7）时，保留账户锁和最后完整样本，关闭旧连接后依次等待
1 分钟、5 分钟，再以至少 15 分钟的间隔尝试原前置。取得新的完整读回后重置退避。其他认证或登录拒绝保持停止。
数据库由操作员显式应用 [simulation_schema.sql](simulation_schema.sql)。写进程使用
`GUIYI_SIMULATION_WRITER_DSN`，API 使用 `GUIYI_SIMULATION_READER_DSN`。两者按相应 schema 使用独立角色权限。

正式验收把锁定的原生环境放在独立于发布树的版本化目录，并向观察器传递 0600 的 `--writer-dsn-file`。
`--preflight` 核对 SDK、排他锁，以及写入库和工作站正式 reader 的数据库身份与权限。通过后以同一参数运行
`--observe --verify --query-diagnostics`。诊断只含请求序号、段名、原生返回码、回包匹配、末包和耗时。
正式观察器使用已有账户登记，只更新 `accounts.status`、`accounts.status_at`、`accounts.last_readback_failure`，并追加 `readbacks` 和 `fills`。

已有专库切换新版观察器前，以库管理员执行 [读回诊断增量](simulation_readback_failure.sql)，将 psql 变量 `writer_role` 绑定到现行专用观察器角色，`reader_role` 绑定到工作站只读角色，并重新执行原生预检。失败记录仅保存段名、代次、时钟及诊断码。

从已构建的发布根执行，`$SDK_PYTHON` 指向锁定的原生 SDK，私有文件与目录使用实际绝对路径。

```sh
PYTHONPATH="$PWD/services/quant-api:$PWD/packages/quant-core" "$SDK_PYTHON" \
    services/newow-vnpy/simulation_observer.py --preflight \
    --account-config /absolute/private/account.json --workdir /absolute/private/account-runtime \
    --writer-dsn-file /absolute/private/writer.dsn
```

[模拟交易中心合同](../../openspec/specs/simulation-center/spec.md)。

## 火天大有离线执行演练

`simulation_execution.py` 的 `OfflineExecution` 先接受离线双轮柜台结构样本，再收取 HTDY completed 信号与有物理合约证据的执行输入。
它以 PostgreSQL 记录 reducer 命令、风控决定、VeighNa 请求领取和原生结构证据。`prepare()` 返回 `OrderRequest` 或 `CancelRequest`。
`reconcile()` 需要输入已匹配的离线回包和有来源的样本费用；同日快照缺已知委托或成交时保留上一次通过读回。
`realized_trades()` 从可重放账本计算已对账平仓样本损益，统一标记 `OFFLINE_CTP_REHEARSAL`。

测试在一次性空库依序应用 `simulation_schema.sql` 和 `simulation_execution_schema.sql`。使用隔离测试 DSN，
运行 `tests/test_simulation_execution.py` 和 `quant-api/tests/simulation_center/test_execution_store.py`。离线表独立于现有 SimNow 验收数据库。

## 已退役的 JM 共享试点

原苏冰、火天大有共享焦煤试点已停止。原账本、历史柜台读回和策略归属仅供复盘。
不再安装守护进程、领取晨间任务或恢复执行。现役策略使用各自的本地 Paper。
通用观察宿主仍只读，独立执行演练沿用上文入口。
