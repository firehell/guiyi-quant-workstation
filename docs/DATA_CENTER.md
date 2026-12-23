# Canonical 数据基础

更新时间：2026-09-09

本页定义数据身份、质量和执行校验；任务授权与是否需要人工再次确认以 `AGENTS.md` 为准。
交办的数据修复任务可在各阶段精确校验通过后连续执行，不因本页历史“批准/授权”措辞逐步请示。
完整品种历史候选闭环包含必要的 RQData 下载、Canonical/Catalog 修复和候选资产构建；Codex
自行冻结精确维护计划并校验，不等待 owner 再批准 plan hash 或每个分包。只读/仅编码限制、维护锁、
预算、质量、原子发布、幂等与未知结果停止合同保持有效。宿主拒绝按 `AGENTS.md` 独立处理。

## 1. 唯一 active 数据语言

```text
DatasetKey
MarketDataset
MarketPartition
TradingCalendar
TradingSession
MainContractMap
MarketDataService
```

物理 Dataset 由 `(kind, symbol, series_or_contract, frequency)` 唯一确定。`kind` 只允许
`continuous|contract`；主连的 `series_or_contract=MAIN`；`actual_dominant` 是查询模式，不是物理
Dataset。

行情总览的日度现货参考仅供展示。金银取米筐上金所午盘基准价，股指取对应中证指数收盘，多数商品取生意社现期表。
米筐在北京时间 15:15 后才读取当日值，18:00 后允许刷新。生意社在 16:30 后首次读取时每日尝试一次，失败保留带日期的旧报价。
生意社公开页依赖本机 Chrome、/opt/homebrew/bin/node 和 Web 项目的 Playwright，使用独立临时浏览器渲染。
行情总览打开时按发布时间检查，关闭后由下次访问触发，不启动后台任务。
补充参考取食品商务网威海苹果和沧州红枣批发价、Mysteel 中国氧化铝汇总价和山东花生采购价（指数页标注日）、
上海航运交易所 SCFIS 欧洲航线、上海石油天然气交易中心周报阿曼原油现货（美元/桶，按观察日）。
每日以北京时间 17:00 分两段按需读取，失败项间隔至少两分钟可重试一次，最多保留 31 天。苹果和红枣缺交割等级，阿曼原油口径不同，均只展示。
基差取同交易日现货参考减所示物理合约最新价，基差率以现货为分母。鸡蛋折为元/500千克，生猪折为元/吨。
玻璃、铁矿石、烧碱、焦炭、燃料油仅展示原报价。参考价不进入 Canonical、策略、回测、账本或交易。

盘中完成分钟使用 RQData `bar_<contract>` 推送，单独记录为 `rqdata-minute-v1`。同物理合约、交易日及
Bar 端点的盘中值与盘后值出现差异时，历史读取、修复与派生周期重算使用后续已校验的 RQData Canonical 值。
Live 原件（包括旧 Tick 留存）、first-seen 参考计算、事件及决策保留各自的原始来源和真实接收时间。
H1 的已验证同身份数值修订通过 `rqdata_live_history_revision_v1` 追加证据，Canonical 历史独立复算；
身份、端点、质量、未知值或哈希错误仍阻断。精确比较、幂等与展示合同见 reference-trading canonical。

`1m` 的 `continuous/MAIN` 输入固定为 `{SYMBOL}88` 未平滑主力连续；`{SYMBOL}99` 持仓量加权指数
不是可替代来源，任何空窗都必须显式失败。期货 `1d` 的事实固定为 RQData
`futures.get_exchange_daily`：真实合约直接读取，`continuous/MAIN` 按每个交易日 rank1
`MainContractMap` 拼接对应真实合约。`1w` 仅由同一交易所日行情在完整 ISO 周内聚合，缺任一应有
交易日事实即失败。RQData 对零成交日返回 `volume=0`、有效正 `close` 且 O/H/L 同时为空或同时为零时，adapter
只允许用同一行 `close` 规范成平价 OHLC；交易所原始的全零 O/H/L/close 零成交行保留其事实。
周线聚合版本 `exchange-daily-no-trade-v2` 在 Calendar/Session、合约生命周期和完整源端点证明后，
只从严格 `OHLC=0, volume=0, turnover=0` 以外的合法正价日计算混合周 OHLC；零量正价日仍参与。
周端点和交易日取权威完整周末，量额汇总全部源日，OI 取周末原行。全周严格无交易保留全零 W1，
由 Newow 跳过该有效观察。D1 原始事实不改；部分零价、缺价、缺日和重复继续失败或按既有质量合同中断。
旧 W1 月分区不能仅随 reader 升级解释为 v2，差异周须冻结 D1 revision 并受控重建相应 W1 月；
新 URI/content hash 是数据 revision，修复回执记录聚合版本、D1 preimage 和旧新 W1 hash。
对物理合约 D1 严格匹配 O/H/L=0、`close>0`、`volume>0` 且其余来源、身份和端点校验通过的行，
仅按已批准的 `PRICE_UNAVAILABLE` 质量事实记录并中断 Newow 计算，不生成 CanonicalBar；
其他非零成交、部分价格缺失、部分零价或无效 `close` 仍须失败。W1 不得借此缺价日聚合成功。
隔离候选的 Newow W1 质量读取可把已完成周内的 D1 合法 Bar 与 `PRICE_UNAVAILABLE` 事实逐端点证明为完整互斥集合：
有缺价的周只形成 `weekly-d1-quality-v1` 计算中断，不返回 W1 价格 Bar；普通 MDS W1 查询仍严格失败。
同周还有未解释缺日、重复或身份冲突时不得豁免。现有正常 W1 必须与同一 D1 来源聚合数值一致；

已登记的 D1 `NONPOSITIVE_CLOSE` 使 V2 周形成中断时，矛盾的旧 W1 Bar 可由现有
`scripts/pf_rs_weekly_quality_repair.py` 精确撤下。新增 v2 packet 接受哈希绑定的合约/周末清单与
固定 cutoff，重新证明 D1 完整端点、来源质量、旧 W1 行和分区前像；只变更 W1，不下载或写 D1。
锁内重算完整 packet，所有指针同事务发布；空月份只撤 Catalog 指针，旧 immutable 文件保留。
inspect 区分 old/candidate/mixed，恢复核对旧文件哈希、D1 前像和当前 candidate 身份；结果不明不重试。

苏冰 D1 候选合同新增显式 opt-in 的 source-quality union：正常 Bar、既有 `PRICE_UNAVAILABLE` 与版本化
`NONPOSITIVE_CLOSE` 必须精确覆盖 expected endpoints。全零行归入后者，不得称为 `NO_TRADE`。D1 实际主力的严格范围查询
校验完整物理月分区，只拒绝请求窗口内由 rank1 合约拥有的质量端点。普通物理合约严格读取和旧版 Newow reader
的质量政策保持；Newow D1 质量策略 v2 单独接入已验证 union，按新计算与输入版本切断计算；未知、缺失、重复、Session/Map/owner 或证据身份冲突继续
fail closed。生产发布须使用不可变文件、旧 pointer/hash compare、维护锁、原子 Catalog commit、严格读回和
可恢复旧 pointer；候选代码与 prepare-only plan 不证明生产写入已完成。
分区写入、正式数据恢复及 Runtime 切换分别受各自 Gate 约束。
不得用 `get_price` 的期货日/周 `close` 或 `settlement` 互相替代。

来源响应中的原始 `order_book_id`、端点唯一性和交易日归属在归一化前验证；同一响应的重复行不能由字典覆盖。分钟 provider 请求的日期窗口从 Calendar/Session 所属交易日得出，夜盘跨自然日、周末仍按所属交易日请求。维护计划冻结允许补缺或 refresh 的端点，只有该集合内的来源记录可进入发布。

## 2. Canonical 物理合同

```text
canonical/
  kind={continuous|contract}/
  symbol={product}/
  series={MAIN|actual-contract-code}/
  frequency={1m|5m|15m|30m|60m|1d|1w}/
  year=YYYY/
  month=MM/
  part.<sha256>.parquet
```

行字段为 `bar_end`、`trading_day`、`open`、`high`、`low`、`close`、`volume`、`turnover` 和
`open_interest`。价格和金额用 Decimal，量额聚合必须精确求和且不得继承进程 Decimal context；
RQData 入口的成交额（turnover/total_turnover/amount）唯一采用 `rqdata-turnover-truncate-18-v1`：
合法缺失 `None` 和数值 NaN 哨兵维持原 nullable `None` 语义；存在的值先拒绝负数、字符串 `"NaN"`
与 Infinity，再独立于进程 Decimal context 以 `ROUND_DOWN` 向零截断超出 18 位的小数；
已有不超过 18 位的值和 `None` 不变，整数位不变。1m/1d/1w 共用该规则，W1 先逐日规范化再精确求和。
OHLC、volume、open_interest 不截断；规范化后的成交额及其余字段仍必须可无损表示为 Canonical
`decimal128(38,18)`，否则发布前拒绝。源窗口、raw response、严格无交易日识别和已有不可变文件不变。
维护 evidence 冻结 code revision、policy version、raw response SHA 和有变化的原值→规范值，不新增 Catalog schema。
`bar_end` 是 UTC timestamp，identity 不在行内重复。

发布前必须完成 schema、主键单调唯一、OHLCV、交易日/session/frequency、coverage 和物理可读性
校验。新发布文件以实际 Parquet bytes 的全小写 SHA-256 命名为 `part.<sha256>.parquet`，不可变、
无覆盖，先完成文件与目录 durability，再在既有 DB 事务内 register/flush，并通过真实
`MarketDataService` strict-read 校验候选 Catalog URI。事务 commit 是该月新指针唯一可见点。
维护 strict-read 对计划中冻结的 expected 端点做精确读回；普通查询与分页独立按 Calendar/Session 证明请求窗口端点完整，缺口不能以缩短返回窗口掩盖。
每 DatasetKey 每月只有一个 active Catalog pointer，记录 `coverage_start`、`coverage_end`、
`row_count` 与精确 `file_uri`；不要求目录中只有一个物理文件，不新增 schema、version table、
history API、sidecar 或发布清单。

提交前失败必须保持旧 pointer 与旧文件不变。commit 异常必须报告 `COMMIT_OUTCOME_UNKNOWN` 并停止
本批次，不自动重试、删除候选文件或回滚可能已提交的指针；必须另开独立只读事务确认提交结果。
旧文件保留以支持已经取得旧 URI 的 reader；本阶段没有 GC。原子单位是单个 partition，
不是多月、多周期或 metadata 的全局 snapshot。

真实更新前必须完成所有 consumer 升级并停止旧 writer；新 URI 发布后，不得盲目回退到无法读取新 URI
的旧 Runtime。代码集成本身不证明生产迁移、真实更新、release 或 Runtime promotion 已发生。

`contract` partition 必须包含全部 rank1 required Bar，同时其中每一条 Bar 都必须在该 Contract 的 active
lifecycle、TradingCalendar 与 TradingSession 内。这个 superset 合同允许保留同物理合约、上市有效期内的真实
warm-up prefix，但不改变 `actual_dominant` 的 rank1 owner；`continuous` 继续使用 exact expected equality。

## 3. 八表 Catalog

```text
exchanges
instruments
contracts
trading_calendars
trading_sessions
main_contract_map
market_datasets
market_partitions
```

`main_contract_map` 以 `(symbol, trade_date)` 唯一保存 rank1 当前事实。`market_datasets` 以四字段
identity 唯一；`market_partitions` 以 `(dataset_id, year, month)` 唯一，保存 coverage、URI、row count
和创建时间。未来回测所需参数应由新的回测合同设计，不阻塞 K 线底座。

### 工作台读回

`/system#assets` 按品种分页读取 RQData 物理合约目录，并按日期读取 Calendar、Session 与 rank 1。Catalog 月分区显示价格覆盖、来源覆盖与质量指纹。进入 `/system#quality` 后，MarketDataService 读取同一物理合约交易月的 Canonical 文件，并逐日比较七周期端点。周线使用完整 ISO 周的交易日历。价格质量异常、证明缺失和窗口尚未完成显示为待核验。交易月份按 trading day 归属，夜盘端点可在上一自然日。

`/system#maintenance` 可读取本机已留档的 `data contract-warmup --apply` 和 `data contract-session-repair --apply` 原生 JSON 回执。回执保存在 `~/Library/Application Support/GuiyiQuant/market-foundation/manual-maintenance/<symbol>/<CONTRACT>/<sha256>.json`。文件名使用原始 JSON 字节的 SHA-256，文件由当前本机用户拥有，禁止组及其他用户写入。页面根据回执目标月关联查询，显示原计划与执行记录。合约补齐的提交计数属于整次尝试，分区发布身份以回执实际提供的指纹为准。没有已留档回执的历史查询显示待核验。

RQData 的 `1m` Session start 是该段首根 `bar_end` 标签，例如 `09:01/10:31/13:31/21:01`。
adapter 在唯一 metadata 边界将其减一分钟后写入 DB，因此 active `TradingSession.start_time` 是统一
`SessionWindow(start, end]` 的排他边界 `09:00/10:30/13:30/21:00`。Historical expected bars、四种日内
聚合与 Live 首根分钟共用该 DB authority；任何层不得再次补偿。分钟不对齐、无效区间、重叠或不可解释
跨午夜布局都 fail-closed。

## 4. 更新、刷新与自然续传

`UpdateRequest.mode` 默认 `full`，公开 update 继续全历史核查；内部 `daily` 模式不接受 `since`。
daily 要求已有 continuous `1m/1d` Catalog baseline，并以完整 Calendar、连续 rank1 映射及 Catalog
分区索引选择当月、缺月、精确首尾落后月；新主力补已证明的 mapped 日期及缺失 W1 所需的同合约完整
ISO 周 D1 context（限制在有效生命周期内），不自动执行 lifecycle warm-up。
若同一物理合约的 D1 Catalog 已有 `PriceUnavailableFact` 或 `NonpositiveCloseFact`，daily 对该 ISO 周
不规划 W1 价格目标及其 D1 伴随刷新；其他周的普通缺口仍按同源批次修复，质量事实原样保留。
缺 baseline、映射断裂或无法确定边界时要求显式历史维护，不执行广域 metadata bootstrap；受限当天/下一
交易日 metadata seam 保留。旧月内部损坏由 full update/audit 检出，daily 不以 row count 或首尾完好声明
全月物理完整。完整 ISO 周仍通过既有 D1/W1 同源批次补齐，必要时读取跨月的 D1 context。

daily 按品种、数据族、月份展开目标并使用既有校验与原子发布入口；Calendar/Session 校验使用 batch
查询。派生源仅在当前 family-month 内复用已验证的 1m，Catalog pointer 改变立即失效，离开批次即丢弃。
可选 `MaintenanceObserver` 只报告 planning/reading/provider/publishing/aggregation 的有界身份、
计数和耗时，不决定处理范围。completed 是各阶段成功操作累计数，provider 按 fetch_many 批次计，
publishing 只在单分区 Catalog commit 后计数；这些数字不是去重分区数。total 未知时字段缺席，不伪造百分比。
阶段可嵌套，`stage_durations` 不得相加推导本轮墙钟时间。observer 失败停止本轮，不能当作
单族 provider 故障继续。无 observer 的既有调用保持兼容，last-success/status 文件不是进度权威。

受审的单次日常恢复使用专用入口：

```text
guiyi data daily-recovery \
  --runtime-root ROOT \
  --runtime-commit COMMIT \
  --expected-status-sha256 STATUS_SHA256 \
  --through YYYY-MM-DD \
  [--apply --expected-plan-sha256 PLAN_SHA256]
```

它不接受 `--symbol/--universe/--since`，品种只取已验证 Runtime binding 的 operational 范围。固定构造
`since=None`、`mode=daily`、`sync_current_day_metadata=false`。默认 dry-run 不初始化 provider client，
不发 provider 请求，也不写 DB、Canonical、status、projection 或 Redis；返回 canonical target windows，
每个窗口除 dataset/year/month 和 expected/missing 起止及数量外，还携带完整排序 UTC ISO 时间戳序列的
`expected_bar_ends_sha256`、`missing_bar_ends_sha256`。两个内层 hash 与外层 target-windows hash 都使用紧凑、
键排序、UTF-8、`ensure_ascii=false` JSON；因此即使端点和数量相同，任一内部 expected/missing 时间戳漂移也会
改变 plan hash，同时每个公开 target 仍保持常数大小。apply 必须提供同一 lowercase plan hash，并在
maintenance lease 内重新核验 root/commit/status、依赖、Live heartbeat 与完整窗口 hash；漂移或锁冲突均
在 projection invalidation 和 provider/写入前阻断。校验 hash 的冻结目标对象
就是执行器消费的唯一计划，不能在失效 projection 后二次动态规划。RQData 配置只从已 pin 的目标 Runtime
`project.env` 解析，并在锁内两次 binding check 中核对已组装的 lazy adapter；通过后才可创建 provider client，
不得回退到执行 checkout 或 ambient provider 配置。随后只运行一次既有 daily manager 路径，不同步当天
metadata、不回退 full、不重试、不续跑、不通知。进度仅以共享事件字段写 stderr NDJSON；stdout 保留唯一
最终 JSON，任何已提交、失败、partial 或 commit-unknown 结果保持原义。

上述完整时间戳 identity 只属于 `daily-recovery` 的 CAS/result；普通 `data update` 与 `data refresh` 继续返回
原有 dataset/year/month/window-start/window-end/missing-count target schema，不附加 recovery identity 字段。

当天/下一交易日 metadata 的受审恢复使用独立三阶段入口；已有冻结源响应可用离线 `import`
代替新一次 `capture`：

```text
guiyi data current-day-metadata-recovery --phase capture --runtime-root ROOT --runtime-commit COMMIT --expected-status-sha256 STATUS_SHA256 --trading-day YYYY-MM-DD --apply
guiyi data current-day-metadata-recovery --phase import --runtime-root ROOT --runtime-commit COMMIT --expected-status-sha256 STATUS_SHA256 --trading-day YYYY-MM-DD --capture PATH --expected-capture-sha256 CAPTURE_SHA256
guiyi data current-day-metadata-recovery --phase plan --runtime-root ROOT --runtime-commit COMMIT --expected-status-sha256 STATUS_SHA256 --trading-day YYYY-MM-DD --snapshot PATH --expected-snapshot-sha256 SNAPSHOT_SHA256
guiyi data current-day-metadata-recovery --phase apply --runtime-root ROOT --runtime-commit COMMIT --expected-status-sha256 STATUS_SHA256 --trading-day YYYY-MM-DD --snapshot PATH --expected-snapshot-sha256 SNAPSHOT_SHA256 --expected-plan-sha256 PLAN_SHA256 --apply
```

三阶段只取已校验 Runtime operational universe。capture 的 `--apply` 是一次 provider source 意图，只调用
共享 current-day adapter 一次并输出严格 snapshot/hash；不写数据库或 Canonical。P60 的正常调用摘要为
64 个应用层调用（next-day probe 1、完整合约 inventory 1、bounded Calendar 1、dominant 60、batched
trading periods 1），不代表 provider 计费请求。`import` 只接受严格 schema、原始字节 SHA、日期/品种/预算
与调用序列一致的本地响应，使用同一 adapter 离线规范化，零 provider 请求。遇到
`CALENDAR_NIGHT_AUTHORITY_MISSING` 的 schema-v3 失败终态时，只有本入口的 import/plan/apply
可绑定该错误码；plan/apply 必须同时提供 `--capture PATH --expected-capture-sha256 CAPTURE_SHA256`，
并与 snapshot 内来源 SHA 相同；plan 前及 apply 维护锁内均重新解析源响应，要求生成的 snapshot
哈希与提交者提供的 snapshot 完全一致。其他恢复入口不扩大可接受状态。
plan 从冻结 snapshot 逐项列出 Calendar、当天/下一交易日
Session 与当天 rank1 Map 的 equal/insert diff，既有值变化即阻断；不构造 provider。apply 在 maintenance
lease 内重检 Runtime/status/heartbeat 与同一 diff，随后通过共享 validated writer 一次事务插入缺失事实；
不构造 provider，`provider_requests=0`。snapshot、plan 或 Runtime 漂移、future-not-ready、commit outcome
unknown 都停止，不 retry，不触碰窗口外 warm-up/Map/Session、Dataset/Partition、Redis、status、projection、
通知或调度。

`effective_start(symbol)=max(product_window_start(symbol), active_history_floor)`，其中
`active_history_floor=2023-01-01`。`update` 使用显式 `--through` 固定水位，先同步 metadata，后
优先完成基础 provider 日线 `1d` 与由其聚合的 `1w`，再按 active universe、Dataset、年月顺序续传基础
provider 分钟线 `1m`。每完成一个 1m dataset-month，立即生成四个日内派生月。

`product_window_starts.csv` 中的 `exchange_listing_start` 表示独立核实的挂牌日。跨挂牌日的严格
`actual_dominant` 周线区间保留原时间窗，以此日期约束 Session 的交易日身份，再按 Catalog 验证挂牌后的覆盖。

18:05 Runtime 先以只依赖 Calendar 的 `latest_metadata_day(operational products)` 判断当天是否为交易日。
该判断要求每个相关交易所存在当天精确的 `provider=rqdata` Calendar 行；缺行或非权威行返回
`TRADING_CALENDAR_MISSING`，以 `attempts=0` 终止并保留失败事实，不能回退到昨天后伪装成
`NON_TRADING_DAY`。相关交易所解析出的维护日期不一致时返回 `TRADING_CALENDAR_CONFLICT`，不能用
最早日期跳过仍开市的交易所。只有所有相关交易所的权威结果一致且当天明确为非交易日时才允许跳过。
交易日再由持 maintenance lock 的
`HistoricalDataManager.update` 同步 metadata 后规划 coverage；不得先用可能尚未同步的当天
TradingSession 判定 `NON_TRADING_DAY`。受限 metadata 同步准备运行名单中的品种：
Calendar 覆盖当天至 ISO 周日或下一交易日（取较晚者），TradingSession 精确替换当天与下一交易日，
MainContractMap 仍只发布当天 rank1。
共享 Calendar 的夜盘字段只用同交易所、同交易日的 Session 正证据；不得把某日夜盘扩散到整个
请求区间，也不得从请求品种子集仅有日盘推导交易所无夜盘。交易日 false 必须由原始
`all_instruments(type="Future")` 完整合约集合及逐日生命周期确定当日品种全集，并由该全集每个
品种的当日 Session 完整覆盖且均无夜盘；缺失生命周期或任一品种 Session 时为 UNKNOWN。
该全集在筛选请求品种之前取得。current-day source 的同一次 `get_trading_periods` 请求须包括
完整交易所有效品种集合各品种的在市物理合约 Session 证明；非 operational 品种只作为
Calendar 判定上下文，不进入正式 TradingSession/MainContractMap 写入集合。非交易日可直接确定 false。
UNKNOWN 仅可保留 trading-day 身份一致的已有 Calendar；缺键报 `CALENDAR_NIGHT_AUTHORITY_MISSING`。
盘后诊断的有界 `failure_context` 记录精确 `exchange_code`、`calendar_day` 与缺口类别
`UNIVERSE_UNPROVEN`、`SESSION_COVERAGE_INCOMPLETE` 或 `SOURCE_CLAIM_MISMATCH`，不记录源响应。
有证据的源事实与已有 Calendar 任一布尔字段冲突则整事务 `CALENDAR_SOURCE_CONFLICT`，不得自动
覆盖已更正的共享历史；实际纠正仍需绑定源证据、精确前像并确认属于交办目标。首次 bootstrap 或未来
交易日缺键不能靠猜测填充，必须补齐上述逐日权威证据后再同步。
当日 RQData 期货日线或分钟线品类未就绪时返回 `RQDATA_NOT_READY`；下一交易日 Session 尚未由
provider 发布时返回 `NEXT_TRADING_SESSION_NOT_READY`。这两种未就绪共享最多一次一小时后的重试；
格式、重复或身份异常仍 fail-closed。这样夜盘 phase resolver 在夜盘前取得下一交易日 Session
事实，同时不会提前发布未来主力映射，也不写 Dataset、Partition 或 Parquet。

after-market 是可写命令。其进程边界若在会话、组装、状态持久化或维护阶段收到未处理异常，公开错误载荷
必须使用 `readonly=false`，不得因最终结果未知而声称本轮只读；weekly-audit 仍保持 `readonly=true`。

既有月等于 expected bars 时跳过；合法子集只下载缺失 bars 并重写完整月；不可读、extra bar 或
identity 冲突时重建相交整月。明确的 RQData 额度异常映射为 `PROVIDER_QUOTA_EXHAUSTED`：本轮
立即停止 provider 调用，保留已发布月，不发布当前未完成月，并返回 `status=partial` 与
`stop_reason=provider_quota_exhausted`。下一次完全相同命令从首个缺失目标续传。

缺失完整 ISO 周的 `1w` 时，同一 maintenance 批次会把该周对应的 `1d` 作为 refresh context；
RQData adapter 先读取完整周日行情，并在调用内按 `(contract, trading_day)` 复用同一 source
snapshot 生成 1d/1w。发布前先验证整组完整性，再按涉及的 1d 月分区、1w 月分区顺序分别提交 active Catalog pointer；不提供整组 snapshot 原子性；
跨月周会刷新两侧日线月分区。`continuous` 日线仍按每日 rank1 拼接；最终 owner 合约用于
`actual_dominant 1w` 整周聚合时，非 rank1 日只作为该周内部 source context，不进入
`actual_dominant 1d` 的可读结果。physical contract 的完整 ISO 周可因此包含成为 rank1 之前的 D1 日期，
但仍以 Contract lifecycle 为硬边界，不构成完整 lifecycle warm-up。dry-run 会显式列出由缺失周线带动的日线 refresh 窗口。

`refresh --symbol --since --through --apply` 强制重建窗口相交月中的 continuous 与所涉 rank1
contract 的基础 provider `1m/1d` 和日线派生 `1w`，再由 1m 重建四个日内派生周期。它不接受 repair plan，
也不产生额外进度或证据文件。

`contract-warmup` 只维护一个已验证 identity 的 physical contract：请求窗口从 `listed_date` 到不晚于最近完整
交易日的 `requested_window.through`；计划的 `effective_window.through` 再按 `expired_date - 1 day` 截断，获取该
contract 的 `1m/1d` 基础事实。CLI schema v2 必须同时公开两个窗口，不使用含义不明的单一 `through`；两者也进入
plan hash identity。省略 `--frequency` 时维持七周期；显式 `1m` 或 `1d` 只规划/执行所选基础周期，显式 `1w`
只规划/执行同源 `1d + 1w`，显式 `5m`、`15m`、`30m` 或 `60m` 仍只规划/执行同 contract `1m` 基础与所选
日内派生。payload 与 plan hash 必须同时绑定所选频率、完整 frequency scope 及其依赖，即使没有 target
也不得跨 scope 复用 hash。其它显式 frequency 均 fail-closed。`1w` 只由同一交易所完整日行情聚合，四个日内派生周期只由同 contract `1m` 生成。dry-run
只读输出稳定 plan hash；apply 必须在 maintenance lock 内重算并匹配该 hash，且不会写 continuous、其它 contract、
MainContractMap、Redis Live、Rule、Scope、Event 或 notification。任一显式 scope 的 provider、发布或派生失败
必须立刻停止该 contract 的后续 target。显式 `1w` 把端点齐全但与 active D1 周聚合数值不一致的旧 W1
纳入修复目标，并绑定现有 D1/W1 分区 revision 到 plan hash。该 scope 先验证本合约全部 D1/W1 候选
和受影响旧周线，再一次提交目标 Catalog 指针；失败时保留旧 active 指针。默认七周期仅当目标
全部属于 D1/W1 时使用该边界；包含日内目标时仍按分区维护。
仅当同族同月存在待补 `1m` 目标时，才在开始派生前推迟到源发布后；
已经开始的派生/发布失败不得按缺源错误码推迟重试。额度耗尽返回 `partial`，不得报告 `passed`。分区失败可明确部分成功，不能自动重试。

同物理合约派生使用的 Session 窗口与 warm-up coverage 一致：按上市日、到期日前一日和 `through`
限制，日内数据另受 `RQDATA_INTRADAY_HISTORY_START` 限制，不套用 active history floor。
Calendar/Session 必须具备逐日权威事实，缺失即失败；`continuous` Session 查询仍保留既有维护起点。

warm-up 只读结果的 `scope_diagnostics` 保留整个 frequency scope 的逐分区有界原因及是否为计划目标，
包括不缺 endpoint 但含原始非正价格的 source companion。普通 source-quality 诊断本身不改变维护目标；
显式 `1w` 的数值冲突是独立修复目标，并进入 plan hash。

普通 W1 或显式 D1 总包可冻结版本化的“来源质量异常单元隔离”策略；旧 prepare/attempt 保持原停批语义，
且 W1/D1 的 policy、manifest、result、invocation 和 prior-isolation schema 不得跨 profile 复用。
仅精确分类的来源质量失败、严格整数零提交、所有实际已开始请求的响应及身份/hash 完整且结果明确时，
才允许隔离该合约并继续同批下一独立单元；不为补齐 journal 发起剩余来源请求，不跳掉整个批尾。
网络/额度、锁冲突、身份或计划漂移、提交未知、读回/清理失败、来源证据不完整仍停止整个总包且不重试。
隔离不是成功，最终必须以成功、隔离失败、已知停止失败、未尝试和未知五类闭合完整分母；
已知但不可隔离的失败保留具体单元和停止原因，不能误归为未尝试或 unknown。
新的准备仍以完整原生 audit 为缺口权威；历史已捕获异常只能凭显式绑定且重新验证的旧执行证据，
与当前原生单元/计划精确匹配后排除新下载。不能裁剪原始报告、冒充原生 REVIEW_REQUIRED、造价或重放旧批准。
W1 的 partial-source-exception 只用于周线既有合同；D1 发生任何部分提交后仍立即停批，不能导入或间接携带
W1 partial receipt，也不能把部分提交改写成零提交隔离。D1 apply 终态落盘后由独立只读进程在相同冻结
`as_of` 重做全部已处理单元的分类保持 replan（明确 unattempted 除外）和完整 operational D1 dependency
audit，并以同一冻结时间、默认窗口及 snapshot token 核对本次冻结范围内品种 Chart/Comparator 的 owner 与 replay
prefix；最终审计、比较器证据失败、超时或保存失败
不得抹去已知执行事实，但必须阻止输入可用结论和成功退出。最终结果分别表达盘点完整、普通恢复完成及
品种×consumer 输入可用性；public D1 matrix 仍保持 `UNOPENED`，不因数据验证自动开放产品能力。
按根因汇总的修复建议不等于异常已修好，任何后续真实操作仍需新的精确执行意图。

### 当日 Live 缺口恢复

Durable Live 前置清理检查中的 Redis 连接或超时读取失败返回
`LIVE_REDIS_UNAVAILABLE`，后续 poll 重新读取同一份原始身份与游标证明。
快照消失且存在未结输入、退役结果未知或已进入提交未知的保护继续保持；
不可通过网络恢复自动清除这类保护。运行 owner 保留固定清理、跨日及游标错误码，
未知文本仍脱敏。

`GUIYI_LIVE_RECOVERY_ENABLED` 默认关闭。配置为 `1` 时，Live 消费进程组合恢复 worker。
恢复按先盘后维护锁、再品种锁的顺序核对当前运行 owner。Live 退出时等待已开始的恢复结束。
启用前必须核实同一 Runtime root/version 下 Live 具备恢复水位及共享锁协议；单纯订阅任务不包含
补取数据或恢复 Redis 写入。关闭时不实例化恢复 adapter/worker；只读诊断不创建锁或调用 provider。

恢复只处理 operational 品种、当日冻结 rank1 subscription snapshot 对应物理合约。Calendar/Session
定义完整 completed 1m 前缀，保留正常 Live 的两秒确认延迟，夜盘请求使用交易日；通过既有 RQData
公开 `get_price` 1m adapter 补取。跨自然日夜盘按交易日读取冻结订阅、预算和恢复水位，保留各端点的实际时间。
重连后缺失的分钟由恢复 worker 从历史分钟补取。既有消费者仅以已验证的补取值预热，
由新的合格完成推送触发其后续决策。恢复产物不成为盘中新完成原件或 Canonical。

Live 自动恢复从米筐返回的合法已完成端点中只补当前
Redis 缺失的 1m。已有实时端点保留原值，米筐在重叠端点的值不参与聚合。米筐尚未给出部分分钟时，
可以先补已验证的端点，剩余端点继续显式报缺。派生周期只用合并后的完整 1m 桶生成，已存在却与该桶
不一致的派生事实仍报冲突。恢复产物在 Redis 带本策略身份。固定捕获和事故入口继续核验冻结的完整
输入及其重叠事实。若缓存缺失而对应完成流仍有原件，补齐以 `LIVE_RECOVERY_ORIGINAL_EXISTS` 停止，
保留原件供恢复缓存时核验。所有入口均核验物理合约、交易日、端点、唯一性及 OHLCV。恢复数据仅进入当日
Live observation，Canonical 仍由盘后归档链负责。

一个后台 worker 合并待检查品种，调度间隔至少 60 秒；每品种每 Session 最多三次 provider 尝试，计数
存入当日 Redis，重启不重置。初始化及查询阶段的权限/额度失败停止当日后续 provider 请求。已有完整
1m 但派生周期缺失时，直接用原 1m 重建完整桶，不下载、不消耗 provider 次数。
Live worker 可在权威 Session 收盘后四分钟内检查尾段覆盖，仍使用已登记交易日与该 Session 的原有预算。
夜盘收盘后的自然日标签只用于阶段展示，补齐继续绑定原交易日、冻结订阅和现有清理锁。

缺失 1m 的请求在领取 provider 尝试预算前，必须用带时区的当前时钟证明
`0 <= now - cutoff <= 60 秒`。排队过期、未来或无时区的时钟以 `LIVE_RECOVERY_CLOCK_INVALID`
失败关闭，不领取预算、不初始化或调用 provider、不修改 Bar/水位；下一轮仍由前台按正常调度重新
采集 Session 与冻结订阅 authority。后台不得刷新 cutoff 或增加尝试次数。已在有效时间内开始的真实查询
仍计入一次尝试；查询或等待锁期间过期时，最终提交继续拒绝，不能撤销预算来形成隐藏重试。
纯 `NO_GAP` 保持只读幂等；有效源 1m 重建派生桶仍须通过提交时效检查。

缺失 1m、完整的 5m/15m/30m/60m 桶及单调恢复水位通过一次 Lua CAS 提交；提交前核对冻结订阅、原
series 与 recovery revision。已有相同内容幂等跳过，冲突拒绝，正常 completed 写入同样不得覆盖冲突。
正常 Live 按品种持有同一进程间锁，完整完成 1m 写入、ready heartbeat、发布及各派生桶写入/发布，
不同时持有多个品种锁。锁忙时保留该品种 pending，其他品种继续；下一正常 poll 再尝试，不把锁忙当作
Redis 故障。恢复仅在本轮正常 ingest/flush 收尾后调度，已有 completed pending 的品种暂不交给恢复。
纯 BREAK、provider cooldown 和订阅失败不因此新增恢复调度。
锁获取的非 busy 异常、临界区与锁释放异常，以及恢复 authority/worker 调度异常沿用
`LIVE_REDIS_UNAVAILABLE` 不可用边界，不退出前台轮询，也不因此丢弃健康 provider 或安排 provider 重连。
只有锁获取阶段的 busy 可以暂缓该品种；释放失败保留已写入/发布和 finalized 事实，不回滚或重放。

恢复初始快照也在同品种锁内读取，避免把正常派生中间态误判缺口。查询返回后在提交锁内重新读取完整
快照：冻结订阅、恢复 revision/水位以及旧 raw payload 不得被改写或删除。自动补齐以临界区重读的
已有端点为准，查询途中正常追加的端点也不再补齐。Lua 严格核对这次重读的完整前像，身份漂移或提交前
再次漂移均拒绝。
所有周期实际缺口均已消失时返回 `NO_GAP`，不创建或推进水位；真实派生缺口仍允许无 provider 修复。
重新核验和聚合后仍检查原 cutoff 的 60 秒提交边界，不刷新 cutoff、不撤销已发生的 provider 尝试。

分钟恢复复用正常前向观察的 30 秒确认窗口。请求截止时仍在窗口内的缺失分钟保留给正常 Live，较早缺口仍可恢复。
开始请求前及写入新 1m 缓存前，核对同一交易日源流游标到尾部之间的记录。目标端点已有待消费的原生分钟时，
由 Live 正常完成该记录。原生记录在最终写入窗口内到达，或注册日、游标、源流尾部变化时，原子提交拒绝，交由下一轮处理。
恢复不发布历史 Bar 消息。已标记补齐的 1m 如果后来收到原生推送分钟，保留 Feed 原始记录，正常推进
消费游标，同时保留补齐缓存及其派生事实，不补发完成观察或前向通知。有数值差异时记录合约和端点供核对。
已打开的行情图表在读到同一合约和交易日的恢复代次变化后重读展示快照，使早于最新 K 线的补点也能显示。
提交结果未知时停止恢复 worker。数据查询在锁外，最终 CAS 和提交时钟在同品种进程间锁内。原始窗口读取、
Event commit 与 one-shot send 持有同一锁，因此水位不能穿过 Event/send。锁由 OS 持有，无超时租约；
进程退出自动释放。锁文件限于 Runtime `.run/live-recovery-guards/{symbol}.lock`，按品种有界复用，不在
运行中删除。锁或身份不可证明时不继续提交。
退出已获得的锁时先显式解锁，再在 finally 中关闭一次文件描述符；解锁失败也必须执行关闭。
close 报错不能证明描述符仍然打开，不盲目重关可能被复用的 fd。显式解锁避免单独 close 失败遗留持锁；
描述符是否已关闭仍可能不确定，不把解锁成功表述为描述符清理成功。

诊断复用 MarketReadService、MDS lifecycle/session coverage 与已有物理分页入口：历史使用 Catalog
MainContractMap，盘中使用既有冻结 rank1 Live snapshot；当日 MainContractMap 尚未由盘后发布不构成
新的隐藏 Gate。分别报告历史 15m、当日 1m/15m 缺口；不可读历史保持未知，不能假装缺失数为零。

HTDY 5m/15m/60m 计算窗口还须在进入 kernel 前，以 Calendar、逐日 Session 和逐 Bar owner 对最后
32 根做精确端点证明。午休、周末、夜盘归属和短尾桶不是连续时钟缺口；缺失、重复、额外、错误交易日或
owner 则公开失败，不缩窗、不补值、不回退 continuous。历史 owner 来自 MainContractMap；当日 owner 可来自
同一次窗口读取的冻结 Live snapshot。该检查不改变 SuBing 只回放当前物理合约完整 lifecycle 的独立合同。
共享预警窗口读取 Live 时使用带合约身份的 `LiveBarObservation`：逐根证明 payload contract 与冻结订阅
相等、trading_day 正确且端点不重复，并限定至事件 cutoff。不得先丢弃 payload 合约再用 snapshot 补写
owner；相同端点的 Canonical/Live 只有事实和合约均一致时才可去重，Live provenance 异常公开为
`MARKET_READ_LIVE_UNAVAILABLE`，不进入 Kernel、Event 或发送。

### 日线候选与盘后消费核验

Newow 默认日线由独立只读解析取得最近完整收盘快照，并显式区分目标交易日与实际可用交易日。
18:05 盘后任务继续负责运行名单的增量与当日映射发布；
`canonical_updated` 和盘后任务 passed 只说明各自原有阶段，不直接证明牛哇三策略全部可读。
若当日映射尚未发布，Newow 仅允许验证并显示前一完成日，标记当日待更新；
其他输入质量或身份冲突继续失败关闭。此机制不引入盘中 RQData 抓取或额外重试。
盘后主任务终态写入并释放维护锁后，以新只读事务分别验证当前 operational 品种的 D1 和
Newow 能力合同开放品种的 W1。两个范围都覆盖三策略主图、参考与 5 个已开放辅助面板。D1 按每品种目标日
Session 截止，W1 按已发布完整周截止。健康路径复用同一行情窗口，先验证消费者；只有阻断失败
品种才调用 `ContractWarmupPlanner` 生成只读差量提案，不在消费者阶段执行下载或写入。D1/W1
各使用 600 秒、总计 1200 秒的非抢占协作预算，在产品、分组与报告调用边界检查；底层只读事务仍以数据库
statement timeout 兜底，因此不得把 1200 秒表述为可中断单次调用的严格墙钟上限。该预算来自
2026-09-19 完整 60×3 与 41×3 只读实测，
最终用时 1103.196 秒且两个范围均未耗尽。

审计在维护锁外运行，开始与提交时仅非等待短暂核锁，并比较所依赖的 Catalog、rank1、
Calendar/Session 与不可变 Parquet 分区指针摘要；W1 摘要同时绑定 D1 与 W1 输入。
`consumer_checks.newow_d1` 与 `consumer_checks.newow_w1` 分别记录验收数、失败项、未检品种、
逐品种截止、输入摘要、只读预热提案与运行 commit。`READY` 之外的 `WARMING`、
`NOT_APPLICABLE`、`UNAVAILABLE`、`DATA_INTERRUPTED` 保持显式合法状态；未知、预算耗尽、
未检或 `input_changed` 不构成验收通过。
消费者读取可在单次只读快照内复用同品种 Session 窗口及精确物理合约 replay；缓存不得跨事务、
跨品种或进入维护 writer，必须绑定周期、质量分类、窗口与截止时点，失败不得缓存。生命周期、
Calendar/provider 与完整周校验仍按原合同执行，不扩大 600/1200 秒预算。健康读回的旧检查结果
仍绑定其 `input_revision`；未重算当前摘要时标记 `freshness=unverified`，不能把历史失败当作当前失败，
也不能把历史成功当作当前通过。
可选 `diagnostics` 记录 cutoff 解析、输入摘要、消费查询、预热提案和 scope 总耗时，分组预算与跳过状态，
以及最多 8 条最慢消费调用的品种、策略、section、耗时和完成/错误/预算取消状态；仅保留白名单身份与有限数值，
不输出异常正文、SQL、路径或凭据。子报告未检品种按 scope 顺序去重合并；未检不自动等同预算耗尽。
旧状态缺少诊断表示耗时未取证；这些诊断不扩大既有预算，不启动额外检查或重跑自然任务。
消费验收超时或异常只记 `not_verified`/`incomplete`，不得改写主任务终态、触发新的下载、
生产重试或发送额外通知。未执行或旧 Runtime 没有该字段表示未验证。

### 盘后 Runtime 状态合同

新自然运行在清理 Redis 前将 `live_evidence` 写入既有状态：绑定交易日、run、attempt、精确品种范围
摘要、Live subscription 与正式 rank1 摘要及运行 commit；清理后再次读取当日 namespace，记录剩余
Bar key 和 subscription 是否存在，残留或读回失败保持失败关闭。旧运行没有这些字段仍表示证据缺失，
不得补造。新 Historical 发布在不可变 Parquet metadata 记录实际输入来源与输入摘要，终态
`historical_publications` 绑定本次分区身份与文件内容 hash，可经 Catalog 指针独立读回；这是本次发布
来源证据，不追溯证明旧资产来源，也不把与 Live 相同的价格值视为来源证明。无来源 metadata 的旧资产
继续标为未验证，不为添加标签重写旧数据。
发布摘要最多 8192 次且紧凑序列化不超过 4 MiB；整个状态写入和所有状态 reader 共用 16 MiB
边界，跨版本历史封装共用 32 MiB 边界；配置、heartbeat 和独立恢复状态仍保持其原有较小边界。
维护锁内冻结实际 update 计划，W1 伴随 D1 发布计入预估；保留既有当天 metadata 前置同步；在行情 Bar provider 访问和 Canonical 发布前校验发布
数量及包括上轮结果、本轮进度、消费者检查的完整状态预算，超限明确失败，不截断或遗漏发布证据。
已确认提交的证据随进度持久化，失败终态保留已确认前缀；显式 interrupted closeout 仅继承
已白名单校验的原 run 发布及 Live 证据，不将 closeout 现场检查冒充原 run cleanup。进度不是恢复
checkpoint，不允许据此重复下载或发布。文件和替换目录均 fsync；超限或持久化失败停止后续清理，不写出无法读回的状态。
通知投递失败只保留独立诊断，不改写每日增量 status、成功交易日或触发数据重跑；通知诊断自身
持久化失败也不得覆盖已经确认的增量结果。

`.run/after-market-status.json` 写 schema v3；读取兼容旧 schema v1/v2。schema v3 在受监督自然盘后运行开始、任何
coverage/RQData/update 尝试之前写入 `current_run`，白名单化保留 `attempt/stage/updated_at/stage_started_at/elapsed_seconds`、
`current_symbol/current_partition/counters/stage_durations/retry_at`。阶段转换立即写，普通进度最多每 5 秒写一次；
中途崩溃保留 `current_run`，进度不续传也不是 checkpoint。建立新 run 前，writer 先有界读取旧摘要，
再安全地将同一自有普通文件 truncate/fsync 持久失效，然后原子发布初始 v3。初始、中间或终态权威写失败都以
`AFTER_MARKET_PROGRESS_UNAVAILABLE` 停止；已成功失效后不得重新暴露旧 passed。若连同文件失效都无法产生任何持久变化，
启动在新 run 建立前被拒绝；纯文件 reader 物理上无法观测这次未留下任何字节变化的尝试。`last_run.failure_notification`
只允许 `{attempted_at,state=provider_accepted|failed,error_type}` 公开字段，不保存 provider reference。

Runtime health 顶层 `status` 表达基础服务运行：行情链的 `db`、`redis`、`live_market` 与
`after_market` 保持既有严格语义；已启用的 Reference owner 的身份、心跳、处理循环和
后台线程故障也参与。策略输入、Rule、coverage、Reference路线阻断和通知历史仍公开在原组件中，
不因策略未就绪而把可运行的基础服务报为故障；可选 weekly audit 不参与。
只有 typed `evaluation_warming_up` 能证明有效样本尚不足，按 `warming_up` 等待积累；笼统数据不可用、
未识别失败和 prior unresolved 不改写成正常等待。顶层 `ok` 不表示各策略可计算、通知送达或
Runtime promotion/交易准入，预热与执行继续核验原 component/input/proof Gate。
Live 已启用、心跳新鲜且 available=true，所有 operational 品种
明确为 CLOSED（计数完整且无其他 phase）时，cleanup 或休市重启后的 `coverage=unverified`
不再使 Live operational health 降级。混合开市/休市时，仅在 `phase_by_product` 的品种集合、phase 与
汇总计数完整一致时，逐品种豁免明确 CLOSED 的未验证 coverage；开市品种仍须保持正常 coverage。
原 coverage 和缺失证据始终保留，不表示历史连续性已通过。
已知 lagging、开市或未知 phase 的未验证 coverage、心跳缺失/过期/未来、连接不可用继续降级。
盘后增量的失败、缺跑、卡住、状态不可读及以下时序规则保持不变；不得以提醒失败掩盖行情失败，
也不得通过清除历史错误、重跑盘后或补发通知改变健康展示。

只读 Runtime health 从 `operational_products.txt` 对应的 `Instrument.exchange_code` 与权威
`TradingCalendar` 唯一解析 expected trading day：上海时间 18:20 前只考虑先前交易日，18:20
起当日可成为 expected day；交易所结果不唯一、产品/日历事实不完整或 chronology 无效时均
fail-closed。从未产生过状态时，只有当日为交易日且上海时间已到 18:20、当日已 due 才是
`degraded/missed`；周末/节假日和首次应执行时点前仍是 `pending`。已有状态时，最后成功日落后于
expected day 才是 `degraded/missed`。合法 `current_run` 也只是已持久的未验证摘要，不能证明 writer 存活或后续写会成功；
`updated_at` age 不超过 2h 为 `degraded/running`，超过 2h 为 `degraded/stuck`。无效、损坏或不可读状态一律 fail-closed 为 degraded。
与 expected day 匹配的终态失败保持 `failed/failed`，不能由旧成功日覆盖。

跨版本 health 的历史接续使用独立 `.run/after-market-history.json`，保留来源 commit、原状态字节
SHA、规范化状态摘要及保留时间；它不是新版本的自然任务，也不参与 promotion 的通过条件。
Market 安装在原 preflight 通过后、服务 mutation 前从精确 supervised authority 保留终态证据；
当前无状态时可继续转递上次已验证的历史证据。同 root 重装不搬运，首次安装没有历史证据仍为 pending。
历史文件创建一次、原子发布，冲突或损坏失败关闭；显式 archived 导入必须绑定 source commit 和字节 SHA。
健康读取验证品种集合与顺序、日期和时间、摘要 hash、自有普通文件；只有历史成功覆盖 expected day、
且当前没有失败、last_failure、running/stuck/interrupted 或状态异常时，才允许 `ok/retained`。
新版本的 `last_run/current_run` 原样保留，API 独立公开 `retained_success`；历史失败独立公开
`retained_failure` 并降级。新版本自己的合法成功替代历史接续，过期历史不能补足更新后的 expected day。
自然状态和历史证据缺失不能推导 RUNTIME_READY；消费者 incomplete/budget_exhausted 继续公开，
不能把历史成功或 health=ok 当作消费者完整通过。

盘后更新的结果与失败原因从 Runtime health、运行状态和日志读取。

历史 metadata 的 full update/refresh 按品种只替换来源声明的 `[main_contract_starts[p], through]` Session。
下界必须来自 adapter 实际请求且不早于 caller floor，不从响应最早日期推断；窗口自然日 Calendar 须连续，
以其中权威交易日证明 Map 恰好逐日一行、Session 的日期集合完整且时段合法。Calendar 可保留既有窗口外
上下文，Session 不能越过声明窗口。窗口前 warm-up 和窗口后明确按日事实保留。
空、稀疏、错身份、重复或非法时段，以及既有 open-ended、跨任一边界或未来非按日模板，均以
`HISTORICAL_SESSION_REPLACEMENT_UNPROVEN` 整事务失败；不得拆分模板或删除窗口外事实。
这不改变受限当天/下一交易日同步的独立写入范围，也不证明既有历史已完整。

### 中断盘后运行的显式收尾

`data.close-interrupted-after-market` 默认只读；必须绑定现役 Runtime root、40 位 commit 和原状态字节 SHA-256。
它要求五服务 installed/loaded 身份一致、现役 checkout 为干净 detached annotated release，Live 声明
共享恢复保护开启、盘后进程明确 idle。允许同日或先前自然日的合法 `current_run`；开始时间不得晚于核验时刻，
scheduled_date 必须匹配原开始日期。不停止进程、不创建缺失锁。
数据依赖只能由目标 Runtime 的固定外部 `project.env` 与目标 universe 文件显式构造，不能使用执行 CLI 的开发配置。
配置的变量名只接受精确白名单且不执行 shell；参与收尾依赖的值只接受字面赋值与先前 dependency source
赋值展开。文件须自有 0600、父目录自有 0700。
现场历史配置中仓库已明确识别且当前无 active consumer 的退役变量名可以存在，但必须命中精确的 inert
键白名单。另外，已有活跃进程仍可消费、但本收尾命令不消费的已列举配置键也可以存在。这两类键都必须在收尾依赖组合前
剔除，其右侧内容视为 opaque，不解析、不执行、不保存；只有精确列举的 dependency source 键可参与
PostgreSQL、Redis、Canonical 和恢复开关的变量展开，
退役键或收尾忽略键的值不得直接或间接进入这些依赖。任何未识别键仍 fail-closed，不能用前缀或通配规则扩大任何集合。
installed/loaded 启动参数必须指向相同受审 launcher；环境白名单拒绝 HOME 改址、shell startup、数据源与 libpq 覆盖。
loaded 变量仅从直接的 environment、inherited environment、default environment 块读取；
event triggers/descriptor 的 `=>` 不是环境赋值。重复块/键、畸形或嵌套环境块均拒绝。
执行进程中的 PG* 覆盖亦拒绝。配置、launcher、五服务 plist 和 universe 的 inode/content/mtime/ctime 必须保持不变，
且全部源必须早于原运行。`project.env`、exact-tag launcher、universe 与目标根目录元数据还必须早于
最早当前消费者进程；分阶段安装可重写共享 launcher 副本与各服务 plist，但只有在共享 launcher
字节与 exact-tag 源完全一致，且 installed plist 的参数、工作目录和所有显式环境项均与 loaded job 一致时才合格。
连接 URL、Redis 连接参数、Canonical root 和 coverage 配置须匹配。
目标 `.env` 必须不存在（含悬空链接），目标根目录也纳入早于进程的元数据检查，防止事后删除第二配置来源掩盖覆盖。
这些检查及 fresh Live identity 在读取历史数据前和状态替换前重验；来源无法证明时停止，不回退到 `.env`。
先非阻塞获取该 Runtime 的既有 after-market OS guard，再取得 Catalog maintenance lease；在新的
repeatable-read/read-only 事务中，通过 Catalog inventory 和既有 Canonical reader 检查 operational 全部已提交指针，
包括预期窗口外的文件，并复用 audit 检查中断日 metadata、rank1 和目标窗口。只允许确认为有效子集的
`EXPECTED_PARTITION_MISSING` 留作待维护；额外端点、其他 finding、未知异常均阻断。待维护计数不证明缺失由这次中断造成。
原交易日 Live snapshot 完整合法且与 rank1 一致时记录 `verified_match`；成功读取明确为 None 时可仅作行政收尾，
记录 `not_verified_missing` 与对账未核验，不推断从未生成或 TTL 过期。空/部分集合、额外产品、错合约、
不匹配、格式错误或读取异常仍阻断，不得降为 missing，也不使用其他日快照代替。
审计时与替换前分别读取原日 snapshot，分类或内容变化即阻断，不自动重试。after-market guard 不冻结
普通 Live 初始化，证据只描述记录的核验时点；不能宣称整个审计窗口 snapshot 恒定。

显式 `--apply` 在同一锁窗口重新校验身份与原状态字节，使用 pinned directory FD 原子替换并 fsync。
唯一写入是原盘后状态文件：新收尾写 schema v5、`last_run.status=interrupted`、`error_code=AFTER_MARKET_INTERRUPTED`，
清除 `current_run`，保留原开始时间与最后成功日；旧 schema v2 未记录的 attempts 保持 null，v3 保留已记录次数。
不发送通知、不发布 canonical_updated、不清理 Live，不调用 provider 或写行情/DB/Redis；不自动重试。
替换前失败保留原状态；替换或其后 fsync 的结果不确定返回 `AFTER_MARKET_CLOSEOUT_OUTCOME_UNKNOWN`、
`status_written=null` 和锁内只读 readback 分类，不能假称未写入或直接重试。

reader 兼容 v1-v5；v4 的既有中断语义保持不变，v5 额外持久记录原日 snapshot 分类、核验时点与
reconciliation 是否经过验证；这些字段统一位于 `last_interruption`，包括 `trading_day`、`started_at`、
`closed_at`、`snapshot_checked_at`、`snapshot_classification` 和 `reconciliation_verified`。
公开 API/health/Web 保留缺失证据，不能仅在内部 JSON 或 CLI 展示。
新自然运行承接该中断摘要时保留其版本及缺证信息，不继承为业务成功；正常终态仍按自然运行合同写入。
Runtime health 保持 `degraded/interrupted`，Web 显示收尾及未核验的 Live 对账。自然 reconciliation 和
promotion 的通过条件不改变，interrupted 不能成为 after_market_complete。旧 reader 不认识新版本时降级，
不能当健康；本入口不授权部署。它确认当前已提交视图，不能还原旧 writer
每次 commit 的执行轨迹，不是 checkpoint，也不替代每日完成或每周历史审计。

### 每周 operational 全历史只读审计

`data.weekly-audit` 固定使用 `operational_products.txt` 的 `operational_full_history` scope，不借用可变的 active 研究范围。
它复用 `HistoricalDataManager.audit`、八表 Catalog/metadata、Canonical reader 与既有 maintenance lock：先非阻塞取得
状态路径专属写入锁，再原子写 running、非阻塞获取 maintenance lock，获锁后才打开 fresh read-only transaction。
写入锁使用状态文件旁固定的 `.lock` 文件，保持 inode，不删除或替换；一直持有到进度/终态写入和 maintenance lease
释放完成。竞争者未取得写入权时只向调用方返回 `skipped_busy`，不改写持有者的状态、不获取 maintenance lock。
独占的新尝试若遇到 maintenance lock 忙，持久化本次 `skipped_busy`；取锁异常则持久化脱敏的 `failed`，不沿用旧成功。
写入锁无法安全建立时拒绝启动，不无锁改写状态或声称本次状态已持久化。中断仍保留未完成 running，进程退出释放锁。
计划入口只在周六 09:00–23:00 的有限 launchd 触发窗口内工作，并在状态写入锁内以本周六 09:00
作为 `scheduled_for` 身份去重。整周只有首次触发可建立尝试；`running/passed/findings/failed/skipped_busy`
均终止本周后续触发，后续只返回无副作用的 `already_attempted`。手工入口保留 `trigger=manual`，计划入口记录
`trigger=scheduled`。不等待、抢占或对已建立的尝试重试；审计不调用 provider/
metadata writer/Redis，`provider_requests=0`、`data_writes=0`，只报告 finding，不修复、不通知。

`.run/weekly-audit-status.json` 是单份原子替换的、最近取得写入权并建立运行的审计状态，不是所有调用的尝试日志、checkpoint 或 active data selector。
它绑定 exact Runtime root/40 位 commit、operational 顺序、scope 和 `through`；运行超过 2h 映射 `stuck`，终态超过 8 天映射
`stale`，身份、计数、时序或只读计数不符合合同则映射 `invalid`。独立 `weekly-audit-enabled` marker 缺失时为
`disabled`；已启用但本周时点未到且无本周尝试为 `not_run`；已过本周时点仍无本周尝试为 `missed`。
同周切换版本后，当前状态文件缺失时校验 `weekly-audit-history.json` 的目标身份、原件摘要、范围与本周终态。
有效记录阻止本周重复调度。当前版本仍为 `not_run`，旧版结果单列于 `predecessor`，未通过时保留异常提示。
交接记录校验失败显示 `invalid`，不据此重试。上周记录不能抵扣本周任务。
`missed` 只诊断漏跑，不授权补数、重跑或通知。`passed` 必须有已审计 cutoff、全部品种完成且 finding 为零。
Runtime health 先独立计算现有服务 overall，再附加可选 `components.weekly_audit`摘要；旧状态缺字段不得推导历史健康，
历史 finding 也不改写当前数据新鲜度或 Runtime overall。

## 5. 唯一查询入口

```text
series_kind = continuous | actual_dominant | contract
symbol
contract       # 只有 contract 必填
frequency
start
end
```

Historical reader 只打开 Catalog 精确引用的 URI。对于 hash 文件名，必须校验实际 bytes SHA-256，
并从同一份 bytes 解析 Parquet，避免 hash 与 parse 间文件变化；不 glob、自选最新文件或回退固定路径。
旧 `part.parquet` 仅在 Catalog 明确引用时兼容读取，仍执行既有 strict validation。

`continuous` 读取 Canonical `SYMBOL.MAIN`（`1m` 由 RQData `{SYMBOL}88` 构建，`1d/1w` 由 rank1
真实合约的交易所日行情构建）；`contract` 读取指定真实合约；`actual_dominant` 由 rank1
映射拼接，`1w` 按完整 ISO 周最后交易日的 rank1 合约取整周真实合约 bar。映射、日历、分区或
coverage 缺失时 fail-closed。`actual_dominant` 按与 `(start, end]` 相交的历史 Session 选择映射日；
夜盘 bar 的身份始终是其 `trading_day`，而不是发生时刻所在的前一自然日。响应只返回请求、bars、
coverage 和 resolved contract segments。

响应中的 `resolved contract segments` 只描述该周期实际返回 Bar 的 owner 子集，不是全窗口
MainContractMap 的替代物。跨周期研究使用 `MarketDataService.actual_dominant_segments(symbol, since,
through)` 读取与窗口相交、按 MainContractMap 已知完整边界展开的全局 rank1 分段，再逐 Bar 验证响应
owner 与全局 owner 的 contract 一致。短主力段可能有 D1/60m Bar 而没有完整 W1 Bar，因此各周期 owner
子集无需相等；不得使用 D1、周期并集或任一观察结果反推全局主力分段。完整分段边界只用于 lineage、
segment identity 与换月状态隔离，不得根据未来 `end_trading_day` 提前产生信号。

按 `since/through` 交易日表达窗口的研究消费者使用
`ActualDominantTradingDayQuery` 或 `ContractTradingDayQuery`；`MarketDataService` 先要求目标自然日期区间内
每一天都有权威 TradingCalendar 行，再从其中的 `is_trading_day=True` 行解析首末 TradingSession，最后进入
同一 `SeriesQuery`。显式 `is_trading_day=False` 的周末或节假日是完整日历事实并正常跳过；首界、中间或尾界
任一 Calendar 行缺失均以 `TRADING_CALENDAR_MISSING` fail-closed，Session 缺失同样不得缩短窗口。

`ContractTradingDayQuery` 还必须由 Catalog 中同时存在的 `listed_date` 与 `expired_date` 证明物理合约有效期，
唯一 active 区间为 `[listed_date, expired_date)`。请求先收窄到该区间；任一 metadata 缺失返回
`CONTRACT_METADATA_MISSING`，active 区间非法或与请求不相交返回 `CONTRACT_ACTIVE_WINDOW_MISSING`。消费者
不得用自然日加减或固定夜盘时刻猜测查询边界，也不得因此要求窗口外下一交易日的 MainContractMap。

## 6. CLI 与外部操作

`au-calendar-correction` 是单键来源冲突的显式例外，不是通用 Calendar 编辑器，也不改变下面
`metadata-repair` 的 insert-only 语义。它只接受先前获准取得的 AU2304／2022-03-16 交易时段响应，
以代码冻结的源内容 SHA-256 和 CLI 显式文件 SHA-256 双重绑定；本地输入限当前用户普通文件、
64 KiB，不接受链接、重复 JSON 键或读取期间变化。复用既有 Session 规范化，绝不查询 provider。
唯一目标是 `trading_calendars(id=46796, exchange_code=SHFE, trade_date=2022-03-16)` 的
`has_night_session: false → true`。旧 Calendar 全字段必须匹配已核实的前像，AU2304 生命周期、
AU/SHFE 身份、活动状态和时区须有效，且该日期仍无 SHFE Session；不插入 Session 或其他元数据。

默认 dry-run 使用 fresh read-only 事务、60 秒预算、finally rollback，plan hash 绑定输入证据、
数据库身份及相关 Calendar/Contract/Instrument/Exchange 完整前像。`--apply` 还须精确 plan hash 和
新的单次真实写入意图；在新事务中以 5 秒 lock timeout 锁定上述五张 metadata 表、重新规划比对，
只修改这一字段，flush/核对后一次 commit。短事务会暂时阻塞这五表的其他 writer，不阻塞普通读取；
必须在执行计划中向 owner 明示共享 SHFE 历史 Calendar 消费者影响，不把它表述成 AU 私有数据。

提交前失败 rollback；进入 commit 后任意异常一律 `COMMIT_OUTCOME_UNKNOWN`，不重试或自动逆向
恢复。commit 返回后使用独立只读事务核对前像仅该字段改变；读回失败为
`COMMITTED_READBACK_UNVERIFIED`，不能报成功。已更正旧值使旧计划失效，不提供自动 NOOP 或撤销。
如需纠正错误执行，须另行只读核对；安全且仍属交办目标的前向处置可继续，不能把已证实错误的 false 自动写回。
该入口无 RQData、Canonical、MainContractMap、Runtime、Scope、通知写入；完成单键更正不意味着
其他历史日期、Session 或 Newow 历史行情已修复。

`metadata-repair` 是独立的 missing-key 三阶段入口：默认 plan 只读 Catalog；fetch 和 apply 分别要求
显式 phase、对应内容 hash 与单次外部执行意图。范围只来自最多 64 个明确的 active
`symbol/contract/through` 目标，Contract、Instrument、Exchange 和生命周期必须已有权威事实；
未知身份保持 `IDENTITY_UNKNOWN`。Calendar 上下文沿用上市月起点前一个自然月到 effective through 后
七天，按 exchange/date 去重；Session 只规划已被 Calendar 确认为交易日且整个日期无既有行的
product/date。任何已有 Session 日期都保留并单列 `existing_session_dates_preserved`，不把部分日
拼补或宣称其完整；冲突身份、非权威行和重叠 template 显式阻断。

plan hash 绑定 source targets、生命周期、相关既有事实、缺键、classification 来源和固定 provider 参数；
自然日期键数、Session 日期数、尚未知的 Session 行数与精确请求次数分开公开。未知 Calendar 只允许对
连续缺键组做 `get_trading_dates` 分类，不猜周末，也不在同次 fetch 自动增加 Session 请求。分类快照
只能经新的显式 plan 纳入新增 Session 日期并重算 hash。Calendar `has_night_session=true` 必须有当日
精确历史夜盘正证据；非交易日可为 false，单品种仅日盘不能证明交易所无夜盘，此时保留
`NIGHT_SESSION_EVIDENCE_REQUIRED`，整个 blocked snapshot 不可 apply。

上市前等 Calendar 上下文允许可选显式 `evidence_sources`（symbol/contract/date）：只给原缺键集合中
已分类为交易日的精确日期提供 Session 证据，必须独立通过 Catalog identity/lifecycle 校验并进入
request/hash；不自动搜寻合约，不从供证合约上市日再扩建 Calendar 范围，也不写供证 Session。
供证 `date` 不等于 target `through`：target 仍必须早于今天；原计划 through 后七天上下文中的
未来缺键可显式供证，但该键必须已分类为交易日、保持在原 exchange/date 范围内，且供证合约在
该日期满足 `[listed_date, expired_date)`。供证身份仍须为 active 品种及已有 RQData Catalog 合约。
完整交易所负证据可显式传入 `exchange_universes`：每项严格为 exchange/date/products/sources，
必须同时提供单份 `exchange_inventory_evidence`，严格包含 identity/response：identity 为
`{method: all_instruments_by_type, args: [], kwargs: {instrument_type: Future, market: cn}}`，response 为
该请求未经品种/交易所过滤的完整原始 futures inventory 行。原生 `_exchange_day_products` 按每个
exchange/date 重算 products，与声明集合及 source symbols 精确一致；任何 inventory 行身份或生命周期
异常（包括其他交易所）均阻断。每个物理 source 还须存在于该原文且当日有效，不能用 caller hash、
target 子集、active_products 或部分 Catalog 合约代替完整响应。原始 identity/response 只存一份，
进入 plan/hash/recheck/apply；最多 100000 行、16 MiB，不新增隐式 provider 查询。每键最多 64 个
active 品种，每品种恰好一个 symbol/contract/date 来源，最多 256 个键、4096 个唯一来源。
每个来源均须在相同交易所通过 Catalog identity/provider/lifecycle 校验，且键仅限原计划已分类为
交易日的 missing Calendar；允许来源属于另一 batch，但不得扩大 target cutoff 或 Session 写入范围。
集合、来源、基线与固定请求均进入 plan/hash/recheck/snapshot；沿用 `calendar_night_fact`：任一当日
精确来源夜盘为 true，仅完整集合全部精确来源覆盖且均为日盘才为 false，部分来源仍阻断；provider
缺行或错键直接拒绝。原有 `evidence_sources` 保持仅正证据语义，不把单品种日盘升级为负证据。
同 product/date 的多个物理来源必须一致。fetch 串行执行固定请求，每次响应立即校验，首次失败停止，
无 retry/fallback/补充调用。Session 复用中性 source-contract/day 纯转换与 start-exclusive 规范化，
不伪造或写入 MainContractMap。

apply 不构造 provider，在一个新事务锁定相关五张 metadata 表后重读计划，再只插入缺失 Calendar
和完整 Session 日期，一次 commit，失败 rollback；不覆盖、删除或合并已有行，不写 Contract、
Instrument、Exchange、MainContractMap、Dataset、Parquet、Redis 或 Runtime。重复旧 snapshot 遇到
已插入事实要求 replan，不能把相似行冒充同一 prior result 的 NOOP。commit 前失败可回滚；commit 后
保留新事实并只读 replan，不自动删除。命令与 fixture 验证入口见 `TESTING.md`。

Newow dependency audit 复用 `NewowProductReader`、共享 rank1 owner validator 和 MDS 的生命周期
endpoint authority：先枚举各 section 必需的 owner，再独立验证每个物理合约/周期的完整 prefix，
一个缺失合约不能阻止发现后续独立合约。chart/auxiliary 使用权威近期窗口，reference 使用独立统计
窗口，explanation 使用三周期输入；每个依赖保留 owner 区间及 strategy/frequency/section consumer provenance。
W1 合法零 Bar owner 标为 `NOT_APPLICABLE`，不得填 Bar 或计入 data-ready。
当前 staged capability 已标记的未开放 frequency/section 在 matrix 中为 `UNOPENED`；尤其周版
`explanation` 不枚举 D1/60m 依赖、不调用 section service，也不计为 incomplete。显式 data audit 仍可按
`--frequency` 检查未开放周期的 Canonical 准备度，但不能因此把产品面标成已开放。

`newow-readiness` 只接受互斥的单 active symbol、active universe 或 operational universe，并可显式重复
`--frequency` 收窄到 `1w/1d/5m/15m/30m/60m` 的任意非空、不重复子集；未传时保持 `1w/1d/60m` 三周期兼容审计。Newow `1m` 产品 readiness 拒绝；其可信来源检查由所选派生周期依赖承担。必须固定带时区
`as_of`，串行工作量和 deadline 均有界。metadata 不足时返回 `UNKNOWN` 与 bounded metadata repair proposal，预计根数/请求数
为 null；预算耗尽明确 `incomplete`，保留未启动枚举/依赖/case，不能报告完整覆盖。未知异常仅公开固定内部
错误，原始非正价格单列 `SOURCE_EXCEPTION`，完整性错误单列 `INTEGRITY_ERROR`，两者不生成盲目下载目标。

仅已证明缺 replay/partition 的依赖进入精确去重的候选请求；纯 `ContractWarmupPlanner` 与
`HistoricalDataManager` 共用同一规划规则、频率 scope、计数、日周 companion 与 hash。metadata 不足或
规划未完成不得提供有效 hash/计数。该候选不执行 apply，不能调用会替换更大 Session/Map 集合的
`MetadataSynchronizer` 来补 Calendar。审计只组合 MDS/Catalog/Canonical reader/coverage/planner，
不构造 provider、Redis、metadata writer 或维护 apply pipeline；DB 使用 fresh read-only transaction、
no-autoflush、statement timeout 和 finally rollback。
审计必须检查整个 planner scope（含 W1 的 D1、60m 的 1m），任一 source/integrity finding 都使候选成为
`REVIEW_REQUIRED`，不提供 plan hash 或总下载请求数；不能借缺 W1/60m 重新纳入已排除的损坏/非正源输入。
SQLite 的 connection-level `query_only` 必须在 rollback 归还连接池前恢复原值；恢复或回读失败即丢弃该连接。

matrix 模式按所选 universe × 三策略 × 显式 frequency scope 生成 main cases，同时独立运行实际 section service，
保留 `EVIDENCE_REQUIRED`、`NOT_APPLICABLE`、`WARMING` 等业务状态。`complete=true/status=audited`
仅表示本次限定审计已完成，不表示全部数据 ready、原站 parity、Release 或 Runtime acceptance；
main ready count 只计算实际主图 READY，不把其他 section 的证据状态算作数据成功。真实只读连接亦须位于
交办任务范围，fixture 验证与命令存在不证明真实连接或数据修复已完成。用法与定向测试见 `TESTING.md`。
`--compact` 只压缩公开结果：保留状态计数、每个 repair 的 symbol/contract/frequency/through/hash/工作量、
metadata proposal 与 matrix case，省略逐 dependency、逐月窗口和 consumer 明细；默认完整 JSON 仍是精确审计事实，
compact 结果不能单独替代 apply 前的原生 `contract-warmup` plan/hash 重读。

```bash
guiyi data update (--symbol X | --universe active) [--since DATE] [--through DATE] [--apply]
guiyi data daily-recovery --runtime-root ROOT --runtime-commit COMMIT --expected-status-sha256 HASH --through DATE [--apply --expected-plan-sha256 HASH]
guiyi data current-day-metadata-recovery --phase {capture,plan,apply} --runtime-root ROOT --runtime-commit COMMIT --expected-status-sha256 HASH --trading-day DATE [--snapshot PATH --expected-snapshot-sha256 HASH --expected-plan-sha256 HASH --apply]
guiyi data refresh --symbol X --since DATE --through DATE [--apply]
guiyi data contract-warmup --symbol X --contract CONTRACT --through DATE [--frequency {1m,5m,1d,1w,15m,30m,60m}] [--expected-plan-sha256 HASH] [--apply]
guiyi data audit (--symbol X | --universe {active,operational}) [--through DATE] [--progress]
guiyi data newow-readiness (--symbol X | --universe {active,operational}) --as-of TIMESTAMP [--frequency {1w,1d,5m,15m,30m,60m}]... [--matrix] [--compact] [--max-work N] [--timeout-seconds N]
guiyi data session-anchor-repair --phase plan
guiyi data session-anchor-repair --phase prepare --shadow-root PATH --manifest PATH --apply
guiyi data session-anchor-repair --phase publish --shadow-root PATH --manifest PATH --apply
```

无 `--apply` 的 update/refresh/contract-warmup/daily-recovery 仅计划，零 RQData、零 PostgreSQL 写入、零 Parquet 写入；
current-day metadata capture 虽带 `--apply` 也只授权外部 source read，DB/Canonical 写入仍为零；audit
始终只读。audit 对每个请求品种独立返回结构化 finding（`code`、`category`、dataset、year、month）：已知
Session、Calendar 与产品窗口元数据缺口分别归为 `metadata_session`、`metadata_calendar`、
`metadata_window`，但不会中断其余品种；主力映射、预期分区缺失与物理一致性问题分别归为
`main_contract_map`、`partition`、`physical`。未知基础设施异常仍 fail-closed。已退役品种
`br/cs/ic/if/ih/im/lu/nr/sp` 曾完成一次性生产清退。IC、IM 已重新纳入品种配置。
其余退役代码继续受到精确拒绝防护，系统不提供重复删除入口。
`--progress` 是 audit 专用 opt-in：最终 stdout JSON 与未传该参数时完全兼容；stderr 每品种输出
started/completed 两条 compact NDJSON 进度记录，固定字段为 `schema_version=1`、
`event=data.audit.progress`、`state`、`completed`、`total`、`symbol`、`finding_count`，started 的
`finding_count=null`。该观察不接 provider，audit 的 `provider_requests=0`；若 stderr 首次 write/short
write/flush 失败，立即禁用后续进度输出，审计异常和最终 stdout 结果均保持原语义。
省略 `--through`
时，update 在规划开始解析最新完整交易日，并将该值作为本轮固定水位；相同解析值的再次完整运行
必须为 NOOP。真实 `--apply`、生产 schema migration 与正式数据删除/重建仍须分别核对精确范围和执行条件。

`contract-warmup --apply` 还必须提供 dry-run 输出的全小写 SHA-256 plan hash；锁内重算的 identity、
lifecycle、Calendar/Session 或 target 漂移都会在第一次 provider 请求和写入前阻断。dry-run 或测试不证明
真实 apply 已完成；重试先只读核对结果和幂等边界，不能盲目再次写入。

`session-anchor-repair` 是 0044→0045 的一次性 forward-only seam。`plan` 只读扫描全部日内
Dataset/partition、预计缺失首分钟与稳定 scope hash，不调用 RQData。`prepare --apply` 须属于交办修复目标，
只把完整 Canonical 复制到外部 shadow root，再用 RQData 真实缺失 1m 重建 `1m/5m/15m/30m/60m`；不得合成，
且 D1/W1 hash 必须不变。manifest 必须位于 active/shadow root 之外。`publish --apply` 须重新核对现场维护条件，
只在五项 Runtime 均停止且 revision、Catalog、active/shadow 文件 hash 与 scope 全部未漂移时切换 root、更新
coverage/row_count、执行精确 0045，再清理 publish 执行时由 operational phase authority 唯一解析的当前交易日旧锚点 Redis Live Bar。该 repair cleanup 只删除
`live:bars:<trading-day>:*`，必须保留同日不可变 rank1 subscription snapshot；它不清理其他交易日，且不得把
snapshot 改写为 Canonical 或合成的事实。0045 成功后失败只能保持维护状态继续 forward recovery，不能恢复错误
session。修复继续使用唯一 Canonical V2，不创建并行 data-version。该 legacy repair 的原合同保持不变，
固定 `part.parquet` 写入仅隔离在 shadow prepare，不得作为普通 update/refresh 的发布路径。

自然 after-market 是与 repair 分离的严格边界：Canonical 更新后必须用既有 immutable subscription snapshot 对
formal rank1 做 strict reconciliation。snapshot 缺失、格式错误、不完整或 identity 不匹配均失败关闭，不能以 repair、
重新查询、合成 snapshot 或其他回退替代；只有 reconciliation 完成后，才一次原子 full cleanup 删除该交易日全部
Live Bars 与 subscription snapshot。repair-only cleanup 不改变这条自然 after-market 语义。

### Market Runtime promotion preflight

`run-local-service.sh market-runtime-preflight` 是只读、bounded-JSON 的 promotion preflight。shell 只负责安全
加载运行环境并调用一次 Python，不解析 terminal JSON 或自行选择 supervised status。Python authority 读取既有
operational universe、Calendar/Session phase authority、当前交易日 immutable Live subscription snapshot、公开
after-market status，以及 stopped 分支所需的 installed plist、launchd identity 和 Live heartbeat；不连接
RQData，不写 Catalog、Redis 或状态文件。

跨 checkout promotion 时，正常 loaded authority 来自当前 supervised 的 after-market launchd root，并与已安装
plist 声明交叉校验；candidate checkout 不能自行取得 status authority。D 后 stopped authority 只接受 exact
schema-v5 interrupted terminal：installed after-market plist、release root/commit/config 保持不变，launchd domain
可读且 writer label 明确 absent，其他所有者的 plist/process/root/commit/config 精确，且具备 Live heartbeat
新鲜且证明 recovery guard，并由调用者在 source runtime env 之外提供受审 terminal bytes 的 exact SHA-256，
使用前再核对 status/plist/root/process/config/heartbeat。缺失或不匹配的独立 SHA、permission/error/unreadable
不是 absent；writer 重现或任一 pinned fact 漂移都以 `MARKET_RUNTIME_PROMOTION_STATE_UNAVAILABLE` 阻断。
只有 label 明确 not-found、不存在 installed plist 且 candidate `.run/after-market-status.json` 也不存在的 genuine
first-install 才可使用 candidate root；该模式不读取任何 candidate status。preflight 的受控 status path、account
HOME 与 expected terminal SHA 不受 runtime env 覆盖。

只有以下四种窗口可通过：有效 snapshot 与 operational symbols/contract identities 精确对应的
`snapshot_ready`；所有 operational 产品尚未到权威 Session 的真正最早 start 的 `before_first_session`；同一
trading day 的 after-market 已完成且 products 精确保持 operational 顺序的 `after_market_complete`；以及没有
当前 trading day、没有 active Session 的 clean `non_trading_interval`。任何 post-start 缺失 snapshot、无效或
部分 snapshot、UNKNOWN/分歧 phase、缺失或歧义 Session authority、running/corrupt/unreadable after-market
status，或不可能的 status chronology 都必须阻断；其稳定公开原因仅为
`MARKET_RUNTIME_PROMOTION_LIVE_SNAPSHOT_REQUIRED`、`MARKET_RUNTIME_PROMOTION_LIVE_SNAPSHOT_INVALID` 或
`MARKET_RUNTIME_PROMOTION_STATE_UNAVAILABLE`。

这个 preflight 没有 override、repair、synthetic snapshot、retry、replay 或 fallback；它不把预检通过表述为
release、Runtime ready、formal rank1 reconciliation 或生产验证。

Market 安装顺序固定为 after-market（只 bootstrap/enable，保持 idle）再到 Live（bootstrap/enable/kickstart），
使新 writer 先取得新 root 的 status ownership。新 root 不继承或复制旧 `.run`；旧 schema-v5 terminal 留在旧
root。安装器在任何 candidate mutation 前保存 shared launcher、两个 market plist 与两个 label
loaded/absent 的有界精确前像，并把此后的 launcher copy/chmod、marker 准备、plist/load 都纳入统一失败
恢复。所有 loaded/absent 判断均调用 `runtime_status_authority` 的 Python 状态入口；shell 只消费 bounded
`loaded`/`absent` 结果，不解析 `launchctl` 文本。只有 exit 113 与 exact requested label/user 的现场缺席形状可判为
absent，其他退出码或输出均为 unknown。部分安装失败先逆序停止本次 candidate label，再恢复并逐字节/逐状态验证该前像；原先 loaded 的进程还须
精确读回 root、commit、arguments、working directory 和 environment，全部通过后才恢复 activation marker。
恢复成功仍明确 blocked，必须以新的 preflight 与安装意图重试。bootout/print/restore 的 permission、domain、
非当前 label 的 quoted not-found 或其他未知错误都保留 marker 并报告 unknown，不得声称 stopped 或 recovered；
不会加载已停止的旧 writer。恢复测试还须以旧 schema-v5 terminal、独立 expected SHA、真实
`RuntimeDataBinding`、四服务 identity/config 与双 heartbeat 证明下一次 Python authority/public preflight 可达。

当两个 market label 与 activation marker 已提交后，前像/backup 删除失败属于 post-commit cleanup unknown：
不得回滚已启用 Runtime，也不得返回可被误读为“安装未发生”的普通失败；安装器成功退出并报告
`cleanup=unknown retry_safe=false` 与 `do not retry`，后续只能只读核实清理状态。

研究和运行名单各有 43 个品种，分别使用 `active_products.txt` 与 `operational_products.txt`。
BZ（纯苯）、PB（铅）、PF（短纤）、PL（丙烯）、PR（瓶片）、PX（对二甲苯）、SN（锡）、SS（不锈钢）
以及 B（豆二）、BU（沥青）、HC（热卷）、L（聚乙烯）、PG（液化石油气）、SF（硅铁）、Y（豆油）
均登记在 `retired_products.txt`。PP（聚丙烯）继续纳入研究和运行范围。
现役目录、显式行情与研究请求拒绝退役品种，已有证据保留原身份。
IC、IM 使用中金所按交易日发布的 Session，日内采集分别按 09:30 和 13:00 起算，
首个完成分钟端点分别为 09:31 和 13:01。切换采集范围须保留生效前的订阅快照和原始流身份。
历史 Canonical、Catalog、原始观察和归档凭证按当时范围保留。牛哇副图按请求范围核对已完成行情。
旧 51 和 44 品种凭证保留原范围，校验通过后可用于证明旧日清理，不能替代当前 43 品种的行情证据。
对其他不明范围继续失败关闭。

## 批量 Session 读取的可信边界

读取成本优化只改变 SQL 批次，不改变行情事实：Calendar 完整性、精确 provider/active Session、
合约生命周期、夜盘前一交易日、重叠校验与完整预期端点必须保留。批量读取的 Session 事实仅在
请求内使用；缓存命中不能跳过 Catalog、物理分区和输入依赖验证，也不能裁剪同合约 warm-up。


### 节假日供应商晚到恢复

Market 盘后仍在本地 18:05 自然运行，`RQDATA_NOT_READY` 或
`NEXT_TRADING_SESSION_NOT_READY` 最多等待一小时重试一次。盘后 daily 写入前必须
检查全部精确目标的源响应，冻结已验证批次再写入；类别级 ready 不能代替逐目标完整性。
缺 endpoint 的预检不发布任何历史分区；质量异常、部分提交、未知提交结果不能纳入自动恢复。

两次均因上述安全的晚到原因失败时，独立记录失败交易日和 operational 范围，
在失败日加两个自然日（即使是假日）19:05 由 `com.guiyi.quant-late-provider-recovery`
只检查一次。米筐没有已确认的公开机器公告接口时记录 announcement=unavailable，
不声称不存在公告，按 owner 决策继续默认检查。恢复状态与原自然 after-market 状态分开。

检查前原子落盘 claimed；崩溃、源仍不齐、维护锁冲突、写入或读回失败均消费该次机会，
不自动补跑。19:05 前不运行；延迟超过一小时或错过当日记 expired。源齐全后，同一范围
通过有界 metadata 同步、daily-recovery 精确计划/CAS、全部源完整性和物理读回，
才记录恢复 passed。只清理原交易日 Live，原自然失败不改成成功，不补发通知。

下一交易日与短周边界仅由 RQData Calendar/Session 证明：例如 2026-09-30
下一交易日是 2026-10-08，10-10 调休工作日不是交易日；不得用工作日算术替代。
新服务随已交办的 Market Runtime 安装，schedule-only idle 不算服务失败。
升级时须显式保留未消费的延后恢复状态，不能以新的空状态丢弃未完成检查。

### PP 单条人工 OHLC 修正（2026-10-08）

owner批准 `pp2405-20230608T210300-high-equals-open-v1`：仅PP2405/1m，
北京时间2023-06-08 21:03、交易日2023-06-09；原O/H/L/C=6910/6890/6890/6890、
volume=1、turnover=34525、OI=1684时，仅high改为6910。不是米筐确认的修正。
精确前像守卫、原始响应封存、不可变Parquet内的人工规则标记与版本合同见
`openspec/specs/canonical-market-storage/spec.md`。不扩展其他Bar自动修复，
不放宽OHLC/Session/coverage校验，不改变日周或Runtime。


### 正常交易日日切 metadata 准备

Market Live 的既有前台轮询（包括休市）在开始新交易日订阅前运行正常准备 hook；
它直接复用 MarketPhaseResolver 的 Calendar/Session 权威，在当前交易或距离开盘 30 分钟内选择
唯一 trading_day，夜盘使用 Session 所属交易日，不使用本机自然日期推断主力。
独立Feed在旧reader已验证退役后，必须先运行该准备hook，再进入CLOSED_CLEANED或旧日清理fence；
这不重建旧订阅、不接收旧buffer。退役结果未知仍先阻断，metadata失败不得标记Feed ready。
范围固定为运行名单；已经完整的 Catalog rank1、物理合约身份和 Session 不开启 provider。
缺失时，在全局 maintenance lease 内先持久化单次 capture 意图，再调用
MetadataSynchronizer.capture_current_day，冻结 snapshot 和经过共享 exact-diff 校验的 plan，
随后复核 plan 并使用 preserve_equal 的共享 writer 提交。只允许 equal/insert，冲突 fail-closed；
不改历史 Canonical、不将 Redis 映射晋升 Catalog，也不调用或放宽 failed/interrupted recovery CLI Gate。
RQData 尚未发布下一交易日主力或 capture 异常属于真实 source 失败证据，不能依据单元测试判定已可用。

Feed 按当日正式订阅快照建立 rank1 `bar_<contract>` 通道。夜盘使用 Session 的交易日。
日切前核实上一交易日清理凭证、原消费者水位及目标交易日 rank1/Session。首分钟使用推送原件和正式完成校验。
运行日志区分订阅范围、实际接收、完成确认及缺口。

正式分钟日切状态保存在 `~/Library/Application Support/GuiyiQuant/market-day-metadata-preparation-minute-51.json`，
独立于发布树 `.run`，绑定 Catalog 连接、Canonical 根和运行范围。旧来源的状态、快照、计划及回执按原身份留存。
切换前先核实跨来源的同日未决提交。
索引保留 status、source/plan hash、receipt 和归档引用；passed/blocked 的完整 snapshot、exact plan 与
receipt 按日写入相邻 `.json.archives` 目录，以 day+content SHA 文件名不可变保留，文件和目录
fsync 后才替换 index。当前选中日验证 archive hash、大小、Catalog binding 和记录摘要；
缺失或损坏 fail-closed，不读取所有旧日快照。已有完整 v1 terminal 在 flock 内归档，prepared/inflight
保持原 attempt；索引提交或 archive fsync 失败仍保留此前完整状态和证据，不重做 source/DB 操作。
同日 inflight、blocked、未知提交或进程中断需要独立 readback，
不会因为重启、换 release、已有 Catalog 行或再次轮询自动重试。维护 lease 忙且尚未捕获 source
不消耗 attempt。缓存已验证 ready 的全部相关事实 fingerprint；任何 owner、Calendar、Session 或
合约身份变化触发重新验证。新日 Redis 订阅只能使用已发布 Catalog rank1，并核对已有 Redis 冻结映射，
冲突禁止订阅。metadata 的运行名单范围不扩大实际 TRADING phase 的 quote channels。

`build_day_metadata_preparation` 也提供正常单次调用：`tick(now, phase="plan")` 只捕获并冻结计划；
`tick(now, phase="apply", expected_snapshot_sha256=..., expected_plan_sha256=...)` 必须匹配该 durable
prepared 记录，在 lease 内复核后提交，无 provider 调用。目标日仍须由当前/即将开盘的权威 Session
选择；normal 入口不依赖盘后任务失败状态，不接受任意日期或跨 Catalog state。


## 盘中交接观察缓冲

唯一 `market-feed` 按 operational、MainContractMap 与 Session 订阅 RQData `bar_<contract>`，将完成分钟原件写入
按交易日划分的 source journal。Live 保持两秒完成确认、既有接收时限和质量校验，原子提交正常 Bar、
`completed` journal 及消费前沿。5m、15m、30m、60m 必须从同物理合约、同交易日、同 Session 的完整 1m 桶生成。
Pub/Sub 仅唤醒。D1/W1 和历史归档使用 Canonical。分钟历史补取带恢复身份，`notification_eligible=false`，只供展示及预热。

两类 Stream 按交易日分区，三天保留、每日每类 120,000 条上限；Lua mutation 前验证键类型、身份、内容、容量及 cursor。
不静默 trim 未消费条目。相同身份内容幂等，冲突/过期/进度缺失/提交未知显式阻断。跨日先排空旧注册分区，再由 Feed
在新空分区推进注册日。缺失的连续前缀显式阻断，消费进度从原游标接续。
成功 NEW_DAY 只延长已证明到达旧尾部的现有 cursor 保留期，至少覆盖当时旧 journal 的剩余寿命及新一轮三天保留，且不缩短既有 TTL；不重建缺失 cursor、不改 ID 或 ACK。无期限旧 journal 显式阻断换日。
APPEND 与 Live completed 原子提交在任何 mutation 前复核注册日，已换日的旧事务不得追加内容、发布消息或延长旧 journal/identities/cursor TTL。已完全排空、无待写项且不推进 cursor 的旧日空轮询，仅在新注册日及其真实 cursor 复核通过后作为无写入 NOOP；其余身份或游标缺失仍 fail-closed。
重启排旧分区前，Live 从既有 Calendar/Session 权威入口恢复该日 Session 缓存；合法末 Bar 仍按原始接收时间
和原有 60 秒 Session-end arrival grace 校验，不使用当前墙钟窗口替代旧日窗口，也不扩大宽限。
Feed 在闭市启动也只使用当前 Calendar 证明的交易日；先证明旧注册消费者到达真实尾部及目标分区无孤儿内容，
再以当日权威 rank1/Session 原子创建缺失订阅，随后执行既有 NEW_DAY 注册协议；不从 next Session 推断未来日。

`raw_received_at` 与 `source_observed_at` 保留真实原始接收时间；`confirmed_at` 是首次正常 completed 原子提交时刻，
幂等重放复用已提交值。Reference 捕获以 confirmed 时刻证明 completed 合法性，通知时效仍用原始接收时间，
不会通过确认、扫描或重启延长 30 秒预算。未完成更新和逐笔报价已退出活跃来源与图表合同。


### 正常主力切换的历史准备

`contract_preparation_v1` 在既有 Market Live 进程的独立线程运行。准备范围使用 Live 已绑定的
`operational_products.txt` 品种和七种正式行情周期。正常日切与启动时，以权威 Calendar/Session、
正式 rank1 和物理合约生命周期确认需求；消费者缺物理前缀的请求只用于提示既有准备入口。
缺历史不阻断来源采集，不用旧合约、连续序列或实时原件替代 Canonical。

准备复用原生 `contract_warmup`：已完成历史截止、生命周期、周期和精确 plan hash 在 maintenance lease
内重新校验，来源请求前持久化预算预留/attempt，安全单元间检查1200秒准入预算，不强杀提交。
每合约64来源请求/200万预期Bar，每交易日256请求/800万Bar；合法派生先用已有合格1m。
`noop` 与 `passed` 都必须经独立新事务的原生重规划和物理读取后才可READY。
同源周期等待不消耗attempt，不反向阻断原任务唯一一次一小时后provider未就绪重试；partial、未知提交、
身份/质量异常与进程中断均保留READBACK_REQUIRED，不以新key、重启或重复需求绕过。
READY依赖漂移只触发重新读回，不自动重跑已不明的生产写入。稳定状态与不可变终态归档跨发布保留。

闭市启动恢复仍以既有 `MarketPhaseResolver.completed_observation_trading_day` 的最新已开始Session owner为准；
不使用CLOSED的自然日展示字段。仅当已完成历史截止严格早于该owner交易日时准备当前合约；
当截止覆盖该日后，既有后台线程按全名单逐品种检查下一次实际开盘。以开盘时点重新解析
Session 所属交易日，Calendar、Session、正式 rank1 及合约身份齐全才提前准备，也覆盖仅日盘的品种。
缺依据时等待正常日切补齐，保留盘前 30 分钟检查和锁内复验。不会提前发起新的 metadata capture。
上一交易日合约只用于换月排序和展示。准备不影响实时订阅身份，换月优先，单品种失败隔离。

预留前的连接、超时或计划/准入漂移可延后一分钟重新检查一次；锁占用等待，不消耗来源次数。
未预留的旧记录不能阻止新截止日期的只读核验。对于已预留的未决写入，继续阻止同源新尝试。
后台可按 15 分钟间隔只读检查当前七周期需求的剩余窗口，不能因此重试旧写入或更改受保护记录。
默认仅在零尝试、重规划无目标且独立物理读回成功时自动改为就绪。历史已执行的失败保留并单独核销。

EB2702 截至 2026-12-21 的 1d 预热仅保留原始 PRICE_UNAVAILABLE 未决记录，固定 2026-12-21 北京时间 21:09:09.723014 复查后的身份、完整尝试、预算和缺口统计，仅允许只读复查时间推进。缺口计数为零仍禁止重试，不认定日周线就绪。
EG2702 截至 2026-12-18 的 1d 预热保留原有一笔预留。202 个端点中有两条价格不可用的来源记录，不能据此认定日线、周线就绪。
同范围交接核验该笔身份、完整尝试、预算和不可用原因。仅允许旧进程的只读复查时间推进，交接计划仍锁定原文件全部字节。不得重发请求。

行情总览与市场扫描显式请求 `board_quality=true`。仅当严格读取物理合约返回 `PRICE_UNAVAILABLE` 时，
按最近已收盘交易日核验当日与最新主力归属，使用行情总览既有断点规则。日线核对 300 个端点范围，周线核对合约历史后取最近 80 个端点，
各自从最后一个已证实的缺价断点后重新预热。最新日缺价、身份冲突或覆盖不明不得用旧值替代。
页面展示断点说明，未预热的指标保持不可用。此展示不核销维护预留，不改变图表、策略、回测或交易输入。

#### 历史补齐后的核销

先按上文合约维护入口核清旧提交，验证已入库月份，剩余窗口必须重新 dry-run 并核对精确计划、预算与来源。
补数回执按人工维护规则存放。部分成功不可直接重放，未知提交先独立查明，不能通过核销补做写入。

在工作站 API 环境用 `python -m app.market_data.preparation_reconcile --contract CONTRACT --trading-day DAY --through CUTOFF`
只读预检现有单合约记录。对已预留的待核验周期，还要传 `--receipt-sha256 SHA256`，它必须对应同一合约、
同一截止日、同一周期、不同计划的成功补齐回执。每次限定一份待证明回执，证据不足不改状态。
同一命令追加 `--apply --expected-plan-sha256 HASH` 执行核销。先取预热锁，再取维护锁，重查主力身份、
七周期、旧尝试和预算。原子写入仅更新准备状态并保存原原因、历史尝试、回执关联和核验时间。
锁丢失、受保护预留、证据漂移或读回异常均停止。核销不触发数据下载、分区激活或服务切换。

`GET /api/runtime/health` 的 `components.live_market.contract_preparation.current` 仅汇总本轮确认的主力。
`GET /api/runtime/contract-preparation` 读取同一份有界后台快照，返回按合约、周期的任务状态与最近核验、
计划缺口及恢复信息，供 `/system#maintenance` 使用。心跳过期、身份不符、旧版无快照时显示待核验。
实时覆盖单独按各品种的权威阶段展示；已证实休市且无缺口时不计入应到未核验数。

### SH2703 两个历史分钟的金额例外

`sh2703-20261223-missing-turnover-v1` 只处理 2026-12-23 交易日 SH2703 实月 1m。
北京时间前一晚 22:31 和当日 13:40 的原始成交额分别为 -603300、-1939260。
盘后同两根金额修订为 0，成交量分别为 75、143。仅当原始时间、合约、交易日及量价持仓字段与留存证据全部吻合时，将这两个端点的指定负额或零额记为空。
分区元数据保留原值和证据摘要，涉及的四频聚合桶金额也为空。供应商修正为有效值时走正常校验。
不改写 Live 或补发完成事件。
