# 归一量化 Active Architecture

本文件只描述当前 active 模块和消费者依赖；产品边界见 `PROJECT_SOURCE.md`，当前部署与 Gate 见 `STATUS.md`。

## 模块职责与唯一入口

| 模块 | 入口与职责 | 不承担 |
|---|---|---|
| 行情事实 | HistoricalDataManager 维护；MarketDataService 读取 Canonical/Catalog/rank1 | 策略、参考交易、账户 |
| 策略计算 | quant-core 纯内核；Newow/SuBing/HTDY adapter 绑定输入身份 | Web 状态、DB/Redis、通知 |
| 参考交易 | 纯投影；统一 ReferenceTrading 的历史重算/前向观察仓储与查询 | Order、Fill、Position、PnL |
| API/Web | app.main 的注册路由；Market 两条页面路由和统一详情控制器 | 重新算公式、配对交易或自选行情事实 |
| 策略中心 | `app.strategy_center` 读取 ReferenceTrading、VeighNa SimNow 读回和 SuBing PortfolioJournal | 策略计算、账户、调度、配置写入 |
| 交易日志与复盘中心 | `app.trade_journal` 保存计划、案例与复盘，读取各领域已有证据 | 交易账户、行情、策略与回测执行 |
| 统计与研究中心 | `app.research_center` 读取上游正式证据，隔离 worker 计算并发布带指纹的研究结果 | 行情、成交或原生回测事实，策略晋升 |
| Runtime/Alert | runtime_entry 与既有监督服务；Event 持久化后 one-shot transport | 自行扩大 Scope、重放通知或晋升策略 |
| 维护工具 | guiyi CLI、部署入口和有界修复脚本复用领域服务 | 另建行情 resolver 或绕过维护锁 |

源码依赖与产品开放是两个维度：保留的候选、恢复和手动激活入口不能按普通 HTTP import 闭包判定为死代码。
当前开放组合由 `app.market_data.newow.product_release` 的 capability 合同决定；部署与自然验收只看 `STATUS.md`。

## Dependency graph

```mermaid
flowchart LR
  RQ[RQData] --> HDM[HistoricalDataManager<br/>staging + validation]
  HDM --> CP[Canonical Parquet]
  CP --> CAT[八表 Catalog]
  CAT --> MCM[MainContractMap rank1]
  CP --> MDS[MarketDataService]
  CAT --> MDS
  MCM --> MDS

  ACTIVE[active_products.txt<br/>research capability] --> MARKET[Market API / Kline]
  ACTIVE --> DCLI[data CLI<br/>update / refresh / contract warmup]
  MDS --> MARKET
  MDS --> IND[generic EMA / MACD / ATR / Range]
  MDS --> NREAD[Newow completed multi-period reader<br/>actual_dominant owner segments]
  NREAD --> NMACD[Newow MACD display adapter<br/>same owner bars + generic kernel]
  IND --> NMACD
  NREAD --> NADAPT[Trend / Oscillation / Main-rise adapters<br/>Action + Hint]
  NREAD --> NEXPLAIN[Newow explanation<br/>as-of + evidence state]
  NADAPT --> NREF[ReferenceTradeProjector<br/>pure Decimal projection]
  NADAPT --> NSVC[sectioned Newow product service<br/>snapshot + bounded heavy gate]
  NEXPLAIN --> NSVC
  NREF --> NSVC
  NMACD --> NSVC
  NSVC --> NAPI[read-only Newow strategy-detail API]
  NCAP[Newow product capabilities<br/>staged public Gate] --> NAPI
  NCAP --> NWEB[Newow Web workspace<br/>staged combinations + typed sections]
  NAPI --> NWEB
  NWEB --> WEB
  MDS --> HOME[MarketHomeOverviewService]
  HOME --> PROJ[Market Home derived projection<br/>Canonical root/.derived]
  PROJ --> MARKET
  MARKET -. projection miss .-> HOME
  MARKET --> WEB[Market Web<br/>/market + /market/chart]
  IND --> WEB
  MDS --> SREAD[SuBing historical reader<br/>rank1 + physical lifecycle coverage]
  SREAD --> SK[SubingThs15mKernel<br/>single formula authority]
  SE --> SK
  SK --> SREF[SuBing reference projection<br/>Decimal reversal at signal close]
  SREF --> SAPI[read-only SuBing reference API]
  SAPI --> WEB

  MDS --> RBUILD[ReferenceTrading historical build/rebuild]
  RBUILD --> RSTORE[Reference repository<br/>immutable revisions + checkpoints]
  LIVE --> RWORKER[Reference forward worker<br/>explicit activation]
  RWORKER --> RSTORE
  RSTORE --> RQUERY[Reference query + persisted adapters]
  RQUERY --> RAPI[read-only ReferenceTrading API]
  RAPI --> WEB

  DCLI -. apply invalidates .-> PROJ

  OPS[operational_products.txt<br/>Runtime authorization] --> MR[Market Runtime]
  OPS --> AR[single Alert Runtime]
  OPS --> HEALTH[Runtime health]
  MR --> LIVE[Redis completed Live overlay]
  MR --> EOD[after-market daily Canonical update]
  OPS --> WA[weekly full-history readonly audit]
  MR --> HEALTH
  LIVE --> MARKET
  LIVE --> AR
  EOD --> CP
  EOD --> AR
  EOD -. invalidate then refresh after core success .-> PROJ
  WA -. read Catalog/Canonical .-> CAT
  WA --> HEALTH
  RULE[HTDY + SuBing Rule<br/>symbol-frequency Scope] --> AR
  AR --> HE[HTDY evaluator<br/>first_seen]
  AR --> SE[SubingThs15mEvaluator<br/>exact completed actual_dominant 15m]
  HE --> EVENT[alert_events]
  SE --> EVENT
  AR --> HEALTH
  EVENT --> PUSH[one-shot PushPlus]
  EVENT --> WEB
```

## Consumer boundaries

- Canonical publication 先完成校验、不可变 hash 文件和 durability，再在既有 Catalog 事务 register/flush、真实 `MarketDataService` strict-read 后 commit 单月 active pointer；不引入全局 snapshot 或新表。reader 对精确 Catalog URI 的同一份 bytes 校验 hash 并解析，保留旧文件供已有 reader 使用。
- `MarketDataService` 是唯一 Historical Bar reader；普通区间和分页用 Calendar/Session/lifecycle/rank1 证明所承诺窗口的每个端点，`actual_dominant` 只通过 `MainContractMap rank=1` 解析，identity、coverage 或物理可读性异常 fail-closed。维护 strict-read 用冻结目标端点精确读回，避免同一事务内第二次解析 Calendar。
- 默认关闭的 `app.preview` 只组合 Market/Newow routers、SuBing 历史 reference GET 与共享 read-only transaction，固定 code SHA / cutoff；不导入正常 app 或创建 Live/Alert/EOD/provider。候选 Web 精确白名单代理到 8010，只有既有 health/current-events 两项 GET 到受监督的 8000，并显示独立来源与时间口径；启动入口与 fixture 验证见 `TESTING.md`。
- Web 只消费 typed Market/Alert API，不计算策略、建仓或清仓。
- Market WebSocket 先订阅再读快照；快照、state 更新和单连接定时恢复读取在同一有界后台入口执行，每次在 worker 内新建、使用并关闭 Session 与同步 Redis。每进程最多四项读取，满额立即失败，无无界队列；调用取消后仍待实际 worker 结束才释放额度。内部 Bar Pub/Sub 携带物理合约，详情连接只转发与当前交易日/owner 一致的 Bar，并在 owner 变化后先 reset；定时恢复保留 `realtime/post_close` 来源，盘后延迟完成 Bar 不冒充 tick 实时。Pub/Sub 与发送继续在事件循环执行。
- `chart.vue` 只挂载 `MarketDetailPage`。无 `view` 旧链接按 overlay 明确迁移到 HTDY 或 Free，保留合法品种、序列、合约、周期与定位；参数缺省使用 actual_dominant/15m，非法组合拒绝并提供恢复入口。首页普通进入仍为 Newow 趋势日线，Event 经统一身份构造器精确定位。工程与用户视觉验收状态见 `STATUS.md`。
- Newow P1–P6 active 代码路径在图中以实线表示：`MarketDataService` 后的 completed `1w/1d/60m` reader 取得物理 owner 区段和同合约 warm-up，typed adapter 输出主状态、`BUILD/CLEAR` Action 与 `quantity_effect=none` Hint；MACD display adapter 只把同一 owner Bar 送入通用 MACD kernel，并保留参数/hash/点级状态。sectioned product service 负责统计截止、来源事实、snapshot/cursor 验证、有限进程内复用和有界重型执行，`GET /api/v1/market/newow/strategy-detail` 只做 typed 序列化；无 DB 的 `product-capabilities` 在 reader/service 前收窄当前发布面，Web 同样据此显示 staged combinations。三周期代码存在不等于当前全部开放；频率、品种、section 和输入质量政策以 `product_release` 的版本化合同 `capability_contracts.json`、派生常量及 capability 响应为准，本文不复制逐批扩展名单。Release 不代表 Runtime promotion、OOS、原站完整 parity 或真实工作站验收。
- Newow 快照共用 reader、section service 与 MarketDataService，但保留不同政策：日线默认在最近 20 个权威已完成交易日内选择经验证的可读截点；周线同时依据发布状态决定当前/待更新/失败；显式历史快照提供人工恢复入口。所有面板绑定同一 as_of 与 snapshot token，展示实际数据日期和待更新状态；身份、映射、数据损坏或未知错误不得伪装成普通缺数而自动跳过。
- Newow readiness CLI 经共享 reader/owner validator/MDS 枚举与逐合约读取依赖；纯 `ContractWarmupPlanner` 与维护器共用精确候选 scope/count/hash。matrix 复用实际 section service；只读事务使用 `app.db.readonly.readonly_transaction`，不组合 provider、metadata writer、maintenance apply 或 Redis。
- `au-calendar-correction` 只组合已捕获来源文件、共享 Session 规范化与 Catalog 事务；默认只读规划，显式 apply 仅更正一个已确认 Calendar 字段并独立读回。不依赖维护执行器、provider、Canonical writer 或 Runtime；固定身份与失败边界见 `DATA_CENTER.md`。
- `ReferenceTradeProjector` 是无网络、无 DB、无 Redis 的纯 Decimal 投影，只按同策略、周期、物理合约、区段及版本精确配对主动作。它输出 OPEN/CLOSED/ROLLOVER_INTERRUPTED、明确统计窗口和乐观摘要，不创建或代表 Position、Order、Account、Execution、Fill、AlertEvent、PnL 或 Ledger。
- Newow 解释层显式携带各输入周期 `bar_end`、请求 `as_of`、规则身份和证据状态；解释与 Hint 不得反向改变主动作。照妖镜重绘图层、五窗口页面比较器及其样本末理论平仓与 ReferenceTrade authority 隔离。
- `/market/chart?view=newow` 以单一 Newow 控制器承载趋势、震荡、主升浪 × `5m/15m/30m/60m/1d/1w` 当前支持范围，并按 capability 只消费当前开放子集；请求切换使用 generation/Abort 隔离，资源按 section 独立呈现，兼容事实不足时显式降级。Web capability 以显式版本表统一校验，保留每版精确 stage、周期与品种顺序，不把未知版本回退成当前版本。HTDY、SuBing 与 Free 的读取和 Marker authority 不变。
- `MarketHomeOverviewService` 保持generic completed D1/W1唯一计算入口；Newow摘要和普通参考收益复用现有resolver/service。`HomeRecovery` 是正式 `.derived/newow-home.json` 唯一发布执行入口；默认关闭的 `home-projection` 受监督任务在明确启用后自动对账，盘后不再同步回放摘要。正式CLI只读回该所有者结果，显式开发输出在Canonical外通过同执行模块隔离构建。
- 首页概览及 `/market/newow/home-projection` 只读同一持久资产与轻量源版本；缺失不现场计算。全部板块、排序、趋势/震荡切换和展开在浏览器本地完成，completed 1m报价独立更新。
- 持久投影使用`home_source_identity_v2`：保守历史和候选缺失范围的Catalog行修订、完成目标、规范化周发布选择及配置/公式身份；未来无关元数据不影响已确认历史，历史修订不漏检。工作锁/有界原子journal、子进程120秒硬截止、父存活握手及源前后核对保护发布，失败保留完整lastgood；缓存图遍历也受字节/节点/时间边界约束。派生失败不改行情维护结论，不创建源修复或通知。恢复预算和只读delivery元数据见`market-home-overview` canonical。
- 受监督 after-market 在既有 `HistoricalDataManager` 中选择 Catalog-bounded `daily` 范围；公开 update 的 full 语义不变。schema-v3 `current_run`、日志和 health 都是观测面，不是 checkpoint、发布权威或数据完整性证明。
- 每周审计是独立的 `operational_full_history` 只读 adapter：复用 operational 选择、Catalog/Canonical audit 和同一 maintenance lock，只写本地审计状态。`components.weekly_audit` 在现有服务 overall 计算后附加；它不调用 provider/writer/Redis/notification，不改变 MarketDataService、Canonical/Catalog authority 或 Market Home projection 开关。
- `/market` 的市场/消息 Tab 分别消费 overview、`GET /api/runtime/health`、有界历史 Alert Events 与独立 completed 1m 报价。首页成功快照在详情往返间复用，失效后后台刷新；消息不阻塞市场。首页只允许一个 server 固定 operational Scope 的批量 WebSocket，无 per-product HTTP 或写入；详情原有单品种 WebSocket 不作为60品种 fanout 使用。
- 分钟报价 overlay 使用现有 Live/Calendar/Session/MainContractMap 与 MDS 读取能力，先订阅后快照，按交易日/物理合约身份重建并处理同日 availability 恢复；同合约昨收涨跌幅由后端 Decimal 计算。它不覆写 completed D1/W1 overview，不让 Redis 成为历史行情 authority，也不把休市、断线或历史收盘标成 tick 实时。
- 消息历史是 registry-owned immutable Event 的有界日期/规则/品种查询与稳定游标投影；事件生成、尝试通知、实际收件分开，不新增 Event writer、删除/重发、Scope 或通知入口。
- V2 的 `active_products.txt` 定义 57 个研究品种，`operational_products.txt` 定义 Market/Alert Runtime 范围。数据和策略入口共用退役名单。
- Alert 独立于 Market Catalog。一个 `single Alert Runtime` 按 Rule dispatch 到 HTDY `first_seen` 与 `SubingThs15mEvaluator` `exact`，不新增进程。SuBing 只使用同物理 rank1 合约的 completed `actual_dominant` 15m；首次/换月重建经 `MarketReadService -> MarketDataService` 取得同合约 lifecycle Canonical prefix，再严格合并当日 completed Live，缺 history 即 fail-closed；Event 持久化后最多尝试一次 transport。
- Web 的正式 SuBing `S↑/S↓` 只来自 immutable Event，通用 Overlay 不增加 SuBing（`no SuBing overlay`）；API、Web 与 formatter 不复制公式。独立历史参考服务经现有 `ActualDominantResearchSegmentLoader` 和 `MarketDataService` 获取完整主力区段、物理生命周期 Bar 及 coverage，复用同一个 Kernel 后进入纯 Decimal 参考投影。`GET /api/v1/market/{symbol}/subing/reference` 提供单品种只读响应，进程内单并发、30 秒协作式预算；输入 hash 绑定游标、统计与信号，历史参考不依赖 Alert Rule/Scope、Redis 或 Event 写入。
- 默认关闭的 Live recovery worker 属于既有 Market Runtime；复用 RQData adapter、Session 与聚合器，
  只向 Redis Live 原子提交缺失 observation 和恢复水位。MarketReadService 将水位随 Alert window
  传递；同 Runtime root 的 Live 最终提交与 Alert Event/send 通过品种级 OS 锁串行化。只读 readiness
  CLI 复用这些读取与 coverage 入口，不组合 evaluator、downloader 或 transport。
- 0044 只创建 disabled + empty-scope Rule；0045 只把 RQData 1m 首根标签规范化为 `(start, end]` 排他 start。首次 operational × 15m activation 只在精确 0045 使用专用锁定、单 commit、readback seam。
- EMA21 10K slope 是纯函数 primitive，不连接 Runtime、Alert 或周期级正式因子。

## 策略中心

策略中心通过三个领域适配器投影已保存内容。目录与能力查询可独立于运行来源读取。每个 API 进程对每个领域最多发起一笔运行或结果读取，领域超时后保留独立状态并等待原读取释放资源。牛哇正式结果沿用盘后凭证校验，历史审计引用保留原计算序号和截止时间。Compute Registry、市场读数和领域状态推进继续由其原有模块负责。

## 统一参考交易的独立生命周期

`app.reference_trading` 已有历史 build/resume/rebuild、前向 capture/recovery、revision/checkpoint 仓储、
查询 API 与 Web 消费路径。`historical_replay` 和 `forward_observation` 身份、输入及起点不同；
纯 Newow/SuBing 页面投影与持久化 stream 也不能仅因都显示“参考交易”就合并事实。
当前参考交易计算范围仅牛哇。统一 `recording_scope` 同时约束前向调度、Inbox 新投递、历史自动刷新和 active 健康读取；HTDY/SuBing 的旧流与原件保留但不继续计算。两者主图只消费独立 AlertEvent/指标，HTDY 的快期记录仍是账户事实。
显式 activation、reconciliation、worker entry 和恢复入口具有独立用途；HTTP 路由存在不证明生产
bootstrap 或 worker 已启用。当前生产状态与未完成验收见 `STATUS.md`。

Reference 的事务来源与恢复 receipt 校验由 `transaction_guards` 提供，仍在 repository 原事务和锁内执行；
checkpoint/watermark 使用纯工具。Newow reader/service 由 `newow.composition` 组装，
HTTP、snapshot 与 readiness 显式保留各自质量、缓存和预算政策；HTTP 展示转换位于 `api.newow_presentation`。

Runtime 的 launchd、文件快照及心跳身份读取位于 `app.runtime_identity`；安全配置读取位于
`app.private_settings`，专项恢复入口只组合政策并适配既有错误。共享依赖纳入 Runtime 与有界恢复执行指纹。

## 新苏冰固定参数历史研究

V2纯新包 `guiyi_quant.new_subing_v2` 复用不可变输入类型与行情适配器，独立维护阶段、分层账户与身份；
快照、背离扫描和输入校验共用显式版本 `new_subing_common_v1`，Profile 与执行引擎分别维护；
逐prefix指标准备不缓存账户状态。新脚本只读重测并验证V1输入/执行事实哈希，既有结果库与页面区分版本和两档本金。
V2合同见 [NEW_SUBING_STRATEGY_V2.md](NEW_SUBING_STRATEGY_V2.md)；V1公式与结果保持原样。

`MarketDataService -> app.market_data.new_subing_research -> guiyi_quant.new_subing / new_subing_v2`
提供同物理合约 lifecycle 指标前缀、completed 多周期决策与后续1m双向整数手研究模型。
成本、限价与多空保证金来自独立冻结的 RQData facts，缺事实不回退。
离线 CLI 写任务结果；`app.new_subing_research.store` 的精确 SHA index 是结果读取入口，
只读 `/api/v1/research/new-subing/*` 与 `/research/new-subing` 不导入 provider 或运行研究。
本链没有生产数据库、Paper账本、Alert Rule、Live订阅或订单传输依赖；旧苏冰算法和 JM Paper
保持既有身份。V1业务与时序定义见 [基线合同](NEW_SUBING_STRATEGY.md)，V2见上文独立合同。

## Preserved seams

Canonical/Catalog、`DatasetKey`、Trading Calendar/Session、`MainContractMap`、Live/Historical isolation、Newow ReferenceTrade、Alert Application Domain 与 Runtime authorization 保持分离。Market Home projection 与 Newow ReferenceTrade 都不改变行情 authority；ReferenceTrade 是新只读产品身份，不恢复已退役 Historical Projection、账户或策略 Event。Alembic migrations 是 schema lineage，不是已退役域的 active application dependency。

### Market 详情入口迁移

`/market/chart` 统一挂载 `MarketDetailPage`。无 `view` 时：`overlay=htdy` 映射 HTDY，
`overlay` 缺省或 `none` 映射 Free；symbol、series_kind、contract、frequency 保留并校验。
缺省 series_kind 使用 actual_dominant，缺省 frequency 使用 15m，不依赖旧浏览器偏好或变为趋势日线。
指定合约必须匹配 symbol；非法、重复数组型字段、未知 overlay 和 view/overlay 冲突明确拒绝。
旧无 view 且 overlay 缺省/none 时，合法 actual_dominant + 15m 的 focus_bar_end 迁移为 Free 精确 Bar 定位，
不生成 Marker；HTDY actual_dominant 各正式周期保留 exact Bar focus。其他不支持的组合或非法时间明确拒绝。
有效迁移以 replace 规范化地址，不增加历史条目；导航取消、更新或销毁后的旧迁移不得激活旧行情身份。

首页普通品种仍进入 Newow 趋势日线；HTDY 与 SuBing Event 使用明确 view 和精确 focus。
品种选择位于统一导航，数据失败时仍可用；更换品种清除不兼容 contract 和 focus。
成功态保留 TopBar → Quote → ViewNav → workspace 顺序。盘后 last_failure 独立披露为最近盘后更新失败，
不隐藏最后有效 Canonical 报价，不将盘后失败误报为数据正常。
旧页、专用 toolbar/sidebar、旧路由构造器及其偏好读写已删除。统一详情偏好保留旧值迁移：
旧 chart v9 值迁移为 Free 周期与指标偏好；已有详情 v1 偏好按既有路径升级，
不选择旧页、不决定旧无 view URL 行情身份。


### 连续交接 Runtime

`market-feed -> Redis source observation Stream -> Live confirmation/aggregation -> Redis completed observation Stream`
是新拓扑的 transient observation 链。Alert 与 Reference 使用持久 cursor 消费；Canonical/MDS、策略公式、Scope 与通知
one-shot 身份不变。稳定 service-bindings 按服务固定发布根/commit/tag/代次；稳定 dispatcher 不再要求业务服务同根。
候选只读预热、旧版收尾、OS 独占锁、新代次核对、进度现场读回组成单机交接 seam，避免引入消息平台或第二正式 API。
部署与首次迁移见 `deploy/README.md`。旧一根模式仅在 registry 不存在时兼容，corrupt registry 不回退。

## 本地 Paper 试点依赖

JM Paper CLI 复用 MarketDataService 的 verified Canonical 与既有 Newow 原动作，使用版本化
因果目标适配；`guiyi_quant.paper` 负责纯 Decimal 风控、模型撮合和事件重放，
`app.paper.ledger` 在专用本地 PostgreSQL 保存不可变命令与事件。
本域不接 Alert、Redis、普通 API 启动、Broker 或后台 Runtime；不改变 ReferenceTrade。
领域合同与恢复边界见 [PAPER_PILOT.md](PAPER_PILOT.md)。

## SimNow 账户只读准备

`scripts/broker/simnow_readonly.py` 是独立交互式、一次性原生CTP客户端，使用可选隔离SDK，
不导入普通API或策略Runtime，不调用交易/结算写接口。读取只保存本地私有JSON，不写生产数据库，
不把原生持仓压入一手政策或重建模型Fill。两轮完整相等只证明有界稳定，不提供原子快照或Ledger对账；
环境及合同见 [SIMNOW_READONLY](SIMNOW_READONLY.md)。

## HTDY离线账户执行

`app.htdy_execution` 复用operational loader与原信号适配器，显式进入
`guiyi_quant.htdy_account_execution` v2纯状态机；显式账户/合约/报价/Session事实进入风控，
`LocalStore` 原子提交命令、预留、状态与惰性提案。没有Broker transport、Web路由或持续Runtime依赖。
冻结v1仍是原政策基线，新账户语义只在v2；公式、Alert及ReferenceTrade不依赖该账户模块。
合同见[HTDY执行规则](HTDY_SIMNOW_V1.md)。

## SimNow受控请求适配

`guiyi_quant.simnow_execution` 显式注入已登录CTP API及HTDY账户LocalStore，以私有发送journal先领取再调用。
原生回调stage后drain写账户事实；账户writer锁与独立发送journal分离，SDK依赖不进入API服务环境。
没有Alert/Runtime/路由挂接，原只读CLI保持只读。事实与执行边界见[适配合同](SIMNOW_EXECUTION.md)。

## SimNow一次性受控宿主

`scripts/broker/simnow_controlled.py` 在隔离SDK环境中组合既有Probe、原生gateway、执行适配器和本地journal。
`app.simnow_controlled_market.MarketBridge`仅只读组合共享MarketDataService/Calendar/Session和HTDY验证器；SimNow盘口只作owner批准的执行输入，不进入历史或策略。
`inventory/finance/evidence/host`负责稳定两轮回读投影、实际单笔费用证明、原生权益区间收益及有界动作预算；无法证明的费用、现金流或外部事实保持待核。
无API路由、launchd或持续Runtime挂接，原只读CLI保持独立。合同见[受控执行](SIMNOW_EXECUTION.md)。

## SimNow独立持续宿主

`scripts/broker/simnow_supervisor.py` 在隔离SDK环境组合单一账户锁、信号队列、四库账本与连接预算；
`scripts/ops/macos/simnow-service.py` 提供独立服务的准备、安装和身份校验。observe只读观察，
manage/trade实现有各自执行限制，不能由observe运行推导交易开放。共享行情仍经
`app.simnow_portfolio_market` 与既有MDS/Calendar/Session入口，原生盘口不写Historical Canonical。
当前启用模式、exact版本和自然验收以 `STATUS.md` 为准；合同见 [SIMNOW_EXECUTION](SIMNOW_EXECUTION.md#全品种持续宿主simnow_continuous_v1)。

## 模拟交易中心

`app.simulation_center` 从专用 PostgreSQL 读取柜台证据。独立 `services/newow-vnpy/simulation_observer.py`
复用 VeighNa EventEngine、MainEngine 和锁定版 CTP TD 接口。每个 SimNow 账户对应一个原生目录和账户写入者。
市场事实、回测及旧模拟归档沿用各自入口。当前候选为账户观察，执行和迁移条件见
[模拟交易中心设计](../openspec/changes/add-simulation-center/design.md)。

## 快期模拟执行与监控

`guiyi_quant.tq_simulation` 复用 HTDY 账户 reducer，独立 provider 身份隔离旧账本。API 环境的 `app.tq_simulation_market` 通过私有 stdio 复用既有 PortfolioMarket/MDS，SDK 独立环境只构造 TqKq。发送意图、native 身份与不可变原始快照持久化在源码树外；唯一 worker 持续更新并对账。具体合同见 [TQ_SIMULATION](TQ_SIMULATION.md)。

`/api/simulation/monitor/*` 只读 worker 原子投影；overview 的完整权益历史以只读 SQLite 读取同账户 `accounts/<account_id>/dispatch.sqlite`，校验账户/profile 并精确截止于该投影已发布的权益尾点，不读取尚未发布的新尾点。历史无法核验时仅曲线明确不可用，账户监控保留。不创建 SDK 或交易操作。Web 模拟交易 Tab 和 HTDY 快期记录消费此入口；旧 `/api/simnow/monitor/*` 不再挂载，旧 SimNow 历史原件保留。

## 苏冰16品种共享 Paper 模型

`app.subing_portfolio_worker` 从 MDS 取得物理合约与预热输入，消费既有 completed ObservationStream。`PortfolioJournal` 按分钟提交不可变事实与共享账户状态。16 品种共享资金，每品种最多一手；事实中断时保留保护义务，换月需显式处理。历史14品种和单JM账户按原身份重放。工作台的持续模式读取已提交快照，历史模式读取登记回放，本地研究对照可直接导入。详细合同与启动恢复入口见[苏冰共享模型](SUBING_DEVELOPMENT_MODEL.md)。
