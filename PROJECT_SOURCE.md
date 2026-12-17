# 归一量化稳定产品面

更新时间：2026-12-04

归一量化是本地、单用户的国内期货研究工作站。稳定产品边界允许可信行情、Market Web、Newow 只读策略与参考交易、通用指标、HTDY/苏冰研究观察与人工判断，以及独立 CLI 的 JM 本地 Paper 试点；当前不提供自动交易、实盘下单、Broker 账户管理、SaaS、多用户权限或 AI 自动晋升。所有图表和参考交易都是研究观察，`auto_order=false`。Paper 模型订单、成交和账本不接入现有页面事实；合同见 [Paper 试点](docs/PAPER_PILOT.md)。具体代码、Release 与 Runtime 是否已经具备这些能力，仍以代码、测试和 `STATUS.md` 为准。

长期允许按人工 Gate 分阶段评估 `研究观察 → Paper → Shadow → Broker Read-only → 订单草稿 → 人工确认 → 半自动 → 受控自动`；这不是当前能力或晋升授权。AI 可自动研究，不能自动晋升、修改 active 策略或决定真实账户持仓。苏冰课程 Knowledge Foundation 属于独立 AutoTrade 项目，不在本仓库维护课程开发计划、代码、私有数据或 Runtime 依赖。

Web 产品支持范围仅为 PC 浏览器；显示与交互验收遵循 [开发规范](docs/DEVELOPMENT.md#web-支持与验收范围)，不维护手机适配要求。

## Market Web

正式工作站使用行情目录、扫描与合约视图，牛哇指标归档按盘后凭证处理四副图。下述市场与消息双页签及首页投影属于本分支开发预览，不能据此启用正式后台任务。

- 研究和运行名单各含 43 品种。市场搜索、行情区间、自选与现役策略入口排除退役品种，旧书签显示退役状态。历史查询按原策略、行情或账户记录身份保留。见[品种退役合同](openspec/specs/product-retirement/spec.md)。
- Market 页面为 `/market` 与 `/market/chart`；苏冰独立量化工作台为 `/research/subing-decision`。
- Web 隐藏主连入口，仅保留真实主力及已有指定合约。旧 `series_kind=continuous` 链接在请求前迁移为真实主力，保留品种、视图与合法周期，清除旧合约及记录定位，替换地址并提示；旧显示偏好只迁移序列。不匹配当前序列的统计不展示。底层 continuous API、行情与内部研究能力保留。
- Market 首页分为市场与消息 Tab，以独立 bulk 只读资源展示 Runtime health、active completed D1/W1 generic overview、operational completed 1m 报价与 牛哇 Reference 动作记录；浏览器不按品种请求、不重算指标或策略。人工点击品种或参考动作 后进入 `/market/chart` 复核。
- 首页采用深色工作站内的全宽行情列表，支持期货板块本地筛选与涨跌幅表头三态排序；返回恢复成功快照、偏好与位置，必要更新在后台进行。分钟报价通过单个批量 WebSocket 更新，明确时间、来源与状态；较昨收涨跌幅只用同物理合约昨收。日周状态、量比、增仓率仍标明 completed-period 口径。趋势/震荡摘要、日周图标、目标/吸筹与展开后的普通参考收益来自版本化持久投影，首页交互不回放策略；源更新后预计算，缺失/失败保留明确状态。增仓率不能解释为做多。
- 「消息与信号」分页查询已发布的牛哇 Reference 动作，支持品种、周期、动作和交易日筛选。更多直接命名自由看盘，下拉使用统一 SVG 图标；日周未同向用独立分向图标，不表达空仓。
- 首页的红/橙/绿/蓝/灰图标仅表达冻结的 completed-period/数据状态，不表达策略、持仓、买卖建议、订单或交易结果。
- 通用 Research Overlay 仅 `none | htdy`；Newow 使用自身 typed API 和 Workspace 图层，不注册为通用 Overlay。SuBing 的正式 `S↑/S↓` marker 只来自 Event；HTDY 与 SuBing 主图不展示参考交易或收益，也不加载历史参考回放。图表设置保留通用 EMA、MACD、Range Detector 与合约控制。
- Market 详情使用同一工作台切换牛哇、HTDY 与自由看盘。牛哇双策略展示趋势和震荡，并保留独立融合身份，主升浪保留独立策略身份及 URL/API。牛哇图表保留策略状态、全部现有主图叠加、副图和提示。盘中市场图层以已完成分钟 K 线更新，日线、周线和牛哇策略归档从 Canonical 读取。未完成 K 线、逐笔报价和五档盘口已退出产品范围。成交只叠加品种、策略和周期完全匹配的最近完成本地回测，终笔平仓提示读取该回测已记录的每笔净盈亏。指标与回测成交独立加载，参考动作和参考收益仍可从独立研究入口读取。见[工作台合同](openspec/specs/workstation-ui/spec.md)。
- 策略详情不显示模糊的“全历史策略效果”，不把账户收益、持仓、订单或成交混入参考交易，也不恢复已退役策略事件。首页独立模拟交易监控可只读展示 TqKq 账户事实；Newow 的固定统计窗口 ReferenceTrade 摘要是只读研究投影，与该账户事实分离。

自由看盘和火天大有六周期（5m/15m/30m/60m/1d/1w）成交量采用 `subing_volume_tier_display_v1`：保留红绿柱，本根量相对同物理合约、同计算段的前一根已完成量，2≤倍数<3在柱顶显示蓝色圆点，倍数≥3显示紫色菱形；低档、无前根、零分母、质量中断及未确认输入不标记。不恢复成交量说明文字、按钮或弹窗。这是独立展示扩展，不修改仅30m分档的研究因子、预警规则或策略动作；牛哇保持现有成交量展示。

多周期波段路径使用独立展示身份 `guiyi_futures_historical_path_v1`。历史双线与周期样本仅限同物理合约、同计算段，普通参考和 trueup 样本分离；保持公开 v3.4.49 的周期与剩余价格幅度估算，不修改策略或参考收益。剩余时长与预计日期分别验证：日期基于快照行情交易日，通过 MarketDataService 的 Catalog 日历和 Session 证明逐日推进（最长366个自然日），不使用浏览器日期或星期推断。缺历史日历前缀不估算时长；缺未来证明只保留时长及原因；历史快照没有当时捕获的日历身份不借当前日历补日期。日期证明参与快照缓存身份，旧路径身份不视为新模型。无有效 ETA 日期时只画持有清仓目标或空仓吸筹参考，不生成预计日期端点或未来持仓背景；没有同身份止损来源不展示止损距离比。

## 个人工作台

打开工作台默认进入看盘。主工作站使用深色主题与共用导航，Newow 详情采用局部浅色工作台。八页导航、图表布局、自选、指标显示偏好和看盘观察按 `workstation-ui/vX.Y.Z` 独立迭代。指标计算使用 Quant Core，图层使用 Quant Chart，人工观察保存在交易复盘中心。详见[工作台交互合同](openspec/specs/workstation-ui/spec.md)。

## 策略中心

策略库按系列展示策略卡片，也可切到对照表。详情分为策略介绍、图解交易、历史表现、模拟表现，技术详情保留原始信号、范围、运行与版本证据。卡片折线仅示意规则。火天大有图解使用所选 Paper 账户最近一笔日内完整开平仓和同一合约的留存分钟行情。跨交易日记录查模拟交易中心。

`/strategies` 展示七个策略身份。牛哇和火天大有共五个目录身份为 `ACTIVE`。苏冰仅登记独立研究策略 [苏冰 V5](docs/research/subing-v5-revision.md)，按每边 1 跳展示原版双向结果，2 跳仅用于压力测试。[BD 路遥趋势策略](docs/research/bd-luyao.md) 作为一个研究身份展示 30m 结构、双仓风控、原生账户成绩和分步对照。原 BD 双仓、路遥形态及路遥机械只保留历史查询。

`/api/v1/strategies` 提供目录、版本、能力、已登记绑定、运行和原始结果引用。牛哇展示参考动作、提示与交易，火天大有分开展示原公式回看、固定窗口末端信号研究、本地 Paper 三账户和共享 SimNow 读回，苏冰 V5 展示按实月回测的独立品种账户及原始 Run 编号。原共享组合的历史记录和模拟归属保留原身份。支持范围、部署授权和运行读回各有独立来源。详见 [策略中心合同](openspec/specs/strategy-center/spec.md)。

## 回测中心

`/backtests` 提供 RQAlpha Plus 历史研究、增量 Run、逐笔回放与实验验证。BD 路遥按品种和日期新建双向研究账户。原路遥盲评、配对和空间复盘可按原身份查询。按策略和数据组合显示研究资格，历史账户结果绑定独立 Run 与原生输入身份。详见 [回测中心合同](openspec/specs/backtest-center/spec.md)。

## 模拟交易中心

`/simulations` 与 `/api/v1/simulations` 提供账户、策略登记、原生读回和权益采样查询。独立 SimNow 观察宿主沿用 VeighNa CTP，火天大有执行链可在隔离环境验收。见 [模拟交易中心合同](openspec/specs/simulation-center/spec.md)与 [执行启用设计](openspec/changes/add-simulation-center/design.md)。

模拟交易中心的「本地 Paper」按账户只读展示[火天大有前向模拟](docs/research/htdy-paper.md)的持仓、成交、净收益和日结，独立于 SimNow 柜台。

## 交易日志与复盘中心

`/trade-journal` 支持交易计划与版本、人工归案、操作时间线、五维案例复盘及日周复盘。
`/api/v1/trade-journal` 保存用户记录，关联 SimNow、苏冰 Paper、可核验的 TQKQ 历史、牛哇参考交易和回测结果。
已归案的模拟成交可回查柜台原件。案例中的历史回测仅供研究对照，从原始 Run 的逐笔回放可反查这些关联。具体来源与案例归集见[交易日志与复盘合同](openspec/specs/trade-journal-center/spec.md)。

## 统计与研究中心

`/research/statistics` 提供已发布 Run 统计和原始证据下钻、因子与事件研究、同步截面及样本外方案。离线 AI 助手从已有研究生成带引用的假设草稿。后续样本外实验由用户确认并交给回测中心。详见[统计与研究中心合同](openspec/specs/statistics-research-center/spec.md)。

## 苏冰独立量化与 L.M.S 研究

策略中心仅登记苏冰 V5。既有 15 品种共享资金 Paper 仍按原身份单独读回。`/research/subing-decision`
通过只读的 `/api/v1/subing-portfolio/status` 与 `/history` 展示持续观察及按原范围登记的历史回放。
新苏冰 V1/V2、焦煤日线及环境—需求等旧研究已经退役，原件供历史审计。苏冰同花顺预警继续使用独立的 Alert 合同。

L.M.S 仅有作者计划和 Near405 两个研究模式。人工确认回放属于研究工具，关键 K、保护、锁仓、解锁和回补由研究组件提供。
LMS-inspired V1 的历史证据已归档。作者规则和收益仍未完整验证。 [L.M.S 研究手册](docs/research/lms405/REPLICATION_MANUAL.md)

## Newow 与参考交易

牛哇当前页面范围见下文能力合同。已保存参考记录按生成时的范围与身份保留，实际持续记录范围、配置和自然验收以 `STATUS.md` 及运行读回为准。历史资产由完成的 Canonical 重算。持续观察的四个分钟周期来自实际捕获的 completed Live，日周来自 completed Canonical。动作、Hint 与逐 Bar 状态独立保存。

- 本节冻结允许实现的稳定产品合同，不声明 Newow 三策略 × 六周期、ReferenceTrade 或新 Workspace 已发布、已部署或通过生产验收。
- 公共 `ReferenceTrading` canonical 已冻结两种不可混淆的记录口径：`historical_replay` 是可从固定 Canonical 输入和版本重建的研究投影；`forward_observation` 只记录明确启用后实际观察的 completed 输入，默认 FLAT 起点。统一域提供纯 contracts/reducer、checkpoint、历史 plan/build/resume/rebuild、前向 capture/recovery、仓储及 HTTP/Web 查询。worker 与消费者切换受显式启用约束；代码存在不代表生产 migration/bootstrap 或 Runtime 已启用，阶段事实只见 `STATUS.md`；详见 `openspec/specs/reference-trading/spec.md`。
- Newow 主产品范围为趋势、震荡、主升浪 × `5m/15m/30m/60m/1d/1w` 十八个独立组合；历史页面与研究计算只消费 completed Canonical `actual_dominant`，并继续通过 `MarketDataService`、Catalog 与 `MainContractMap` 取得行情和物理 owner。浏览器不聚合周期、不重算公式、不配对交易。
- Newow 详情采用局部白色全宽 Shell、单层策略入口、唯一周期入口、原位展开解释与原生弹窗；K 线、成交量和单一副图共享时间轴。同品种同周期切换 Newow 策略时只替换策略所属图层，加载态清空旧事实但保留兼容窗口元数据，并仅在新时间轴完全兼容时恢复缩放；身份或时间轴不兼容时清空旧图层并重置。默认 MACD 为既有内核的只读显示（12/26/9、sma_window、histogram×2），不声明牛哇 MACD 原站 parity；其他副图替换同一 pane。
- 日线收盘报价通过有界 `actual_dominant + 1d + limit=2` 独立读取并标记时间/非实时。参考记录随文档纵向滚动，首次可见读取一次、cursor 手动加载更多；解释和独立比较器按需读取。长身份/原始时间仍可在来源和详情中查询，缺失或不兼容证据不填示例值。
- 主动作只有各策略自己的 `BUILD/CLEAR`；J、D1–D6、4/7/11、阶段、风险和结构信息是 `quantity_effect=none` 的 Hint。无主动作是有效策略结果，不能与 `EVIDENCE_REQUIRED`、`NOT_APPLICABLE` 或照妖镜重绘混写成“无信号”。
- 主升浪完整物理 owner 生命周期从黄带开始、此前无真实或 warm-up BUILD、首次黄转蓝时，允许输出经 reader lifecycle evidence 证明的 `CLEAR + INITIAL_CLEAR_NO_ENTRY`。页面标为“清仓（无入场）”，不制造 BUILD、ReferenceTrade、零收益、订单或账户事实；裁剪窗口与分页不承担生命周期证明。
- ReferenceTrade 是可从固定输入与版本重算的只读投影，不是 Position、Order、Account、Execution、Fill 或 AlertEvent。趋势使用慢线 B、震荡使用 BUILD Low/CLEAR High、主升浪使用 MA45 作为语义参考价；价格与收益使用 Decimal，零手续费、零滑点，不推断手数、资金或真实可成交性。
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
日线、日周、60m 和短分钟为历史分阶段交付顺序。当前支持范围以 v36 能力合同为准。
同周期主图、主动作/状态、选定副图和ReferenceTrade按各自输入独立验收；依赖未开放周期的
完整综合解释继续明确不可用。`decision_v2`及路径仍只接受1d/1w/60m，不将短分钟替换成60m。
旧链接、偏好和API必须与能力合同一致；不改变HTDY/SuBing/Free、通用分钟链路或正式运行配置。

缺少 60m 输入不能通过沿用原综合总分、补默认值或创造日周简化评分解决。跨周期能力恢复时仍须
按各周期 completed Bar、`bar_end` 与 `as_of` 验证；数据已下载/派生不等于产品已开放。
新版综合评分、公式、参考价格和推送不随日周恢复或 60m 开放自动变更。

实际分阶段开放由 `GET /api/v1/market/newow/product-capabilities` 作为 Web 与 typed API 的共同 authority；
当前 `newow_product_capabilities_v39` 使用 `daily_weekly_intraday_current`，D1 支持现役 43 品种，
W1 与四个分钟周期使用各自已核验的 41 品种名单。IC、IM 的 Newow 周线和分钟周期仍待核验。
旧 v31/v32 历史截止、v33 与 v34 候选及 v35／v36 发布合同按各自原身份保存。
1m仅作为聚合输入。完整 `explanation` section仍显式未开放；独立 `decision_v2` 与分析入口
按各自合同读取已完成输入，不能据此声称所有解释面板均已开放。
当前发布身份、配置和自然运行验收仍只看 `STATUS.md` 与真实 evidence。

## 指标

- EMA、MACD、ATR 与 Range Detector 是通用指标，不拥有策略、下单或 Alert 语义。
- 自由看盘指标库提供默认关闭的 BDMA 主图和 BD 副图，沿用统一行情与图表指标合同，仅用于看盘观察。见[图表指标合同](openspec/specs/chart-indicator-system/spec.md)。
- EMA21 斜率只保留 10K primitive：输入恰好 10 个 EMA21 值，以首尾差除以 9 个 bar interval，再除以当前 EMA21，输出 bps/bar。
- Range Detector 只允许 `range_detector_readonly_display`，不能作为正式策略、Alert 或 Runtime 输入。
- 自由看盘可选“震荡／趋势”研究显示（30m/1d），使用独立 `subing_dynamic_range_v1`；完整物理前缀计算、逐根不可回写边界，仅 Historical Canonical，Live 未归档部分留空。向左分页校验来源后补充历史点，不作为正式入场过滤器；合同见 [震荡因子](docs/research/subing-range-factor.md)。

## HTDY、苏冰与站内消息

HTDY 指标和原始公式保持 observation-only。60m 固定一手双向离线规则及输入适配见
[HTDY SimNow](docs/HTDY_SIMNOW_V1.md)，模拟账户与柜台证据沿各自账户合同读取。苏冰研究公式和 Paper 成交有各自的身份与记录。

只有牛哇策略继续维护产品参考交易。消息页通过只读 `GET /api/market/messages` 展示已发布的牛哇 Reference 动作。旧 HTDY 与苏冰参考流、预警事件、投递记录和发布凭证保留为审计原件。当前应用退役 Alert 及 PushPlus，盘后失败通过运行状态与日志查阅。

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
- V2 的 `active_products.txt` 定义 57 个研究品种，`operational_products.txt` 定义持续 Runtime 授权。PD（钯金）、PT（铂金）与 RS（油菜籽）已列入退役名单。
- 物理 Dataset 只有 `continuous` 与 `contract`；`actual_dominant` 只通过 `MainContractMap rank=1` 有效区间拼接。
- `MarketDataService` 是 Historical consumer 的唯一入口；Redis Live 只承载当日 observation，不能提升为 Canonical。
- 同物理 contract 的上市有效期内真实 warm-up Bar 可与 rank1 required Bar 共存；它不改变 actual-dominant owner，且任何越界/非 session Bar 都 fail-closed。唯一维护入口是 hash-locked `data contract-warmup`：dry-run 只读，真实 RQData/Canonical apply 必须在 `AGENTS.md` 定义的交办范围内；数据补全或历史候选闭环无需逐批人工批准，由执行者冻结并校验 exact plan hash。

稳定 HTTP 面包括 `/api/v1/market/*`、只读 `/api/market/messages`、只读 `/api/runtime/*`、`/api/v1/reference-trading/*`、`/api/v1/simulations/*` 及只读 `/api/v1/subing-portfolio/*`。
统一 CLI 为 `uv run --project services/quant-api guiyi`，active domain 为 `data`、`runtime`、`reference` 与 `home`。`reference` 提供精确计划及 build/advance/rebuild/resume，`home build` 显式构建首页派生投影；写入边界仍遵守各自合同。

## 模拟交易

模拟中心读取 SimNow 的登记和原生证据。共享焦煤试点按同一账户的原生委托和成交展示策略及风控原因。旧快期成交以历史来源保存在交易复盘。

账户走势可选近7天、近30天或完整留存历史；近期窗口按北京时间自然日筛选。默认聚焦波动，仅收起末尾连续相同的留存值，保留实际时间轴、最后变化与最新留存时点；可切换完整时间查看不变尾段。不更改账户事实，不跨缺失净收益或跨日净收益边界拼接曲线。

苏冰现役模型为 15 品种共享资金 Paper 组合。旧独立 JM、14 品种和 16 品种账本与研究结果按原身份留存。Paper 与 SimNow 使用独立账户，现役 Paper 的 `auto_order=false`。运行、费用和恢复合同见 [苏冰共享模型](docs/SUBING_DEVELOPMENT_MODEL.md)。
