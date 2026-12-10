# 第一阶段策略资产审计 · P1-01

固定范围、代码基线及截止沿用 [P1-00](phase1-strategy-scope.md)。证据截止为 **2026-12-10 21:34:03 北京时间**。本轮在 21:47–21:54 只读核对数据库、项目原始回放和登记文件。下表区分历史交易资格、信号研究资格和实际账户证据。本次没有计算新 Run 或按收益排序。

牛哇原登记 **318/318** 个组合都查到至少一个原生历史 Run，且各有至少一个 Run 同时含开仓和平仓成交，日结日期与该 Run 的评价交易日逐日一致。**265/318** 还同时满足申报窗 2023-01-01 至 2026-12-02，余下 53 个有较短 Run，未查到满足同一条件的目标长窗。成功 Run 均为 `TRIAL`。本轮还查到 BD 与路遥机械规则的历史真实 Run、苏冰两个旧 Paper 原账本、火天大有回放和独立的前向观察，以及独立 JM SimNow 试点的柜台读回。九个策略目前都没有在本轮核实的独立绩效样本。

## 九个策略的证据与资格

| 策略 | 原件及证据 | 本轮可用范围与缺口 |
|---|---|---|
| `newow_trend` | 原生 SQLite 480 成功、1 失败、1 取消。历史参考归档可按 stream/revision/seq 查。隔离 PostgreSQL 发布库另有 1 个 FU 趋势 5m 成功试用 | 可用具备物理腿及完整日结日期的 Run 做历史交易研究。两个标为 `oos` 的 FU 5m Run 仍待验证候选冻结、窗口隔离和成本一致性 |
| `newow_oscillation` | 原生 SQLite 608 成功、3 失败。历史参考归档可查。已读到单物理合约、验证后的原生 Session callback 及不同交易所物理换月政策 | 可做历史交易研究。策略版本相同仍需按执行政策、价格与费用版本划分 |
| `newow_dual_fusion` | 原生 SQLite 397 成功、5 失败。历史参考归档可查。Run 有融合自己的公式、profile、输入和结果摘要 | 按融合自身 Run 做历史交易研究。底层趋势和震荡的 Run 另有身份 |
| `newow_main_rise` | 原生 SQLite 399 成功、6 失败，其中 154 个成功 Run 原生 Fill 数为零。11 月历史参考重建清单未纳入主升浪 | 非零成交样本可以进入历史交易资格复核。零 Fill 的成功 Run 可研究提示、拦截与无交易区间。主升浪逐笔历史 Reference 原件待定位 |
| `subing_portfolio_16` | 原生通用回测库无此策略。独立 PostgreSQL 有旧 16 品种 Paper 和独立 JM Paper 的完整不可变日志，另有旧 14 品种离线回放 | 可以研究旧模型的决策和观察，并按原归属读取逐日估值。本截止内现役 15 无独立账本，旧 16 与原独立 JM 的账本投影均为零 Fill |
| `bd_dual_tranche` | BD 专用开发库 4 成功、2 失败，另有以物理合约保存的 RB/UR 年度开发实验 | RB、UR 原生 Run 可做底仓/机动仓及净额对账研究。I2605 缺当时可用执行参数。年度实验须逐配置和物理段核对，独立验证资格待证 |
| `htdy_60m` | 通用回测库无此策略。旧 TqKq 有首观和账户原件，10 月有独立模型回放。SimNow 通用观察库缺策略绑定，独立 JM 试点保留了带版本的 baseline 及观察日志 | 可研究有首观证据的信号及部分执行路径。缺首观的回看只保留观察性质。旧 TqKq 明细缺逐笔费用，SimNow 试点截止前柜台样本为零委托、零成交 |
| `luyao_price_action` | 策略目录保留 4 段 30m 形态原件和 1m 探针，正式回测库另有 3 个已揭盲研究和 2 个已揭盲配对研究 | 可研究形态、触发、解释和人机一致性。这些研究记录没有账户执行输出 |
| `luyao_mechanical` | 开发预览库 1 个原生历史 Run，另有挂在该 Run 的空间复盘 | 已具备多空、固定 1R/2R、按物理合约和逐日结算的工程样例。两笔开平只用于已见开发验证 |

策略公式、原生入口和稳定 ID 见 [候选清单](phase1-strategy-scope.md#策略清单与样本资格)。Donchian 由 P1-05 另行核定。

## 原生 Run 来源与口径

| 来源 | 会话库所在路径 | 成功 | 失败 | 取消 |
|---|---|---:|---:|---:|
| 正式回测中心 SQLite | `~/.local/state/guiyi/backtest-center/research.sqlite3` | 364 | 2 | 1 |
| 开发预览 SQLite | `.run/backtest-preview/runs.sqlite3` | 1,133 | 12 | 0 |
| 研究预览 SQLite | `.run/research-preview/preview-backtest.sqlite3` | 7 | 0 | 1 |
| 12 月 4 日独立费用和执行跟进 | `output/newow-history-followup-20261204/**/isolated-stores` | 616 | 1 | 0 |
| FU 各窗口离线研究 | `output/fu2701-backtest-20261202/*/research.sqlite3` | 6 | 0 | 0 |
| rank1 重建检查 | `output/newow-rank1-reconstruction-20261203` 下三份实验库 | 3 | 0 | 0 |
| BD 专用开发库 | `output/bd-center-research/research.sqlite3` | 4 | 2 | 0 |
| SQLite 去重后 | 52 个实际含原生 Run 的库 | 1,889 | 17 | 1 |
| 牛哇独立 PostgreSQL 发布归档 | `newow_backtest_series` / `newow_backtest_runs` | 1 | 0 | 0 |

读取 `bt_runs` 的配置、快照、报告、原生 Fill 日期和日结日期，按 `bt_events` 首次终态、`bt_run_interruptions` 和报告诊断复核状态。原始 SQLite 行 2,152 条，245 个相同 Run ID 的副本经配置、请求、快照及摘要 SHA、结果摘要和状态一致后合并，其中 228 个为正式库与 12 月 4 日独立库副本，12 个为正式库与开发预览副本，5 个为正式库与研究预览副本。15 个额外成功 ID 与其他 ID 共享同一结果摘要，仍保留各自的请求和输入身份。失败包含 3 条 `RECOVERY / BACKTEST_INTERRUPTED_BEFORE_PUBLICATION`，其余 14 条分别为执行代码身份/变更 10 条、时点参数缺失 2 条、制品上限 1 条、原生执行失败 1 条。另有主动取消 1 条。本次在这些库内未见截止前创建且仍在途的原生 Run。

正式库与开发库、试用归档、隔离研究分别保留。扫描项目 `.run`、`output` 及两处证据盘 SQLite 文件时，共检查 139 个候选，其中 87 个没有 `bt_runs`，含独立账户、投影和其他研究原件。没有将测试目录、夹具、纯计划、指标输出或账户 SQLite 算入原生 Run。扫描范围外副本仍可能存在。

[Run 索引](phase1-strategy-run-index.tsv)按品种、策略、信号周期和提交时间排序，记录 1,908 个 Run 的原来源、截止前身份和报告证据。计数 `NA` 表示无该原件，`0` 表示有数组且实为零。Native 日结列 `EXACT` 对照 Run 自身的 `evaluation_trading_days` 顺序逐日相同，`FULL_WITH_EXTRA` 表示无日期重复、覆盖全部评价日但另含申报评价区间以外的日期。该标记仅证明日期覆盖。1,889 个成功 SQLite Run 的日结均覆盖所报评价日，其中 940 个精确一致，949 个另有日期。成功 Run 皆有输入摘要、数据修订、代码摘要、成本证据字段与原生成交数组，464 个数组为空。其余 Fill 的合约都能落入该 Run 的物理合约清单。费用生效时点、每腿匹配、缺日、可执行量、盈亏与净值重放仍按 P1-02/P1-04 核验。每个 Run 的报告可能包含预热行、分段、终端未平仓或和同策略另一次 Run 不同的执行政策。

### 核查命令

使用索引按原来源回查一次 Run 时，SQLite 连接使用 URI `mode=ro`。没有 WAL 的库须确认文件大小与修改时间稳定后才使用 `immutable=1`。含 WAL 的库以 `mode=ro` 读取已提交 WAL。列举某组合可用以下查询，所有参数均由组合和截止绑定。原生日期比较采用 Python 解析明确时区后比较。

```sql
SELECT run_id, created_at, updated_at, status, diagnostic, config,
       json_extract(snapshot, '$.code_revision') AS code_revision,
       json_extract(snapshot, '$.data_revision') AS data_revision,
       json_extract(snapshot, '$.input_sha256') AS input_sha256,
       json_extract(snapshot, '$.physical_contracts') AS physical_contracts,
       json_extract(report, '$.evaluation_trading_days') AS evaluation_days,
       json_array_length(report, '$.native_fills') AS fill_count,
       json_array_length(report, '$.native_settlements') AS settlement_count,
       result_digest
FROM bt_runs
WHERE json_extract(config, '$.product') = :product
  AND json_extract(config, '$.strategy_id') = :strategy_id
  AND json_extract(config, '$.signal_frequency') = :frequency
  AND julianday(created_at) <= julianday(:cutoff)
ORDER BY created_at, run_id;
```

结算日期从同一报告的 `native_settlements[].trading_day` 取。对应的行或原生腿由其 Run ID 回读 `bt_rows`、`bt_native_fills` 或旧版本 `report.native_fills`。独立发布库按 Run ID 读 `newow_backtest_trades`、`newow_backtest_equity`，并保留 `INITIAL` 和 `SETTLED` 区别。入口见 [回测中心](../../services/quant-api/app/api/backtest_center.py)及[发布归档](../../services/quant-api/app/api/newow_backtests.py)。

## 牛哇登记与实际窗口

| 集合 | 组合 | 至少一次成功并有开、平成交和精确日结 | 上一列且申报为目标长窗 | SQLite 状态 |
|---|---:|---:|---:|---|
| 现役历史登记 | 234 | 234 | 199 | 506 成功，2 失败 |
| 退役历史登记 | 84 | 84 | 66 | 176 成功 |
| 合计 | 318 | 318 | 265 | 682 成功，2 失败 |
| 原登记之外 | 588 个有 Run 的组合 | 426 | 424 | 1,202 成功，13 失败，1 取消 |

原登记之外包含融合、主升浪、其他周期与其他品种。按周期分别为 5m 208、15m 106、30m 106、60m 106、1d 53、1w 9 个组合。独立 PostgreSQL 只有已列 FU 趋势 5m，属原登记之外、已存在的组合，保留独立 Run 身份。该试用 Run `d23d2f72b853056654b8199c43d2e9b6165f5944244730bd8da05124d8a5847a` 使用冻结资料重建 FU2603 的 2026-01-05，于 2026-11-25 20:28:19 北京时间完成，4 OPEN、4 CLOSE，1 初始、1 日结。归档标 `eligible=false`，执行为 `same_session_first_open_one_long_lot_v1`。输入及结果摘要见索引。

现役 A、EB、EG、JD 各有 24 个长窗预检成员，本轮读取的原生库无这四品种的 Run。历史图表为何最初未登记仍待原决定证据。回填历史进度给出了可核情况。A、JD 的日内主要缺归档订单数量上限，EB、EG 存在一手政策与物理最小开仓量冲突，分别涉及 42、29 个 rank1 日。四品种日线均有发布原件缺口，周线还涉及最早物理段无法满足 120 周预热。预检记录按产品逐组合见 `output/newow-history-followup-20261204/full-history-progress.json`（SHA-256 `ddaa29ffdeea645798e9b521442df4732a1d4f00fb9de4900d5a8a4d9ad536ce`）。该回填母集 57 × 4 × 6 共 1,368 项，和本次 318 历史登记口径并列保留。

开、平计数来自同一 Run，允许留存原期末仓位。目标长窗表按申报窗口和 Run 评价日匹配计数。比如正式库 I 趋势 60m `cbdafe639f6349beac2d1ac23ae1e350` 于 12-04 20:50:08 完成，12 个物理段、355 条 Fill、948 条原生结算，交易所执行为 `dce_native_flat_then_fresh_build_v1`，沿 `plus_settled_physical_timeline_v1` 结算。I 趋势 15m、30m 可分别用 `d763699785814a30a0d0fc89099b4af1`、`574f3cf9508a4df6aa0df5934f149ef1` 回查。同策略还出现 `next_verified_native_session_callback_v1/v2`、最小量及交易所换月等执行变化。两个 FU 趋势 OOS 标签对应 `13a43ba483f44f76ad4772e9d1aaf1fb` 的 2026-12-01 和 `b9022544bad94c44b654c14b68aa9ba4` 的 2026-12-02，均在 12-03 创建，为已见研究中登记的留出试用，独立性待 P1-04 复核。

### 参考交易与历史归档

正式数据库在本次连接的修订为 `20261203_0062`，旧 `reference_streams`、`reference_trades`、`reference_batches` 均未发现。历史回建原件 `output/newow-full-history-20261108/final-readback.json`（SHA-256 `904a9b4b2ba0bfc66668e9f03eb45f65dc7bdaa6669c41060e291e634e9e0799`）读到趋势、震荡、融合 534/540 路 `source_verified`，当时目标为 60 品种 × 60m/1d/1w × 3 策略。该清单明确留有 SC/SI 周线各 3 路缺口。每条有 revision、seq、历史 cutoff 和质量指标。可按具体目录回查原报告，例如 `a-60m-trend/report.json` 保留 stream `reference-stream:64c7ebe817b02b58b4085fb9e523fba5fb0ba32b8cc2a88edee74fc08fad422a`、revision `87ecbfc4496a4f6382da9b9c80566cec` 与快照 seq。它记录的是旧普通/理想页面参考路径。当前原逐笔 ReferenceTrade 数据库归档与 15m、30m 和主升浪原件未完整定位，不能由重建读回替代。参考交易亦无原生 Run 对应关系与账户成交身份。

## 苏冰四种模型

原账本数据库 `guiyi_subing_development` 使用只读可重复读事务查两条 Run 和全部 3,509 个事件。按原实现重算每条 payload hash、前序 hash、事件 hash 及尾 hash，逐序通过，核实了账本完整性。该校验只读已存事件和状态，跨程序重放由 P1-03 查。查询基准保留每个模型的原政策身份。

| 模型 | 原件 | 观察、成交和估值 |
|---|---|---|
| 现役 15 品种 `shared_fifteen_products_v2` / `subing_portfolio_one_lot_v3` | 原账本无此政策 Run。本机 active 指针仍引用旧 16。组合历史登记 `subing-portfolio-history.json` 缺失 | 现役独立资金、持续账本、成交和逐日估值均待有原件。保留 15 品种范围和代码政策证据 |
| 历史 16 品种 `shared_sixteen_products_v1` / `subing_portfolio_one_lot_v2` | `subing-portfolio-16-20261125T010411219002`，序号 776，尾 SHA-256 `56de4be6d059b3fa33882b0e911559b0c195ae3619a71c98ea1204f9eb7ea99b`。原账本身份的 `subing_one_lot/__init__.py` SHA-256 `8426610b04828bcf638784ca71972d869753e0c2d8ccb3491ca15250e92c0bc3` | 11-25 09:05:09 至 11-26 15:00:07 入账，北京时间。16 个物理账户，1 条带行动决策，零 Fill、零持仓、零未决意图、零待退出义务，2 个交易日有模型估值。另见 11-20 只读覆盖文件 `output/subing-exit-comparison-20261122/coverage-16.json`，仅作预检证据 |
| 历史 14 品种 `subing_portfolio_one_lot_v1` | 未发现 Paper Run。原回放 `output/subing-exit-comparison-20261122/portfolio-14-f1s1.json` 及 `f1s2`、`f2s1` 变体。基线文件 SHA-256 `1fc24cefe29b22531fcac1c325be2457cd30ee41c48539a9d1dd3d76454f068e`，窗口为 11-09 至 11-17 | 3 份记录各有 A/B 场景，保留 14 品种覆盖、费用/滑点、输入、源码和基线/出口变体身份。聚合原件未带独立持久 Run ID、逐日结算或可重放 Paper 事件，资格为已见离线研究 |
| 独立 JM 开发模型 | `subing-dev-20261104T161601`，原账户政策 `subing_development_completed_close_v1`，执行 `next_completed_1m_close_slip1_actual_knowledge_v1`，源码 `subing_model/account.py` SHA-256 `2eaf92f973d6c5b482c8bf8f300d5064ae3b93a394ad74eda9ad79db7585c8ab`。序号 2,733，尾 SHA-256 `542e7d1162b84ea42a5eb9336ba5bbd55e3dbebb7be6b4f7e32349a1ac46269f` | 11-05 00:16:07 至 11-14 02:30:18 入账，北京时间。账户执行归属 JM2701，事件同时含其他品种观察，原 JM 账户零 Fill、零持仓。已登记历史回放见下，按独立资金和版本使用 |

独立 JM 登记目录 `output/subing-workbench-20261104/registered` 保留 4 份带 `input_snapshot_hash`、`execution_facts_hash`、源码和撮合链的回放。索引 SHA-256 `9132f32dbeeafe05b5d73f9a2cc9927e93f57e63f9ddbf71ae8d242d12a29c9e`，4 个文件 SHA 均和登记一致。物理窗为 JM2505 2025-01-06 至 01-13、JM2509 2025-05-26 至 06-04、JM2601 2025-11-17 至 11-24、JM2609 2026-06-01 至 06-08。另有 `output/subing-account-33-reviewed/replay.json`（SHA-256 `494312dca5d81262edff49e33cf51b1875f5b02e851d87b1c5bbb93395286197`）以及 [账户回放的已见研究索引](subing-account-replay.md)。该回放以物理段分别起始 10 万元并标记末仓，各段不可拼成共享资金净值，回顾模型亦无当时到达时钟。

## BD、火天大有与路遥的补充原件

- **BD。** 30m 公式 `bd_dual_tranche_30m_v1`，子档 `bd_lecture_research_v1`。12-01 入库的 RB2605、UR2605 各 2 个成功，窗口 2026-01-12 至 01-30，01-05 预热。RB 每个 17 条原生 Fill（9 开、8 平），UR 各 18 条（10 开、8 平）。每个原报告 20 条结算行覆盖评价日，并保留额外日期及期末仓位。I2605 两次失败均为 `PLUS_POINT_IN_TIME_TRADING_PARAMETERS_UNAVAILABLE`。按索引中的代码、版本和结果摘要区分重复研究尝试。另检查 `output/bd-annual-study/accounts`，有 RB、UR 的 24 个场景目录，96 个物理段 JSON、96 个同名请求与 96 个检查文件。其物理段顺序看同目录 `segments.json` 的 8 段，作为专用开发资产保留。[首轮验证](bd-dual-tranche.md)
- **火天大有。** `huotian_dayou_original_v0`。10 月离线原件 `output/htdy-60m-full-replay-20261025/accepted-run/event-freeze-verification.json`（SHA-256 `ce8213b8693db09cb89a89ed01c3e3bdd8c20ef8b463ac260a8044eda6c91669`）保留 371 条冻结事件，201 条无源观察 ID，接收时点为 `UNKNOWN`。同目录 12 份模型验证项含分钟代理或 Tick L1 代理，按原窗口解释。旧 TqKq 独立核对为 11-04 22:00:05 至 11-26 15:00:15 的 2,035 次观察，计方向 134 条，原账户政策 `htdy_60m_account_execution_v2`。28 个不同原生成交身份的费用均缺，另有人工平仓命令。旧账户观察、回放代理和柜台试点各保留自己的事实身份。[火天大有执行合同](../HTDY_SIMNOW_V1.md)
- **路遥形态。** [30m 样本原件](../../services/quant-api/app/strategy_center/luyao_samples.json)包含 2025-12-04 至 12-05 的 AP、FU 两段和 2026-11-02 至 11-30 的 AP、SA 两段，合计 460 根样本 Bar、7 个记录形态。另有 [1m 探针](../../services/quant-api/app/strategy_center/luyao_flow_sample.json)，两个方向各一例。正式库 `bt_luyao_blind` 的 3 个 study 含 39 个品种窗口，`bt_luyao_pairs` 的 2 个 study 含 23 个品种窗口，均在 12-05 揭盲。按 `7b4570b485c248bfb902a3689010583a`、`6b47030a55d4400197c93b4f6a817d4b`、`7b26c0dabb6f4556bc8061ed67dc2c73` 与 `d2fe3134cd994aa68bb0bec45c0f8022`、`267dd35d6d8d4d91a681cb829920d523` 取各窗及摘要。它们具备观测和解释有效性研究入口，原生账户交易仍单列。
- **路遥机械。** `a2e275a9fa9e4e9395aef5c5e4aa818b` 于 12-05 21:26:27 完成，2025 全年共有 JM2505、JM2509、JM2601、JM2605 四物理段、243 个交易日，原生 2 OPEN、1 CLOSE、1 CLOSE_TODAY。独立抽核了两笔物理开平、60 元/点乘数、每笔费用及逐日到分一致，终仓为零。查阅 `bt_luyao_space_review` 可按同 ID 读到与原 Run 摘要匹配的 `abede1dcb31643cbd5114c554ccb75710162f62939467209dda3e3fb71917d30`。本轮保留为已见研究的工程对照。[规则与逐例研究](luyao-price-action.md)

## Shadow 与 SimNow

[策略研究登记读取](../../services/quant-api/app/strategy_center/research_records.py)所指 `~/Library/Application Support/GuiyiQuant/strategy-research-records.json` 于本次读取不存在。九策略未查到带 evidence ID、冻结公式、输入和同源前向/回放比对的 Shadow 登记原件。旧 TqKq 观察、苏冰 Paper 和柜台账户样本各自仍可追溯。

Simulation Center PostgreSQL 原件 `guiyi_simulation.accounts/readbacks/fills` 在截止前有 `simnow-first` 一个别名，未发现 deployment 绑定。观察状态最后变更于 12-10 19:45:34 为 `OBSERVER_FAILED`，既有 897 条柜台样本覆盖 4 个观察日期，首末分别为 12-01 09:58:58 和 12-10 16:01:59，北京时间。样本聚合原件的委托、成交、持仓数组合计均为零，持久成交表无记录。此读回的账户没有火天大有策略归属。

独立试点 `~/Library/Application Support/GuiyiQuant/simnow-jm-shared-pilot/jm-shared-simnow.sqlite3` 的 `events` / `cabinet_samples` 保留 JM2701 Run `subing_htdy_jm_shared_simnow_fak_v1:2026-12-08`。baseline 读回 12-08 21:02:16，执行修订 `simnow_ctp_native_minimum_v2` 的原件于 12-08 21:30:04 关联同一 Run。93 条本地事件包含 baseline、结算认领、执行修订、最小量及 89 条观察。417 条柜台样本首末为 12-08 21:02:11 和 12-09 21:57:58，原委托、成交、持仓数组累计均为零。相同试点观察可保留苏冰与 HTDY 的计算关联，对账和自然成交归属尚未发生在这些截止前原件中。

## 逐品种登记与长窗覆盖

以下逐格为 **查到的成功 Run 数 / 申报为目标长窗且有开、平原生 Fill、日结日期精确一致的成功 Run 数**。使用 [索引](phase1-strategy-run-index.tsv)按品种、策略与周期取得每个格子的 Run ID、窗口和原来源。

| 品种 | 范围 | 趋势 15m | 趋势 30m | 趋势 60m | 震荡 15m | 震荡 30m | 震荡 60m |
|---|---|---:|---:|---:|---:|---:|---:|
| AG | 现役 | 2 / 1 | 2 / 1 | 2 / 1 | 2 / 1 | 2 / 1 | 2 / 1 |
| AL | 现役 | 2 / 1 | 2 / 1 | 2 / 1 | 2 / 1 | 2 / 1 | 2 / 1 |
| AO | 现役 | 2 / 0 | 2 / 0 | 2 / 0 | 2 / 0 | 2 / 0 | 2 / 0 |
| AP | 现役 | 2 / 1 | 2 / 1 | 2 / 1 | 2 / 1 | 2 / 1 | 2 / 1 |
| AU | 现役 | 3 / 1 | 3 / 1 | 3 / 1 | 3 / 1 | 3 / 1 | 3 / 1 |
| BU | 退役 | 2 / 1 | 2 / 1 | 3 / 1 | 2 / 1 | 2 / 1 | 2 / 1 |
| C | 现役 | 2 / 1 | 2 / 1 | 2 / 1 | 2 / 1 | 2 / 1 | 3 / 1 |
| CF | 现役 | 2 / 1 | 2 / 1 | 2 / 1 | 2 / 1 | 2 / 1 | 3 / 1 |
| CJ | 现役 | 2 / 1 | 2 / 1 | 2 / 1 | 2 / 1 | 2 / 1 | 2 / 1 |
| CU | 现役 | 2 / 1 | 2 / 1 | 2 / 1 | 2 / 1 | 2 / 1 | 2 / 1 |
| EC | 现役 | 2 / 0 | 2 / 0 | 2 / 0 | 2 / 0 | 2 / 0 | 2 / 0 |
| FG | 现役 | 2 / 1 | 2 / 1 | 2 / 1 | 2 / 1 | 2 / 1 | 3 / 1 |
| FU | 现役 | 2 / 1 | 2 / 1 | 2 / 1 | 2 / 1 | 2 / 1 | 3 / 1 |
| HC | 退役 | 3 / 1 | 2 / 1 | 2 / 1 | 2 / 1 | 2 / 1 | 2 / 1 |
| I | 现役 | 2 / 1 | 2 / 1 | 2 / 1 | 2 / 1 | 2 / 1 | 3 / 1 |
| IC | 现役 | 1 / 1 | 1 / 1 | 1 / 0 | 1 / 1 | 1 / 1 | 1 / 1 |
| IM | 现役 | 1 / 1 | 1 / 1 | 1 / 0 | 1 / 1 | 1 / 1 | 1 / 1 |
| J | 现役 | 2 / 1 | 2 / 1 | 2 / 1 | 2 / 1 | 2 / 1 | 3 / 1 |
| JM | 现役 | 3 / 2 | 3 / 2 | 3 / 2 | 3 / 2 | 3 / 2 | 4 / 2 |
| L | 退役 | 2 / 1 | 2 / 1 | 2 / 1 | 2 / 1 | 2 / 1 | 3 / 1 |
| LC | 现役 | 3 / 0 | 3 / 0 | 3 / 0 | 3 / 0 | 3 / 0 | 2 / 0 |
| LH | 现役 | 2 / 1 | 2 / 1 | 2 / 1 | 2 / 1 | 2 / 1 | 2 / 1 |
| M | 现役 | 2 / 1 | 2 / 1 | 2 / 1 | 2 / 1 | 2 / 1 | 3 / 1 |
| MA | 现役 | 2 / 1 | 2 / 1 | 2 / 1 | 2 / 1 | 2 / 1 | 3 / 1 |
| NI | 现役 | 2 / 1 | 2 / 1 | 2 / 1 | 2 / 1 | 2 / 1 | 2 / 1 |
| OI | 现役 | 2 / 1 | 2 / 1 | 2 / 1 | 2 / 1 | 2 / 1 | 3 / 1 |
| P | 现役 | 2 / 1 | 2 / 1 | 2 / 1 | 2 / 1 | 2 / 1 | 3 / 1 |
| PB | 退役 | 2 / 1 | 2 / 1 | 2 / 1 | 2 / 1 | 2 / 1 | 2 / 1 |
| PF | 退役 | 2 / 1 | 2 / 1 | 2 / 1 | 2 / 1 | 2 / 1 | 2 / 1 |
| PG | 退役 | 2 / 1 | 2 / 1 | 2 / 1 | 2 / 1 | 2 / 1 | 2 / 1 |
| PK | 现役 | 2 / 1 | 2 / 1 | 2 / 1 | 2 / 1 | 2 / 1 | 2 / 1 |
| PL | 退役 | 2 / 0 | 2 / 0 | 2 / 0 | 2 / 0 | 2 / 0 | 2 / 0 |
| PP | 现役 | 2 / 1 | 2 / 1 | 2 / 1 | 2 / 1 | 2 / 1 | 3 / 1 |
| PR | 退役 | 2 / 0 | 2 / 0 | 2 / 0 | 2 / 0 | 2 / 0 | 2 / 0 |
| PS | 现役 | 3 / 0 | 3 / 0 | 3 / 0 | 3 / 0 | 3 / 0 | 3 / 0 |
| PX | 退役 | 2 / 0 | 2 / 0 | 2 / 0 | 2 / 0 | 2 / 0 | 4 / 0 |
| RB | 现役 | 2 / 1 | 4 / 1 | 2 / 1 | 2 / 1 | 3 / 1 | 2 / 1 |
| RM | 退役 | 2 / 1 | 2 / 1 | 2 / 1 | 2 / 1 | 2 / 1 | 3 / 1 |
| RU | 现役 | 3 / 1 | 2 / 1 | 2 / 1 | 2 / 1 | 2 / 1 | 2 / 1 |
| SA | 现役 | 2 / 1 | 2 / 1 | 2 / 1 | 2 / 1 | 2 / 1 | 3 / 1 |
| SC | 现役 | 3 / 1 | 3 / 1 | 3 / 1 | 3 / 1 | 3 / 1 | 3 / 1 |
| SF | 退役 | 2 / 1 | 2 / 1 | 2 / 1 | 2 / 1 | 2 / 1 | 3 / 1 |
| SH | 现役 | 2 / 0 | 2 / 0 | 2 / 0 | 2 / 0 | 2 / 0 | 2 / 0 |
| SI | 现役 | 2 / 0 | 2 / 0 | 2 / 0 | 2 / 1 | 2 / 1 | 2 / 1 |
| SM | 现役 | 2 / 1 | 2 / 1 | 2 / 1 | 2 / 1 | 2 / 1 | 3 / 1 |
| SN | 退役 | 2 / 1 | 2 / 1 | 2 / 1 | 2 / 1 | 2 / 1 | 2 / 1 |
| SR | 现役 | 2 / 1 | 2 / 1 | 2 / 1 | 2 / 1 | 2 / 1 | 3 / 1 |
| SS | 退役 | 2 / 1 | 2 / 1 | 2 / 1 | 2 / 1 | 2 / 1 | 2 / 1 |
| TA | 现役 | 2 / 1 | 2 / 1 | 2 / 1 | 2 / 1 | 2 / 1 | 3 / 1 |
| UR | 现役 | 2 / 1 | 2 / 1 | 2 / 1 | 2 / 1 | 2 / 1 | 2 / 1 |
| V | 现役 | 2 / 1 | 2 / 1 | 2 / 1 | 2 / 1 | 2 / 1 | 3 / 1 |
| Y | 退役 | 2 / 1 | 2 / 1 | 2 / 1 | 2 / 1 | 2 / 1 | 3 / 1 |
| ZN | 现役 | 2 / 1 | 2 / 1 | 2 / 1 | 2 / 1 | 2 / 1 | 2 / 1 |
