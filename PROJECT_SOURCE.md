# 归一量化稳定产品面

本地优先、单用户、面向国内期货的 PC 工作站。产品服务于个人看盘、策略验证、模拟观察与人工复盘。行情、公式、回测、账户、人的记录分别有自己的来源。当前 `auto_order=false`。已发布版本、实际运行账户和业务水位见[当前状态](STATUS.md)。

长期允许按人工 Gate 分阶段评估 `研究观察 → Paper → Shadow → Broker Read-only → 订单草稿 → 人工确认 → 半自动 → 受控自动`；这不是当前能力或晋升授权。AI 可自动研究，不能自动晋升、修改 active 策略或决定真实账户持仓。苏冰课程 Knowledge Foundation 属于独立 AutoTrade 项目，不在本仓库维护课程开发计划、代码、私有数据或 Runtime 依赖。

Web 产品支持范围仅为 PC 浏览器；显示与交互验收遵循 [开发规范](docs/DEVELOPMENT.md#web-支持与验收范围)，不维护手机适配要求。

## 个人工作台

主导航和页面选择器共用四个入口。打开工作台回到最近的有效图表。查看账户、定位成交和打开旧书签保留各自的来源身份。详见[工作台交互合同](openspec/specs/workstation-ui/spec.md)。

| 入口 | 默认页面 | 常用操作 |
| --- | --- | --- |
| 看盘 | 图表工作台 `/market/chart` | 切品种与周期、核对来源、保存观察。更多工具中有画线、品种计划和观察回看 |
| 交易 | 两户同屏 `/simulations?source=overview` | 分别核对苏冰、火天大有的账户概览、持仓、成交和绩效 |
| 复盘 | 待复盘 `/trade-journal` | 跨交易日查未归案成交，再处理交易案例和复盘总结 |
| 研究 | 策略库 `/strategies` | 回测 `/backtests`、验证 `/backtests?view=experiments`、研究档案 `/research` |

顶栏运行状态进入 `/workstation` 查看进度与异常，设置进入 `/system` 核对资产、质量、服务身份、维护与日志。图表沿用 Quant Chart，指标计算沿用 Quant Core。人工观察由交易复盘中心保存。

## Market Web

- 研究和运行名单各含 43 品种。市场搜索、行情区间、自选与现役策略入口排除退役品种，旧书签显示退役状态。历史查询按原策略、行情或账户记录身份保留。见[品种退役合同](openspec/specs/product-retirement/spec.md)。
- `/market` 提供列表、扫描与合约选择，`/market/chart` 汇集自由看盘、火天大有、牛哇参考。
- Web 隐藏主连入口，仅保留真实主力及已有指定合约。旧 `series_kind=continuous` 链接在请求前迁移为真实主力，保留品种、视图与合法周期，清除旧合约及记录定位，替换地址并提示；旧显示偏好只迁移序列。不匹配当前序列的统计不展示。底层 continuous API、行情与内部研究能力保留。
- 市场首页提供行情列表、扫描和合约视图，品种目录、运行健康、分钟行情与研究数据各自读取。浏览器不推算策略状态。
- 板块筛选与排序在浏览器完成。分钟报价由批量 WebSocket 更新，按物理合约区分昨收和当前价格。
- 自由看盘与火天大有可显示匹配的只读委托和成交。进入牛哇时清除这些账户标记。未开放的周期只展示可用的价格预览和缺口原因。
- 正式 Market 详情提供自由看盘和牛哇指标；用户可选择趋势、震荡、双策略或主升浪的本地回测结果，同一回测的成交、仓位、已平仓净盈亏及结算供主图、提醒、决策锚点与波段路径使用。策略和指标单独计算。成交按品种、策略和周期精确匹配最近完成的回测，终笔平仓提示读取该回测已记录的每笔净盈亏。指标与回测成交独立加载。见[工作台合同](openspec/specs/workstation-ui/spec.md)。
- 盘中行情图层使用米筐已完成分钟 K 线，日线和周线从 Canonical 读取，四副图按需复算。实时详情只显示经确认的行情及其可用状态。
- 现货参考价标明来源和日期。米筐及生意社的现货报价仅用于参考和同日基差，不能替代期货 K 线、主力映射或成交依据。

自由看盘和火天大有六周期（5m/15m/30m/60m/1d/1w）成交量采用 `subing_volume_tier_display_v1`：保留红绿柱，本根量相对同物理合约、同计算段的前一根已完成量，2≤倍数<3在柱顶显示蓝色圆点，倍数≥3显示紫色菱形；低档、无前根、零分母、质量中断及未确认输入不标记。不恢复成交量说明文字、按钮或弹窗。这是独立展示扩展，不修改仅30m分档的研究因子、预警规则或策略动作；牛哇保持现有成交量展示。

多周期波段路径使用独立展示身份 `guiyi_futures_historical_path_v1`。历史双线与周期样本仅限同物理合约、同计算段，普通参考和 trueup 样本分离；保持公开 v3.4.49 的周期与剩余价格幅度估算，不修改策略或参考收益。剩余时长与预计日期分别验证：日期基于快照行情交易日，通过 MarketDataService 的 Catalog 日历和 Session 证明逐日推进（最长366个自然日），不使用浏览器日期或星期推断。缺历史日历前缀不估算时长；缺未来证明只保留时长及原因；历史快照没有当时捕获的日历身份不借当前日历补日期。日期证明参与快照缓存身份，旧路径身份不视为新模型。无有效 ETA 日期时只画持有清仓目标或空仓吸筹参考，不生成预计日期端点或未来持仓背景；没有同身份止损来源不展示止损距离比。

自由看盘单图可在「指标 → 指标与图层」独立启用[苏冰量价共振](docs/INDICATOR_KERNEL.md#苏冰量价共振)，默认关闭。主图标注每次已确认的 MACD 交叉、EMA21 方向和前量倍数。悬停可查四周期同向情况和各自收盘时间。该图层只供看盘，不读取持仓或触发交易。

## 策略中心

策略库按系列展示策略卡片，也可切到对照表。详情分为策略介绍、图解交易、历史表现、模拟表现，技术详情保留原始信号、范围、运行与版本证据。卡片折线仅示意规则。火天大有图解使用所选 Paper 账户最近一笔日内完整开平仓和同一合约的留存分钟行情。跨交易日记录查模拟交易中心。

`/api/v1/strategies` 提供目录、版本、能力、运行和证据引用。目录生命周期、回测资格、部署和账户读回分别核验。详见[策略中心合同](openspec/specs/strategy-center/spec.md)。

- 牛哇有趋势、震荡、主升浪三套基础公式和一套组合策略。双策略复用趋势与震荡。四个目录身份均为 `ACTIVE`，历史实验单列资格。
- 火天大有 60m 为 `ACTIVE`。分开展示原公式回看、固定窗口末端信号研究和 FOUR644 本地模拟。原公式会重绘。
- 苏冰只登记 `subing_portfolio`。策略页与模拟交易中心读取同一个[15 品种共享 Paper](docs/SUBING_DEVELOPMENT_MODEL.md) 账户。通用回测不开放单品种新建。策略页保留[焦煤 JM 15 分钟 V5 + ATR](docs/SUBING_DEVELOPMENT_MODEL.md#焦煤独立研究)的四个历史回测编号供核验。[60 分钟课程复刻](docs/SUBING_DEVELOPMENT_MODEL.md#课程复刻研究)仅用于离线研究，未加入策略目录或共享账户。
- BD 和路遥系列策略已退役，原件离线保留。看盘指标不自动成为可执行策略。

## 回测中心

`/backtests` 提供 RQAlpha Plus 历史研究、增量 Run、逐笔回放与实验验证。回测与统计研究共用[火天大有组合](docs/research/htdy-shared-study.md)。按策略和数据组合显示研究资格，历史账户结果绑定独立 Run 与原生输入身份。详见 [回测中心合同](openspec/specs/backtest-center/spec.md)。

历史实验保留策略版本、数据修订、有效区间、实月、手续费、滑点、价格限制与换月规则。只在完成信号之后的可执行时点撮合。预热、时序或执行依据不足时标明缺项。查看历史期末持仓、已平仓净盈亏与当前账户时分别标出来源。页面参考、历史回测、独立样本外和前向记录各自评价。

## 模拟交易中心

交易页分别读取两个前向 Paper 账户，各自显示时点、估值和缺项，不合计资金。打开详情或切换来源只改变查看对象。

| 来源 | 入口与边界 |
| --- | --- |
| [火天大有 Paper](docs/research/htdy-paper.md) | `/simulations?source=htdy-paper&account=FOUR644` 独立前向账户。按日结和完整交易日看进度，另列同期回测差异。A、B、B_SECTOR 封存。 |
| [苏冰 Paper](docs/SUBING_DEVELOPMENT_MODEL.md) | `/research/subing-decision` 的持续模型。可按实际成交交易日、Run 和原始成交编号进入复盘。 |
| [期权买方](docs/research/option-buyer-tools.md) | 研究 → 验证 → `/simulations?source=option-paper` 只读核验独立前瞻账本，分别核对选合约、盘口深度、退出及费用。 |
| [SimNow](openspec/specs/simulation-center/spec.md) | 保留 `/simulations` 和原账户深链接，读取登记、柜台原件与权益采样。共享焦煤试点已退役。 |

账户走势可选近7天、近30天或完整留存历史；近期窗口按北京时间自然日筛选。默认聚焦波动，仅收起末尾连续相同的留存值，保留实际时间轴、最后变化与最新留存时点；可切换完整时间查看不变尾段。不更改账户事实，不跨缺失净收益或跨日净收益边界拼接曲线。

## 交易日志与复盘中心

`/trade-journal` 支持计划与版本、观察笔记、人工归案、操作时间线、五维案例、日周月复盘和经验库。苏冰 Paper 与火天 FOUR644 各按现役 Run 列未归案成交，可筛到账户、品种和交易日。来源缺证据时保留原因。逐笔定位使用苏冰原成交编号、火天原账本序号或 SimNow 原生身份。火天费用已含滑点，缺少逐笔已实现毛利时不计算案例净损益。建案例、关联同一持仓方向的开平记录和写下个人判断均由用户操作。已保存的快期历史证据保持原来源。牛哇参考交易与回测结果仅作研究对照。见[交易日志与复盘合同](openspec/specs/trade-journal-center/spec.md)。

## 统计与研究中心

`/research` 与原 `/research/statistics` 及任务深链接共用同一页面。提供已发布 Run 统计和原始证据下钻、因子与事件研究、同步截面及样本外方案。离线 AI 助手从已有研究生成带引用的假设草稿。后续样本外实验由用户确认并交给回测中心。详见[统计与研究中心合同](openspec/specs/statistics-research-center/spec.md)。

## 苏冰独立量化与 L.M.S 研究

`/research/subing-decision?mode=history` 属于研究中心，历史回放不提供当前成交归案。持续模型属于模拟交易。当前 15 个品种共享资金。工作台从 `/api/v1/subing-portfolio/status` 和 `/history` 读取持续观察与历史结果。新苏冰 V1/V2、焦煤日线、环境—需求及 LMS-inspired V1 已退出产品面，历史材料保留。L.M.S 作者计划和 Near405 继续独立研究。旧单 JM、14 品种与 16 品种的账目、持仓和退出义务保留原身份。

## Newow 与参考交易

正式图表的行情和四副图来自同一核验窗口。历史回看显示截止时点与修订身份。选择已完成的本地回测时，主图、交易列表、净盈亏和解释引用同一 Run。策略状态、页面参考、回测成交、模拟账户和真实账户不可互换。缺结果时保留可用行情与说明。

### 分阶段开放边界

1m 用于基础行情。5m、15m、30m、60m、1d、1w 的输入、可展示面板和可回测性分别核对。短分钟不得冒充 60m。行情已归档不说明 Plus、跨周期解释和所有交易窗口均可用。

后端以[能力合同](services/quant-api/app/market_data/newow/capability_contracts.json)和[发布范围](services/quant-api/app/market_data/newow/product_release.py)确定准入，[生成器](tools/generate_newow_capabilities.mjs)据此生成 Web 合同。旧能力查询路由已退出工作站。旧版开放名单与分批验收仅解释对应版本的历史资产。当前工作站的可用范围还受实际路由、行情覆盖及 Run 核验约束。

### 历史参考的解释口径

旧参考计算和持续刷新已退役。已保存的历史回放与前向观察保留各自身份。以下规则用于核对原始记录，详见[牛哇手册](docs/research/newow-v3.2.82/REPLICATION_MANUAL.md)和[产品参考交易合同](openspec/specs/newow-product-reference-trading/spec.md)。

- 主动作只有各策略自己的 `BUILD/CLEAR`；J、D1–D6、4/7/11、阶段、风险和结构信息是 `quantity_effect=none` 的 Hint。无主动作是有效策略结果，不能与 `EVIDENCE_REQUIRED`、`NOT_APPLICABLE` 或照妖镜重绘混写成“无信号”。
- 主升浪完整物理 owner 生命周期从黄带开始、此前无真实或 warm-up BUILD、首次黄转蓝时，允许输出经 reader lifecycle evidence 证明的 `CLEAR + INITIAL_CLEAR_NO_ENTRY`。页面标为“清仓（无入场）”，不制造 BUILD、ReferenceTrade、零收益、订单或账户事实；裁剪窗口与分页不承担生命周期证明。
- ReferenceTrade 是可从固定输入与版本重算的只读投影，不是 Position、Order、Account、Execution、Fill 或 AlertEvent。趋势使用慢线 B、主升浪使用 MA45 作阈值。工作站信号解释保留 `newow_gap_fill_price_v1`，建仓取阈值与有效 Open 的较高值，清仓取较低值。震荡沿用 BUILD Low/CLEAR High。价格与收益使用 Decimal，零手续费、零滑点，不推断手数、资金或真实可成交性。已保存的历史快照继续按原身份读取。
- 未清仓记录保持 `OPEN`；主力区段结束但没有 CLEAR 时为 `ROLLOVER_INTERRUPTED`，只使用旧物理合约、旧区段、同周期最后 completed Close 单列参考浮动，不伪造 CLEAR、不跨合约或跨频补价、不计入 CLOSED 统计。
- 多周期解释必须携带各输入周期 `bar_end` 与快照 `as_of`，不能用未来完成的周线回填历史 60m 决策。`display_window` 与显式 `performance_since/performance_through` 相互独立；缩放或分页不改变参考交易身份与统计。
- 五窗口页面比较器保持独立页面身份；其同 Bar Close、样本末理论平仓或参数排名不能写入三策略 ReferenceTrade、主动作或正式图表参数。照妖镜保持 `repainting=true / formal_signal_eligible=false`，只供回看，不进入交易、收益或历史当时可知事实。

私有选股、排名与诊股原文均为 `UNKNOWN / OUT_OF_SCOPE`。研究评分与解释提示不自动成为策略条件。

## 指标

- EMA、MACD、ATR 与 Range Detector 是通用指标，不拥有策略、下单或 Alert 语义。
- 自由看盘指标库提供独立可选、默认关闭的 BDMA（20）主图和 BD（28）副图，沿用统一行情与图表指标合同，仅用于看盘观察。见[图表指标合同](openspec/specs/chart-indicator-system/spec.md)。
- EMA21 斜率只保留 10K primitive：输入恰好 10 个 EMA21 值，以首尾差除以 9 个 bar interval，再除以当前 EMA21，输出 bps/bar。
- Range Detector 只允许 `range_detector_readonly_display`，不能作为正式策略、Alert 或 Runtime 输入。
- 自由看盘可选“震荡／趋势”研究显示（30m/1d），使用独立 `subing_dynamic_range_v1`；完整物理前缀计算、逐根不可回写边界，仅 Historical Canonical，Live 未归档部分留空。向左分页校验来源后补充历史点，不作为正式入场过滤器；合同见 [震荡因子](docs/research/subing-range-factor.md)。

## HTDY、苏冰与站内消息

HTDY 指标和原始公式保持 observation-only。60m 固定一手双向离线规则及输入适配见
[HTDY SimNow](docs/HTDY_SIMNOW_V1.md)，模拟账户与柜台证据沿各自账户合同读取。苏冰研究公式和 Paper 成交有各自的身份与记录。

牛哇四副图随看盘请求按已完成行情复算。旧策略参考计算已退役，历史参考记录保留。旧 HTDY 与苏冰参考流、预警事件、投递记录和发布凭证保留为审计原件。当前应用退役 Alert 及 PushPlus，盘后失败通过运行状态与日志查阅。

## 数据与稳定入口

`/system` 提供数据资产、数据质量、数据维护、系统服务、版本管理和日志审计。数据资产查询 Catalog 的物理合约、交易日、当日主力映射、Session 和月分区。数据质量以物理合约逐日核验七周期端点。数据维护读取盘后进度和已留档的人工维护回执。行情更新和修复沿用现有 CLI。详见 [数据中心](docs/DATA_CENTER.md)。

```text
RQData -> staging + hard validation -> Canonical Parquet
       -> 八表 Catalog + MainContractMap -> MarketDataService
       -> Market Web / indicators / HTDY 研究 / 苏冰模拟
```

- RQData 是唯一期货行情外部事实源，Canonical Parquet 是唯一 active Historical Bar 存储，PostgreSQL 不存 Bar。
- 盘中正式来源为 RQData `bar_<contract>` 实时推送的已完成 1m，经物理合约、交易日、Session 和接收时间校验后进入 Live。5m、15m、30m、60m 由同物理合约、同 Session 的完整 1m 桶聚合。历史补取的分钟只用于展示与预热，盘中新决策由符合既有准入条件的新源完成观察触发。旧 Tick 来源、事件和决策原件作为历史审计证据保存。
- RQData `1m` session 首根时间是首根 `bar_end`；adapter 必须先减一分钟，将其规范化为统一 `(start, end]` 的排他 start。Canonical 仍只有一个 V2 当前事实，不并行创建 data-version。
- V2 的 [研究清单](data/universe/active_products.txt) 定义 43 个研究品种，[运行清单](data/universe/operational_products.txt) 独立定义持续 Runtime 授权。[退役清单](data/universe/retired_products.txt) 与历史研究样本均不用于新增订阅。
- 物理 Dataset 只有 `continuous` 与 `contract`；`actual_dominant` 只通过 `MainContractMap rank=1` 有效区间拼接。
- `MarketDataService` 是 Historical consumer 的唯一入口；Redis Live 只承载当日 observation，不能提升为 Canonical。
- 同物理 contract 的上市有效期内真实 warm-up Bar 可与 rank1 required Bar 共存；它不改变 actual-dominant owner，且任何越界/非 session Bar 都 fail-closed。唯一维护入口是 hash-locked `data contract-warmup`：dry-run 只读，真实 RQData/Canonical apply 必须在 `AGENTS.md` 定义的交办范围内；数据补全或历史候选闭环无需逐批人工批准，由执行者冻结并校验 exact plan hash。

HTTP 边界以 [API 实际注册](services/quant-api/app/main.py) 为准。运行健康只读，牛哇历史实验由回测中心展示。旧消息及通用参考交易查询不再作为工作站入口。统一 CLI 为 `uv run --project services/quant-api guiyi`，子命令为 `data` 和 `runtime`。离线批量研究使用[共享启动器](docs/DEVELOPMENT.md#离线批量研究)。
