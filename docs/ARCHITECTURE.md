# 归一量化 Active Architecture

本文记录当前模块和消费者依赖。产品边界见[稳定产品面](../PROJECT_SOURCE.md)，实际部署与待验事项见[当前状态](../STATUS.md)。

## 正式牛哇副图

看盘从同一 Canonical 读事务返回已完成 K 线、行情指纹和四副图。按需复算主力控盘、主力照妖镜、涨跌动能和趋势转折。旧 Reference 策略与共享接收箱退出运行，独立回测、Paper 账本及已冻结的手工复盘按各自来源读取。

## 模块职责与唯一入口

| 模块 | 入口与职责 | 不承担 |
|---|---|---|
| 行情事实 | HistoricalDataManager 维护；MarketDataService 读取 Canonical/Catalog/rank1 | 策略、参考交易、账户 |
| 策略计算 | quant-core 纯内核；Newow/SuBing/HTDY adapter 绑定输入身份 | Web 状态、DB/Redis、通知 |
| 牛哇副图 | Canonical 已完成行情与四个显示指标，按请求窗口复算 | 旧 Reference 策略续算、事件、交易与账本 |
| API/Web | app.main 的注册路由；Market 两条页面路由和统一详情控制器 | 重新算公式、配对交易或自选行情事实 |
| 策略中心 | `app.services.strategy_center` 读取火天大有本地 Paper 心跳、苏冰共享 Paper 快照与独立研究记录 | 策略计算、账户、调度、配置写入 |
| 回测中心 | `app.backtest_center` 固定输入与执行口径，保存可定位的历史 Run | 实时持仓、前向成交或账户晋升 |
| 模拟交易中心 | `app.simulation_center` 按来源读取火天、期权和 SimNow。苏冰工作台读取 `subing_portfolio` | 把不同账户或历史结果合成同一本账 |
| 交易日志与复盘中心 | `app.trade_journal` 保存计划、案例与复盘，读取各领域已有证据 | 交易账户、行情、策略与回测执行 |
| 统计与研究中心 | `app.research_center` 读取上游正式证据，隔离 worker 计算并发布带指纹的研究结果 | 行情、成交或原生回测事实，策略晋升 |
| Runtime | 受监督的行情接收、消费、盘后维护与审计。模型进程另核对 | 扩大范围、恢复旧参考流或晋升策略 |
| 维护工具 | guiyi CLI、部署入口和有界修复脚本复用领域服务 | 另建行情 resolver 或绕过维护锁 |

[正式应用路由](../services/quant-api/app/main.py)决定 HTTP 开放面。[工作站导航](../apps/quant-web/src/utils/workstationNavigation.ts)按看盘、交易、复盘、研究组织页面。交易读两个独立 Paper 来源，复盘按原 Run 和成交身份引用证据，领域归属及账本权限保持不变。代码库中保留的研究实现、历史 reader 或恢复工具不代表已注册产品能力。

## Dependency graph

```mermaid
flowchart LR
  RQ[RQData] --> HDM[HistoricalDataManager<br/>staging + validation]
  ACTIVE[active_products.txt] --> SCOPE[研究品种选择]
  OPS[operational_products.txt] --> MR[分钟采集和盘后维护]
  RQ --> MR
  MR --> LIVE[已确认 Live 观察]
  MR --> HDM
  HDM --> CP[Canonical Parquet]
  HDM --> CAT[Catalog + MainContractMap]
  CP --> MDS[MarketDataService]
  CAT --> MDS
  MDS --> MARKET[行情与按需指标]
  LIVE --> MARKET
  MARKET --> WEB[我的看盘]
  SCOPE --> MARKET
  MDS --> BT[历史输入与执行事实核验]
  SCOPE --> BT
  STRAT[版本化策略内核] --> BT
  BT --> RUN[回测中心 Run]
  RUN --> WEB
  RUN --> STUDY[统计与研究]
  RUN --> DIR[策略中心只读目录]
  LIVE --> SB[苏冰共享 Paper]
  LIVE --> HT[火天 FOUR644]
  MDS --> SB
  MDS --> HT
  SB --> SIM[模拟交易分来源展示]
  HT --> SIM
  HT --> DIR
  OPTION[期权独立前瞻账本] --> SIM
  CTP[SimNow 已保存原件] --> SIM
  SB --> J[复盘证据查询]
  CTP --> J
  RUN --> J
  OLD[已保存参考与快期原件] --> J
  J --> HUMAN[人工选择与记录]
  HUMAN --> CASE[计划和案例]
  MR --> HEALTH[运行与数据状态]
  CAT --> HEALTH
```

箭头表示读取或处理关系。模型、回测和柜台的成交各有独立权威。Web 只传递定位信息。复盘关联不向上游回写。

## Consumer boundaries

- Canonical publication 先完成校验、不可变 hash 文件和 durability，再在既有 Catalog 事务 register/flush、真实 `MarketDataService` strict-read 后 commit 单月 active pointer；不引入全局 snapshot 或新表。reader 对精确 Catalog URI 的同一份 bytes 校验 hash 并解析，保留旧文件供已有 reader 使用。
- `MarketDataService` 是唯一 Historical Bar reader；普通区间和分页用 Calendar/Session/lifecycle/rank1 证明所承诺窗口的每个端点，`actual_dominant` 只通过 `MainContractMap rank=1` 解析，identity、coverage 或物理可读性异常 fail-closed。维护 strict-read 用冻结目标端点精确读回，避免同一事务内第二次解析 Calendar。
- 默认关闭的 `app.preview` 只组合行情只读入口，使用固定 code SHA 与截止时间，不启动 Runtime、盘后任务或行情供应商。
- 看盘只消费 typed Market 和四副图 API。Marker 和交易状态由各自的独立回测、账户或复盘业务读取。
- Market WebSocket 先订阅再读快照；快照、state 更新和单连接定时恢复读取在同一有界后台入口执行，每次在 worker 内新建、使用并关闭 Session 与同步 Redis。每进程最多四项读取，满额立即失败，无无界队列；调用取消后仍待实际 worker 结束才释放额度。内部 Bar Pub/Sub 携带物理合约，详情连接只转发与当前交易日/owner 一致的 Bar，并在 owner 变化后先 reset；定时恢复保留 `realtime/post_close` 来源，盘后延迟完成 Bar 保留原来源。Pub/Sub 与发送继续在事件循环执行。
- `chart.vue` 挂载 `MarketDetailPage`，统一承载普通 K 线、四副图与历史日期回看。旧策略地址迁移到行情或副图视图，保留可用的合约、周期和时间定位。
- `GET /api/v1/market/newow/indicators` 在同一只读事务中读取 Canonical K 线和四副图，提供物理合约、行情指纹和固定截止时间。Web 在行情与副图读数精确对齐后显示，历史回看沿用同一校验。

- `au-calendar-correction` 只组合已捕获来源文件、共享 Session 规范化与 Catalog 事务；默认只读规划，显式 apply 仅更正一个已确认 Calendar 字段并独立读回。不依赖维护执行器、provider、Canonical writer 或 Runtime；固定身份与失败边界见 `DATA_CENTER.md`。
- 有历史依据的 `ReferenceTradeProjector` 只解释原始参考投影，按策略、周期、物理合约、区段及版本配对，保留原始状态和乐观口径。前向捕获与历史回算分开核验。
- Newow 解释层显式携带各输入周期 `bar_end`、请求 `as_of`、规则身份和证据状态；解释与 Hint 不得反向改变主动作。照妖镜重绘图层、五窗口页面比较器及其样本末理论平仓与 ReferenceTrade authority 隔离。
- 首页按需读取品种目录、行情、扫描与研究结果。页面访问不触发历史策略计算、后台恢复或投影写入。
- 受监督 after-market 在既有 `HistoricalDataManager` 中选择 Catalog-bounded `daily` 范围；公开 update 的 full 语义不变。schema-v3 `current_run`、日志和 health 都是观测面，不是 checkpoint、发布权威或数据完整性证明。
- 每周审计是独立的 `operational_full_history` 只读 adapter：复用 operational 选择、Catalog/Canonical audit 和同一 maintenance lock，只写本地审计状态。`components.weekly_audit` 在现有服务 overall 计算后附加；它不调用 provider/writer/Redis/notification，不改变 MarketDataService、Canonical/Catalog authority。
- `/market` 读取行情概览、运行健康与独立 completed 1m 报价。首页只使用一个固定 operational Scope 的批量 WebSocket。
- 分钟报价 overlay 使用现有 Live/Calendar/Session/MainContractMap 与 MDS 读取能力，先订阅后快照，按交易日/物理合约身份重建并处理同日 availability 恢复；同合约昨收涨跌幅由后端 Decimal 计算。它不覆写 completed D1/W1 overview，不让 Redis 成为历史行情 authority，休市、断线和历史收盘分别保留来源与可用状态。
- `active_products.txt` 定义研究品种，`operational_products.txt` 定义 Market Runtime 范围。数据和策略入口共用退役名单。
- 默认关闭的 Live recovery worker 属于既有 Market Runtime；复用 RQData adapter、Session 与聚合器，
  只向 Redis Live 原子提交缺失 observation 和恢复水位。MarketReadService 将水位随 completed observation window
  传递；同 Runtime root 的 Live 最终提交与新观察读取通过品种级 OS 锁协调。只读 readiness
  CLI 复用这些读取与 coverage 入口，不组合 evaluator、downloader 或 transport。
- EMA21 10K slope 是纯函数 primitive，不连接 Runtime、Alert 或周期级正式因子。

## 策略中心

策略中心按领域读取牛哇、火天大有和苏冰的已保存结果。目录与资格查询可以独立于运行来源读取。每个 API 进程限制同领域并发，超时后保留独立状态。火天固定窗口研究和 FOUR644 模拟心跳分别核验。苏冰只登记 `subing_portfolio`，复用 `subing_portfolio.read_status` 的已提交账户快照。V5 原始结果只由研究中心按归档身份核验。组合历史研究由回测与统计页面共享同一份证据。

## 从图表追到原始结果

- 牛哇 `/api/v1/market/newow` 下的 `indicators`、`historical-chart`、`status-observation` 提供按需读取。`archived-trade-endpoint` 只定位旧资产。通用参考交易路由、前向计算、自动刷新和旧接收箱均已退出工作站。
- 回测中心按策略、品种和信号周期定位 Run。Web 按结果摘要、物理合约与可见窗口请求已有成交。缺证时保留行情和缺项，不把参考价、回看重绘或样本末理论平仓当作 Fill。
- 研究中心列表和任务深链接使用同一 `ResearchPage`。研究可引用已有 Run、账户读回和固定输入，不能反写历史结果。历史项目「新苏冰」V1/V2 的研究查询不再注册为工作站路由。

Runtime 的 launchd、文件快照及心跳身份读取位于 `app.runtime_identity`；安全配置读取位于
`app.private_settings`，专项恢复入口只组合政策并适配既有错误。共享依赖纳入 Runtime 与有界恢复执行指纹。

## Preserved seams

Canonical、Catalog、交易日历、Session、主力映射和授权范围各自校验。历史与盘中行情独立。看盘派生缓存、历史参考记录和数据库迁移沿革均不能决定当前行情、策略或账户事实。

### Market 详情入口迁移

`/market/chart` 统一挂载 `MarketDetailPage`。无 `view` 时：`overlay=htdy` 映射 HTDY，
`overlay` 缺省或 `none` 映射 Free；symbol、series_kind、contract、frequency 保留并校验。
缺省 series_kind 使用 actual_dominant，缺省 frequency 使用 15m，不依赖旧浏览器偏好或变为趋势日线。
指定合约必须匹配 symbol；非法、重复数组型字段、未知 overlay 和 view/overlay 冲突明确拒绝。
旧无 view 且 overlay 缺省/none 时，合法 actual_dominant + 15m 的 focus_bar_end 迁移为 Free 精确 Bar 定位，
不生成 Marker；HTDY actual_dominant 各正式周期保留 exact Bar focus。其他不支持的组合或非法时间明确拒绝。
有效迁移以 replace 规范化地址，不增加历史条目；导航取消、更新或销毁后的旧迁移不得激活旧行情身份。

首页普通品种进入 Canonical 看盘。牛哇视图保留四副图和历史日期回看。
品种选择位于统一导航，数据失败时仍可用；更换品种清除不兼容 contract 和 focus。
成功态保留 TopBar → Quote → ViewNav → workspace 顺序。盘后 last_failure 独立披露为最近盘后更新失败，
不隐藏最后有效 Canonical 报价，不将盘后失败误报为数据正常。
旧页、专用 toolbar/sidebar、旧路由构造器及其偏好读写已删除。统一详情偏好保留旧值迁移：
旧 chart v9 值迁移为 Free 周期与指标偏好；已有详情 v1 偏好按既有路径升级，
不选择旧页、不决定旧无 view URL 行情身份。


### 连续交接 Runtime

`RQData bar_<contract> -> market-feed -> Redis source observation Stream -> Live confirmation/aggregation -> Redis completed observation Stream`
是盘中已完成分钟观察链。正常来源使用 `rqdata-minute-v1`；同一物理合约、交易日和 Session 内的完整 1m
生成 5m、15m、30m、60m。历史补取只供展示和预热。D1/W1 与牛哇历史复算读取 Canonical/MDS。
既有盘中消费者按原范围和权限使用带确认时刻、接收时间和来源代次的完成流。稳定 service-bindings 按服务固定发布根、提交、标签与代次。
候选只读预热、旧版收尾、OS 独占锁、新代次核对、进度现场读回组成单机交接 seam，避免引入消息平台或第二正式 API。
部署与首次迁移见 `deploy/README.md`。旧一根模式仅在 registry 不存在时兼容，corrupt registry 不回退。

## 隔离验证与历史入口

下列工具按自身范围保留。历史 JM 试点、只读客户端和离线验收不构成运行中的账户。查看工作站不会建立柜台连接或重启已退役试点。

### 本地 Paper 试点依赖

JM Paper CLI 复用 MarketDataService 的 verified Canonical 与既有 Newow 原动作，使用版本化
因果目标适配；`guiyi_quant.paper` 负责纯 Decimal 风控、模型撮合和事件重放，
`app.paper.ledger` 在专用本地 PostgreSQL 保存不可变命令与事件。
本域不接 Alert、Redis、普通 API 启动、Broker 或后台 Runtime；不改变 ReferenceTrade。
领域合同与恢复边界见 [PAPER_PILOT.md](PAPER_PILOT.md)。

### SimNow 账户只读准备

`scripts/broker/simnow_readonly.py` 是独立交互式、一次性原生CTP客户端，使用可选隔离SDK，
不导入普通API或策略Runtime，不调用交易/结算写接口。读取只保存本地私有JSON，不写生产数据库，
不把原生持仓压入一手政策或重建模型Fill。两轮完整相等只证明有界稳定，不提供原子快照或Ledger对账；
环境及合同见 [SIMNOW_READONLY](SIMNOW_READONLY.md)。

### HTDY离线账户执行

`app.htdy_execution` 复用operational loader与原信号适配器，显式进入
`guiyi_quant.htdy_account_execution` v2纯状态机；显式账户/合约/报价/Session事实进入风控，
`LocalStore` 原子提交命令、预留、状态与惰性提案。没有Broker transport、Web路由或持续Runtime依赖。
冻结v1仍是原政策基线，新账户语义只在v2；公式、Alert及ReferenceTrade不依赖该账户模块。
合同见[HTDY执行规则](HTDY_SIMNOW_V1.md)。

### SimNow受控请求适配

`guiyi_quant.simnow_execution` 显式注入已登录CTP API及HTDY账户LocalStore，以私有发送journal先领取再调用。
原生回调stage后drain写账户事实；账户writer锁与独立发送journal分离，SDK依赖不进入API服务环境。
没有Alert/Runtime/路由挂接，原只读CLI保持只读。事实与执行边界见[适配合同](SIMNOW_EXECUTION.md)。

## 模拟交易中心

- `app.simulation_center.htdy_paper` 核验 FOUR644 账户及账本，`/comparison` 读取同一账户的同期 Run。A、B、B_SECTOR 仅保留封存原件。首日部分覆盖、缺失估值和缺失对账单列。见[前向合同](research/htdy-paper.md)。
- `app.simulation_center.option_workspace` 以只读方式校验第十批实测账本、冻结身份、交易日进度与盘中快照。期权独立账本不借用期货 Fill。见[期权买方](research/option-buyer-tools.md)。
- SimNow 来源由专用 PostgreSQL 提供已采集的柜台证据。独立观察宿主使用 VeighNa CTP，按账户隔离目录与写入者。共享焦煤试点已退役。见[模拟交易中心合同](../openspec/specs/simulation-center/spec.md)。

## 复盘来源

- `SimulationSources` 提供统一入口。切换来源时不传递另一账户的身份。苏冰持续模式归模拟交易，历史模式归研究。共用导航不合并账户或改变服务授权。
- `journalFillLink` 用来源、账户或 Run、成交交易日和原生编号定位成交。交易日取自成交本身。目标有歧义或响应范围不匹配时不展示待归案成交。历史回放不提供当前成交的归案链接。
- 交易复盘中心只在人工操作后保存关联。快期仿真执行已退役，`TQKQ_HISTORY` 只查已保留的历史原件。

## 苏冰 15 品种共享 Paper 模型

`app.subing_portfolio_worker` 从 MDS 取得物理合约与预热输入，消费既有 completed ObservationStream。`PortfolioJournal` 按分钟提交不可变事实与共享账户状态。15 品种共享资金，每品种最多一手。事实中断时保留保护义务，换月需显式处理。工作台持续模式读取已提交快照，历史模式按登记结果的原范围读取，旧 16 品种、14 品种和单 JM 账目保留原身份。详细合同与启动恢复入口见[苏冰共享模型](SUBING_DEVELOPMENT_MODEL.md)。
