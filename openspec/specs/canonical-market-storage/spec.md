# canonical-market-storage Specification

## Purpose

定义唯一长期历史 Bar 资产的身份、月分区、最小 schema、发布校验、派生边界及消费者共享的读取契约。

## Requirements

### Requirement: 物理日线涨跌停字段

物理合约 D1 分区 MAY 使用含可空 Decimal `limit_up` 和 `limit_down` 的 Parquet schema。两字段
MUST 按同一 RQData 未复权日线记录成对出现，记录的物理合约与交易日 MUST 匹配目标 Bar，且
`0 < limit_down < limit_up`。缺值保留为缺值。旧分区可读，其他周期与连续合约沿用原 schema。
涨跌停随同一文件内容哈希和 Catalog 指针发布。既有 OHLCV 策略输入指纹保持独立口径。

### Requirement: 四字段 DatasetKey 与单月 active Catalog pointer
物理 DatasetKey SHALL 精确为 `(kind, symbol, series_or_contract, frequency)`；kind 仅允许
`continuous|contract`，frequency 仅允许七个正式周期。每 Dataset 每自然月 SHALL 只有一个 active
Catalog pointer。新文件 SHALL 以实际 Parquet bytes 的 SHA-256 命名 `part.<sha256>.parquet`，
不可变且不得覆盖；旧物理文件 SHALL 保留供已取得旧 URI 的 reader 使用。除下述 D1 来源价格不可用的
最小 Catalog 质量字段与 migration 外，MUST NOT 新增 GC、history API、version table、active overlay、
sidecar 或内容清单。

#### Scenario: 非法物理身份
- **WHEN** 输入 actual_dominant、未支持周期或 kind/series 不匹配
- **THEN** 系统在创建路径或 Catalog 身份前拒绝输入

### Requirement: Contract partition preserves valid lifecycle warm-up
对 `contract` Dataset，所有 rank1 映射所需的端点 MUST 被持久化 Bar end 或下述已验证的 D1
`PRICE_UNAVAILABLE` 质量事实恰好覆盖；每一条已持久化 Bar 又
MUST 被 Contract 的 active lifecycle、TradingCalendar 与 TradingSession 共同证明合法。非 rank1 的同物理
合约 warm-up Bar 因此可被保留，但不得改变 `actual_dominant` 的 rank1 owner 解析。`continuous` Dataset
继续要求 persisted 与 expected 精确相等，不采用此 superset 合同。refresh 覆盖含合法 warm-up 的 contract
分区时 MUST 将这些 timestamps 纳入 provider 重拉目标，不得静默删除。

#### Scenario: A valid pre-rank1 contract prefix exists

- **WHEN** contract partition 同时含 rank1 required Bar 与其上市有效期内的真实 pre-rank1 Bar
- **THEN** 分区通过校验，且 actual_dominant 仍只返回 rank1 有效日对应的 owner

#### Scenario: A persisted contract Bar is outside its lifecycle

- **WHEN** contract partition 含有超出 Contract active lifecycle、Calendar 或 Session 的 Bar
- **THEN** 该分区 fail closed；合法 warm-up 规则不得放宽越界 Bar

### Requirement: 最小行 schema 和发布校验
Parquet 行 SHALL 只包含 `bar_end`、`trading_day`、`open`、`high`、`low`、`close`、`volume`、
`turnover`、`open_interest`；价格与金额使用 Decimal，`bar_end` 为 UTC timestamp。发布前 MUST 验证
schema、identity、主键单调唯一、OHLCV、session/frequency、coverage 和物理可读性；失败 MUST 保留
最后有效月且不得发布半成品。

#### Scenario: 覆盖不完整
- **WHEN** 候选月未覆盖 TargetWindow 的预期 bars
- **THEN** 该月不发布，后续 update 将其仍视为待处理目标

### Requirement: RQData turnover fractional precision normalization

RQData ingress SHALL apply `rqdata-turnover-truncate-18-v1` only to `turnover` (including provider aliases
`total_turnover` and `amount`) before constructing Canonical 1m/1d/1w values. The raw value MUST first be
finite and nonnegative when present; tiny negative values, present string `"NaN"` and Infinity MUST fail closed
before normalization. Nullable missing `None` and numeric NaN sentinels SHALL retain the existing missing-value
semantics (`None`); values already within 18 fractional decimal places SHALL remain unchanged. Excess
fractional places SHALL be truncated towards zero using `ROUND_DOWN` to 18 places, independently of the
process Decimal context. Integer digits SHALL remain exact; Canonical `decimal128(38,18)` capacity checks
remain mandatory. OHLC, volume and open interest SHALL NOT use this normalization and MUST remain losslessly
representable. W1 turnover SHALL normalize every authoritative D1 source value before exact summation;
normalizing only the final raw sum is forbidden. Source identity, windows, raw responses and strict no-trade
recognition SHALL remain unchanged. Existing immutable partitions SHALL NOT be rewritten by readers.
Maintenance evidence SHALL freeze the code revision, normalization version, raw-response hash and changed
raw-to-normalized turnover values; this policy does not add a Catalog schema or version table.

#### Scenario: An observed SC turnover has excess fractional places
- **WHEN** raw turnover is `1.1641532182693481E-10`
- **THEN** Canonical turnover is `0.000000000116415321`, while the raw response remains retained unchanged

#### Scenario: A negative turnover would truncate to zero
- **WHEN** raw turnover is negative, even with magnitude below `1e-18`
- **THEN** ingress rejects it before truncation rather than publishing zero

### Requirement: Complete-week exchange-daily aggregation excludes strict no-trade prices

`exchange-daily-no-trade-v2` SHALL first prove physical contract lifecycle, Calendar/Session and every expected
exchange-daily endpoint of the completed ISO week. A strict no-trade D1 Bar has OHLC, volume and turnover all zero;
open interest MAY be nonzero. In a mixed week, W1 OHLC SHALL use only the remaining positive-price D1 Bars,
including valid zero-volume Bars. W1 `bar_end` and `trading_day` SHALL remain the authoritative completed-week
endpoint, volume and turnover SHALL sum the complete D1 source set exactly, and open interest SHALL come from the
last authoritative D1 row. An entirely strict no-trade week SHALL retain an all-zero W1 Bar; Newow SHALL skip it
as an effective observation. Raw D1 Bars and their coverage remain unchanged.

Partial zero prices, missing turnover on a proposed no-trade day, source price gaps, absent/duplicate endpoints,
or wrong physical identity MUST NOT be converted to no-trade. A changed W1 value requires a new immutable month
URI and Catalog revision; the repair receipt SHALL pin the aggregation version and D1/W1 preimages. Existing
active W1 partitions remain on their prior revision until a controlled rebuild; readers MUST NOT silently replace
stored W1 with an on-demand aggregate.

#### Scenario: A complete week has one strict no-trade day
- **GIVEN** the physical D1 source proves every expected endpoint and one row has zero OHLC, volume and turnover
- **WHEN** the remaining D1 rows have valid positive prices
- **THEN** W1 OHLC uses the positive-price rows while week end, sums and final-day open interest retain their authority
- **AND** the raw no-trade D1 row remains unchanged

### Requirement: Narrow D1 source-price exception preserves coverage without inventing prices
仅物理合约 `1d` 的 RQData exchange-daily 行同时满足 O/H/L 为零、`close>0`、`volume>0`，
且其他字段、身份、Calendar/Session 与生命周期通过校验时，MAY 记为 `PRICE_UNAVAILABLE`。
它不是 `NO_TRADE`，也不是合法 CanonicalBar；不得用 close、settlement、前价或插值填充价格。
其他零价、缺失、重复、冲突或来源身份不明仍 MUST fail closed。原始字段、交易日、端点、来源
request/response 摘要、取得时间和分类规则版本 MUST 与分区质量事实绑定并可读回。

候选月的合法 Parquet 行端点与异常端点 MUST 互斥且精确覆盖权威预期集合；质量字段及摘要与
不可变 Parquet URI 同一 Catalog pointer 原子注册。`row_count` 和价格 coverage 只计合法行；
完整来源异常月 MAY 有零行空 Parquet 与空价格 coverage，但 MUST 保有来源 coverage。
普通严格消费者 MUST 拒绝该分区，显式质量感知消费者才可读取类型化的合法行和异常事实。
来源异常不得使 W1 或其他未适配周期被推断为完整。Newow 专用 W1 质量读取仅在全周 D1 端点逐一由
合法 Bar 或该质量事实解释时导出计算中断；导出值不写 Canonical、不含替代 OHLC、不构成正常价格 coverage。

#### Scenario: One known source-price day and one valid day
- **WHEN** 同一月的合法行与经过来源证明的异常日恰好覆盖全部预期端点
- **THEN** 分区仅发布合法 Bar 行及独立质量事实；严格读取拒绝，质量感知读取返回两类事实

#### Scenario: Unknown or conflicting day
- **WHEN** 存在缺日、重复、额外端点、身份漂移、文件或质量摘要冲突
- **THEN** 发布或读取 fail closed，不将异常改写为合法价，也不把该日从目标集合删除

### Requirement: Historical publication retains bounded source evidence

New HistoricalDataManager publications MUST retain bounded source evidence in immutable Parquet metadata
`guiyi.historical_provenance`: version, actual input source, and SHA-256 of the exact input values.
The metadata MUST be included in physical verification and the content-addressed filename. A post-market
publication receipt MUST bind the committed dataset/month, filename digest, and this evidence, permitting
independent Catalog-pinned readback. This proves only the recorded publication input; it MUST NOT claim
provenance for prior unannotated assets or infer provenance from price equality with Live. Missing metadata
on prior assets MUST remain unverified and MUST NOT trigger rewrites solely to add labels.

#### Scenario: Read back a new Historical publication

- **WHEN** a provider-backed or Canonical-1m-derived partition is committed
- **THEN** its metadata and immutable file digest retain the exact publication input evidence
- **AND** a later reader can verify it without Redis subscription or Bar retention

#### Scenario: Preserve prior assets without provenance

- **WHEN** a Catalog-pinned prior partition has no publication provenance metadata
- **THEN** the source evidence is unknown, while existing physical and quality validation still apply
- **AND** the reader does not fabricate a source label or rewrite the partition

### Requirement: Immutable publication uses Catalog commit as its visibility point

候选 MUST 完成全部发布校验，再完成不可变文件及目录 durability，随后在既有 DB 事务内
register/flush，并由真实 MarketDataService strict-read 校验无异常候选、质量感知 read 校验
有异常候选的 Catalog URI。commit SHALL 是
新 pointer 唯一可见点。普通维护的原子单位 SHALL 是 partition；仅含 D1/W1 目标的 physical-contract warm-up
恢复可在候选 D1/W1 全部验证后，把该合约有界目标分区置于同一个 Catalog 事务内激活。
这不保证跨合约、metadata 或消费者多次查询的全局 snapshot。

#### Scenario: Failure before commit
- **WHEN** validation、文件发布、register/flush 或 strict-read 失败且尚未尝试 commit
- **THEN** 旧 Catalog pointer 和旧文件保持不变

#### Scenario: Commit outcome is uncertain
- **WHEN** commit 抛出异常
- **THEN** 返回 `COMMIT_OUTCOME_UNKNOWN` 并停批，不自动重试、删除文件或回滚可能已提交的 pointer
- **AND** 结果必须通过新的独立只读事务确认

#### Scenario: Production writers and consumers transition
- **WHEN** 即将真实发布 hash URI
- **THEN** 所有 consumer 必须已升级且旧 writer 已停止；不得盲目回退不支持新 URI 的旧 Runtime
- **AND** 工程集成不授权生产迁移、真实写入、release 或 Runtime promotion

### Requirement: 基础 provider 与派生周期边界
`1m/1d` SHALL 是 RQData 的基础 provider 周期；`1w` SHALL 只由完整同源交易所日行情聚合。
`5m/15m/30m/60m` SHALL 只从质量通过的同 Dataset Canonical 1m 按实际 Session 聚合，且 MUST NOT
调用 RQData 或回退其他周期。
RQData `1m` session 的首根标签 SHALL 在 adapter 边界减一分钟，转换为统一
`SessionWindow(start, end]` 的排他 start；聚合器、Live 与 Historical consumer MUST 共用该 DB session，
不得分别补偿。分钟不对齐、无效、重叠或跨午夜布局不可解释时 MUST fail closed。
`continuous/MAIN` 的 `1m` 来源 SHALL 仅为 RQData `{SYMBOL}88` 未平滑主力连续，系统 MUST NOT
将 `{SYMBOL}99` 持仓量加权指数作为空窗 fallback；其 `1d` SHALL 按每个交易日的 rank1
`MainContractMap` 读取 RQData 真实合约交易所日行情，`1w` SHALL 只由完整同源 `1d` 聚合。

#### Scenario: 1m 月发布
- **WHEN** 1m dataset-month 通过发布校验
- **THEN** 系统可在同一轮生成该月四个日内派生分区

#### Scenario: RQData 真实首分钟标签
- **WHEN** provider 返回 `09:01/10:31/13:31/21:01` 作为各 session 首根 1m `bar_end`
- **THEN** DB session start 为 `09:00/10:30/13:30/21:00`，首根 Bar 被 `(start, end]` 包含且 15m 完成时间不右移

#### Scenario: 修复既有错误锚点
- **WHEN** 受控 repair 以真实缺失 1m 重建并发布既有日内分区
- **THEN** 唯一 Canonical V2 的分区内容、coverage 与 row count 被替换，不创建并行 data-version；D1/W1 hash 不变；0044→0045 legacy repair 原合同不变，固定路径写入仅隔离在 shadow prepare

#### Scenario: continuous 日周事实
- **WHEN** 系统构建 `continuous/MAIN` 的 `1d` 或 `1w`
- **THEN** 日线按 rank1 真实合约交易所事实拼接，周线只由完整同源日线聚合，不读取 `{SYMBOL}88/99` 日周线

### Requirement: Partition boundary validation batches authoritative metadata reads

生产维护 composition 中的 Canonical boundary validation MUST 以单次分区的全部 Bar 为一个批次，批量取得必要 Contract、Calendar、Session 事实，再验证每条 `(bar_end, trading_day)`。同一固定分区及相同事实范围内，metadata SQL 往返 MUST NOT 随 Bar 数线性增长。批量处理 MUST 保留现有完整性、生命周期、history floor、session、周线、夜盘及合法 warm-up 合同，不增加无关稀疏日期要求，也不放宽必要上下文。

#### Scenario: More bars share the same partition facts

- **WHEN** 同一完整事实夹具、同一分区由 1 根增加到 5 根、60 根合法 1m Bar
- **THEN** continuous 与 contract 的 metadata SELECT 次数分别保持固定，所有 Bar 仍逐值通过权威边界验证

#### Scenario: Timestamp and trading day disagree

- **WHEN** Bar 的 timestamp 看似合法，但其 trading_day 不匹配权威端点归属
- **THEN** 分区被拒绝，不能通过跨日期 endpoint 集合误接受

#### Scenario: Weekly or night context crosses a date boundary

- **WHEN** W1 横跨月末，或夜盘依赖前一交易日
- **THEN** 验证复用现有权威完整上下文，不能只根据输入月份或出现的日期猜测端点

#### Scenario: Invalid lifecycle or missing authority

- **WHEN** 某 Bar 越出合约生命周期，或所需 Calendar/Session 事实缺失或不合法
- **THEN** 整个候选按既有错误合同失败，最后有效分区与 pointer 受到既有发布流程保护

### Requirement: Boundary validation context is local to each validation call

发布校验与严格 Catalog 读取 MUST 分别执行权威批量验证，不得复用跨调用的已验证缓存。store 的批量 callback MUST 与正式 composition 和 closeout 精确来源检查一致；closeout MUST 拒绝缺失、旧 scalar 或其他 coverage 实例的 callback，保留原 session/root 身份检查。

#### Scenario: Authority changes between independent validations

- **WHEN** 一次验证通过后，相关权威事实已提交变更，后续独立验证事务可见该变化
- **THEN** 后续验证重新读取事实，拒绝已不合法的旧候选

#### Scenario: Bound closeout receives a mismatched validator

- **WHEN** manager 注入 None、旧 scalar callback 或其他 coverage 实例的 validator
- **THEN** closeout 依赖来源检查 fail closed，不因 callback 可调用而通过

#### Scenario: Storage validation and physical readback remain separate

- **WHEN** 候选通过批量边界验证但 strict-read 的 hash、schema、rowcount 或 coverage 检查失败
- **THEN** 既有发布流程仍拒绝提交新 pointer，批量优化不替代其他校验

## Owner-approved single-Bar OHLC correction

For physical PP2405 Canonical 1m only, UTC bar_end=2023-06-08T13:03:00+00:00
and trading_day=2023-06-09, the owner approved local policy
`pp2405-20230608T210300-high-equals-open-v1` on 2026-10-08. The exact raw
O/H/L/C=6910/6890/6890/6890, volume=1, turnover=34525, open_interest=1684
SHALL change only high to 6910. This is an owner-approved inference, NOT a
provider-confirmed correction. Raw source evidence MUST remain preserved.
The raw response fingerprint is
`cca15848ed35479e39fb848c2dba0c3723ddeea857ac1d7be7ab767d21b01cb5`.

The adapter SHALL bind physical identity, frequency, timestamp, trading day and
all listed original values before applying this rule. An already matching
corrected source row is accepted unchanged; other preimage drift at this exact
identity fails closed. Other timestamps, contracts, frequencies and OHLC errors
MUST NOT be repaired by this rule. The unscoped CanonicalBar validator remains
strict. Published immutable PP2405/1m partitions containing this row SHALL
retain the approved local policy and original/corrected values in Parquet
metadata `guiyi.approved_local_ohlc_policy`. Its content-addressed file digest
binds that marker; derived frequencies continue through the single native
Canonical 1m aggregation chain and source lineage. No DB or Parquet column
schema migration is introduced. Superseding this rule requires an explicit new
policy and a separately bounded data revision; never silently overwrite it.


## Requirement: Closed-session historical publication preserves monthly facts

A physical-contract monthly partition MAY contain a complete, authoritative ended night before its
trading day is complete. This SHALL NOT assert complete whole-day coverage. Scoped historical repair
MUST merge and retain all unrelated same-month Bars and typed quality facts, retain prior immutable
files, and use existing atomic Catalog publication and strict consumer readback. Source/scope hashes
MUST identify the exact historical repair; original Live evidence and first-seen identity are separate.

### Requirement: SH2703 two approved missing turnover observations

For physical SH2703 on trading day 2026-12-23 only, policy `sh2703-20261223-missing-turnover-v1`
SHALL map the exact captured 22:31 and 13:40 negative amounts or their zero revisions to null after matching the complete
source fields. Preserve source evidence and record the policy in the immutable partition.
An affected intraday bucket SHALL retain unknown turnover. All other negative amounts remain invalid.

#### Scenario: No synthetic publication
- **WHEN** the approved historical rows pass validation
- **THEN** publish only through historical maintenance without creating live observations or fills
