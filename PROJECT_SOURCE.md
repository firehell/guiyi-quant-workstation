# 归一量化稳定产品面

更新时间：2026-12-04

归一量化是本地、单用户的国内期货研究工作站。稳定产品边界允许可信行情、Market Web、Newow 只读策略与参考交易、通用指标、HTDY/苏冰研究观察与人工判断，以及独立 CLI 的 JM 本地 Paper 试点；当前不提供自动交易、实盘下单、Broker 账户管理、SaaS、多用户权限或 AI 自动晋升。所有图表和参考交易都是研究观察，`auto_order=false`。Paper 模型订单、成交和账本不接入现有页面事实；合同见 [Paper 试点](docs/PAPER_PILOT.md)。具体代码、Release 与 Runtime 是否已经具备这些能力，仍以代码、测试和 `STATUS.md` 为准。

长期允许按人工 Gate 分阶段评估 `研究观察 → Paper → Shadow → Broker Read-only → 订单草稿 → 人工确认 → 半自动 → 受控自动`；这不是当前能力或晋升授权。AI 可自动研究，不能自动晋升、修改 active 策略或决定真实账户持仓。苏冰课程 Knowledge Foundation 属于独立 AutoTrade 项目，不在本仓库维护课程开发计划、代码、私有数据或 Runtime 依赖。

Web 产品支持范围仅为 PC 浏览器；显示与交互验收遵循 [开发规范](docs/DEVELOPMENT.md#web-支持与验收范围)，不维护手机适配要求。

## Market Web

- 研究和运行名单各含 43 品种。市场搜索、行情区间、自选与现役策略入口排除退役品种，旧书签显示退役状态。历史查询按原策略、行情或账户记录身份保留。见[品种退役合同](openspec/specs/product-retirement/spec.md)。
- Market 页面为 `/market` 与 `/market/chart`；苏冰共享 Paper 工作台为 `/research/subing-decision`。
- Web 隐藏主连入口，仅保留真实主力及已有指定合约。旧 `series_kind=continuous` 链接在请求前迁移为真实主力，保留品种、视图与合法周期，清除旧合约及记录定位，替换地址并提示；旧显示偏好只迁移序列。不匹配当前序列的统计不展示。底层 continuous API、行情与内部研究能力保留。
- 市场首页提供行情列表、扫描和合约视图，品种目录、运行健康、分钟行情与研究数据各自读取。浏览器不推算策略状态。
- 板块筛选与排序在浏览器完成。分钟报价由批量 WebSocket 更新，按物理合约区分昨收和当前价格。
- 通用 Research Overlay 仅 `none | htdy`；Newow 使用自身 typed API 和 Workspace 图层，不注册为通用 Overlay。SuBing 的正式 `S↑/S↓` marker 只来自 Event；HTDY 与 SuBing 主图不展示参考交易或收益，也不加载历史参考回放。图表设置保留通用 EMA、MACD、Range Detector 与合约控制。
- 正式 Market 详情提供自由看盘和牛哇指标；用户可选择趋势、震荡、双策略或主升浪的本地回测结果，同一回测的成交、仓位、已平仓净盈亏及结算供主图、提醒、决策锚点与波段路径使用。策略和指标单独计算。成交按品种、策略和周期精确匹配最近完成的回测，终笔平仓提示读取该回测已记录的每笔净盈亏。指标与回测成交独立加载。见[工作台合同](openspec/specs/workstation-ui/spec.md)。
- 盘中行情图层使用米筐已完成分钟 K 线，日线和周线从 Canonical 读取，四副图按需复算。实时详情只显示经确认的行情及其可用状态。
- 策略详情不显示模糊的“全历史策略效果”，不把账户收益、持仓、订单或成交混入参考交易，也不恢复已退役策略事件。首页独立模拟交易监控可只读展示 TqKq 账户事实；历史 ReferenceTrade 仅供原资产与复盘读取，工作站无回测时不从策略动作推断仓位或收益。

自由看盘和火天大有六周期（5m/15m/30m/60m/1d/1w）成交量采用 `subing_volume_tier_display_v1`：保留红绿柱，本根量相对同物理合约、同计算段的前一根已完成量，2≤倍数<3在柱顶显示蓝色圆点，倍数≥3显示紫色菱形；低档、无前根、零分母、质量中断及未确认输入不标记。不恢复成交量说明文字、按钮或弹窗。这是独立展示扩展，不修改仅30m分档的研究因子、预警规则或策略动作；牛哇保持现有成交量展示。

多周期波段路径使用独立展示身份 `guiyi_futures_historical_path_v1`。历史双线与周期样本仅限同物理合约、同计算段，普通参考和 trueup 样本分离；保持公开 v3.4.49 的周期与剩余价格幅度估算，不修改策略或参考收益。剩余时长与预计日期分别验证：日期基于快照行情交易日，通过 MarketDataService 的 Catalog 日历和 Session 证明逐日推进（最长366个自然日），不使用浏览器日期或星期推断。缺历史日历前缀不估算时长；缺未来证明只保留时长及原因；历史快照没有当时捕获的日历身份不借当前日历补日期。日期证明参与快照缓存身份，旧路径身份不视为新模型。无有效 ETA 日期时只画持有清仓目标或空仓吸筹参考，不生成预计日期端点或未来持仓背景；没有同身份止损来源不展示止损距离比。

## 个人工作台

打开工作台默认进入看盘。主工作站使用深色主题与共用导航，Newow 详情采用局部浅色工作台。八页导航、图表布局、自选、指标显示偏好和看盘观察按 `workstation-ui/vX.Y.Z` 独立迭代。指标计算使用 Quant Core，图层使用 Quant Chart，人工观察保存在交易复盘中心。详见[工作台交互合同](openspec/specs/workstation-ui/spec.md)。

## 策略中心

策略库按系列展示策略卡片，也可切到对照表。详情分为策略介绍、图解交易、历史表现、模拟表现，技术详情保留原始信号、范围、运行与版本证据。卡片折线仅示意规则。火天大有图解使用所选 Paper 账户最近一笔日内完整开平仓和同一合约的留存分钟行情。跨交易日记录查模拟交易中心。

`/strategies` 展示六个策略身份。牛哇和火天大有共五个目录身份为 `ACTIVE`。苏冰 V5 为 `RESEARCH`。BD 和路遥系列策略已退役，记录仅离线保留。`/api/v1/strategies` 提供目录、版本、能力、已登记绑定、运行和原始结果引用。牛哇展示参考动作、提示与交易，火天大有分开展示原公式回看、固定窗口末端信号研究、本地 Paper A、B 账户及其运行心跳，苏冰 V5 按窗口展示回测中心独立品种账户及 Run 编号，每边 1 跳为主，2 跳仅用于压力测试。共享 Paper 与模拟记录保留原归属。支持范围、部署授权和运行读回各有独立来源。详见 [策略中心合同](openspec/specs/strategy-center/spec.md)。

## 回测中心

`/backtests` 提供 RQAlpha Plus 历史研究、增量 Run、逐笔回放与实验验证。回测与统计研究共用[火天大有组合](docs/research/htdy-shared-study.md)。按策略和数据组合显示研究资格，历史账户结果绑定独立 Run 与原生输入身份。详见 [回测中心合同](openspec/specs/backtest-center/spec.md)。

## 模拟交易中心

`/simulations` 与 `/api/v1/simulations` 提供账户、策略登记、原生读回和权益采样查询。[火天大有本地 Paper](docs/research/htdy-paper.md) 分别读取 A、B 和独立的 FOUR644 账户。B_SECTOR 仅保留历史记录。独立 SimNow 观察宿主沿用 VeighNa CTP，火天大有执行链可在隔离环境验收。见 [模拟交易中心合同](openspec/specs/simulation-center/spec.md)。

## 交易日志与复盘中心

`/trade-journal` 支持交易计划与版本、人工归案、操作时间线、五维案例复盘及日周复盘。
`/api/v1/trade-journal` 保存用户记录，关联 SimNow、苏冰 Paper、可核验的 TQKQ 历史、牛哇参考交易和回测结果。
具体来源与案例归集见[交易日志与复盘合同](openspec/specs/trade-journal-center/spec.md)。

## 统计与研究中心

`/research/statistics` 提供已发布 Run 统计和原始证据下钻、因子与事件研究、同步截面及样本外方案。离线 AI 助手从已有研究生成带引用的假设草稿。后续样本外实验由用户确认并交给回测中心。详见[统计与研究中心合同](openspec/specs/statistics-research-center/spec.md)。

## 苏冰独立量化与 L.M.S 研究

新范围使用 15 品种共享资金 Paper，旧 16 品种 run、持仓和退出义务沿用各自的原始身份。工作台从 `/api/v1/subing-portfolio/status` 和 `/history` 读取持续观察与历史结果。新苏冰 V1/V2、焦煤日线、环境—需求及 LMS-inspired V1 已退出产品面，历史材料保留。L.M.S 作者计划和 Near405 继续独立研究。

## Newow 与参考交易

牛哇当前页面范围见下文能力合同。已保存参考记录按生成时的范围与身份保留，实际持续记录范围、配置和自然验收以 `STATUS.md` 及运行读回为准。历史资产由完成的 Canonical 重算。持续观察的四个分钟周期来自实际捕获的 completed Live，日周来自 completed Canonical。动作、Hint 与逐 Bar 状态独立保存。

- 本节冻结允许实现的稳定产品合同，不声明 Newow 三策略 × 六周期、ReferenceTrade 或新 Workspace 已发布、已部署或通过生产验收。
- 公共 `ReferenceTrading` canonical 已冻结两种不可混淆的记录口径：`historical_replay` 是可从固定 Canonical 输入和版本重建的研究投影；`forward_observation` 只记录明确启用后实际观察的 completed 输入，默认 FLAT 起点。统一域提供纯 contracts/reducer、checkpoint、历史 plan/build/resume/rebuild、前向 capture/recovery、仓储及 HTTP/Web 查询。worker 与消费者切换受显式启用约束；代码存在不代表生产 migration/bootstrap 或 Runtime 已启用，阶段事实只见 `STATUS.md`；详见 `openspec/specs/reference-trading/spec.md`。
- Newow 主产品范围为趋势、震荡、主升浪 × `5m/15m/30m/60m/1d/1w` 十八个独立组合；历史页面与研究计算只消费 completed Canonical `actual_dominant`，并继续通过 `MarketDataService`、Catalog 与 `MainContractMap` 取得行情和物理 owner。浏览器不聚合周期、不重算公式、不配对交易。
- Newow 详情采用局部白色全宽 Shell、单层策略入口、唯一周期入口、原位展开解释与原生弹窗；K 线、成交量和单一副图共享时间轴。同品种同周期切换 Newow 策略时只替换策略所属图层，加载态清空旧事实但保留兼容窗口元数据，并仅在新时间轴完全兼容时恢复缩放；身份或时间轴不兼容时清空旧图层并重置。默认 MACD 为既有内核的只读显示（12/26/9、sma_window、histogram×2），不声明牛哇 MACD 原站 parity；其他副图替换同一 pane。
- 日线收盘报价通过有界 `actual_dominant + 1d + limit=2` 独立读取并标记时间/非实时。参考记录随文档纵向滚动，首次可见读取一次、cursor 手动加载更多；解释和独立比较器按需读取。长身份/原始时间仍可在来源和详情中查询，缺失或不兼容证据不填示例值。
- 主动作只有各策略自己的 `BUILD/CLEAR`；J、D1–D6、4/7/11、阶段、风险和结构信息是 `quantity_effect=none` 的 Hint。无主动作是有效策略结果，不能与 `EVIDENCE_REQUIRED`、`NOT_APPLICABLE` 或照妖镜重绘混写成“无信号”。
- 主升浪完整物理 owner 生命周期从黄带开始、此前无真实或 warm-up BUILD、首次黄转蓝时，允许输出经 reader lifecycle evidence 证明的 `CLEAR + INITIAL_CLEAR_NO_ENTRY`。页面标为“清仓（无入场）”，不制造 BUILD、ReferenceTrade、零收益、订单或账户事实；裁剪窗口与分页不承担生命周期证明。
- ReferenceTrade 是可从固定输入与版本重算的只读投影，不是 Position、Order、Account、Execution、Fill 或 AlertEvent。趋势使用慢线 B、主升浪使用 MA45 作阈值。工作站信号解释保留 `newow_gap_fill_price_v1`，建仓取阈值与有效 Open 的较高值，清仓取较低值。震荡沿用 BUILD Low/CLEAR High。价格与收益使用 Decimal，零手续费、零滑点，不推断手数、资金或真实可成交性。已保存的历史快照继续按原身份读取。
- 未清仓记录保持 `OPEN`；主力区段结束但没有 CLEAR 时为 `ROLLOVER_INTERRUPTED`，只使用旧物理合约、旧区段、同周期最后 completed Close 单列参考浮动，不伪造 CLEAR、不跨合约或跨频补价、不计入 CLOSED 统计。
- 多周期解释必须携带各输入周期 `bar_end` 与快照 `as_of`，不能用未来完成的周线回填历史 60m 决策。`display_window` 与显式 `performance_since/performance_through` 相互独立；缩放或分页不改变参考交易身份与统计。
- 五窗口页面比较器保持独立页面身份；其同 Bar Close、样本末理论平仓或参数排名不能写入三策略 ReferenceTrade、主动作或正式图表参数。照妖镜保持 `repainting=true / formal_signal_eligible=false`，只供回看，不进入交易、收益或历史当时可知事实。
- 证据状态与策略结果分离为 `ACTIVE_CODE_VERIFIED / RESEARCH_EVIDENCE_ONLY / EVIDENCE_REQUIRED / OUT_OF_SCOPE`。缺精确证据的功能 fail-closed；现有 D1 兼容入口、其他已验证能力和 HTDY/SuBing/Free 不因此改写。

Newow 提供显式历史快照入口：当前数据缺失时可主动选择已验证完整的历史主图与照妖镜，持续显示截止时间并可返回当前；其他面板独立报告证据或数据不足。历史快照不代表当日输入恢复。

### 分阶段开放边界

分钟 Newow 产品周期为 `5m/15m/30m/60m`，使用同物理合约 Canonical 1m 独立聚合。
正式开放以 capability 的品种、周期与 section 为边界。v36 页面使用当前已发布 completed Canonical 截止，
显式历史as_of仍受快照身份校验，旧v31/v32固定截止证据保持原身份；页面明确来源与时间。
持续记录不由历史验收或源码发布自动启用，现场配置与验收见 `STATUS.md`。
1m仅承担行情事实和聚合输入，Newow的1m页面与策略产品后续单独版本处理；保留通用Market的1m能力。
RB四周期趋势、震荡及独立双策略是早期分阶段验收范围；当前开放与验收状态见 `STATUS.md`。

十八组合为当前代码支持面，不表示所有品种、窗口与面板均通过生产数据或Runtime验收。
日线、日周、60m 和短分钟为历史分阶段交付顺序。支持范围由下方正式能力合同决定。
同周期主图、主动作/状态、选定副图和ReferenceTrade按各自输入独立验收；依赖未开放周期的
完整综合解释继续明确不可用。`decision_v2`及路径仍只接受1d/1w/60m，不将短分钟替换成60m。
旧链接、偏好和API必须与能力合同一致；不改变HTDY/SuBing/Free、通用分钟链路或正式运行配置。

缺少 60m 输入不能通过沿用原综合总分、补默认值或创造日周简化评分解决。跨周期能力恢复时仍须
按各周期 completed Bar、`bar_end` 与 `as_of` 验证；数据已下载/派生不等于产品已开放。
新版综合评分、公式、参考价格和推送不随日周恢复或 60m 开放自动变更。

后端以[能力合同](services/quant-api/app/market_data/newow/capability_contracts.json)和[发布范围](services/quant-api/app/market_data/newow/product_release.py)确定准入，[生成器](tools/generate_newow_capabilities.mjs)据此生成 Web 合同。旧能力查询路由已退出工作站。
当前 `newow_product_capabilities_v39` 使用 `daily_weekly_intraday_current`，D1 支持现役 43 品种，
W1 与四个分钟周期使用各自已核验的 41 品种名单。IC、IM 的 Newow 周线和分钟周期仍待核验。
旧 v31/v32 历史截止、v33 与 v34 候选及 v35／v36 发布合同按各自原身份保存。
1m仅作为聚合输入。完整 `explanation` section仍显式未开放；独立 `decision_v2` 与分析入口
按各自合同读取已完成输入，不能据此声称所有解释面板均已开放。
当前发布身份、配置和自然运行验收仍只看 `STATUS.md` 与真实 evidence。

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

- RQData 是唯一外部行情事实源，Canonical Parquet 是唯一 active Historical Bar 存储，PostgreSQL 不存 Bar。
- 盘中正式来源为 RQData `bar_<contract>` 实时推送的已完成 1m，经物理合约、交易日、Session 和接收时间校验后进入 Live。5m、15m、30m、60m 由同物理合约、同 Session 的完整 1m 桶聚合。历史补取的分钟只用于展示与预热，盘中新决策由符合既有准入条件的新源完成观察触发。旧 Tick 来源、事件和决策原件作为历史审计证据保存。
- RQData `1m` session 首根时间是首根 `bar_end`；adapter 必须先减一分钟，将其规范化为统一 `(start, end]` 的排他 start。Canonical 仍只有一个 V2 当前事实，不并行创建 data-version。
- V2 的 [研究清单](data/universe/active_products.txt) 定义 43 个研究品种，[运行清单](data/universe/operational_products.txt) 独立定义持续 Runtime 授权。[退役清单](data/universe/retired_products.txt) 与历史研究样本均不用于新增订阅。
- 物理 Dataset 只有 `continuous` 与 `contract`；`actual_dominant` 只通过 `MainContractMap rank=1` 有效区间拼接。
- `MarketDataService` 是 Historical consumer 的唯一入口；Redis Live 只承载当日 observation，不能提升为 Canonical。
- 同物理 contract 的上市有效期内真实 warm-up Bar 可与 rank1 required Bar 共存；它不改变 actual-dominant owner，且任何越界/非 session Bar 都 fail-closed。唯一维护入口是 hash-locked `data contract-warmup`：dry-run 只读，真实 RQData/Canonical apply 必须在 `AGENTS.md` 定义的交办范围内；数据补全或历史候选闭环无需逐批人工批准，由执行者冻结并校验 exact plan hash。

稳定 HTTP 面包括 `/api/v1/market/*`、只读 `/api/market/messages`、只读 `/api/runtime/*`、`/api/v1/reference-trading/*`、`/api/v1/simulations/*` 及只读 `/api/v1/subing-portfolio/*`。 牛哇历史实验由回测中心的只读接口展示。
统一 CLI 为 `uv run --project services/quant-api guiyi`，当前子命令为 `data` 和 `runtime`；写入边界仍遵守各自合同。新苏冰离线研究使用上文专用脚本，不恢复退役研究产品。

## 模拟交易

模拟中心读取 SimNow 的登记和原生证据。旧快期成交以历史来源保存在交易复盘。

账户走势可选近7天、近30天或完整留存历史；近期窗口按北京时间自然日筛选。默认聚焦波动，仅收起末尾连续相同的留存值，保留实际时间轴、最后变化与最新留存时点；可切换完整时间查看不变尾段。不更改账户事实，不跨缺失净收益或跨日净收益边界拼接曲线。

既有苏冰 15 品种共享资金 Paper 组合独立于策略中心的 V5 研究。旧独立 JM、14 品种和 16 品种账本与研究结果按原身份留存。共享焦煤 SimNow 试点已退役，原有账本和柜台样本只作历史复盘。现役火天大有和苏冰 Paper 的 `auto_order=false`。运行、费用和恢复合同见 [苏冰共享模型](docs/SUBING_DEVELOPMENT_MODEL.md)。
