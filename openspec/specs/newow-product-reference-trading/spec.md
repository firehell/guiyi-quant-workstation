# Newow Product Reference Trading

## Purpose

定义 Newow 趋势、震荡、主升浪在 `5m / 15m / 30m / 60m / 1d / 1w` 上的只读产品合同，以及主动作、Hint、
ReferenceTrade、乐观参考摘要、多周期解释、证据状态和回看图层之间不可混淆的边界。
该能力服务个人期货研究复核，不创建 Position、Order、Account、Execution、Fill、Ledger、AlertEvent，
不授权生产数据写入、通知、Runtime、策略晋升或真实交易。

## Requirements

### Requirement: Unified detail chart and independent quote presentation

The unified detail page SHALL own one native main chart, candle series and volume series across
Newow, SuBing, HTDY and Free view changes. A view switch SHALL preserve a valid market identity,
including its period and explicit physical contract, while unsupported analysis remains unavailable
without issuing an invalid strategy request. This navigation identity does not enable Newow 1m or
contract analysis. Shared detail minute coordinates SHALL use the formal completed Bar end; standalone
legacy chart consumers retain their existing interval-opening presentation. Neither presentation changes Bar facts.

An identical verified shorter price suffix SHALL retain already loaded history; changed facts SHALL
replace it, mapping the visible range by common time rather than assuming equal local array indices.
Action location, visible-time and follow-latest logic SHALL use the native shared axis. Explicit experiment
segment selection SHALL replace its window. Strategy leases SHALL release their own overlays, primitives,
price lines and listeners without destroying the page chart; stale leases SHALL NOT mutate current resources.

The quote header SHALL use the existing home completed-minute quote and its own price baseline,
independent of strategy and period. D1 OHLCV SHALL retain its own date and physical owner; unavailable
quote facts SHALL NOT be replaced with selected-chart values. Historical snapshot cutoffs and explicit
contracts SHALL prevent borrowing incompatible current-owner quotes. Quote data SHALL NOT enter strategy inputs.

Retained same-strategy chart layers SHALL be explicitly historical preview during fresh verification;
old actions, caution, process hints and action-derived stop/breakout levels SHALL remain hidden. Shared
auxiliary display requires the full compatible input proof below and never rewrites snapshot tokens.
Newow keeps its selected auxiliary across its own strategies; SuBing/HTDY and Free retain their own indicator defaults.

#### Scenario: Shorter adapter locates the same physical-time Bar
- **WHEN** a verified 500-Bar chart is followed by its identical 300-Bar suffix in another analysis view
- **THEN** the loaded 500-Bar prices and visible time range remain intact
- **AND** locating a record uses its actual native time index, not its index in the 300-Bar adapter array.

### Requirement: RB historical intraday candidate preserves independent period and model identities

The default-off RB candidate SHALL recognize `5m / 15m / 30m / 60m` for trend and oscillation,
and an independent persisted dual-fusion reference model. Canonical 1m SHALL remain an aggregation
source only in this version; Newow 1m calculation identities and API entry SHALL fail closed,
while the unified detail route MAY retain a valid 1m market-chart identity without issuing Newow analysis requests,
without deleting historical 1m assets or altering generic Market 1m readers. Formal daily/weekly capability and
its deferred 60m gate SHALL remain unchanged. In this frozen RB candidate only, minute main-rise SHALL be rejected before kernel
execution; candidate recognition SHALL NOT enable Runtime, observation, notification or orders.

Each derived period SHALL aggregate independently from trusted physical-contract Canonical 1m
through the existing MarketDataService and Session authority using `(start,end]`. Short Session
tails SHALL remain explicit; breaks, physical owners and quality segments SHALL NOT be bridged.
Full owner lifecycle prefixes SHALL be used for warming, while actual-owner intervals alone
are eligible for displayed reference trades. Unconfirmed Bars SHALL NOT enter historical assets.

#### Scenario: Saved minute history is reused without changing source or generation
- **WHEN** an RB minute reference or fusion query reads a saved historical revision
- **THEN** it verifies fresh Catalog-resolved immutable Canonical bytes, quality digest,
  rank1 owner/calendar/Session proof and exact saved source generations
- **AND** a changed proof, manifest, revision or sequence rejects reuse rather than silently appending.

The two base kernels SHALL retain their existing formulas. Fusion SHALL use oscillation priority,
sell-before-buy ordering and one long/flat reference position, preserve stable source and trade IDs,
and never force-close an OPEN or interrupted trade to manufacture completed return.
Complete maintained-history statistics and curve SHALL be independent of snapshot-bound near-year
record pages. Scientific Decimal notation SHALL preserve exact numeric facts. Display anchors may
be bounded, but sums, the curve and selected trade facts SHALL retain all completed entries.
Theory-mode curve selection SHALL NOT replace ordinary reference-card returns with theoretical returns.

#### Scenario: Minute current state and background explanations remain separate
- **WHEN** a minute strategy page displays the current completed state
- **THEN** its D1/W1 decision is explicitly background-only with an independent daily identity
- **AND** the minute period is excluded from composite scoring and existing four-combination AI ranking.

Persisted minute reference reads SHALL have bounded admission separate from current calculations,
retain fail-closed cancellation between scan batches, and bind cache reuse to exact saved generations.
The RB candidate may use a measured bounded cache adequate for complete base/fusion snapshots;
this SHALL NOT expand the formal default cache or truncate history to satisfy memory limits.


### Requirement: Local candidate preview is explicitly enabled and read-only

Candidate preview SHALL be default-off, local API `127.0.0.1:8010` and development Web
`127.0.0.1:5174`, sharing the configured authoritative Catalog/Canonical through existing
Market/Newow readers. It MUST NOT import the normal application, construct workers/providers,
enable Runtime, write projections/data, or connect Redis. Each database request SHALL use the shared
fresh read-only transaction and always rollback. Validation and unexpected failures SHALL be sanitized.

Preview SHALL bind the current repository commit and an explicitly supplied timezone-aware cutoff.
Market bars SHALL clamp the exclusive `before` cursor to that cutoff; Newow SHALL clamp `as_of`
to the cutoff, preserving earlier historical snapshots and existing completed/owner validation.
The historical resolver SHALL use the same upper-bound clock. Home overview and dominant metadata
SHALL retain their independent authoritative timestamps, without implying that all rows or panels
share a last Bar or a historical database revision.
The independent candidate daily quote SHALL explicitly request the trusted configured `before`,
require the echoed cutoff to match that instant without discarding sub-millisecond precision, and
reject Bars at or after this exclusive bound. Normal mode SHALL retain its unbounded request and
null-echo contract. Decimal, physical-owner, coverage and rollover validation SHALL remain unchanged.

Only exact existing GET paths for preview identity, bars, dominants, home overview, strategy detail,
historical snapshot and lowercase-product SuBing historical reference SHALL reach the candidate API.
SuBing reference SHALL clamp its `as_of` to the candidate cutoff, while retaining the existing safe
`since`, `through`, `before` and `limit` query validation. Legacy queries without a safe cutoff seam
SHALL return `PREVIEW_ROUTE_FORBIDDEN`. Web proxy SHALL permit only exact GET `/api/runtime/health`
on the supervised formal API `127.0.0.1:8000`; all other
management methods/routes and business WebSocket forwarding SHALL be rejected. Existing frontend
API/WS environment overrides MUST NOT bypass preview isolation; no Live state request or subscription
SHALL start. Normal development behavior SHALL remain unchanged.

The visible banner SHALL identify candidate versus supervised status origins, code SHA, cutoff scope,
non-realtime behavior and unsupported routes. Candidate page queries SHALL wait for matching API code
identity and cutoff; mismatch or unavailable identity SHALL fail closed. Actual process startup and
database connections remain separately authorized operations, not a consequence of fixture tests.

#### Scenario: A later date is supplied to the preview

- **GIVEN** the preview is explicitly bound to a fixed cutoff
- **WHEN** a browser supplies a later bars cursor or Newow as-of
- **THEN** the existing authoritative reader receives the bounded cutoff, not the later date
- **AND** supervised status and home metadata retain their separately labeled source timestamps

#### Scenario: A management request uses an encoded or trailing path

- **WHEN** preview receives a management method, encoded/trailing API path or business WebSocket
- **THEN** it rejects the request before any proxy forwarding or database access

### Requirement: Read-only readiness enumerates independent dependencies

Readiness audit SHALL use the existing reader and shared validated MDS rank1 owner enumeration before
reading physical prefixes. It SHALL enumerate the complete planned matrix, but only read dependencies for the
currently opened release scope. In the daily stage this means `1d` chart, auxiliary, reference and comparator;
`1w/60m` main cases and all explanation cases remain visible as `UNOPENED`, cause no reader calls and do not count
as incomplete readiness. When a later stage opens them, the audit SHALL collect every independent
contract/frequency failure across that newly opened scope, preserving owner segments and consumer provenance.
Missing metadata SHALL retain UNKNOWN enumeration and null counts, with only bounded repair proposals.
Exact repair requests SHALL be deduplicated and use the same read-only contract warm-up planner as maintenance;
source nonpositive rows and integrity errors MUST NOT become blind download targets.
This exclusion SHALL cover the complete planner frequency scope, including daily inputs for weekly targets
and minute inputs for hourly targets, even if those source partitions have no missing endpoints. The shared
planner SHALL expose bounded per-partition reasons without changing maintenance target/hash semantics.
Any source/integrity finding in that scope SHALL yield REVIEW_REQUIRED with no ordinary candidate hash.

The audit SHALL require fixed timezone-aware as_of, an active symbol or mutually exclusive active universe,
serial work and deadline budgets. Budget interruption MUST retain UNSTARTED cases and explicit incomplete
coverage within the opened scope. The 60-product matrix SHALL contain 540 planned main strategy/frequency cases,
including explicitly UNOPENED cases, and preserve actual section EVIDENCE_REQUIRED/NOT_APPLICABLE/WARMING states
independently of readiness counts. Only a real section service READY result may count as main ready. Completed
auditing MUST NOT imply all dependencies are ready.

Composition SHALL contain only read authorities and the pure planner, never a provider, metadata writer,
maintenance apply pipeline or Redis. A fresh read-only database transaction SHALL use no-autoflush and always
rollback; real connections and any future repair remain separate authorized operations.
SQLite connection-level read-only state SHALL be restored before returning the connection to its pool;
restoration failure SHALL invalidate the connection rather than leak uncertain state to the next consumer.

#### Scenario: The first physical owner lacks its prefix

- **GIVEN** two authoritative owner contracts have independently missing replay prefixes
- **WHEN** the dependency audit runs
- **THEN** both failures are collected, with one repair request per exact contract/frequency/through scope
- **AND** all affected consumers remain visible; no download or metadata synchronization occurs

#### Scenario: The matrix deadline is reached

- **GIVEN** an active-universe matrix has 540 planned main cases
- **WHEN** the serial budget expires
- **THEN** the report is incomplete and every remaining main case stays UNSTARTED
- **AND** missing section evidence is never relabeled READY

### Requirement: Parallel development without production promotion

Newow 产品 SHALL 以趋势、震荡、主升浪 × `5m / 15m / 30m / 60m / 1d / 1w` 十八个独立组合提供只读主状态、
主动作、Hint、ReferenceTrade 和乐观参考摘要。这是新的产品能力，不是恢复已退役 Historical Projection、
账户、策略 Event 或 Runtime。

本阶段 MUST 与 SuBing 公式、Rule、Scope、Event、PushPlus、进程、launchd、Canonical、生产数据和
现役 Runtime 隔离；`auto_order=false` 不变。代码、测试或文档通过不能改变 SuBing 自然验收、
release、Runtime、通知送达或交易 Gate。

产品实现 MUST 服从下列完整能力矩阵；“三策略 × 六周期完整”不表示每个辅助能力可机械复制到全部组合。
每个实际输出 MUST 携带适用的 formula/rule identity、输入周期、`bar_end`、请求 `as_of`、warming 与
repaint/evidence 状态。表中的 `ACTIVE_CODE_VERIFIED` 只表示 BASE 保留源码和测试入口，不表示本阶段已经
完成产品包装；`RESEARCH_EVIDENCE_ONLY` 必须先恢复并核对冻结原件再实现；`EVIDENCE_REQUIRED` 必须阻塞
对应子功能验收。若证据没有证明某能力的 repaint 属性，响应 MUST 标为 unavailable，而不是默认非重绘。

| 能力 | 适用策略与周期 | formula identity | evidence status | warming / repaint / as-of 边界 |
|---|---|---|---|---|
| 趋势主状态 | `trend × 5m/15m/30m/60m/1d/1w` | `newow_trend_band_page_v3` | `ACTIVE_CODE_VERIFIED` | completed 本周期、同物理区段 warm-up；BUILD/HOLD/CLEAR/FLAT 不跨合约继承 |
| 趋势通道圆点 | `trend × 5m/15m/30m/60m/1d/1w`，chart-layer only | `newow_hhv_llv_channel_page_v1` | `ACTIVE_CODE_VERIFIED` | 同批 completed Bar 的 HHV(high,10) 绿色上轨与 LLV(low,10) 红色下轨；按物理合约和 Segment 重置，不进入趋势策略或 ReferenceTrade 身份 |
| 震荡主状态 | `oscillation × 5m/15m/30m/60m/1d/1w` | `newow_oscillation_hhv_llv10_page_v2` + `newow_hhv_llv_channel_page_v1` | `ACTIVE_CODE_VERIFIED` | completed 本周期、同物理区段 warm-up；HHV/LLV10；主图 CLEAR 当根不再 BUILD（普通 AI 回测保留独立先清后建） |
| 主升浪主状态 | `main_rise × 5m/15m/30m/60m/1d/1w` | `newow_main_rise_ma35_ma45_page_v1` | `ACTIVE_CODE_VERIFIED` | completed 本周期、同物理区段 warm-up；MA35/MA45 主动作不由 Hint 改写 |
| S 跑 / D1–D3 | `trend/main_rise × 5m/15m/30m/60m/1d/1w`，Hint only | `newow_escape_d123_page_v2` | `ACTIVE_CODE_VERIFIED` | 必须报告公式所需 warming 与已验证 repaint 属性；只使用当时 completed 输入，不改变 BUILD/CLEAR |
| D4–D6 | `main_rise × 5m/15m/30m/60m/1d/1w`，Hint only | `newow_buy_d456_page_v1` | `ACTIVE_CODE_VERIFIED` | 同物理区段、当时 completed 输入；Low×0.99 仅为显示锚点，不产生加仓 |
| J 风险 | `main_rise × 5m/15m/30m/60m/1d/1w`，Hint only | `newow_main_rise_j_reduce_page_v1` | `ACTIVE_CODE_VERIFIED` | 同物理区段、当时 completed 输入；不推导减仓比例 |
| 4/7/11 | `main_rise × 5m/15m/30m/60m/1d/1w`，结构 Hint | `newow_magic11_page_v1` | `ACTIVE_CODE_VERIFIED` | 按物理区段重置；不得产生独立 Action |
| 主力控盘副图 | 三策略 × `1w/1d/60m`，共享解释层 | `newow_main_force_control_page_v1` | `ACTIVE_CODE_VERIFIED` | 必须报告公式 warming 与已验证 repaint 属性；“主力”不证明真实持仓或席位 |
| 主力照妖镜副图 | 三策略 × `1w/1d/60m`，retrospective only | `newow_zhaoyao_mirror_repainting_page_v2` | `ACTIVE_CODE_VERIFIED` | `repainting=true / formal_signal_eligible=false`；不进入 Hint、Action、ReferenceTrade、收益或历史 as-of 事实 |
| 涨跌动能副图 | 三策略 × `1w/1d/60m`，共享解释层 | `newow_up_down_energy_page_v1` | `ACTIVE_CODE_VERIFIED` | 短区段 warming/unavailable；不得跨合约借值，且必须报告已验证 repaint 属性 |
| 杯柄 | `trend × 1d`；`1w/60m = NOT_APPLICABLE` | `newow_cup_handle_v1`，`page_parity=false` | `ACTIVE_CODE_VERIFIED`（clean-room） | 只显示 confirmed D1 witness；`pivot_at` 不是首次可知时间 |
| 目标/吸筹显示选择 | 三策略共享 `1w/1d/60m` context | `newow_target_absorb_display_selection_page_v2` | `RESEARCH_EVIDENCE_ONLY` | 实现前必须核对日/周选择、周线覆盖、昨收、clamp 与 warm-up；输出来源周期、来源 `bar_end` 与 `as_of`，只读展示不等于交易目标或真实吸筹 |
| 综合解释（13 格、方向/确定性、ATR20/Close、第一行动、周日 16 组合） | 三策略共享多周期 context | `newow_composite_decision_page_v3_2_82` 及待冻结子身份 | `RESEARCH_EVIDENCE_ONLY` | 每项输入使用各自 completed `bar_end` 与 `as_of`；不产生第十条策略或改变主动作 |
| 五窗口页面比较器 | `oscillation × 1w/1d/60m`，独立 comparator | `newow_hhv_llv_window_optimizer_page_v1` | `RESEARCH_EVIDENCE_ONLY` | 独立页面 as-of/样本假设；期末理论平仓不进入 ReferenceTrade |
| 页面诊断 token / 六组合评分映射 | 三策略共享解释层候选 | `UNFROZEN` | `EVIDENCE_REQUIRED` | 缺稳定机器合同时 unavailable；不得以“无信号”、0 分或通用知识填补 |

#### Scenario: Product read does not promote execution
- **WHEN** a supported Newow strategy detail is read
- **THEN** its output remains read-only and auto_order stays false
- **AND** no account order or notification scope is created

### Requirement: Daily historical display remains usable while an update is pending

默认日线看盘 MUST 在最新日线尚未发布时展示最近可验证的历史快照。沿用现有权威交易日候选与
统一行情入口，在 30 秒预算内最多核对 20 个 completed 交易日；每个候选 MUST 以自己的精确
`as_of` 验证完整图表输入。只允许已分类的行情缺失继续核对旧候选；身份冲突、物理损坏、
Session/Calendar 缺失和未知错误 MUST 明确失败。映射缺失只有该候选日的 owner 也缺失时可跳过，
不得掩盖已存在 owner 的内部映射缺口。这是显式历史展示，不是给最新输入补 Bar 或跨频回退。

返回的 `expected_trading_day` 与 `available_trading_day` MUST 分别保留预期日及实际可读日；
历史图表、辅助面板和参考交易共用返回的精确 `as_of`。旧快照 MUST 标 `pending_update`，显示
实际截止日期；顶部最新报价标不可用，即使该旧快照的报价读取成功也不得称最新报价可用。
日线更新后重新解析快照，够用的指标独立计算，不足的显示正常待积累，不降低预热阈值。

辅助面板 MUST 从服务端已有逐段状态分别表达覆盖最新展示 Bar 的计算段状态和历史部分状态。
当前段 READY 时可显示“当前可计算”；WARMING 时显示“数据不足，待积累”。历史未预热段的
数量与状态单列，不能用整体历史 WARMING 抹去当前段已经可读的指标，也不能把历史短段改为 READY。
不新增指标算法，不跨物理合约或价格中断继承状态，杯柄仍仅适用于 `trend × 1d`。

#### Scenario: SuBing has not produced a natural Event

- **GIVEN** SuBing Task 11–13 尚待自然市场证据
- **WHEN** Newow 产品开始设计、测试或实现
- **THEN** 可以推进独立 Newow 开发，但不得更新 SuBing 闭环状态、触发通知或切换现役 Runtime

### Requirement: Frozen formula profiles remain distinct

当前产品趋势 MUST 使用 `NEWOW_TREND_D1_PAGE_V2` 的公式身份，不得把旧 clean-room 参数覆写到 page-v2。
公式 authority 为 `packages/quant-core/guiyi_quant/newow/profile.py`、`trend_band.py` 与 `escape_d123.py`。

| 合同 | 当前 page-v2 | 保留的 clean-room v1 身份 |
|---|---|---|
| Profile | `newow_trend_d1_page_v2` | `newow_trend_d1_v1` |
| 趋势公式 | `newow_trend_band_page_v3` | `newow_trend_band_cleanroom_v1` |
| 典型价 T | `(Close + High + Low) / 3` | `(3*Close + Open + High + Low) / 6` |
| 趋势线 | `A=MA(T,7)`，`B=MA(T,10)`；不足窗口按已有样本平均 | `B=WMA(T,20)`（新值权重大），`C=MA(B,5)`；不足完整窗口 unavailable |
| 黄带条件 | `Close >= B` | `B >= C` |
| 风险公式 | `newow_escape_d123_page_v2` | `newow_escape_d123_v1` |
| VAR4 | `raw=100*(Close-LLV(Low,10))/(HHV(High,10)-LLV(Low,10))`，零区间取50；VAR4为最近至多3个raw均值、保留4位小数 | RSV9 + SMA(3,1)递推；不是 page-v2 VAR4 |

page-v2 风险条件 MUST 保持：`Z=MA(Close,120)`、`V3=round4((MA(High,5)-Z)/Z)`，窗口不足按已有样本；
D1 为前 VAR4≥95、当前<95 且 V3>0.3；D2 为前 VAR4≥93、当前<93、30根振幅>0.10 且前Z/Z>0.997；
D3 为 Close<Z、Z<前Z、前VAR4>90、当前VAR4<前VAR4 且前VAR4>前前VAR4。
D3 不得改成“当前下穿90”，D1/D2/D3 不得互斥压缩为一项；这些风险提示不改变主动作。
旧 v1 的 MA120 十点斜率/0.0005 阈值和 RSV9 仅属于其独立身份，不是 page-v2 的隐藏过滤。
所有公式 MUST 使用同物理区段的 completed 输入；首个状态不补建仓，跨物理区段重置，Marker 的关联身份不得回写。

#### Scenario: A historical design uses different periods

- **GIVEN** 历史 clean-room 设计写有 20/5 与 RSV9，而当前产品选择 page-v2
- **WHEN** 实现、维护或迁移文档
- **THEN** 保留两者独立公式身份，以 page-v2 的 7/10 与10周期VAR4执行当前产品，不把旧计划当成参数变更授权

### Requirement: Cup handle is a bounded causal D1 setup

杯柄 MUST 保持 `newow_cup_handle_v1`、`page_parity=false`，仅 `trend × 1d` 可用；它是 clean-room 结构观察，
不是买卖、减仓、选股或页面私有公式。权威参数为 `NEWOW_TREND_D1_V1` 中的 cup 字段，page-v2 继承同一杯柄参数。
正杯/倒杯按方向归一化计算，不能把倒杯变成可执行空单。

| 参数组 | 冻结值 |
|---|---|
| ATR / Pivot | Wilder ATR14，反转1.25 ATR、最小腿3根；ATR在极值位置冻结，确认靠后来已完成Close |
| 前置趋势 | 左沿前20–60个interval；归一化OLS斜率>0，方向收益≥10%或移动≥4 ATR |
| 杯体 | 左右沿含端点25–90根；深度10%–50%，偏好≤35%，且≥3 ATR；沿差同时≤5%与≤1.5 ATR |
| U形 | 底部区为杯深25%；READY底部连续停留≥3根；左右腿软比例0.5–2、硬比例1/3–3；中轴穿越软上限3、硬上限5 |
| 柄部 | 5–15根；深度≤15%，回撤≤右腿高度1/3，位于杯体上半部；柄/右腿量中位数≤0.8，柄/前20根基准≤0.9 |
| 突破 | 冻结P加0.1当前ATR；当前量/前20根中位数≥1.2，当前量/冻结柄窗口中位数≥1.5 |
| 分数 | 前趋势15+几何25+U形20+柄20+量20；FORMING体分≥45、READY总分≥80、BREAKOUT完整分≥85 |
| 生命周期/内存 | READY 20根未突破过期；BREAKOUT 20根后内部清除；历史220根、已确认Pivot32个、每步候选检查256次、最近终态ID32个 |

在硬条件通过后，分项评分 MUST 保留以下边界（先命中的分支优先）：

| 分项 | 计分 |
|---|---|
| 前趋势 | 收益和ATR门槛均满足15；仅一项通过且强度≥1.5倍12，否则10；按较强门槛强度、较弱门槛强度、较短窗口依次择优 |
| 几何 | 杯长35–70取5，否则3；深度≤35%取8，否则4；深度≥4ATR取5，否则3；沿差同时≤2.5%和0.75ATR取7，否则5 |
| U形 | 底部停留≥5/≥3/=2/≤1分别8/6/2/0；腿比0.75–1.33取6、0.5–2取4、其余硬范围内2；穿越≤1/=2/=3/>3分别6/4/2/0 |
| 柄 | 长度7–10取6，否则4；深度≤8%/≤12%/其余取5/3/1；回撤比例≤0.20/≤0.28/其余取5/3/1；上半区通过再加4 |
| 量能 | 柄/右腿≤0.65/≤0.75/其余取7/5/3；柄/基准≤0.75/≤0.85/其余取7/5/3；有效放量突破另加6 |

READY分数最高94，突破量能6分不得预支。杯长含左右沿端点；柄长为柄确认index减右沿pivot index。
杯深使用两沿均值减底部，深度百分比分母为两沿均值绝对值；柄深用右沿减柄极值，
柄回撤分母为右沿减杯底，不能用杯深替换。仅有单Bar杯底可FORMING诊断，但不能READY。
primary候选 MUST 按BREAKOUT（含本Bar可突破）优先、READY、FORMING，再按分数高、确认时间新、candidate ID字典序选择。

TR MUST 为 `max(High-Low, abs(High-前Close), abs(Low-前Close))`，前14个有限TR均值为种子，
后续ATR为 `(13*前ATR+TR)/14`。同合约不具观察资格的warm-up可预热ATR，但不得进入Pivot、形态、量窗或候选ID；
合约/segment改变时全部重置。ATR或连续窗口缺失 MUST 明示不可用，不得借跨合约历史补齐。

Pivot MUST 分开 `pivot_at` 与 `confirmed_at`；只允许确认后消费，等高/等低保留较早极值。
杯底、左右沿和柄必须来自已确认锚点；候选ID绑定公式、方向、物理合约、segment及杯体锚点。
锚点选择 MUST 精确如下：L/R为同类已确认杯沿；B在L/R之间的反类Pivot中取归一化价格最低，等价取更早pivot index；
H在R之后的反类Pivot中筛选`H.confirmed_index-R.pivot_index`为5–15，再取归一化价格最低，等价取更晚pivot index。
Pivot初始阶段若向上/向下反转同时成立，MUST 先比较各自移动除极值ATR的归一化幅度，取较大者；
相等取更早极值，仍相等优先确认HIGH。该H选择的晚锚点tie不能与单个Pivot追踪时等价保留早极值混淆。

P MUST 为`R.pivot_index+1 .. H.confirmed_index-1`内正杯最高High、倒杯最低Low，
同时排除R本身与H确认Bar；连续窗口缺失时不可用，不得使用确认Bar的新高/新低抬升或降低P。
量能中位数窗口 MUST 分别为右腿`B.pivot_index+1 .. R.pivot_index`、柄`R.pivot_index+1 .. H.confirmed_index-1`、
READY基准20根`R.pivot_index-19 .. R.pivot_index`（包含R）、突破基准20根`current_index-20 .. current_index-1`（排除当前）。

candidate ID MUST 为固定`newow_trend_v1` namespace、cup公式版本、physical contract、segment、direction、
L/B/R的pivot_at规范值按固定顺序连接后的SHA-256，不包含H；同一L/B/R候选进入终态后不得通过换H重生。
READY/BREAKOUT/WEAKENED/INVALIDATED/EXPIRED Marker ID MUST 绑定candidate ID、Marker类型与当前bar_end；
`related_marker_ids`保留此前已发出的同候选生命周期Marker，不能借新候选ID重写关联。
FORMING允许换候选；READY冻结候选、柄极值、P、分项分数及witness，不能被新高分候选替换。
同Bar READY/BREAKOUT MUST 保留有序双Marker及关联ID；READY时已在阈值上方但未有效上穿不得追认突破。
突破必须同时满足前Close≤前阈值、当前Close>当前阈值及量能条件；穿越但量能不足只记录诊断，须先回阈值下方再有效上穿。
成交量窗 MUST 排除当前突破Bar，冻结柄窗排除柄确认Bar；缺量/零中位数不得猜测放量。

`READY / BREAKOUT / WEAKENED` 的归一化Close跌破柄极值减0.1当前ATR时 MUST 优先INVALIDATED；
BREAKOUT跌回P下方才WEAKENED，WEAKENED不重发BREAKOUT。终态Marker保持不可变，不得因内部清除而改写历史。
终态触发Bar MUST 只完成当前候选终态，不在同Bar再次枚举或建立新候选。
分项评分及明确边界实现由 `cup_handle.py` 的 `_pretrend_score / _body_facts / _ready_handle_facts /
_ready_volume_facts / _breakout_facts` 承担；参数或评分变更 MUST 新建版本，不得以收益调优覆盖v1。
恢复状态损坏、重复/乱序Bar、身份或witness冲突 MUST fail-closed；batch、incremental、重启恢复与prefix结果必须一致。

统一D1 Engine遇physical contract或segment切换 MUST 清空band、D1/D2/D3、杯柄与ATR状态；
首个rollover Bar可开始新段预热但不产生任何新Marker，不把旧杯柄伪造为INVALIDATED或EXPIRED。
Engine的bar_end和trading_day MUST 均严格递增；同segment内observation_eligible可以保持False或True，
仅允许False→True的资格转换，True→False必须拒绝；合法rollover新段可以重新从False预热。
恢复状态损坏（含各子状态/witness/身份不一致）时 MUST 返回全frame `UNAVAILABLE`、空Marker、空杯柄、
诊断`NEWOW_ENGINE_STATE_INVALID`及initial state；不得只忽略损坏部分继续输出正常frame。
仅杯柄正常warming/ATR不足或候选级unavailable MUST 不清除正常band和D1/D2/D3输出。
同Bar Marker family顺序 MUST 为BUILD/CLEAR主动作、D1→D2→D3、杯柄READY→BREAKOUT→WEAKENED→INVALIDATED→EXPIRED；
family内部保持类型与稳定Marker ID的确定顺序，不按图层覆盖或候选分数重排。

#### Scenario: A pivot is only confirmed later

- **GIVEN** 历史极值在后续反转Bar才完成确认
- **WHEN** 历史as-of或图层显示杯柄
- **THEN** 确认之前不可见，确认之后才显示原极值位置及独立确认时间，不回填为当时已知交易信号

### Requirement: Independent completed series and owner validation

各组合 MUST 只消费 `active_products.txt` 研究边界内、由 `MarketDataService` 读取的 completed
Canonical `actual_dominant`。`1w / 1d / 60m` SHALL 独立读取本周期 Canonical，逐 Bar 校验
`physical_contract / segment_id / trading_day / bar_end`；浏览器和应用层不得用分钟线拼周线、
猜测主力或跨频回退。

segment ID MUST 绑定品种、物理合约及真实owner起点，不包含query cutoff、可变区段末尾或input hash；
同一合约退出后重返rank1 MUST 使用新owner起点与新segment ID，不能因合约代码相同继承旧区段。

同合约生命周期前缀可用于 warm-up，但跨物理合约或不连续 owner 区段 MUST 重置递归状态和参考持有。
warm-up Bar 不得产生有效主力区段内的 BUILD；新主力起点已经处于持有状态时，只能显示 HOLD 和
“无本段有效建仓记录”。60m 同一交易日可有多根 Bar，完整前缀 MUST 通过有界分页取得，不得静默截断。

#### Scenario: Weekly owner segment has no Bar

- **GIVEN** 全局映射包含一个没有该周期 Bar 的合法区段
- **WHEN** 查询周线
- **THEN** 不生成填充 Bar，也不要求周线区段集合等于日线集合；只逐根验证实际返回的周线 owner

### Requirement: Explicit as-of context

综合解释 SHALL 提供每个输入周期自己的 `bar_end` 与快照 `as_of`，并只使用该历史时点已经 completed
的事实。当前综合摘要不得冒充历史开仓依据；不能证明当时可知时 MUST 返回不可用。若公开页面使用未完成
大周期值，公式 parity 与 completed-only 期货输入适配身份 MUST 分别声明，不能笼统声称整体 page-exact。

#### Scenario: A higher-period Bar was not complete at the historical time

- **GIVEN** 某 60m Bar 发生时，本周周线尚未完成
- **WHEN** 显示该历史时点的多周期解释
- **THEN** 只允许使用当时已完成的大周期事实；不能借当前完整周线回填，不足时明确不可用

### Requirement: Separate trade actions from explanatory hints

主图过程提示 MUST 直接展示已接受快照中的 Hint，不在 Web 重新推算 4/7/11、J、D1–D6。
4/7/11、J、★B 与 ★S 采用价格坐标上的文字图层，不添加影响价格轴范围的辅助 series。
低点文字的 `LOW × 0.99` 仅为显示位置，不修改 `anchor_price`、动作参考价或收益。
主升浪 `main_values.magic11_count` 是既有 `newow_magic11_page_v1` 的计数线事实投影：
`1` 表示黄色，`-1` 表示红色，`null` 表示无可展示计数；它不是新的交易指标或状态。
非 eligible Bar 不生成计数线。图层开关、快照撤销和策略切换 MUST 清除对应文字及计数线；
不跨物理合约、计算段或来源身份拼接提示。它们继续保持 `quantity_effect=none`。
`main_values.ma10_display_v1` 为主升浪只读辅助线：同一计算段的 completed CLOSE 10 根简单均值，
不足 10 根为 `null`；采用粉色虚线显示。该独立显示版本不参与任何主动作、Hint 或收益公式，
不从 Web 当前分页窗口重新计算，不跨计算段连接。MA35/MA45 的原策略版本保持不变。

主动作 MUST 只有各策略自身的 `BUILD / CLEAR`。J、D1–D3、D4–D6、4/7/11、阶段、风险和结构信息
均为 `quantity_effect=none` 的 Hint，不得改变 entry、持有、收益、手数或仓位。无主动作是完成计算后的
有效结果，MUST 与 `EVIDENCE_REQUIRED`、`NOT_APPLICABLE` 和 retrospective repaint 分开表达，不能合并为
“无信号”。

Action MUST 带稳定 identity、策略及公式、周期、品种、物理合约、区段、Bar 时间、同 Bar 顺序、
动作类型和语义参考价。内核提供 `related_marker_ids` 时 MUST 优先精确验证并使用该关联；只有内核没有
关联 ID 时，策略 adapter 才可在同一策略、周期、物理合约和有效 segment 内运行确定状态机。Web 不得
模糊搜索最近 BUILD。完全相同的 identity/content MUST 幂等去重为一项；相同 identity 但 content 不同，
或出现乱序、跨策略/周期/合约/区段关联时 MUST fail-closed。震荡主图 v2 的 CLEAR 当根不得重新 BUILD；独立普通 AI 回测仍按 CLEAR 后 BUILD；
无法证明相对顺序的同 Bar Hint 只能作为 Bar 级提示。

#### Scenario: A reduction hint occurs during an open reference trade

- **GIVEN** 已有有效 BUILD，尚无 CLEAR
- **WHEN** 内核输出 J 或 D 风险提示
- **THEN** 图表与过程列表保留提示，但 entry、参考持有状态和收益公式不因该提示改变

#### Scenario: Oscillation chart CLEAR cannot rebuild on the same Bar

- **GIVEN** 震荡主图同 Bar 同时触及清仓和建仓阈值
- **WHEN** v2 内核输出 CLEAR
- **THEN** 当根只清仓；普通 AI 回测的独立同根先清后建不得改变主图 Marker

### Requirement: Initial trend or main-rise CLEAR without an entry remains an action-only fact

当趋势或主升浪某个物理 owner/segment 的完整、未左裁生命周期重放从有效黄带开始，之前没有任何真实或 warm-up
BUILD，且首次黄转蓝产生 CLEAR 时，产品 SHALL 输出
`CLEAR + trade_eligibility=INITIAL_CLEAR_NO_ENTRY + related_build_id=null`。该资格只允许用于
`trend / main_rise`、eligible completed Bar、`main_state=CLEAR` 和同 Bar `sequence=0`；不得用于震荡、BUILD、
已有 Action 的 owner、带关联 BUILD 或带持仓/收益事实的转换。

生产 replay MUST 由 `NewowProductReader` 在既有 MDS lifecycle coverage 验证成功后传递按
product/frequency/physical_contract/segment、首尾 Bar、数量、有序输入 SHA-256、source 和 cutoff 绑定的
evidence。adapter 与 ReferenceTradeProjector MUST 各自验证 evidence 与输入完全一致；缺失、错 owner、错周期、
左裁、Bar 替换、旧 cutoff 或重复 evidence 均 fail-closed。warm-up 中发生的初始 CLEAR 只消费一次资格而不输出，
后续不能重建资格；物理 owner/segment 切换后独立重置。

ReferenceTradeProjector SHALL 独立验证该 Action 的完整先前 frame/action 历史、对应趋势带或 MA35/MA45 状态和参考价；
验证成功后只追加一次 `INITIAL_CLEAR_NO_ENTRY` diagnostic，不创建或关闭 ReferenceTrade，不制造零收益，
closed/open/interrupted/initial-before-window 计数均不因此增加。之后真实 BUILD/CLEAR 仍按既有合同形成正常交易。
未来 Action 不得泄露到较早 as-of；viewport、分页和 chart limit 只能在完整 replay 后裁剪。

typed product schema 与 ReferenceTrade model SHALL 分别使用 `newow_product_detail_v2` 和
`newow_marker_reference_zero_cost_v2`。合同组须参与 cache、dependency proof、chart/reference page identity 与
ReferenceTrade ID；v2 Web MUST 拒绝 v1 envelope，旧 token/cursor 不得跨版本复用。公式、profile、
Action/Hint ID 和 capability/historical 合同保持。期货输入适配按本合同后续要求升级为
`newow_futures_segment_interrupt_no_trade_v2`。

#### Scenario: The first observed main-rise exit has no entry

- **GIVEN** reader 证明同一 owner 的完整前缀从黄带开始，之前没有 BUILD，当前首次黄转蓝
- **WHEN** adapter 和 projector 重放该前缀
- **THEN** 图表显示“清仓（无入场）”，详情说明未观察到可配对 BUILD，投影为零交易且不产生收益

#### Scenario: Lifecycle evidence does not bind the replay

- **GIVEN** evidence 缺失、错配、左裁、过期或被复用于替换过 Bar 的输入
- **WHEN** adapter 或 projector 尝试认可初始 CLEAR
- **THEN** 以 pairing/evidence conflict fail-closed，不从空 Action 历史推断生命周期完整

### Requirement: Reference return is not an account return

`ReferenceTrade` SHALL 是从当前数据和固定版本规则重算的只读投影，绝不是 Position、Order、Account、
Execution、Fill、Ledger 或 AlertEvent。趋势 BUILD/CLEAR MUST 使用内核慢线 B，震荡 MUST 使用 BUILD Bar
Low 与 CLEAR Bar High，主升浪 MUST 使用主带信号 MA45；绘图锚点、Hint 价格和 Close 不得替代这些语义价。

ReferenceTrade ID MUST 只由entry_signal_id、reference_model_version与futures_adaptation_version决定，
不包含exit、return、viewport或input hash；
OPEN变CLOSED、查询裁剪或输入指纹变化不得改写同一entry交易身份。
所有价格和参考收益 MUST 使用 Decimal 并序列化为十进制字符串；计算采用本地context的precision=28与ROUND_HALF_EVEN，
不得修改global Decimal context；显示舍入不得反向影响统计。对正数且有限的
有效参考价，CLOSED 单笔 SHALL 计算
`(exit_reference_price / entry_reference_price - 1) * 100`。该 long/flat 零成本乐观口径 MUST 明示
未计手续费、滑点、资金占用和真实成交限制，且不得推断手数、空单、账户净值或真实收益。

#### Scenario: A chart label uses a displaced price

- **GIVEN** D4 文字锚点为 Low×0.99，而主升浪 BUILD 语义参考价为 MA45
- **WHEN** 计算主升浪参考交易
- **THEN** 只使用主动作输出的 MA45，不使用 D4 锚点，也不推断真实成交

### Requirement: Do not manufacture exits

有效 BUILD 后在本 owner 区段未出现 CLEAR 时 MUST 保持 OPEN；样本结束、缩小图表或改变查询 through
不得制造 CLEAR。当前参考浮动只使用同周期、同物理合约的最新 completed Close；没有合法价格时明确
unavailable。

权威映射证明旧主力区段结束且尚未 CLEAR 时，记录 SHALL 转为 `ROLLOVER_INTERRUPTED`，保留原 BUILD，
并仅用旧主力有效区段内同周期最后一根 completed Close 单列 `mark_change_pct` 与估值时间。该值不是清仓价
或已实现收益，MUST 不计入 CLOSED 统计；不得跨频、跨合约、跨区段或用新主力补价。

#### Scenario: Rollover interrupts a losing trade

- **GIVEN** 旧合约已有 BUILD，尚无 CLEAR，中断时参考浮动为负
- **WHEN** 权威主力区段结束
- **THEN** 保留整笔历史并标为 `ROLLOVER_INTERRUPTED`，单列负浮动；不删除、不记成盈利或零收益，也不生成 CLEAR

#### Scenario: No eligible valuation price

- **GIVEN** 已发生换月但无法取得合法旧合约同周期估值
- **WHEN** 返回中断记录
- **THEN** 保留中断状态和原 BUILD，估值字段为不可用并带原因；不跨频或跨合约补价

### Requirement: Statistics independent of chart viewport

`display_window` SHALL 只决定图表 Bar；`performance_since / performance_through` MUST 是明确选择、显示且
独立的统计窗口。分页、缩放或拖动不得改变 ReferenceTrade identity 或统计。数据不完整时不得静默缩短后
仍称“全部历史”。

收益曲线使用同一统计窗口、截止与输入身份下的完整 `curve_trades`（仅计入统计的 CLOSED）；
交易列表 `items / next_before` 独立分页，不得因列表只读取首页而隐藏完整曲线。
前端必须校验交易身份唯一、已完成笔数和逐笔 Decimal 累计与服务端摘要一致；不一致时明确提示。

默认 membership 使用 `entry_in_window_v1`：BUILD 在统计窗口内才进入样本，且只有截止时点内已 CLEAR 的
CLOSED 交易进入胜率、均值与 `sum(single_trade_return_pct)` 简单百分比点合计。OPEN、
ROLLOVER_INTERRUPTED 与期初已有记录 MUST 分列。零笔 CLOSED 时胜率、均值和收益合计显示“— / 暂无已完成
参考交易”，不得以 0% 暗示表现；不得输出账户净值、年化、资金回撤、组合 Sharpe 或跨品种/组合账户收益。

#### Scenario: Viewport changes

- **GIVEN** 策略、数据、公式及 performance window 未变
- **WHEN** 用户向左加载或缩放图表
- **THEN** 已完成交易数、统计与记录 identity 不变，仅图表展示窗口变化

### Requirement: Isolate exact page comparator semantics

五窗口 `10/20/24/30/52` 比较器若恢复，MUST 使用独立、已验证的页面 identity。同 Bar Close、零成本、
收益相加与样本末理论平仓只属于比较器假设结果，不得替换三策略 Action 参考价或不伪造退出政策。
比较器排名 SHALL 标注样本内，不自动改主策略参数，不接因果研究、ReferenceTrade 或候选晋升。

#### Scenario: The page comparator closes a sample-end position

- **GIVEN** 五窗口比较器按其独立页面合同计算期末理论平仓
- **WHEN** 同页展示三策略参考历史
- **THEN** 理论结果只属于比较器，不改变 ReferenceTrade 的 OPEN 状态，也不新增 CLEAR

### Requirement: Explain without changing main actions

综合解释 SHALL 输出输入事实、来源周期与时间、规则 ID、方向、参考仓位区间、确定性拆分、波动率、第一行动
和稳定 token；它 MUST 不产生第十条综合策略，也不得反向改变 BUILD/CLEAR。13 格 MUST 保留源页面已经确认的
原控制流及其不可达 warning 分支，周日 16 组合保持其解释 identity；任何行为修正 MUST 使用新的 clean-room
formula/rule identity 并经过独立审阅，不得覆盖或静默改写现有 page identity。第一版不调用外部 LLM。

证据状态 MUST 与功能结果分离为 `ACTIVE_CODE_VERIFIED / RESEARCH_EVIDENCE_ONLY / EVIDENCE_REQUIRED /
OUT_OF_SCOPE`。缺原始证据的阈值、评分、排序或诊断映射 MUST 标为 `EVIDENCE_REQUIRED` 并阻塞该功能的
精确复刻验收；不得用通用技术分析、0 分或“暂无信号”填补。其他已验证功能可以独立交付。

#### Scenario: Only a research summary is available

- **GIVEN** 某评分只有汇总匹配率而缺可核对的完整规则或输入
- **WHEN** 恢复其产品功能
- **THEN** 标记 `EVIDENCE_REQUIRED` 并阻止该功能被验收为精确复刻，不用通用指标知识补分支

### Requirement: Keep retrospective display outside trade authority

照妖镜 MUST 保持 `repainting=true / formal_signal_eligible=false`，只在独立回看副图显示，不进入
BUILD/CLEAR、ReferenceTrade、胜率、综合交易动作或历史当时可知 Hint。杯柄 SHALL 保持既有 D1 clean-room
identity 与确认时间语义；`pivot_at` 不得冒充首次可知时间，其他周期为 `NOT_APPLICABLE`。

组件公式 parity、期货输入适配、参考交易政策和证据包可重放性 MUST 分别声明；completed-only、换月中断、
统计窗口与本合同收益摘要不属于证券页面原样行为，整个产品不得笼统标记 `page_parity=true`。

#### Scenario: Retrospective marker changes

- **GIVEN** 照妖镜随新增 Bar 重绘历史图形
- **WHEN** 刷新页面
- **THEN** 只更新标明回看的图层，不改 ReferenceTrade 的 BUILD/CLEAR 与收益，也不把回绘点写为当时的交易原因

### Requirement: Render the frozen mirror display without changing its values

照妖镜副图 MUST 使用冻结 v3.2.82 的六类柱线与叠加顺序：进场红色宽柱、拉高黄色宽柱、
洗盘绿色窄柱、出货蓝色窄柱，以及退场和诱多细虚线。零轴 SHALL 位于绘图区 48%，
可见窗口的上方与下方 SHALL 分别缩放；诱多参与上方最大值但按下方比例绘制的原件规则 MUST 保留。
“小心”三角、文字和引线 SHALL 按原件显示，原件已隐藏的星标 MUST NOT 恢复。
这些坐标变换 MUST NOT 修改原始指标值、公式身份或 retrospective-only 边界。

#### Scenario: Pan changes visible extrema

- **GIVEN** 可见区外存在更大的照妖镜值
- **WHEN** 用户平移、缩放或加载历史窗口
- **THEN** 副图只按当前可见窗口重新缩放，时间坐标与主图对齐，不连接成通用指标折线

### Requirement: Default D1 view uses a verified completed close

默认 `1d` 页面 MUST 先由服务端按权威 Calendar/Session 解析最近已完成交易日，
并使用该日最后 Session 结束后一个微秒作为整个页面的统一 `as_of`。
服务端 SHALL 使用既有 reader 验证主图的 owner、物理历史、质量和预热；
返回 `requested_at`、`expected_trading_day`、`available_trading_day`、`as_of` 与
`freshness`。页面 MUST 标明实际收盘日期，待更新时 MUST 同时标明目标交易日。
日线未完成时不得要求尚未发布的当日历史映射，也不得用墙钟时间冒充日线事实截止。

若最近已完成交易日缺少尚未发布的 MainContractMap，默认解析 MAY 验证并展示前一完成交易日，
且只能后退这一个末尾交易日。其他数据缺失、质量/身份冲突、损坏或来源错误 MUST 显式失败，
不得扫描更早历史凑成成功。主图解析成功后，参考及副图 SHALL 使用同一 `as_of` 独立报告状态。
该模式不改变固定 `as_of` 请求的 owner 校验、策略公式或参考收益。

#### Scenario: Post-close publication is pending

- **GIVEN** 最新已完成交易日的映射尚未发布，前一完成日的日线已通过完整输入验证
- **WHEN** 用户打开默认日线页面
- **THEN** 主图使用前一完成日的精确截止，页面显示目标日待更新，参考及副图使用相同截止

#### Scenario: Historical input is corrupt

- **GIVEN** 最新候选的物理分区或身份存在冲突
- **WHEN** 用户打开默认日线页面
- **THEN** 页面明确失败，不自动回退前一日

### Requirement: Historical snapshot selection is explicit and verified

显式当前事实请求输入不足 MUST 明确不可用，不得自动使用历史数据或推断缺失 owner。
用户主动选择历史入口后，服务端 SHALL 从权威完成交易日逆序检查最多 20 个候选；
候选 as_of 为该日最后 Session 结束后一个微秒且不得晚于当前时间。
返回候选前 MUST 使用既有 reader 验证主图和照妖镜所需完整输入，包括同合约 warm-up 和物理可读性。
只有可证明为缺失的数据错误允许检查更早日期；身份、完整性或截止时间冲突、未知错误、取消或超时 MUST 停止。
`CONTRACT_REPLAY_COVERAGE_UNAVAILABLE` 旧 code 本身 MUST NOT 授权历史回退；只有结构化
`REPLAY_PREFIX_MISSING` / `REPLAY_ENDPOINTS_MISSING` 或明确缺失的 Calendar、Session、合约元数据
等 reason 允许继续既有限定候选搜索。额外 Bar、重复/乱序、截止不一致以及无已知 reason 的基础设施失败
必须立即停止。除本合同定义的严格期货无交易事实外，原始非正价格使用
`NEWOW_SOURCE_NONPOSITIVE_PRICE`，不得跳行、填充或改变 warm-up；该来源限制不授权更早候选回退或重复下载。
候选日期 SHALL 分批读取，不能另加自然日截止而缩短最近 20 个完成交易日的范围；
解析器 SHALL 使用 30 秒单调时钟预算并在读取边界检查取消，超时后不得返回成功。

客户端 SHALL 显著显示历史截止时间并提供返回当前入口；切换时取消旧请求、重置 token 与分页，
所有面板 MUST 使用同一 as_of；历史模式 SHALL 隐藏独立的当前日报价与当前合约标题，返回当前后恢复。
候选验证只覆盖主图和照妖镜，其他面板 SHALL 独立报告输入不足。
该入口 MUST NOT 下载、写入、推断主力映射或静默放宽原当前请求的 owner 边界。

#### Scenario: Current owner missing but historical input complete

- **GIVEN** 当前日期映射缺失且较早完成交易日通过完整输入检查
- **WHEN** 用户主动选择最近可用历史快照
- **THEN** 页面使用已验证历史 as_of 并持续标明截止时间，当前输入 Gate 保持未关闭

#### Scenario: No verified candidate within the bound

- **GIVEN** 最近 20 个完成交易日均存在输入缺口
- **WHEN** 用户请求历史快照
- **THEN** 返回明确不可用，不继续扫描或以部分输入生成成功响应

### Requirement: Futures no-trade facts pause effective observations

Newow 期货输入适配 SHALL 将权威 Canonical 中同时满足 `open=high=low=close=0`、`volume=0`、
`turnover=0` 的完成 Bar 识别为严格 `NO_TRADE` 事实。原始 Bar、日期、coverage 与 lineage MUST 保留在
Canonical/MDS；适配层 MUST NOT 用前收、结算价、插值或任意正数改写它。

严格 `NO_TRADE` 不得构造 `NewowDailyBar`，不得进入指标窗口，不得推进 warming、周期计数或策略状态，
不得生成 Action、Hint、ReferenceTrade 或再次确认 HOLD。下一根有效 Bar SHALL 直接承接上一根有效 Bar；
依赖前收的指标按这两根有效观察计算，因此无交易间隔后的价格跳空仍由恢复交易 Bar 自身表达。
该规则对 owner 前同物理合约 warm-up 和 owner 内有效观察一致适用。

部分零价、`turnover` 缺失或其他不能严格证明无交易的非正价格事实 MUST 继续 fail-closed；
例外仅为来源质量合同严格定义且完整可验证的物理合约 D1 `PRICE_UNAVAILABLE`，以及日线质量策略 v2 显式接受的 `NONPOSITIVE_CLOSE`。
它是来源质量中断，不是 `NO_TRADE` 或行情 Bar。reader/readiness SHALL 公开 raw、effective、
`NO_TRADE` 与价格不可用数量，并把 `newow_futures_quality_observation_v2` 纳入输入证明；
旧日版产品与 ReferenceTrade 使用 `newow_futures_quality_segment_v3`；日线质量策略 v2 使用 `newow_futures_daily_quality_segment_v4` 与 `newow_futures_daily_quality_observation_v3`，旧身份不改写；隔离候选 W1 使用
`newow_futures_weekly_quality_segment_v1`，不改写既有 D1 Trade ID。不得笼统声明证券页面原样 parity。

#### Scenario: A zero-activity futures day appears in warm-up

- **GIVEN** 权威物理合约前缀包含严格 `NO_TRADE`，其后恢复为有效正价 Bar
- **WHEN** 三种 Newow 策略重放同一 owner 生命周期
- **THEN** 输出等同于有效观察序列中不存在该 Bar，所有指标、状态、Action 与 ReferenceTrade 均不多走一步

#### Scenario: A zero price still carries activity

- **GIVEN** 非正价格 Bar 的 `volume`、`turnover` 或其他严格条件不满足
- **WHEN** reader 构造策略输入
- **THEN** 除上述已证明的窄 D1 类型外，返回 `NEWOW_SOURCE_NONPOSITIVE_PRICE`，不把异常降级为无交易日

### Requirement: D1 price-unavailable days split calculation and reference history

同一物理合约的 D1 `PRICE_UNAVAILABLE` 日，以及日线质量策略 v2 所接受的已验证 `NONPOSITIVE_CLOSE` 日，MUST 在该合约有效前缀切断计算，即使当时尚未成为
rank1。物理合约及 owner segment 身份保持原样，计算区段 MUST 有独立版本化身份；后续有效
completed Bar 从新段重新预热所有依赖指标和策略状态，不得跨断点继承递推状态或配对见证。
按 owner 排列的物理生命周期前缀不保证全局时间递增。每根 Bar 的断点归属 MUST 仅取同一
`physical_contract + owner segment` 中 `effective_at <= bar_end` 的最近中断；不得因前一 owner
已推进到较晚日期而提前应用后一 owner 的中断。完整窗口与独立 owner 前缀的标记及重放 MUST 一致。
其他 owner 的异常不得传染当前完好 owner。只有满足各自真实预热条件的当前状态可标 READY；
最新已完成日恰为缺价或仍在预热时，不得以断点前旧 Frame 冒充当前 READY。

断点前真实 CLOSED 参考交易可保留；断点时 OPEN MUST 转为 `DATA_INTERRUPTED`，保留 entry 和
中断时间，但无 exit、无已完成收益。断点后 CLEAR 不得配对断点前 BUILD；无可验证 BUILD 的
初始 HOLD 不得制造 OPEN。`DATA_INTERRUPTED` 与换月中断分别标示，均不计入 CLOSED 统计。
统计仅可汇总有效计算区段内的真实 CLOSED 样本；历史窗口若有缺价或重新预热，MUST 明示
`PARTIAL`、排除区段及原因，不得展示为连续完整历史收益。页面参考仍为零成本乐观展示，
不是模拟或真实成交；不得从数据缺陷推断交易所停市或供应方错误。

W1 只在完整 ISO 周末应用由 D1 来源逐端点证明的 `weekly-d1-quality-v1` 中断；一周多日缺价合并为
一个稳定中断，保留原始缺价日期和来源摘要。该周无有效 W1 Bar，后续正常周从新计算区段按周线
预热。末尾中断即使没有后继 Bar 也必须终止当前 READY/OPEN；跨断点 CLEAR 不得配对旧 BUILD。
普通缺日、同端点旧 W1 与质量冲突时返回来源错误，不得按质量中断跳过。
只读 dependency 报告中的 W1 `DATA_READY` 表示预期端点由正常 W1 Bar 与已证实中断精确覆盖，
不等于策略当前 READY 或历史全正常；报告必须给出 `source_quality` 和中断数量，且两种数量之和
等于预期端点数。候选验收须单列中断依赖与当前业务状态。

#### Scenario: One price gap during an open reference trade

- **WHEN** 完整来源证明显示 owner 内一日价格不可用
- **THEN** 该日无 Bar/Marker/成交，OPEN 变为 DATA_INTERRUPTED 且已完成收益为空；后续计算重新预热

#### Scenario: Clean suffix after a gap

- **WHEN** 新计算段已有足量有效 completed Bar
- **THEN** 当前策略可 READY，但历史窗口仍显式 PARTIAL 且只展示有效区段样本统计

### Requirement: Sectioned product delivery is computation-bounded

首次日线/周线 `chart` MAY 使用 `resolve_current=true`，MUST 与显式 `as_of`、窗口、旧游标和
snapshot token 互斥。服务端 SHALL 直接返回解析器已验证的同一主图及 `snapshot_context`，
不丢弃主图后重读。后续 section SHALL 绑定返回的截止与快照证明。待更新或覆盖不足时，
默认当前模式 SHALL 只保留明确截止时间的价格预览，不显示策略、信号、解释或收益；显式历史回看独立。

#### Scenario: Price precedes verified strategy

- **WHEN** 当前身份的正式主图尚未验证或最新周期待发布
- **THEN** 客户端可从 `/bars/page` 或有界历史缓存展示带截止时间的价格，MUST 隐藏旧策略事实
- **AND** 已验证主图一次性接替预览，当前辅助随后读取，解释、收益和双策略参考仅在可见或主动展开时读取

详情价格缓存 SHALL 仅用于预览，内存常驻上限8MiB、磁盘32MiB、最长7天，来源/序列/合约/周期/窗口隔离；
缓存命中和TTL不证明当前映射、质量或输入。静态目录显示缓存最长24小时，主力映射仍需新读取。
能力配置 SHALL 会话共享5分钟并合并在途请求，支持ETag和刷新；304无已验证缓存体 MUST 失败。
冻结权益仅按run/hash复用。前台只读传输上限2、后端重型计算上限1；离场取消等待任务及最后订阅，
保留其他有效订阅。gzip只影响传输，不改变数值、窗口或后端缓存预算。

新的 `GET /api/v1/market/newow/strategy-detail` MUST 使用单一路由和显式
`section = chart | auxiliary | reference | explanation | comparator`；省略时仅为 `chart`，MUST NOT
提供隐式 `all`。每次请求只读取和计算该 section 的必要依赖，不能先计算整包再删掉未请求字段。

`chart` SHALL 只装配当前组合的 completed Bar、主图值、状态、有序 BUILD/CLEAR、适用 Hint 与诊断；
`auxiliary` SHALL 只计算显式选择的一个副图或杯柄；`reference` SHALL 使用完整统计输入并分页投影；
`explanation` SHALL 只读取趋势/震荡在 `1w/1d/60m` 的必要事实和 D1 波动前缀；`comparator`
SHALL 只在显式请求时运行。图表默认 500 根、单页最多 2000 根并使用严格向左时间游标；这些响应限制
MUST NOT 截断 warm-up、owner 验证、参考统计或比较器的必要计算输入。

所有 section SHALL 返回共同查询身份、实际读取身份和该 section 的真实输入指纹。响应中的五个 section
字段各自使用 `{delivery, status, value}` wrapper：请求项 `delivery=delivered` 并保留真实运行/证据状态，
四个未请求项 `delivery=not_requested, status=null, value=null`。`not_requested` 不是 Core `FeatureStatus`，
客户端 loading 也不是业务运行状态。

#### Scenario: Chart is requested before research panels

- **GIVEN** 客户端只请求默认 `chart`
- **WHEN** 服务装配响应
- **THEN** 不调用 ReferenceTrade 统计、三副图、多周期解释或比较器，主图不等待未请求研究

### Requirement: Oscillation breakout price line is independent page decoration

`newow_oscillation_breakout_line_page_v1` SHALL show an orange (`#FF9800`) dashed native price line
labelled `突破 score/7` on a ready oscillation chart. It uses the existing public volume/body/penetration
score, selects the latest eligible displayed CLEAR with score >=4, and scans the last 50 loaded Bars for
the latest high touching inclusive HHV10 with score >=4 regardless of holding state. A newer raw candidate
uses its close; a same-date CLEAR retains the server reference price. The next one or two available Bars
may add one point if their close exceeds their own inclusive HHV10; valid aligned OHLC cannot satisfy
that condition, so Web MUST NOT invent a confirmation or change it to a different threshold.

Selection and score windows SHALL stay within the latest contiguous physical contract/physical Segment/
calculation Segment. Scoring requires ten loaded, completed Bars in that run; insufficient loaded prefix
does not borrow from another owner. Per-Bar source identity alone is not a reset. A price outside
0.01–50 times the latest close SHALL be suppressed. Strategy switches, unavailable/loading charts,
and absent candidates SHALL remove the old line. The line is page-parity decoration (`executable=false`),
MUST NOT create Actions/Hints or alter strategy formulas, ReferenceTrade, or returns. Reference source:
public v3.3.59 `_updateBreakoutLines`, audited HTML SHA-256
`b12da74d89a7ac304d7479999d11f13ab53ced834a8472f937d78a0c1bd03709`.

#### Scenario: Breakout decoration uses a qualifying completed candidate
- **WHEN** a ready oscillation chart contains a qualifying score >=4 candidate within its latest contiguous calculation segment
- **THEN** the chart displays the orange dashed breakout price line using the candidate selection and price rules above
- **AND** strategy Actions, ReferenceTrade prices and returns remain unchanged

#### Scenario: Switching or insufficient inputs clear the prior breakout line
- **WHEN** the chart is loading, unavailable, switches strategy or has no qualifying candidate in its current calculation segment
- **THEN** the prior breakout price line is removed without borrowing an older owner or changing the formula threshold

### Requirement: Trend channel dots are independent aligned display facts

`strategy=trend` 的 `chart.value` SHALL 返回独立 `trend_channel` 图层。绿色上轨逐 Bar 使用冻结
v3.2.82 页面 `HHV(high,10)`，红色下轨逐 Bar 使用 `LLV(low,10)`；两者只读取该 chart replay
已经读取的同批 completed Bars，并按 `(physical_contract, segment_id)` 重置。少于十根的真实
Segment 前缀 SHALL 保留页面的部分窗口语义，第一根的 upper/high 与 lower/low 即为可用值；不得以
固定十根门槛删除这些页面事实。若权威 Bar 缺失、Bar 与图层 owner/source 身份冲突或无法建立有效
同 Segment prefix，则对应点 SHALL 为 `status=unavailable`、`upper/lower=null` 并返回 reason code，
不得跨换月借值或补造坐标。同一 owner run 的唯一 Bar 时间倒序时整个 run SHALL fail-closed；重复 Bar
及其后不足十根可信 Bars 的污染前缀 SHALL unavailable，只有重新积累十根严格递增、非重复 Bars 后才可
恢复 ready。`source_identity` 是逐 Bar 来源身份，图层必须逐点原样对齐，不能误当成 owner-run 常量。

图层及每个点 SHALL 保留 `formula_version=newow_hhv_llv_channel_page_v1`；每个点 SHALL 与返回 Bar
按数量、顺序、`bar_end`、physical contract、Segment 和 source identity 一一对齐。该公式身份 MUST
NOT 加入 trend `ProductIdentity.formula_versions`，也不得改变 `main_state`、主图 A/B、Action、Hint、
ReferenceTrade 或收益。非 trend chart SHALL 返回 `trend_channel=null`；trend 响应缺少该字段或返回 null
时 Web SHALL 拒绝该 chart，不能把合同缺失静默解释为无图层，也不得在浏览器计算替代值。

Web SHALL 使用独立 primitive 在真实价格坐标绘制圆点，不连线：upper 为
`rgba(52,199,89,0.9)`、lower 为 `rgba(255,59,48,0.9)`、媒体坐标半径固定 `2.5px`。趋势柱继续位于
bottom layer，圆点位于 normal layer，K 线与 Action marker 交互保持可见。product、strategy、
frequency、snapshot、page identity 或分页累积变化时，primitive SHALL 以当前已验证图层整包替换；
null 或非 trend 响应 SHALL 清空旧点。

#### Scenario: A new physical owner begins after a high prior segment

- **GIVEN** 前一 Segment 的十根 high 均高于新物理合约第一根 high
- **WHEN** trend chart 计算新 Segment 的第一个通道点
- **THEN** upper 等于新 Bar high、lower 等于新 Bar low，不继承旧 Segment 极值

#### Scenario: An unavailable point is aligned but not drawn

- **GIVEN** chart 返回与 Bar 同位置但 `status=unavailable` 且 upper/lower 为 null 的通道点
- **WHEN** Web 验证并投影主图
- **THEN** 保留显式不可用事实但不生成绿色或红色圆点，也不使用邻近 Bar 补点

### Requirement: White detail preserves section ownership and accessible disclosure

The Newow route SHALL use a white full-width shell with document scrolling, a compact two-line
strategy summary, inline expanded explanation and one native modal dialog. Dialog controls SHALL
support keyboard focus containment, Escape, backdrop close and trigger focus restoration without
reviving an old identity. Historical Action/Hint dialogs SHALL retain their own exact facts;
current snapshot explanation MUST NOT be presented as historical reasoning.

The chart SHALL share one timeline across price, same-Bar volume and one selected auxiliary pane.
MACD SHALL load by default after chart acceptance; reselecting the selected component MUST NOT
close or reload it. Every selected auxiliary request SHALL carry the accepted chart's exact
`chart_from/chart_through` window and snapshot proof. A compatible chart-window change SHALL move
the auxiliary lifecycle out of ready until that exact window is loaded or restored from its own
window-keyed cache; same-window chart pagination MUST NOT cause a duplicate auxiliary request.
The quote SHALL use an independent bounded completed actual-dominant D1
read of two Bars with physical-owner validation, labeled as non-live. Reference SHALL load once
on first visibility, preserve explicit retry and manual cursor pagination, and render vertical
cards with raw identities accessible in details. Filtering and chart location MUST NOT alter
server statistics. Explanation and comparator SHALL remain user-requested and distinct.

#### Scenario: Reference section enters the viewport repeatedly

- **GIVEN** the reference section has already loaded for the accepted identity
- **WHEN** it leaves and re-enters the viewport
- **THEN** the client SHALL reuse it without prefetching every history cursor
- **AND** a failed first request SHALL require explicit retry

#### Scenario: Chart navigation changes auxiliary ownership

- **GIVEN** the current auxiliary is ready for the accepted default chart window
- **WHEN** exact reference location loads an older owner window and the user later returns to current
- **THEN** each accepted window selects auxiliary facts by the same snapshot and exact from/through bounds
- **AND** no prior ready auxiliary is aligned to a different owner window or exposed as ready-empty

### Requirement: MACD auxiliary display preserves the generic kernel contract

`section=auxiliary&component=macd` SHALL remain a read-only display branch of the existing route, with the same product identity, snapshot proof, resource budgets and physical-owner lifecycle. It MUST use the registered TA-Lib MACD implementation with fast=12, slow=26 and signal=9, and expose the TA-Lib DIF, DEA and histogram outputs directly. The display calculation MUST NOT apply the legacy `sma_window` custom kernel or an additional histogram ×2 multiplier. The formula identity SHALL be `talib_macd_12_26_9_v1`; the display adapter identity SHALL be `guiyi_newow_macd_display_v2`. TA-Lib package version and parameter identity MUST be included in the calculation manifest/cache identity. The client SHALL retain `parameters_hash` as 16 lowercase hexadecimal characters, distinct from the 64-character source/snapshot SHA-256 fields. The display adapter version and parameters hash MUST participate in the MACD section cache key.

Each physical owner segment SHALL calculate from the existing completed, as-of-bounded lifecycle replay prefix before projecting observation-eligible points into the display window. Warm-up-only Bars MAY seed that same physical segment but MUST NOT be displayed. The adapter MUST NOT fetch provider data, borrow another contract's state, change strategy formula versions, Action or ReferenceTrade identities, or turn missing/warming values into zero.

The MACD-only envelope SHALL retain `display_adapter_version`, `parameters` and `parameters_hash`; each segment's `data.dif/dea/histogram` SHALL contain aligned points with `bar_end`, `value`, `ready`, `valid` and `reason`. Readiness SHALL follow finite TA-Lib output and the registered warm-up policy; non-finite values MUST remain unavailable. The branch SHALL set `repainting=false`, `formal_signal_eligible=false`, `page_parity=false`, and `allowed_uses=["research_display"]`. Existing auxiliary branch shapes SHALL remain compatible; the top-level envelope SHALL remain `newow_product_detail_v4`. MACD MUST NOT feed actions, reference returns or Alert. The client SHALL reject malformed, non-finite, misaligned or contradictory points.

#### Scenario: Display windows share a physical MACD prefix

- **GIVEN** two compatible snapshots differ only in their requested display windows
- **WHEN** each window displays the same physical Bar
- **THEN** DIF, DEA and histogram values and point states SHALL be equal for that Bar
- **AND** a later physical owner segment SHALL restart its own MACD calculation prefix.

#### Scenario: MACD output follows TA-Lib directly

- **GIVEN** a valid completed same-owner Bar prefix and the registered TA-Lib 12/26/9 definition
- **WHEN** the auxiliary MACD section is calculated
- **THEN** its DIF, DEA and histogram are the direct TA-Lib outputs with no additional histogram scaling
- **AND** the section remains research-display-only and does not affect strategy actions, reference returns or Alert.

### Requirement: Reference cutoff is authoritative and independent of chart data

`performance_since / performance_through` SHALL 表示用户明确选择的统计 membership 窗口，并必须成对。
省略统计窗口时，默认 `performance_through` MUST 不晚于请求 `as_of` 对应的上海日期，不能跟随
服务端墙钟推进到历史快照之后；实际可用截止仍由权威 Calendar/Session 解析。
Reference 的实际估值/状态截止 MUST 由所选 `performance_through`、权威 Calendar/Session 与请求 `as_of`
共同解析，且不得晚于 `as_of`。服务 MUST 返回请求统计窗口、实际 `reference_cutoff`、实际可用 through
及其 availability；数据不完整、节假日、非交易日、夜盘跨自然日和未完成 W1 不得用自然日午夜、服务端
当前时间或任意一根 Bar 静默替代。

Web MUST 分开显示用户选择的 `performance_through` 与服务端返回的
`actual_available_through`。只有服务端以 typed availability 明确指出当前选择包含未完成 W1，且同时返回
精确的最近完整统计边界时，页面才 MAY 提供“使用最近完整统计区间”动作；客户端不得按星期、节假日表或
本地时钟猜测该边界。该动作 MUST 以服务端边界显式重发 reference 请求，不得静默改变统计窗口或复用旧摘要。

投影 MUST 以 `reference_cutoff` 重放，且 `ReferenceProjection.as_of == PerformanceWindow.cutoff`。
所有时间比较按同一 UTC instant 进行，`fact_time <= reference_cutoff <= request_as_of` 的事实可见，严格晚于
cutoff 的事实不可见；`as_of == server_now` 合法，只有 `as_of > server_now` 为 422。若 `as_of` 早于所选
through 的权威 session 完成时点，服务返回实际更早的 available through/cutoff 与降级 availability，
不得读未来或伪称完整窗口。
统计截止之后发生的 CLEAR、Hint 或 owner 边界不得进入早期快照；图表即使展示更晚行情也不得关闭早期
ReferenceTrade。显式延长统计截止后可以形成新的 CLOSED，但 reference trade identity 仍只由 entry 与
固定政策决定。viewport、chart cursor 与 `history_limit` MUST NOT 改变同一统计窗口的 summary、trade id
或 reference 指纹。

#### Scenario: A later CLEAR is visible only on the chart

- **GIVEN** BUILD 位于统计窗口内，CLEAR 晚于已解析的 reference cutoff，但图表窗口已经包含该 CLEAR
- **WHEN** 同一查询身份请求 `reference`
- **THEN** 截止时 ReferenceTrade 仍为 OPEN 且 closed_count 不增加；只有用户显式延长截止后才变为 CLOSED

#### Scenario: Night session belongs to the authoritative trading day

- **GIVEN** 夜盘 Bar 的自然日与 trading_day 不同
- **WHEN** 解析统计 membership 与 cutoff
- **THEN** 使用权威 trading_day 和 Session，不使用 `bar_end.date()`

#### Scenario: An unfinished weekly interval offers an explicit completed-window action

- **GIVEN** 用户选择的 `performance_through` 落在服务端判定的未完成 W1，且响应返回最近完整统计边界
- **WHEN** 页面呈现 reference availability
- **THEN** 同时显示选择截止、实际可用截止与未完成原因，并提供一次显式的最近完整区间重载动作
- **AND** 节假日、跨年周或缺少服务端边界时客户端不猜测可用日期

### Requirement: Explanation inputs are server constructed and source bound

HTTP 客户端 MUST NOT 提交 evidence 对象、任意 signal 值、原件 hash 或公式参数来获得 verified 状态。
应用层 SHALL 从 ProductReader 的 completed Bar、受控 strategy replay 与 owner 上下文构造 P3 输入；每项
输入 MUST 携带 role、来源类别、公式/适配版本、周期、`bar_end`、physical contract、segment、`as_of`
和实际依赖。固定原件 hash 只证明规则来源身份，不证明当前数值来源。

可直接核验的价格 MUST 与读取的权威 Bar 值逐字段一致；不得仅以相同时间证明相同数值。页面前端、页面
API、clean-room 与归一期货适配 SHALL 分开标识；页面 API 与前端的已知冲突不得机械统一。不能从现有原件
证明来源或时机的字段 MUST 只使对应子功能 `evidence_required`/`unavailable`，并列出缺失项；不能用当前
选择的主策略状态替代综合解释的全部趋势/震荡输入。`previous_close=None` 时价格 guard SHALL 明示未激活，
并保留 raw/display 值，不能把上一根当前周期 Close 擅自称为页面昨收。

#### Scenario: Client supplies a forged evidence hash

- **GIVEN** 客户端尝试提交 evidence、signal 或 hash 参数
- **WHEN** 请求新 GET
- **THEN** 以 422 拒绝，不能因此产生 verified P3 输出

### Requirement: Snapshot reuse and bounded resources never replace validation

支持的部署拓扑 SHALL 在同一 API 入口使用单个应用进程，统一持有 snapshot cache、重型门禁与在途去重。
正式启动入口 MUST 显式固定一个 worker，环境并发默认值不得扩大该数量；多 worker 或多个 API 副本不在
当前支持范围。单进程内多连接请求 MUST 在共同事实兼容时接受同一有效 token，不得依靠连接粘滞。
进程重启、淘汰或过期后的 token MUST 按既有失效语义返回分类 409，不得因重算相同事实接受未知 token。

应用层 SHALL 分开查询身份、输入事实身份和实际读取时间。若无可靠全局 revision，
`data_revision_identity` MUST 为 null；`input_content_sha256` 仅为真实输入指纹，不是 Canonical revision 或
历史 PIT 快照。跨 section 拼接只能在共同依赖逐字段一致且相关来源版本兼容时发生。

Optional `meta.shared_input_proof` SHALL use schema `newow_shared_input_proof_v1`, with
`market_input_sha256` and nullable `auxiliary_input_sha256`. The market proof SHALL bind the complete
authoritative read, including physical warm-up Bars, owner mapping/boundaries, calculation and quality
segments/policies, lifecycle evidence, cutoff and exact display/statistics windows, independently of
strategy and strategy formula. Auxiliary proof SHALL additionally bind the selected component and its
own formula/parameter/adapter identity; strategy-dependent applicability MUST remain distinct.
Responses without this optional proof remain valid legacy responses, but SHALL NOT authorize
cross-strategy display reuse. Matching proof permits only shared market/auxiliary display reuse; it
does not replace existing snapshot validation, cursor identity or strategy-specific result identity.

客户端可省略 snapshot token；服务端 snapshot/cache 机制仍是 P4 必做。token MUST 是有界、进程内、不透明
且非权限凭证，绑定 product/strategy/frequency/series/as-of、共同 owner/Bar 逐事实证明和来源版本；entry namespace
只使用规范化查询身份，entry 内保存并扩充已验证的共同事实集合。跨 section 时 MUST 至少存在共同事实，且相同
frequency/contract/segment/bar_end 的 OHLCV/OI、trading_day、source identity 与 eligibility 必须逐值相等；无共同事实或
任一重叠事实冲突均拒绝。section result/dedup key MUST 另含实际 section 输入指纹与规范化参数：chart 的
from/through/cursor/page identity、auxiliary component、reference performance window 与 history cursor/page identity。
summary 可在同 reference 指纹下共享，页结果不得跨 cursor/limit 复用。TTL 固定 300 秒且只负责淘汰，不能证明新鲜度。
最多保留 32 条、总计 128 MiB、单条超过 32 MiB 不缓存，按 LRU 淘汰。
预算 MUST 包含 entry 中验证proof、共同事实、结果及实际容器/index分配容量，不得只计算响应value。
扩展proof或插入结果前 MUST 先估算增量并校验单条/总预算；超限必须原子拒绝或按既有缓存政策淘汰，
不得留下半更新proof、超额entry或错误token；拒绝时未过期旧entry的value、proof、token、TTL和LRU位置必须不变，
也不得以缓存命中绕过逐事实重验。旧 cursor、失效 token、数据修订或共同事实冲突 MUST 返回
可分类 409，要求客户端清除相关旧结果并重建快照；不得无限自动重试或继续旧 cursor。

结果容量拒绝后，若请求携带的既有 token 仍有效、namespace 一致，且本次重新验证的 proof **全部键和值**
已被该 entry 保存并覆盖，响应 MAY 绑定该既有 token；这不表示超限结果已缓存，不更新 proof、TTL 或 LRU，
也不得返回未原子保存的更早窗口导航。只有交集相同而存在未保存的新 proof 键时不得采用该路径；首次超限读取、
失效 token 或缓存关闭时仍不得宣称已建立 snapshot。

失败、不完整读取和未验证结果不得缓存。关闭缓存时结果、身份和错误语义 MUST 不变。reference/comparator
共享同一个重型预算：运行并发 1、等待队列最多 2、等待 5 秒超时；第三个等待者或超时返回429。
等待中的当前主图优先于所选辅助、可见收益/解释及历史追加，同级 FIFO；不抢占运行任务，
不扩大既有持久化参考读取的独立额度。取消或超时的等待任务不得取得执行额度。
排队取消必须移除 waiter 并释放名额，运行阶段在安全边界释放 permit，不新增常驻 worker。取消 MUST
传至分页和安全计算边界；共享计算以相同 entry key+section result key 去重且只有最后消费者取消才停止。对不可抢占原语不得承诺
浏览器 abort 即瞬时停止，也不得跨线程共享不安全数据库 Session。

#### Scenario: Independent connections share one snapshot owner

- **GIVEN** 单 API 应用进程已签发一个有效 token，共同输入事实未变
- **WHEN** 多个独立连接交错请求 chart、reference、auxiliary 与分页或历史定位
- **THEN** 兼容请求共用该 token，各自保持窗口、cursor 和输入身份，不发生进程归属引起的 409

#### Scenario: Restart invalidates the previous process token

- **GIVEN** API 已重启且新进程计算了与旧进程相同的事实
- **WHEN** 请求携带旧进程签发的 token
- **THEN** 返回既有分类 409；客户端清除关联旧状态并按既有最多一次规则重建，不增加重试预算

#### Scenario: A data revision invalidates a cursor

- **GIVEN** 客户端持有旧 reference cursor 或 snapshot token
- **WHEN** 服务重新验证发现共同输入事实已变化
- **THEN** 返回 409 数据世代冲突，不把旧 summary 与新图表拼接

#### Scenario: Same facts with different section parameters do not collide

- **GIVEN** 两个请求共用相同事实指纹但 component、requested window 或 cursor 不同
- **WHEN** 服务查找已验证结果
- **THEN** 不得命中另一组专属参数的 section 结果

### Requirement: Typed API keeps availability and legacy semantics explicit

当前正式 GET MUST 只接受 active product、三策略、能力合同声明的`5m/15m/30m/60m/1d/1w`、`actual_dominant`、合法 section 及其专属参数；
日期有序、performance 成对、`as_of` 带时区且不晚于服务器当前时间。非法参数为 422；身份、数据、token
或 cursor 世代冲突为 409；资源队列满为明确 429。opaque cursor 不得作为路径、SQL 或对象反序列化入口。

wire 模型 MUST 完整传递 delivery、运行/证据/子功能状态、reason、来源、known parity difference、
repainting、formal-signal eligibility、允许用途、实际图表/统计窗口、reference cutoff、分页身份和输入
指纹。Decimal 价格与收益 MUST 序列化为十进制字符串或 null；合法零 CLOSED 的聚合指标保持 null。
顶层 ready 不得掩盖子功能 `evidence_required`，也不得把参考交易资格表达成真实下单授权。
未预期内部错误使用固定
`500 {"detail":{"code":"NEWOW_INTERNAL_ERROR"}}`，不得返回异常文本、SQL、内部路径、stack 或凭据。
当前与历史快照端点 SHALL 共用有限公开错误码映射，不得信任任意 `NEWOW_` 前缀的异常文本。
已知数据不可用返回 409，并可附加 `diagnostic`：有限 `reason`、只含已验证品种/合约/周期/日期/时间/数量的
`context` 与 `historical_candidate_recoverable`。后者只表示本次错误可检查下一历史候选，不证明历史快照存在。
Web SHALL 先验证该 envelope，再逐面板显示中文原因、安全位置及重试/历史入口提示；未知 reason
不得透传文本或诱导历史回退。其他面板缺失不得清除已验证主图。

分阶段发布 MUST 由无数据库依赖的 `GET /api/v1/market/newow/product-capabilities` 返回唯一公开边界，
并由当前与历史 typed endpoint 在进入 reader/service 前执行同一 server-owned Gate。当前日周版 stage 对
全部 60 品种开放 `1d`，并对版本化全部 60 品种开放 `1w` 的
chart/auxiliary/reference/comparator；语法合法但不在品种范围内的 `1w` 返回
`NEWOW_PRODUCT_FREQUENCY_NOT_OPEN`，`60m` 返回 `NEWOW_FREQUENCY_NOT_OPEN`，依赖未开放
跨周期输入的 explanation 返回 `NEWOW_SECTION_NOT_OPEN`。Web 必须严格校验 capability envelope；旧链接和
存储偏好不得把未开放周期静默改写为已开放周期，而要显示本版未开放并提供明确回到已开放周期的操作。
该 stage 不删除 kernel/reader 的三周期能力，不改变 HTDY/SuBing/Free。后续 `1w` 或 `60m` 开放须更新同一 capability 合同、数据验收和发布状态，不能仅解除前端按钮。
正式日周版使用 `newow_product_capabilities_v22`、`daily_weekly` 声明 `1d/1w`，并携带唯一的
`weekly_products`。b、bz、cj、eb、eg、j、oi、pf、pg、pk、pl、pr、px、rs、sf、sh、si、sm、sr 在正式周线请求上使用 `newow_weekly_input_quality_v2`，
原先 41 个正式品种保持 `newow_input_quality_v1`。隔离只读候选可继续使用 `newow_product_capabilities_v4`、
`daily_weekly_candidate` 声明 `1d/1w` 的
chart/auxiliary/reference/comparator；候选响应同时携带唯一的 `weekly_products`。v9 候选覆盖全部 60 品种，
候选 v9 的固定品种次序保持不变。
正式 v22 合同只有在独立 Release 与 Runtime promotion 完成后才成为现场事实。历史 v21、v20、v19、v18、v17、v16、v15、v14、v13、v12、v11、v10 与 v8
分别表示先前的 59、58、57、56、55、54、53、52、51、50、49、48 与 41 品种正式周线。
候选的 `60m` 和 explanation 仍关闭；Web 必须逐版本严格校验成对的 schema/stage/open/deferred 集合。
AU 单品种周期预览及 PD/PT/AP 的 60m 预览保持原 envelope 和品种限制，不复用正式周线品种字段。

#### Scenario: Formal weekly scope and deferred hourly requests cannot bypass the release Gate

- **GIVEN** 当前 capability 的 `release_stage=daily_weekly`、`open_frequencies=["1d","1w"]`
  及固定 `weekly_products`
- **WHEN** 客户端以语法合法但不在品种范围内的品种请求 `1w`，或任意品种请求 `60m`
- **THEN** 服务在构造 reader/service 前分别返回分类 409 `NEWOW_PRODUCT_FREQUENCY_NOT_OPEN` 或 409 `NEWOW_FREQUENCY_NOT_OPEN`
- **AND** 不改写 frequency、不请求其他周期、不影响旧固定 D1 兼容 endpoint

#### Scenario: Daily-weekly stage admits its exact product-frequency scope

- **GIVEN** 当前 capability 的 `release_stage=daily_weekly`
- **WHEN** 客户端直接请求任意正式品种的 `1d`，或 `weekly_products` 中品种的 `1w`
- **THEN** 服务在频率 Gate 之后进入既有 reader/service，不再返回 `NEWOW_FREQUENCY_NOT_OPEN`
- **AND** 不改写请求周期，也不因此开放 `60m` 或 explanation

#### Scenario: Cross-frequency explanation remains closed

- **GIVEN** 日线主图和独立同周期面板可用，但 explanation 仍需要未开放的跨周期输入
- **WHEN** 客户端请求 `1d` 的 `section=explanation`
- **THEN** 返回分类 409 `NEWOW_SECTION_NOT_OPEN`
- **AND** 不删除输入后沿用综合总分，也不创造日线简化评分

#### Scenario: A requested explanation has an evidence gap

- **GIVEN** 主策略事实可用，但某解释输入来源无法证明
- **WHEN** 请求 `section=explanation`
- **THEN** 仅对应子功能返回准确 evidence status/reason/source，不能用 0、空数组、neutral 或“暂无信号”掩盖

#### Scenario: Shared explanation context is independent of the selected strategy

- **GIVEN** 趋势、震荡或主升浪页面请求共享综合解释
- **WHEN** 校验 `context.weekly/daily/hourly` 的来源身份
- **THEN** 各槽保持同品种、对应周期的 `trend` replay 身份及其 profile/formula，外层响应仍绑定所选页面策略
- **AND** composite 有实际值且仅部分子功能 evidence_required 时，页面展示已验证解释与证据缺口，不提示整层“解释暂不可用”；无值、失败及 stale 状态仍明确展示

### Requirement: Compatible chart windows retain reference state

服务端 snapshot token MUST 决定已验证共同事实的兼容关系。定位历史记录重新加载不同chart窗口时，
若服务端仍接受同一token，客户端 MUST 保留独立reference统计、列表与cursor；
不能仅因新窗口输入hash变化自行判作数据世代改变。同一chart窗口向左分页仍 MUST 严格校验
input hash及page identity，不能以token相同跳过分页合同。无token时仍须严格校验指纹；
shared Bar逐事实冲突、真实token替换、409不兼容或来源版本改变时，MUST 失效相关旧结果、
取消旧在途请求并阻止晚到响应污染重建快照。

共享 Bar proof MUST 比较 Bar 数值、physical contract、segment 与已验证 owner membership，
不得把查询窗口裁剪的 owner 终点或该窗口未包含的前任边界当作 Bar 差异。
边界 MUST 保持独立 proof；两个资源共同读取的同一边界身份或来源变化仍须拒绝兼容。

#### Scenario: Locating a historical trade changes only the chart window

- **GIVEN** reference统计窗口未变且服务端接受同一snapshot token
- **WHEN** 用户定位历史记录，重新加载不同chart窗口及其输入hash
- **THEN** 保留reference统计、列表与cursor；同窗口分页身份和无token严格指纹校验仍独立生效

### Requirement: Older chart windows are server issued and bounded

默认图表 SHALL 只选择最近的有界 completed trading-day viewport；窗口内 `next_before=null`
仅表示该窗口分页耗尽，不得据此声称权威历史已耗尽。服务端 SHALL 通过同一个 ProductReader /
MarketDataService completed-day resolver 查找严格早于当前窗口的前一有界窗口；客户端不得猜日期。
每页 `chart_limit` 为 1–2000，默认 500；Web 累积最多 3000 根并同时停止两种游标。
固定公式所需同物理合约 lifecycle prefix 仍完整读取，不用 viewport 限制截断 warm-up。

只有窗口内分页耗尽且权威 completed days 仍有更早历史时，服务端 MAY 返回独立
`next_older_window`；客户端只在用户请求更早历史时提交 `chart_older_window` 和同一
`snapshot_token`，不得同时提交 `from/through` 或 `chart_before`。显式选择的窗口保持有界；
只有来自服务端默认/更早窗口的已验证窗口内分页可延续更早导航。缓存禁用、未保留、过期、
淘汰或容量拒绝时不得宣称有可用的更早游标；缺少游标不证明数据湖没有历史。

更早游标 SHALL 是随机不透明值，绑定规范化 product/strategy/frequency/series/as-of、
原窗口、page limit、输入指纹与 snapshot。状态、窗口注册和结果 MUST 一起计入既有
32 entry / 128 MiB total / 32 MiB entry / TTL 300s 缓存预算，并原子接受或拒绝，
不得建立第二个无界游标 registry。重启、失效、篡改或身份不匹配返回可分类 409。

跨窗口 SHALL 重新通过权威 reader 读取前一个已接受的有界窗口作为 anchor，验证其完整输入
指纹及共同逐值事实，再读取前一窗口并合并无冲突 proof。即使窗口位于不同物理 owner、
没有自然共享 lifecycle prefix，也不得跳过共同 Bar 校验或仅信任旧缓存。
更早窗口和新帧 MUST 严格更早且不与旧帧重叠。窗口间允许不同输入 hash/page identity，
但必须保持同一服务端验证的 snapshot 及来源版本；窗口内 `chart_before` 继续严格匹配
原输入 hash/page identity，不得用 token 一致代替。generation switch、abort、冲突和
最多一次快照重建继续隔离旧响应。分页不改变 ReferenceTrade identity、公式或统计窗口。

#### Scenario: Default viewport ends while earlier authoritative history exists

- **GIVEN** 真实 resolver 选择的默认窗口已耗尽，但权威 completed days 仍有更早交易日
- **WHEN** 用户加载更早主图
- **THEN** 服务端验证 anchor 后返回严格更早的有界窗口，并保持参考统计和快照兼容

#### Scenario: Hourly window contains more bars than one page

- **GIVEN** 一个已解析交易日窗口包含超过 chart_limit 的 completed 60m Bar
- **WHEN** 用户继续向左加载
- **THEN** 先耗尽同窗口 chart_before，再发 next_older_window；两类指纹校验不混用


### Requirement: Reference waiting state and dates remain display-only

The reference panel MAY show a blue waiting card only from the latest completed, observation-eligible,
ready FLAT frame of a compatible ready current chart snapshot. Explicit historical mode, historical
viewport, stale/loading/conflicting sections, identity mismatch or a same-owner OPEN contradiction
SHALL suppress that card. Its state time and physical segment SHALL remain visible or inspectable.
The card SHALL NOT create a ReferenceTrade, infer the latest CLOSED trade from a paginated subset,
copy an old-owner interruption return, or invent a return when exact association is unavailable.
Current-window provenance SHALL come from an accepted default chart request in the current loader
snapshot generation, not a comparison with the natural calendar day. The authoritative completed-day
window may end before as-of on weekends, before close or midweek for weekly inputs. Same-window
pagination SHALL preserve provenance; explicit historical windows, older-window navigation and
historical snapshot mode SHALL suppress it. Default reload SHALL restore it only after acceptance.
Loading/stale, token rebuild, identity reset and dispose SHALL suppress the current claim; late or
rejected responses MUST NOT restore it.
Historical-window labelling SHALL likewise come from accepted explicit/older/historical-snapshot request
provenance; absence of a current claim alone MUST NOT relabel retained loading or stale content as history.
History filters SHALL affect only history rows and SHALL preserve the server summary and waiting state.

Reference-card intraday labels SHALL show Shanghai MM-DD HH:mm; cross-year comparisons SHALL retain
the year. Daily and weekly labels SHALL show YYYY-MM-DD without a clock. Full original timestamps,
physical contract, segment, signal and formula identities SHALL remain available in title/details.
All prices and returns SHALL remain server Decimal strings; no frontend return formula is permitted.

#### Scenario: Current FLAT exists with no proven latest trade

- **GIVEN** a compatible ready current FLAT chart and an empty or partial reference page
- **WHEN** the reference section is ready
- **THEN** the waiting card shows the state time without an associated trade or return
- **AND** OPEN, CLOSED and interruption statistics remain the independent server result

#### Scenario: A night-session trade spans calendar years

- **WHEN** the user reads an intraday reference spanning two Shanghai calendar years
- **THEN** both endpoint labels retain the year and clock, with full raw times in the details

### Requirement: Conflict invalidation revokes asynchronous write eligibility

客户端失效资源时 MUST 同步撤销旧请求的写入资格、取消在途请求、清除关联 token、数据及分页状态。旧请求即使忽略 abort，其成功、失败及 finally MUST NOT 修改失效后的状态或后续请求身份。chart/reference/explanation 的事实或响应冲突 MUST 失效全部五个 section 与 auxiliary cache，防止共享冲突快照再次通过 compatible token 被选用。auxiliary/comparator 自身局部响应错误 MAY 仅失效该 section 及 auxiliary cache。

#### Scenario: An explanation arrives after shared chart conflict

- **WHEN** explanation 仍在请求中而 chart 发现 shared Bar 冲突，随后旧 explanation 成功返回
- **THEN** 旧请求已经被取消且失去写入资格，相关资源保持 input_conflict 且数据为空
- **AND** 同样的保护适用于忽略 abort 的请求与晚到异常

#### Scenario: A later request replaces an invalidated request

- **WHEN** 冲突后新请求开始，旧请求再执行 finally
- **THEN** 旧 finally 不得清除新 controller/token，新请求可以正常提交已验证结果

#### Scenario: Rebuilding one incompatible snapshot

- **WHEN** 当前请求遭遇允许重建的 409
- **THEN** 关联旧资源与其他在途请求失效，当前请求可保留身份完成最多一次去除旧绑定的重建
- **AND** 第二次失败不再重建，429 不得触发自动重试
- **AND** reference 的重建若清除了已接受的主图，先重建原主图窗口，再用新主图 snapshot proof
  重读 reference 页首；主图重建失败、无 token 或身份已切换时不得继续该 reference 重读
- **AND** auxiliary 不得去除 snapshot proof 后直接重试；首次 409 先按原 current 或 explicit/older
  chart window 重建主图，再至多发起一次带新 snapshot proof 的 auxiliary 请求，重复 409 后显式停止

#### Scenario: Compatible navigation preserves independent reference state

- **WHEN** 服务端接受同一 snapshot token 的不同 chart 窗口
- **THEN** 客户端保留独立 reference 统计、列表及 cursor
- **AND** 同窗口分页和无 token 情形仍执行既有严格身份验证

#### Scenario: Conflict clears navigation and auxiliary provenance

- **WHEN** 主要事实冲突导致全部 section 失效
- **THEN** chart current-window provenance、分页与 generation signature 被清除，旧 auxiliary cache 不得恢复结果，后续 token 选择不能命中失效快照

### Independent dual-source fusion reference v2

`newow_dual_fusion_reference_zero_cost_v2` is an opt-in page-parity, non-executable long/flat reference model, not a new strategy kernel or account model. The reference section accepts `include_fusion=true` only for trend/oscillation, without a history cursor. It replays both formula identities over the same authoritative full input and cutoff and returns independent trend, oscillation and fusion summaries. Chart limits, viewport and history pagination do not enter fusion arithmetic.

- One fusion position. Within each completed observation-eligible bar, process CLEAR before BUILD. When holding, any source CLEAR exits; then a BUILD may reopen on that same bar. Flat CLEAR is ignored. Holding BUILD is ignored.
- Multiple CLEARs or BUILDs on the same bar select oscillation before trend, then source sequence. Use the selected action's explicit reference price. Cross-strategy pairing is permitted. A source CLEAR with `NO_ELIGIBLE_ENTRY` or verified `INITIAL_CLEAR_NO_ENTRY` can close a fusion entry; `WARMUP_ONLY` actions cannot enter fusion.
- Both replays must have identical market bars and input-quality identity. Owner lifecycle prewarm bars are excluded from transaction time ordering. Authoritative rollover/data interruptions break positions; owner/calculation identity changes fail closed by interrupting, never pairing across contracts or calculation segments.
- Stable fusion trade identity includes model version, product/frequency, both formula versions and the selected entry signal. Original strategy pair relationships remain unchanged. Decimal precision 28 arithmetic, zero fees/slippage, `(exit/entry-1)*100`. Holding bars exclude the entry bar.
- Window membership remains `entry_in_window_v1`; entries before the window are separately marked initial and excluded from all three summaries. Only CLOSED returns are simply added in percentage points. OPEN is not force-closed on the last bar. OPEN mark change and interruption-before mark change use the last eligible Close and are not realized reference returns.
- Response includes full-window summaries and at most the latest 200 fusion rows, with explicit truncation. Input hash, cutoff, formula versions and independent model version remain visible. This model is computed on request, not persisted into the existing reference assets and not enabled in Runtime.

#### Scenario: Fusion remains a separate reference model
- **WHEN** the optional display is requested
- **THEN** the comparison keeps its own version and never changes account or original strategy facts

### CDV2 explanation and cross-period prices

The opt-in `explanation` request with `decision_v2=true` reads completed D1/W1 context through the unified reader, each with its own admitted quality policy. It does not open the deferred 60m product capability or legacy explanation request. Missing periods are unknown/idle with age -1; no period substitution. Context facts carry source/formula/time/owner and calculation-segment lineage. Legacy explanation remains versioned; new output is independent `decision_v2` data.

`newow_composite_decision_cdv2_1_2_0_v1` replicates the public CDV2 1.2.0 priority chain: trend/oscillation bias, MM3→MM4→MM1→MM2, R4→R3→R2→R1→R0, five scores, explicit J/care/tent deductions, certainty/resonance exposure caps and bearish/insufficient overlays. R4 permits two known aligned cycles per axis. Exposure percentages express page-reference strength, never futures margin, hand count or probability. It cannot gate BUILD/CLEAR or alter reference trades. The futures adapter calculates age from the full same-calculation-segment prefix; it never invents the original page's batch cross age zero. Only recent same-owner main-rise J hints from the current view frequency contribute -5; care/tent are explicitly disabled. Daily mean TR/Close volatility reuses the existing public rounding implementation. Missing J or volatility sources are disclosed.

`newow_target_absorb_selection_v3_3_81_v1` (public strategy-calc SHA256 `f490dcf6e24a60a2e4e0c178d153a4ff58442e3727181a1c449e18dd68491ea0`) adds the public 1.005 inclusive upgrade buffer, preserves the daily double-HOLD non-upgrade branch, and keeps shared selection and weekly status-card channel fallback/override distinct. Explicit source facts bind role, frequency, physical owner, calculation segment, time and source family. The pure selector accepts monthly facts; the current futures adapter supplies no monthly input. Canonical HHV10/LLV10 candidates are labelled `canonical_channel` under `guiyi_canonical_channel_cross_period_v1`, never private batch facts. Chart-legend prices remain their independently sourced current-period channel surface. State-card output does not silently replace them. Shared absorb selection retains daily/weekly priority, applies generic cost fallback in every branch, then applies the previous-close guard and caps a positive guarded absorb above the valid current completed Close to that Close with public JS Number/toFixed(2) rounding. Raw value and provenance remain intact. Weekly status-card target uses the positive shared weekly-view target first, falling back to local HHV10 only when it is unavailable/non-positive. Absorb uses the direct local weekly LLV10 override. These direct local channel values receive only public toFixed(2) rounding, without the shared previous-close guard or support cap. This display change cannot modify BUILD prices, LLV channels or reference performance. The older `newow_target_absorb_display_selection_page_v2` surface remains frozen evidence-only, not an alternate active display formula.

The guard baseline is a prior completed, observation-eligible D1 Close from the same physical owner/calculation segment. Missing baseline remains unavailable; no settlement, previous-close alias, synthetic roll price or current Close substitution. Shared selection, status-card selection, previous Close and current Close keep distinct source identities. Context owner conflicts become unknown/missing, never mixed prices. All outputs are read-only explanations, not account, execution or causal profitability facts.

`guiyi_cdv2_daily_weekly_presentation_v1` adds read-only advice and first-action copy to these facts. It reuses the existing first-action priority with omitted hourly idle, never inventing hourly confirmation. Incomplete daily/weekly states cannot establish a permissive first-action result; known bearish trend facts may retain their conservative warning. Stock-index and fixed stock-allocation copy is adapted to futures observation without changing the numerical CDV2 action, scores or exposure. Original weights and certainty thresholds remain unchanged: the daily/weekly maximum is 78, not rescaled to 100. The Web header remains visible while the body is collapsed, remembers the overall fold preference and offers a separate evidence fold. Snapshot/identity changes discard old results and close evidence. Missing volatility and state facts remain explicitly unavailable.

#### Scenario: Presentation does not change strategy or reference results
- **WHEN** daily/weekly CDV2 explanation is read or its UI folds are toggled
- **THEN** first-action and advice remain presentation-only, the same reference trades are returned, and no missing hourly state is treated as confirmed


#### Scenario: Missing cross-period facts stay unavailable
- **WHEN** the optional display is requested
- **THEN** missing physical-owner or strict-before facts remain unavailable without fabricated prices

### Independent hindsight theoretical display v1

`newow_hindsight_peak_reference_v1` is a retrospective, non-executable page display. It preserves existing BUILD/CLEAR pairing, entry reference prices, owner and calculation segment, and `entry_in_window_v1` membership. Only CLOSED trades qualify: OPEN and interrupted results are never force-closed. Trend/main-rise use the highest Close from entry through exit inclusive; oscillation uses the highest High. Decimal precision 28 HALF_EVEN produces per-trade returns and simple summed percentage points. Incomplete endpoints, missing holding bars, duplicate bars, or ineligible observations suppress the theoretical payload. This model does not change original reference trades, strategy formulas, persisted records, or account facts.

The theoretical tab requests all available maintained history. Other range tabs continue the existing completed-trade reference model; they do not claim Niuwa's separate floating equity model. Every date tab clamps its start to the initial server-resolved full-history start, whose authority is max(provider/listing start, active history floor). Same effective windows produce the same values. The selected tab changes only when the server accepts its exact requested window. Theoretical curves/statistics use the independently versioned payload while records retain original reference prices. The UI explicitly discloses hindsight and zero costs.

#### Scenario: Theoretical returns preserve original records
- **WHEN** the optional display is requested
- **THEN** only complete CLOSED trades contribute hindsight returns while original entry and exit records remain unchanged

### Independent AI page-analysis ranking v1

`newow_ai_summary_ranking_page_v1` is a deterministic, read-only historical summary analysis, not an LLM, StrategyDecision, or ReferenceTrade projection. `/api/v1/market/newow/ai-analysis` accepts only product and an aware non-future `as_of`. It returns six trend/oscillation × W1/D1/60m combinations with no cross-frequency fallback. All inputs MUST use the shared validated ProductReader, completed-only actual-dominant observations and frequency-specific active quality policy. The one request cutoff is common to all combinations; each combination exposes its window, actual endpoint and digest binding OHLC lifecycle facts, source digests, quality policy and calculation segment identities. Known missing-period/warm-up inputs remain unavailable; integrity and unexpected faults fail the whole request.

The public single-segment kernel replicates `runOscBacktest`, `runTrendBacktest` and `scoreCombos` from detail v3.3.59 source SHA256 `b12da74d89a7ac304d7479999d11f13ab53ced834a8472f937d78a0c1bd03709`. Trend uses close versus MA10((close+high+low)/3), reference B-line transition prices and partial MA prefix means. Oscillation uses inclusive HHV/LLV10 and low/high touch prices, including same-bar CLEAR then BUILD. Both start at index 9 with minimum 11 input bars. Marked equity is the simple cumulative closed percentage points plus current floating return; drawdown is the peak-minus-current difference with initial peak zero. At the input terminal, an open reference estimate is valued at Close and included in this analysis's win/trade statistics. Public floating-point arithmetic and `toFixed` rounding are source-parity operations; delivered metrics use Decimal strings. This kernel is not causal execution evidence.

`guiyi_newow_ai_segment_valuation_v1` independently runs each eligible physical-owner/calculation-quality segment; non-owned physical warm-up prefixes are excluded. Segments shorter than 11 bars are disclosed as warming. Positions MUST NOT cross a physical or calculation segment boundary. Terminal estimates at each boundary are explicitly counted; they MUST NOT create strategy CLEARs, reference-history exits, simulated fills or roll transactions. Simple returns and marked drawdown accumulate across these independently ended estimates. Accordingly the adapter declares `page_kernel_parity=true`, `page_parity=false`, `executable=false`. Public period windows are W1 from 2024-06-01, D1 from 2025-09-01, and 60m from 2026-04-01, bounded by validated completed facts and the selected snapshot, with no fabricated input replacement.

Only combinations with at least three analysis trades enter scoring. Min-max normalized cumulative return, log1p(max(0, return/drawdown)) and rounded integer win rate have weights 0.40/0.35/0.25; a constant component normalizes to zero. Zero drawdown uses ratio 999 only for positive return, otherwise zero. Fewer than 10 trades multiply the score by 0.85; score rounds to four decimals. Best selection sorts by score then trade count, retaining original order on exact ties. Display ranking sorts stably by score only. No valid samples means no recommendation. The UI MUST disclose dates, terminal estimates, and history-only/non-executable semantics. Adopt only changes the visible product strategy and frequency; it neither promotes a strategy nor writes an account or Runtime decision.

When the replay selects `newow_gap_fill_price_v1`, analysis uses `newow_ai_analysis_v5` and `newow_ai_summary_ranking_gap_fill_page_v1`. The trend estimate uses the same completed Bar Open as the daily four-step and chart pricing policy. A valid Open above the entry threshold or below the exit threshold becomes the respective reference price. Invalid or missing Open falls back to the threshold. Oscillation estimates retain the separate public HHV/LLV analysis rules, and terminal valuation uses Close. The historical path consumes the replay's price policy and identifies it in its source. The last 20-Bar path window counts a visible OPEN entry before considering the eight-trade fallback.

#### Scenario: Workstation comparison and reminders use one completed chart

- **GIVEN** 工作站在 `historical-chart` 确定品种、周期、交易日、已完成截止和行情输入摘要
- **WHEN** 用户查看 `status`、`fusion_status` 或按需打开 `comparison`
- **THEN** 交易事实仅来自回测中心。信号价格保留 `newow_gap_fill_price_v1` 等原始身份。工作站不构造 ReferenceTrade、普通页面收益或按 BUILD 推算止损。历史资产及独立原式研究保留原始身份。
- **AND** `newow_backtest_comparison_v1` 比较趋势、震荡各周、日、60 分钟回测。截止前未完整结算或未核验的结果不参与。仅至少两组各满三笔平仓且所有合格样本的交易日、合约、数据、资金、撮合与费用条件一致时，沿用公开评分权重，输入改为结算净收益率、最大回撤和已平仓胜率。四步法无独立回测策略时不替代估值。
- **AND** `newow_chart_study_v2` 按合约、主力段和计算段匹配已完成末根。周、日、60 分钟使用各自最后动作与交易日，短分钟主图独立取价。解释 `newow_signal_guard_v3532_v1` 只将建仓改为等待，逃顶近六根优先，否则须同时满足小心近六根和 J 减仓近四根。禁止改变打分、Marker、配对及执行。
- **AND** `newow_week_cross_futures_v1` 按交易周重建首次上穿。分钟依据不完整时 W0，未触发按已完成周线区分 W1/W2，触发且未收周 W3，收周 W4。同周已定稿且触发事实未变时保留 W4，禁止跨周、跨合约段及向历史回看继承。

#### Scenario: Completed chart auxiliary references and decision evidence

- **GIVEN** 主图最新同合约、主力段和计算段的有效已完成前缀
- **WHEN** 工作站加载辅助参考及综合决策
- **THEN** `newow_aux_3544_v1` 使用十根 High／Low、末根 Close 和 38.2%、50%、61.8% 三档，等号归后一档，归一距离不超过 4% 提示接近。机械浪取 20 至 60 根 Close，按 5% 反转确认，只标前八段，独立保留可重绘末端及确认时间。两项仅供回看，不生成 Marker、持仓或交易。
- **AND** 综合依据分五段，按同一回测在截止时的已核验仓位选择共享目标或吸筹，未知则留空，分开披露主图、状态卡和路径来源。周状态卡仅在共享目标无效时回退到周目标，周吸筹独立取周 LLV10。主升浪保留自身事实与跨策略背景，不套用趋势建仓提示。固定历史比较不得切至最新行情。

#### Scenario: Presentation-mode switch retains analysis cutoff
- **WHEN** the user switches between loaded single-trend and dual mode without changing market input identity
- **THEN** the analysis cutoff remains available, while an open analysis closes on route identity change

#### Scenario: Segmentation changes invalidate analysis provenance
- **WHEN** identical OHLC observations have a different calculation segmentation or quality policy
- **THEN** the analysis input digest changes even if the shared lifecycle OHLC digest does not

#### Scenario: Modal request lifecycle is bounded
- **WHEN** the user closes, reruns, changes product/cutoff, or unmounts the modal
- **THEN** previous requests are cancelled, late results cannot become visible or be adopted, and transport errors do not display private exception details


### Independent completed-Bar holding valuation v1

`newow_reference_marked_curve_v1` adds `holding_curve` to the on-demand base-strategy reference and D1/W1 dual-fusion comparison. Every completed observation-eligible Bar inside the performance window exposes closed percentage points, the current same-owner Close floating return and their simple sum. This is a zero-cost non-executable page reference, independently versioned from the existing CLOSED-only summary/curve. It preserves `entry_in_window_v1`; initial holdings before the window contribute neither realized nor floating returns. UI subwindows recompute their CLOSED baseline from complete records and filter floating membership by `entry_trading_day`, without changing reference facts.

CLEAR realized return is included before a same-Bar BUILD is marked at that Bar's Close. OPEN positions remain OPEN. Contract, owner or calculation boundaries interrupt valuation: a boundary emits an `INTERRUPTED` curve point with null floating/marked values at the next eligible Bar, and never realizes the interrupted mark or values an old position on the new contract. Missing endpoints/holding observations, duplicated observations or ambiguous concurrent positions suppress the payload. Source input/cutoff, window and owner lineage remain unchanged; reference records, account facts and causal research are not modified.

#### Scenario: Holding values survive a temporary loss
- **WHEN** an entry reference price is 100, intermediate completed Close is 95, and explicit CLEAR reference price is 110
- **THEN** the marked curve shows 0, -5 and +10 percentage points while the original CLOSED return remains +10

### Independent fusion hindsight High display v1

`newow_dual_fusion_hindsight_peak_high_v1` adds an optional `theoretical` payload to the on-demand D1/W1 fusion comparison. It preserves the fusion entry, selected source price, pairing, physical owner, calculation segment and entry-window membership; for each complete CLOSED trade it uses the highest High from entry through exit inclusive. It uses Decimal precision 28 HALF_EVEN and simple summed percentage points, exposing per-trade ideal exit price, return, win rate and mean. OPEN/interrupted trades never become CLOSED; missing, duplicate or ineligible holding observations suppress the payload. Original ordinary CLOSED curve and records remain unchanged. This retrospective page display is non-executable and changes neither base-strategy theoretical models nor persisted reference assets/Runtime. Fusion result revision binds High as well as Close because changing High can now change the independent hindsight payload.

#### Scenario: Fusion theoretical retains ordinary source exits
- **WHEN** a fusion entry at 100 and explicit CLEAR at 110 have a holding High of 150
- **THEN** theoretical return is +50 while the ordinary CLOSED record and marked exit remain +10

### Requirement: Independent completed daily and weekly price-path illustration

The read-only `decision_v2.daily_weekly_path` surface SHALL expose D1 and W1 separately under
`guiyi_daily_weekly_path_v1`, `page_parity=true`, and `executable=false`. The illustration SHALL NOT
modify strategy markers, scoring, ReferenceTrade, returns, or execution decisions.

Each active period SHALL obtain its reference cost from exactly one unmatched trend BUILD identity
in its own completed, observation-eligible calculation prefix. CLEAR SHALL close only its explicit
`related_build_id`; absent or ambiguous entry identity SHALL remain unavailable. Cost SHALL carry
its BUILD signal identity, raw Decimal price, frequency, source, bar timestamp, physical contract,
segment, calculation segment and strategy formula versions. A current mark before entry SHALL NOT
be drawn as a completed holding path.

D1 and W1 targets SHALL independently use their own Canonical HHV10 channel with provenance;
shared cross-period target selection and weekly status-card overrides SHALL NOT substitute for
these two paths. Targets remain a disclosed futures adaptation, not proof of the private Niuwa batch
price algorithm. A latest completed current close may be shared only within the same physical
contract and owner segment. Future, foreign-owner, foreign-calculation or missing period facts
SHALL fail closed; missing data SHALL NOT be treated as FLAT or replaced by another period.

#### Scenario: Holding and observing paths stay distinct

- **WHEN** the user expands the daily/weekly illustration
- **THEN** the UI SHALL use distinct period colors on one price scale and connect available reference
  cost to current price with a solid line, and current price to target with a dashed line
- **AND** FLAT/CLEAR SHALL display observing state with no fabricated open cost or held solid line
- **AND** absent cost/target/period facts SHALL remain explicitly unavailable, with source evidence
- **AND** the horizontal axis SHALL describe completed and future illustration stages, not forecast
  dates; absent stop-loss facts SHALL NOT produce a stop-loss line.


### Requirement: P7 single-product historical intraday candidate scope

The local historical candidate SHALL accept an explicit singleton from the current P7 queue
(FU, MA, UR, TA, SH, V, SA, AU, AG, NI, SF, SM, CJ, JD, AP, C, LH, M, RM, PK, SR).
Eligibility SHALL NOT imply source readiness, asset completeness, acceptance, formal release or Runtime activation.
The actual configured product SHALL remain the only readable product. Existing black/steel batch capability v26
SHALL retain its exact scope and wire contract; a singleton outside that batch SHALL use capability v27 and
`single_product_intraday_candidate`, opening only 5m/15m/30m/60m and compatible D1/W1. Newow 1m SHALL remain closed.
Malformed, duplicate, unknown or expanded singleton configurations SHALL fail closed before readers.

#### Scenario: MA singleton candidate

- **WHEN** the local preview explicitly configures only MA
- **THEN** capability v27 lists only ma, rejects other products and Newow 1m, and leaves formal minute access closed


### Requirement: Released historical intraday scope

Formal capability v28 uses `daily_weekly_intraday_history`, retains all 60 existing D1/W1 products,
and opens only `5m/15m/30m/60m × trend/oscillation/dual` for the following 26 products:
`ag ap au c cf cj hc i j jd jm lh m ma oi pk rb rm sa sf sh sm sr ta ur v`.
Formal capability v29 retains the same historical contract and expands the validated scope to 45 products:
`a ag ap au b bz c cf cj eb ec eg fg hc i j jd jm l lc lh m ma oi p pd pf pg pk pl pr ps pt px rb rm sa sf sh sm sr ta ur v y`.
The v28 scope remains its original 26-product wire contract. v29 adds exactly `a b bz eb ec eg fg l lc p pd pf pg pl pr ps pt px y`;
at v29, all other operational products remain daily/weekly only.
Formal capability v30 retains the same historical contract and expands the validated scope to 59 products,
adding exactly `al ao bu cu fu ni pb rs ru sc si sn ss zn` to the immutable v29 45-product scope.
PP remains daily/weekly only; v28 and v29 retain their original exact product lists.
The exact `intraday_as_of` is `2026-09-24T07:00:00.000001Z`. Web SHALL bind minute requests to
this timestamp and display the historical cutoff in Beijing time. Newow 1m and minute main-rise
remain closed. Products outside this set retain their existing daily/weekly scope.

The minute reference section SHALL read the existing historical materializations in
`newow_intraday_pilot_20260927` through the native persisted reader using a schema-scoped session
factory. Every persisted query retains its bounded repeatable-read read-only transaction and the
fresh Canonical source proof; D1/W1, public reference endpoints and workers do not change schemas.
The released minute service uses its own bounded 512 MiB / 256 MiB-entry snapshot cache; the
existing D1/W1 and resolver cache remains at 128 MiB / 32 MiB-entry.
This release does not activate streams, install a reference worker, advance the cutoff, change
formula/profile/reference-model identities or introduce a production writer. Source drift still
fails closed and requires an explicit native rebuild; a past candidate closure is not current source proof.

#### Scenario: Released minutes are fixed historical observations
- **WHEN** a released product requests a minute chart/reference without an as-of
- **THEN** the server binds the exact historical cutoff and the Web labels it as historical reference
- **AND** an explicit later as-of is rejected before reading, and 1m, unclosed products and minute main-rise stay closed

#### Scenario: Source drift is not hidden by release admission
- **WHEN** a saved historical minute source hash no longer matches fresh MDS evidence
- **THEN** the persisted reader rejects the result using its existing source-identity error
- **AND** the consumer does not recalculate, choose another schema, truncate the window or activate a stream as fallback


### Requirement: Sixty-product historical hourly decision and six-combination analysis

Formal capability `newow_product_capabilities_v31` SHALL admit all sixty operational products,
including PP, for existing historical `5m/15m/30m/60m × trend/oscillation/dual` pages.
The fixed historical cutoff remains `2026-09-24T07:00:00.000001Z`; 1m is aggregation input only,
minute main-rise and the continuous reference worker remain closed.

The opt-in `decision_v2` explanation SHALL read completed W1, D1 and 60m through the unified
reader with independent per-period quality policies and one historical as-of. Requests from
later daily/weekly charts SHALL cap the explanation cutoff without reusing their later chart
snapshot token. All sources must match the anchor physical contract and segment; missing,
warming, interrupted or foreign-owner periods remain unavailable. No minute MAIN_RISE replay
is allowed; unavailable J inputs SHALL remain unavailable. Existing CDV2 numerical formulas,
weights, 13 action meanings and first-action priority remain unchanged. Presentation version
`guiyi_cdv2_daily_weekly_hourly_presentation_v1` exposes hourly states and ages, and never treats
a missing hourly state as positive confirmation. Daily/weekly path diagrams keep their two
background periods. Canonical cross-period prices may use completed 60m current close with
D1/W1 channel targets; this is a futures adapter, not private batch-price parity.

AI response `newow_ai_analysis_v2` SHALL return six distinct trend/oscillation combinations
across W1/D1/60m, with respective start dates 2024-06-01, 2025-09-01 and 2026-04-01. All six
share the capped historical snapshot. Original scoring, sample gates, segment terminal
estimates and stable tie selection remain unchanged. Adoption changes only the visible
strategy/period. Unavailable combinations stay visible and cannot be recommended.

#### Scenario: Hourly facts participate without opening minute main-rise
- **GIVEN** completed same-owner D1/W1/60m inputs at the historical cutoff
- **WHEN** a 60m trend or oscillation decision is requested
- **THEN** hourly facts, ages and original score contributions are delivered
- **AND** no minute main-rise kernel is called and no Runtime decision or order is written

#### Scenario: Later daily chart cannot contaminate historical hourly comparison
- **GIVEN** a daily chart newer than the fixed minute cutoff
- **WHEN** the cross-period decision or six-combination analysis is requested
- **THEN** all periods use the capped cutoff and every reported source bar ends at or before it
- **AND** unavailable periods are explicit rather than substituted or artificially rescored

### Requirement: Current completed daily weekly intraday product capability

The active formal capability `newow_product_capabilities_v39` SHALL use release stage
`daily_weekly_intraday_current`. The current 43 products SHALL be eligible for D1.
W1 and 5m/15m/30m/60m SHALL use their qualified 41-product lists. IC and IM
remain unqualified for those periods. Trend, oscillation, main-rise and independent
dual use the capability's per-period product admission. `strategy_frequencies`
SHALL declare main-rise at 5m/15m/30m/60m/D1/W1; 1m remains
aggregation input only. `latest_completed_frequencies` SHALL be exactly `1d,1w,60m,5m,15m,30m`.
The historical v35 contract enumerated 24 recording routes per product and 1440 overall.
Current chart capability SHALL NOT create, enable or expand persisted Scope.

Formal D1/W1/60m/5m/15m/30m requests SHALL use the requested completed Canonical cutoff through the
existing Catalog/MainContractMap/MDS reader, with no fixed September 24 cap. Intraday reference
reads SHALL use current public reference assets rather than the frozen pilot schema; missing
or stale assets SHALL remain unavailable. Unconfirmed Live input SHALL NOT enter Canonical
page calculations. The existing v31 wire, source evidence and exact historical cutoff remain
immutable together with v33, the v34 candidate and the v35 and v36 releases. The v39
`intraday_as_of` SHALL be null. Explicit historical requests still bind one
completed Canonical as-of. Completed Live observation remains separately labelled and
SHALL NOT be substituted into historical page calculations.

The current D1/W1 candidate preview SHALL use `newow_product_capabilities_v40`.
Its W1 list SHALL contain the same 41 qualified products as the current formal capability.

Current `decision_v2` requests SHALL use one explicit as-of across D1/W1/60m and retain
same-owner, segmentation and independent quality-policy checks. Formal AI response
`newow_ai_analysis_v3` SHALL bind its six existing combinations to that exact requested
Canonical cutoff. Explicit historical as-of remains supported; v2 candidate/legacy wire and
historical cutoff helpers remain readable. Existing formulas, scores, sample gates, action
semantics, page-parity and non-executable boundaries SHALL remain unchanged.

#### Scenario: Current hourly main-rise retains minute boundaries
- **GIVEN** v37 and verified completed hourly Canonical input for a qualified product
- **WHEN** main-rise 60m is requested after the former fixed cutoff
- **THEN** the current authoritative input is read with the unchanged main-rise kernel
- **AND** 5m/15m/30m main-rise uses the same kernel, original MA35/45, J, D1–D6 and 4/7/11 parameters
- **AND** frozen intraday previews still reject main-rise intraday and 1m remains closed

#### Scenario: Short main-rise selection preserves the selected frequency
- **GIVEN** v37 and a 5m/15m/30m selected chart for a qualified product
- **WHEN** the user selects main-rise
- **THEN** chart, auxiliary, reference history and ordinary/theoretical performance retain the frequency
- **AND** previous response, snapshot and pagination identities cannot overwrite the new selection
- **AND** missing warm-up, authoritative inputs or reference assets remain explicitly unavailable
- **AND** existing cross-period explanation openness and D1/W1/60m background rules remain unchanged

#### Scenario: Explicit historical analysis retains source identity
- **GIVEN** an explicit historical Canonical as-of
- **WHEN** formal v3 AI or current cross-period decision is requested
- **THEN** all six combinations or three periods use that exact cutoff
- **AND** unavailable owner, quality or preheating facts remain explicit without substitution

### Requirement: Home projection column sorting

首页目标价、日、周、趋势列头 SHALL 沿用降序、升序、默认三次点击循环，支持键盘及当前方向说明，
并复用首页排序偏好持久化。排序 SHALL 仅消费已筛选列表和共享投影，不发起额外读取或改变公式。
目标列 SHALL 对当前显示的目标/吸筹原始正十进制价排序；日/周降序 SHALL 为BUILD、HOLD、CLEAR、FLAT，
随当前策略视角切换；趋势列 SHALL 使用独立D1 MA60近似展示方向，降序向上、向下，不替换成策略状态。
两个方向的未知/预热值 SHALL 始终置后，同值保留原有顺序。排序 SHALL NOT 声称牛哇私有权重已知。

#### Scenario: Projection sorting preserves display facts and input identity
- **GIVEN** a filtered list containing ready, warming and missing projection values
- **WHEN** a user cycles any of the four column headers or switches the displayed strategy
- **THEN** displayed facts alone determine order, missing values stay last, and ties remain stable
- **AND** no extra HTTP request is made and no state, formula, reference price or Runtime Scope changes
- **AND** the selected sort and direction survive a page reload

### Requirement: Independent v3.3.79 page performance projection

适用范围：本节 `newow_page_performance_v3379_v2` 的 page_parity、末根估值和理论峰值规则仅约束该旧模型。当前普通震荡及融合使用 owner 已确认的统一 trueup：`newow_unified_trueup_page_v1`，`page_parity=false / kernel_parity=true / executable=false`；普通消费同源动作并保留末根 OPEN，理论峰值包含退出根 High。当前身份及细则见牛哇手册「2026-11-04 当前实现：trueup默认化与测试5闭环」。不得用本节旧规则覆盖当前统一口径。

P0 的 active 产品 envelope SHALL 为 `newow_product_detail_v4`，ReferenceTrade model 为
`newow_marker_reference_zero_cost_v4`，趋势主动作政策为 `newow_trend_marker_initial_clear_v2`，
profile 为 `newow_trend_d1_page_v4`。这些身份 SHALL 进入缓存、资产、快照和分页身份；旧响应与 token 不得跨版本复用。
本节更新此前 v2/v3 envelope 身份，既有 ReferenceTrade 事实合同继续有效。
趋势 MA7 / B10 SHALL 按公开 calcMAFrom 的最新到最旧顺序，以 binary64 逐次加法累加后除以周期；不得以补偿 sum、Decimal 或重排窗口替换。Close 与 B10 的边界比较保留原式，批量、增量和 checkpoint 重启必须一致。趋势带公式更新为 `newow_trend_band_page_v3`；旧 v2 候选不得复用。

`newow_page_performance_v3379_v2` SHALL 独立返回 ordinary / ideal 的摘要、完整曲线和估值交易，
绑定来源版本、源码 SHA-256、有序输入 SHA-256 和来源 evidence SHA-256。所有输出
`page_parity=true / executable=false`。不得从 ReferenceTrade 已裁剪的列表反推页面收益。

当全输入存在窗口起点之后的 eligible Bar 时，聚合层 SHALL 排除结束于起点之前的 owner，收益、曲线、回撤和未完成计数均不得因逐 owner 的 no-match fallback 回流。全输入没有起点匹配时保留原站单序列 fallback。此窗口适配修正使用独立页面投影 v2，不修改 ReferenceTrade 身份或原式单段过滤函数。

ordinary SHALL 从权威完整物理生命周期前缀计算，按退出日期选择窗口，保留公开函数的标记权益归零及舍入。
完整最终 owner 的末根 Close forceClose 只属于页面估值统计，不生成 CLEAR，不关闭 ReferenceTrade OPEN。
缺口、换月或不完整末端不得估值平仓；跨 owner 的累计曲线拼接不得把中断的浮动权益丢失算成已成交亏损。
回撤取各 owner 内部原式回撤最大值，此为显式期货适配差异。

ideal SHALL 独立配对：趋势 entry 使用 B10 且最高 Close 包含退出 Bar；主升浪 entry 使用 Close 且峰值排除退出 Bar；
震荡使用 rolling HHV，可包含建仓前高点，并保留公开 buy/update/sell 顺序；融合先 SELL 后 BUY，
震荡来源优先，峰值 High 排除退出 Bar。ideal 不从 ordinary 或 ReferenceTrade 配对派生。

Web ordinary / ideal 切换 SHALL 同时切换摘要、曲线和独立估值记录。末根估值明确标记；
ReferenceTrade 状态和诊断保留独立展示，缺少新投影时不得用旧收益冒充新模式。

Web SHALL 展示 `newow_page_summary_annualized_v1` 页面参考年化，使用所选 ordinary/ideal
已存在完整累计曲线首末值与上海自然日跨度：
`100 * (((1 + last_equity / 100) / (1 + first_equity / 100)) ** (365 / calendar_days) - 1)`。
多合约段 MAY 汇总显示此页面统计，MUST 标注页面参考及合约段数量；不得相加各段年化、
生成跨段成交、补齐换月价格或把此值作为账户/因果研究年化。各段独立年化继续保留。
模式/窗口改变 SHALL 使用对应曲线重新计算；维度或身份不完整、区段回流、样本不足、
时间无有效跨度、首末参考净值非正或结果非有限时 MUST 明示不可计算。
此显示统计不修改 `newow_page_performance_v3379_v2` 摘要、曲线、估值交易或 API 身份。

#### Scenario: Window entry precedes the visible window

- **GIVEN** 完整前缀在显示窗口前建仓，窗口内清仓
- **WHEN** 计算独立页面收益
- **THEN** 该退出属于页面窗口，保留真实前置买入价；ReferenceTrade 自身窗口成员合同不改变

#### Scenario: Terminal valuation does not create an execution fact

- **GIVEN** 完整末段最后一根仍持有
- **WHEN** ordinary 包含 forceClose 估值记录
- **THEN** 基础 ReferenceTrade 继续 OPEN，不创建 CLEAR、PaperFill 或账户收益


### Requirement: Independent seven-pattern hindsight overlay
The Newow chart SHALL expose the public v3.3.79 cup-handle, saucer, double-bottom, flat-base, ascending-base, consolidation and tight-area detectors as a separately versioned hindsight decoration, `newow_public_patterns_v3379_v1`.
The overlay SHALL carry page-parity, non-executable and repainting identity, SHALL NOT replace the causal cup-handle facts, and SHALL NOT affect BUILD/CLEAR, reference returns or strategy decisions.

#### Scenario: Complete loaded owner input
- **WHEN** the user opens pattern recognition
- **THEN** the detector evaluates all loaded completed bars of the selected contiguous physical-contract/segment/calculation-segment owner, without sampling or implicit truncation
- **AND** scores, loop boundaries, first-on-tie choices and stable sorting follow the frozen public formulas
- **AND** the highest-scoring candidate is the default overlay; each candidate can be drawn or cleared
- **AND** the displayed input span is explicit, so a loaded window is not presented as whole-history evidence.

#### Scenario: Chart changes during computation
- **WHEN** product, frequency, strategy, snapshot or loaded window changes
- **THEN** the old overlay is revoked and a cancelled Worker generation cannot publish old results
- **AND** geometry anchors map only to accepted same-owner bars and their source identities.

### Requirement: W1 D1 and 60m independent illustration
The independently versioned `guiyi_daily_weekly_path_v2` SHALL include W1, D1 and 60m rows. A 60m score SHALL NOT substitute for its path facts.
Each row SHALL use a same-period completed HHV10 target with physical-contract, segment, calculation-segment and as-of validation. A cost for buy, hold or sell SHALL require a proven same-period strategy BUILD identity. A wait row may expose ready current/target facts with cost=null, without drawing a complete cost path. Current completed Close may be shared across periods only with an explicit source identity and compatible owner.
The target SHALL be labelled a futures adaptation, not the unavailable private page batch price. Cost→current→target uses stage coordinates 0/62/100 and SHALL NOT be represented as predicted times or executable prices.

#### Scenario: Cleared or missing position reference
- **WHEN** the strategy is in sell state
- **THEN** the path may display the historical BUILD cost only from the exact same-owner CLEAR.related_build_id relationship, and uses a dashed path
- **WHEN** required BUILD cost for buy/hold/sell, compatible owner or target cannot be proven
- **THEN** the row is partial/unavailable and no complete path is invented
- **AND** no ReferenceTrade OPEN/CLOSED fact or strategy state is altered.


### Requirement: Orthogonal XP1 and shared period-basis display
The CDV2 response SHALL expose independently versioned `newow_period_conflict_v3379_v1`: trend week up and day down alone yields XP1. Scores, R/MM, legacy action, exposure caps and strategy BUILD/CLEAR SHALL remain unchanged.
The page SHALL use `newow_basis_decision_v3379_v1` as the shared source of action, strength, reason, conflict and status stance. Week basis uses W1/D1; day basis uses D1/60m. BUILD/HOLD are holding, CLEAR is cleared, FLAT is neutral for this display; CDV2 normalized down SHALL NOT substitute for neutral.

#### Scenario: Selected basis changes
- **WHEN** the user switches week/day basis
- **THEN** both cards and price-progress orientation update from one decision row without changing strategy facts or rereading data
- **AND** old action directions are hidden or explicitly identified as original weekly/daily background inside folded evidence
- **AND** no exposure or account sizing is recomputed.

#### Scenario: Missing inputs or incompatible fusion partner
- **WHEN** required completed facts are missing, future, duplicate or incompatible by physical contract/segment
- **THEN** the selected basis is unavailable and no state is invented
- **AND** dual uses the same compatibility and dominant algorithm as the chart header; an unavailable partner is distinct from valid null dominance (trend fallback)
- **AND** a different dominant snapshot cannot be mixed with the explanation snapshot.


### Requirement: Independent four public oscillation experiments
The page SHALL provide a T menu for `osc-test`, `osc-test2`, `osc-test3` and `osc-test4` with separate versioned experiment identity. These SHALL remain page-parity, non-executable projections and SHALL NOT expand the formal trend/oscillation/main-rise strategy registry, Recording scope or Runtime subscription.
The channel SHALL require ten bars. Tests 1–3 SHALL use a 7% stop and test 4 a 12% stop, checked before other exits; stop reference is min(stop, open). Test 2 SHALL retain entry-bar HHV10 as its target and use max(target, open) on target exit. Test 3 SHALL gate entry on the previous MA10 being strictly above the earlier MA10, using partial windows for the MA. Test 4 SHALL refresh its stored Close on a fresh HHV hit before checking a subsequent-bar confirmation against the older reference; confirmation reference is min(stored reference, open).

#### Scenario: Main chart and ordinary reference intentionally diverge
- **WHEN** tests 1–3 clear on a non-stop HHV or fixed-target event and also touch LLV on that bar
- **THEN** the main chart SHALL prohibit same-bar re-entry while the ordinary page reference SHALL allow it
- **AND** stop exits and test-4 confirmed exits SHALL prohibit same-bar re-entry in both paths
- **AND** terminal ordinary Close valuation SHALL NOT create a CLEAR Marker or an executable fill.

#### Scenario: Theoretical mode uses the public base oscillation path
- **WHEN** any experiment switches to theoretical value
- **THEN** the page SHALL use the independent base oscillation ideal path without experiment stop, fixed target, MA gate or delayed-exit options
- **AND** the displayed curve, summary and records SHALL use that same mode and identify this base ideal interpretation.

#### Scenario: Futures owner and completed snapshot boundaries
- **WHEN** an existing verified completed MDS snapshot is read for an experiment
- **THEN** physical contract and calculation-segment boundaries SHALL reset its state and prevent cross-owner pairing
- **AND** ordinary terminal valuation SHALL apply only to the eligible final segment, with interrupted open references excluded from realized results
- **AND** warmup bars SHALL contribute to windows; marker-state warmup and page-reference eligible trading SHALL retain their separate existing semantics
- **AND** missing inputs SHALL remain unavailable, never trigger download, asset construction or cross-frequency fallback.

#### Scenario: Experiment selection invalidates former display facts
- **WHEN** symbol, period, formal strategy or experiment selection changes
- **THEN** pending requests SHALL be cancelled and stale or mismatched experiment responses SHALL be rejected
- **AND** base strategy state, reference history and experimental results SHALL NOT be displayed under each other's identity.

### Requirement: Explicit page loss statistic presentation

The page performance projection MAY expose optional mode-level `drawdown_kind` as
`maximum_trade_loss`, `peak_difference`, or `mixed_segment`. It describes the actual
source computation, not the selected UI preset. A no-op date filter retains the source
kind; an effective date filter declares peak difference; mixed owner-segment kinds
remain explicitly mixed. This metadata changes no curve, trade, return, win count or
source arithmetic. Older frozen projections without the field remain readable and
SHALL use a qualified generic theoretical loss label rather than infer an algorithm.

#### Scenario: Selected date tab does not prove a loss algorithm
- **WHEN** the same filtered projection is remounted or a requested window includes all input
- **THEN** the display uses the result's declared loss kind rather than button memory
- **AND** percentage-point loss is not labelled as normalized account drawdown

### Requirement: Unified non-executable performance presentation

Newow base, fusion and experiments SHALL share the ordinary performance shell and SVG
renderer with other supported workstation reference and research surfaces. Newow defaults
to page-reference performance; CLOSED and marked reference facts have explicit independent
modes. Marked totals, direction colors, annualization and normalized reference drawdown
SHALL use the selected marked curve; CLOSED win/trade counts SHALL remain labelled CLOSED.
Unavailable marked facts SHALL disclose the reason and any CLOSED-only fallback.

#### Scenario: Floating loss changes the displayed total direction
- **GIVEN** positive CLOSED cumulative return and a larger negative floating reference return
- **WHEN** marked reference mode is selected
- **THEN** its displayed total and direction color both describe the negative marked value
- **AND** switching to CLOSED restores the independent original CLOSED statistic

### Requirement: Verified multi-product display reuse

Current Web requests SHALL establish their MDS authority proof before reusing any
strategy computation. Pure replay reuse SHALL bind every kernel input, lifecycle
and interruption fact, formula/profile and quality policy; it SHALL NOT reuse a
request token, cutoff or window projection as a current authority. Replay artifacts
SHALL share the existing bounded process cache budget. Shared computation SHALL
remain active while any attached reader is still interested.

#### Scenario: Same completed inputs at a later request cutoff
- **WHEN** a fresh authority read establishes unchanged completed kernel inputs at a new cutoff
- **THEN** the service MAY reuse pure replay but SHALL issue the independently verified request envelope
- **AND** revised prices, source hashes, quality policy or physical segments SHALL invalidate that reuse

### Requirement: Selected reference response parts

The API SHALL expose reference `overview`, `curve` and `history` independently for
an explicit reference mode and one accepted snapshot/window/result identity.
The Web SHALL use `panel` to receive overview and only the selected curve from one
verified result in one request. Mode/window changes SHALL request only that selected
mode, including its at-most-three preview records; no other mode curves are computed.
History remains independently requested. A panel SHALL have the same result hash and
field values as the corresponding overview and curve responses; history cursors and
full history records are forbidden on a panel request.
Overview SHALL show at most three recent records; history SHALL use cursors of
50 records and SHALL NOT repeat full curves or summaries. Source record limits
SHALL be explicit and SHALL NOT imply full history coverage. Existing internal
full-result consumers retain their original calculation contract.

Strategy-detail SHALL expose bounded request-local phase durations through Server-Timing:
queue, authority read, identity verification, cache access/admission, computation,
replay and projection, plus total and response-model encoding/construction when available.
Nested phase durations are not additive. The encoding/construction interval excludes
network delivery and compression. Diagnostics SHALL NOT retain or expose query values,
market payloads, credentials or internal paths, and SHALL NOT change response facts.

#### Scenario: Rendering a sampled curve
- **WHEN** a selected reference curve exceeds 2000 original points
- **THEN** the service SHALL retain endpoints, extrema and interruption/owner boundaries without interpolation
- **AND** summary, annualization and drawdown SHALL use the complete result rather than sampled points
- **AND** an unrepresentable boundary set SHALL return an explicit unavailable condition

#### Scenario: Mode switch and hidden page identity change
- **WHEN** the selected mode, window or chart identity changes, including while the reference region is hidden
- **THEN** the Web SHALL cancel obsolete subscriptions and clear incompatible reference results
- **AND** it SHALL reject pages or curves from a different result identity


### Requirement: Read-only experiment transport binds reference pages to verified input

The four public experiments SHALL expose `newow_experiment_detail_v2` with completed-only input identity,
formula/profile/quality versions, actual last Bar and trading day, source revision, input hash and an opaque
process-local snapshot token. This transport version SHALL NOT change any kernel, reference price or return.
A panel SHALL include the complete selected-window curves and summaries but at most three recent reference
records per model and calculation segment. Historical records SHALL use the same read admission, snapshot
cache budgets and cursor identity rules as the product service; each request revalidates current inputs.
No database, Runtime, notification or account write is permitted.

#### Scenario: Historical page is requested from an experiment panel
- **WHEN** a client supplies a panel token, calculation segment and ordinary or theoretical mode
- **THEN** the endpoint returns at most the requested limit (default 50, maximum 200), newest first
- **AND** the next cursor binds the input result, window, segment and mode, and records retain their physical owner.

#### Scenario: Token expires or its verified source changes
- **WHEN** a token has expired, been evicted, or no longer matches current verified source facts
- **THEN** the request fails with a snapshot conflict instead of mixing a new page with the old panel
- **AND** conditional responses include the token generation, so a newly acquired token cannot produce an old 304.

### Requirement: Home event navigation preserves its originating context

A ready home card SHALL attach its product/strategy/frequency, cutoff, input hash and physical calculation
owner to a detail link. An unavailable card SHALL NOT manufacture such context. The detail SHALL validate
this hint against the requested identity and compare it with the actual chart; a changed context SHALL be
shown explicitly without treating the old home event as a current signal. Existing validated home snapshot
reuse SHALL remain the only reuse path; route hints SHALL NOT become a market data authority.

#### Scenario: Data updates between home and detail
- **WHEN** the detail chart proves a different cutoff, input hash or physical calculation owner
- **THEN** the page identifies the update and preserves historical event positioning separately from current state.

Completed Canonical inputs SHALL determine multi-period facts, reference trade projection and returns.
Night-session trading day and actual per-role Bar cutoff SHALL remain explicit.


### Requirement: Completed-bar caution display events have stable first-observation anchors

The product SHALL use `guiyi_caution_completed_state_v2` for the futures caution display adapter,
separately from the unchanged `newow_zhaoyao_mirror_repainting_page_v2` numerical primitive.
This adapter SHALL be `page_parity=false`, `repainting=true`, `executable=false`; no BUILD/CLEAR,
CDV2 care/extra input, reference pairing, return, delivery or account rule may consume its display gate.
The close-5% peak scan SHALL remain shared with the primitive, with no independent alternate peak algorithm.

Within a physical contract, physical segment, calculation segment and frequency, the first eligible
completed prefix of at least 20 bars that produces a fresh candidate SHALL establish the display anchor.
New highs may change the actual `peak_bar_end` but SHALL NOT move that anchor or restart its age.
The deterministic event identity SHALL include these owner identities, frequency, policy version and
anchor time. A new leg SHALL NOT inherit the prior anchor. Recalculation/restart with the same prefix
SHALL produce the same identity and known times without notification records or persistent mutation.
Input that is unordered or duplicated SHALL fail closed. Non-observation warmup bars cannot establish
an event. A historical confirmation before the 20-bar warmup floor SHALL NOT claim visibility before
that floor. Confirmation time remains the actual 5% confirming completed bar, separately from visibility.

The new-event display gate SHALL be the accepted completed input cutoff, not device wall-clock time
or the stock-specific 14:30 rule. Home visibility SHALL include ages 0 and 1 of the event anchor;
detail tentative visibility SHALL include ages 0 through 10 inclusive. New highs cannot revive an
expired tentative event. Confirmed events may remain available as historical display records, with
an explicit `confirmed_at`; they are not fresh home signals. Absorbed nearby peaks SHALL not invent
independent events. This is a documented futures adaptation, not a claim to reproduce private server
first-publication history, intrabar visibility or a real-time trading decision.

Chart `caution_events` SHALL expose a typed shared contract: event identity, frequency, display anchor,
actual peak/time/day, first visibility, confirmation or null, explicit invalidation time/reason or null, cutoff, tentative/confirmed/invalidated state, bar age,
home/detail visibility, maximum tentative age, policy/formula versions and all owner identities.
Home caution items SHALL carry this same contract plus their row fields. Missing policy, unknown
certainty or mismatched ownership/cutoff SHALL NOT be treated as confirmed or silently shown.
Chart data validation SHALL reject contradictory state/time/expiry fields. Main and mirror panels
SHALL draw their caution markers from the accepted chart events, rather than independently drawing
moving raw tentative arrays. Pure raw mirror arrays SHALL remain accessible and unchanged for numerical
parity and explanation. Snapshot dependency proofs and persisted home input identities SHALL include
the display policy version so previous policy output cannot survive as fresh cache data.

Home chips SHALL use orange for tentative, green for confirmed and grey for explicitly
invalidated events. Chart markers SHALL preserve the public canvas palette: bright-green solid
confirmed capsules with dark-green text, green dashed tentative capsules (light/dark text variants),
and pale-grey dashed, diagonally struck withdrawn capsules. Capsules SHALL be 32×16 CSS pixels with
bold 10px text, 8px radius and a 10px dashed leader to the anchor close; pane containment SHALL not
compress capsule width. State identity and wording SHALL remain shared across surfaces. `invalidated` SHALL require `invalidated_at` and `CONDITION_WITHDRAWN`, no
confirmation time, and an invalidation at or after both first visibility and peak, not after cutoff.
Other states SHALL have no invalidation fields. Visibility age expiry, quality failure, missing input
and rollover SHALL NOT be inferred as condition withdrawal. The current completed-bar close-5% scan
has no intrabar withdrawal facts: it SHALL continue producing tentative/confirmed only, with explicit
null invalidation fields. Grey rendering support does not establish a historical withdrawal or add a
new observation producer. No private WARN/WATCHING distinction is claimed.

Home caution clicks SHALL open an identity-bound explanation with current state, first-visible/peak
and confirmation or withdrawal times plus an explicit chart link. A replacement snapshot SHALL refresh
that explanation from its accepted event, and missing/changed owner, strategy or event SHALL remove
it. Main and auxiliary markers SHALL use the same state and chart palette; home chip colors may differ. Missing data SHALL use a neutral
notice distinct from grey invalidated history and from accepted absence.

This change SHALL NOT introduce a preview feed, messages, notifications, persistence, a 14:30 stock
clock gate or trading decisions. The current message domain has no shared caution lifecycle producer;
message/push integration requires an independently authorized observation fact source rather than
reconstructing intrabar appearance from final historical bars.

#### Scenario: Candidate advances but the first completed event remains fixed
- **GIVEN** a fresh event at completed bar A and a higher candidate peak at bar B
- **WHEN** the same owner is queried after B
- **THEN** home and chart share the same event identity and anchor A, while `peak_bar_end` is B
- **AND** a subsequent confirmation retains the event identity and reports its actual confirming bar

#### Scenario: Tentative age expires without rejuvenation
- **GIVEN** a tentative event anchored at A
- **WHEN** its age is 10 accepted same-owner bars
- **THEN** it remains visible in detail but is absent from home
- **WHEN** age reaches 11, including after new highs
- **THEN** neither panel emits a tentative marker for that event

#### Scenario: Warmup, future or foreign identity cannot supply a display event
- **WHEN** a candidate is only available on non-observation bars or another owner/frequency
- **THEN** it cannot establish or replace the current event anchor
- **AND** a future peak/cutoff or missing display policy is rejected, never converted to confirmed

### Requirement: Keep public chart display events independent

The existing chart and experiment responses expose `display_events` under
`newow_public_display_v3431_v1`, independently of actions, hints and reference
trades. Each event owns its formula, frequency, completed Bar, physical contract
and calculation segment. Breakdown events also identify the source chart BUILD,
its threshold and observed close as decimal strings. Events SHALL never affect
BUILD/CLEAR, stops, quantity, scoring, reference trades or performance.

Calculate the authenticated full prefix before window/pagination filtering. A
CLEAR/stop precedes BUILD; a new BUILD resets the first-breakdown latch. Compare
positive prices with public JS `Math.round(Number(price)*100)` and render close
with two decimal places; this page display rule SHALL NOT become a futures tick
or execution rule. Fusion uses only its oscillation leg's threshold. Four
experiments use their chart-state path, not their reference-return replay.

Cross-view reduce-J uses the existing main-rise kernel and defers to same-Bar
ZLGJ `j_warning`; the two formula/source identities remain distinct. Badge state
uses the existing reversal rebound/adjust arrays and current-period Bar counts,
with no copied WR algorithm. Both caution and breakdown remain directly visible
per owner instruction; no new hide preference is introduced. Completed display
events are page-parity, non-executable and have `quantity_effect=none`.

#### Scenario: Public display events remain separate from reference trades
- **GIVEN** completed inputs with matching physical owner and calculation segment
- **WHEN** the chart emits a caution or first-breakdown display event
- **THEN** it exposes the public display identity and `quantity_effect=none`
- **AND** actions, reference trade pairing and performance remain unchanged


### Requirement: Explicit forward formula transition

A forward oscillator formula change SHALL retire its old oscillator and dependent
fusion streams together in one fenced transaction and activate distinct current-formula
streams from verified published historical checkpoints. Old checkpoint/action bytes and
reference history SHALL remain available under their original identities. Existing OPEN
references SHALL acquire an appended `OBSERVATION_INTERRUPTED` version without an exit
action, exit price or return; the control boundary SHALL NOT extend market coverage.
Old immutable snapshot tokens SHALL still resolve their original temporal version.

The replacement streams SHALL start with flat reference state; historical positions
SHALL NOT carry forward. Kernel warm-up SHALL remain scoped to the current physical
contract and calculation segment. A seed without existing READY availability SHALL
be labelled `FORMULA_WARMING` and may receive completed observations. Only actual
subsequent READY availability clears this label; no extra strategy gate or fabricated
warm-up facts are introduced. Unknown commit outcomes require receipt/status readback,
never a blind second activation. This operation does not change account trades or orders.

Historical reference input policy `through_trading_day_boundaries_v1` SHALL exclude
rollover and quality-gap events whose trading day exceeds the explicit request
`through`, or whose effective instant exceeds `as_of`. Later-owner dependency
metadata is not an observed event in that window. Required kernel warm-up remains
unchanged; the source manifest binds this event-scope policy.

#### Scenario: A forward oscillator formula is replaced

- **GIVEN** active oscillator and dependent fusion streams and a verified current-formula checkpoint
- **WHEN** the replacement is committed in its fenced transaction
- **THEN** both old streams are retired together, their saved facts remain available, and their open reference lineage gains an interruption without a fabricated exit
- **AND** the new streams start flat and retain the current physical segment's verified warming state

## Intraday pilot contracts (P0–P6 candidate)

The product identity and wire frequency recognize 5m, 15m, 30m and 60m. Default legacy frequency requests remain W1/D1/60m; extending the enum MUST NOT expand default reads, explanations or release scope. Candidate minute scope consists of trend and oscillation kernels plus the existing independent dual-fusion reference model. Recognition does not open any formal frequency. Existing D1/W1/60m identities remain unchanged. All data is completed physical-contract Canonical through Catalog/MainContractMap/MDS; each derived period is sourced directly from verified 1m using authoritative Session (start,end], including legal short tails. No missing-minute interpolation or cross-period fallback is permitted.

#### Historical page refresh coverage and availability

Existing canonical historical reference assets in the current public product/strategy/frequency scope SHALL be maintained independently of forward observation activation. Historical maintenance SHALL NOT enable observation streams, notifications or orders. Bounded scans SHALL persist their cursor across blocked routes so later eligible histories cannot starve. Missing assets SHALL remain explicit until built through the existing exact-plan maintenance contract; durable pending, blocked and unknown-commit evidence SHALL NOT be cleared merely to restart maintenance.

Reference reads SHALL continue to verify saved input identity and SHALL NOT return an older result as current or synchronously rebuild during a page request. Only verified append-only lag may be reported as updating; source revisions, missing history and insufficient data SHALL retain distinct reasons. Safe availability details MAY expose saved and requested cutoff dates. A reference failure SHALL remain isolated from the accepted quote and price chart.

Historical reference delivery SHALL verify the committed `query_since` covers the requested window, clamped only to the authoritative local storage start. A recent cutoff or a current-owner warm-up prefix SHALL NOT prove earlier rank-1 history. Missing earlier history SHALL be reported as `NOT_BUILT`, separately from append-only update lag, including on cache and fusion reads. Before committing final page material and on reading it, every in-window rank-1 owner SHALL be represented; repeated ownership by the same physical contract SHALL be counted separately, while quality calculation splits SHALL not double-count an owner. For new W1 revisions, the manifest SHALL separately bind the exact physical contract and owner segment identities present in the verified weekly replay inputs. An owner with no usable W1 replay input stays in rank-1 history without requiring page material. Every owner with replay inputs MUST match the material exactly. Classified gaps remain explicit. Displayed reference coverage and unavailable days SHALL use the same authoritative rank-1 owner filter for availability and quality interruptions. Physical warm-up gaps remain in source evidence. Empty availability SHALL NOT be labelled FULL. Full-history reconstruction SHALL use the current formula in a new revision, retain prior version records, and never splice old-formula trades into the replacement.

#### Frozen intraday reference input evidence

Minute candidate builds may pin a verified input only while holding the authoritative Canonical maintenance lease; no input cache survives lease release or interruption. `newow_product_reader_intraday_v3` stores full input hash/count and an exact frozen source-evidence hash instead of repeating every Bar fingerprint in each batch. Source evidence is obtained through MDS and verifies Catalog-selected Canonical file bytes, quality/coverage metadata, physical contract lifecycle, rank1 ownership and Calendar/Session facts. A saved result is rejected when that evidence or frozen scope changes. Compact hashes do not constitute append-only proof; changed source/cutoff requires an explicit rebuild. Historical page queries validate the saved scope and may read necessary initial-holding facts before the record window, but cannot extend the snapshot cutoff or through day.

Fusion snapshot v2 adds complete CLOSED curve facts, summary, entry/exit trading_day and a deterministic result revision independently of the limited record list. This changes delivery completeness only; fusion action order, source-price priority, pairing, terminal OPEN semantics and reference model remain unchanged. Page reference remains non-executable.


## 2026-10-20 小心事件与历史路径展示增量

照妖镜 v2 保留六柱、close 5% ZigZag、历史 caution 和末根置零原式，新增末根 fresh、候选峰、独立 tentative 数组与确认下标。主图小心是独立的 `repainting=true / executable=false` 图层，不写入 Action、ReferenceTrade 或收益。峰时间、确认时间、计算截止不可混用；首页按峰事件/末根 fresh 的最近两根日K显示，跨计算段清空。

`newow_cdv2_care_v3402_v1` 适配器从当前周期同 owner、同 calculation segment 的 completed 前缀取最多66个下标，caution===50 则 care=true；末根 fresh 不直接触发 care，tent 继续关闭。来源不足输出 unavailable/null，不能当作已验证 false。care 仅影响解释分数与参考强度上限，不改变策略动作、账户仓位或正式风控。

旧页面原式研究 `guiyi_daily_weekly_path_v3` 的期货图为 `guiyi_futures_historical_path_v1` 历史买卖双线、预测区、周状态背景和 ETA，原 periods 只保留来源事实，不再渲染阶段示意。使用完整普通页面参考投影及物理/质量段内样本，forceClose 不生成真实卖点；缺样本、日历或周状态明确不可用，不跨段拼线。公开原式 ETA 的日期数组限幅不外推未来交易日。工作站独立适配 `futures_calendar_ceil_v1` 仅在已取得的权威日历与 Session 证明范围内展示估算，禁止把末日限幅当作预测。最新收盘复算由服务端同请求捕获并校验日历身份，指定日期的历史快照不得借用最新证明。缺证据或证明变化时不提供日期。路径终点采用日优先、周回退的原始通道。60 分钟止损缺证据时返回 null 与 EVIDENCE_REQUIRED。股票私有 target/cost 不反推；期货价格仍使用公开标识的 Canonical 通道。

现有 explanation GET 在 `decision_v2=true` 时可附 `path_strategy=trend|oscillation|main_rise|fusion|osc-test|osc-test2|osc-test3|osc-test4`，参数加入缓存身份。该参数只选择普通页面路径的交易来源，不改变 CDV2 背景公式；主升浪周背景使用自身信号，实验使用震荡背景，融合缺独立周背景时明确不可用。理论收益/范围页签与此普通路径独立，不能标成理论路径。所有历史日期采用上海日，instant 按真实时刻比较。


### 首页派生展示投影

首页策略投影已退役。保留详情独立校验与历史收益口径。
旧进程展示缓存及home-card-display-cache入口已退出，不保留兼容reader。
