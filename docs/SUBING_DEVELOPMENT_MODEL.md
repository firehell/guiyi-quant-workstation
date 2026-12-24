# 苏冰 15 品种共享 Paper 模型

苏冰唯一的现役策略是 15 品种共享资金组合。`/strategies/subing_portfolio?section=simulation` 读取同一份已提交账户快照，按运行编号、账本序号和完整账户政策核对。心跳过期、范围交接或身份不符时，策略页不展示当前余额和成交。
`/research/subing-decision` 显示持续模型及按登记结果原范围读取的历史回放。[V5 原版独立账户研究](research/subing-v5-revision.md)已归档，原有空头过滤与仓位规则没有加入共享 Paper。
独立 JM 开发模型及旧 14、16 品种组合的运行入口已退役。旧 run、不可变事件、研究结果、资金和持仓保留原归属。
本模型只读取既有 completed ObservationStream，不新增 Market 订阅、Alert Scope、通知或 Broker 订单，始终 `auto_order=false`。
快期历史证据按退役前身份保留。苏冰共享 Paper 使用独立账户、资金、仓位、成交与策略记录。

## 课程复刻研究

离线研究只沿用一套 60 分钟规则。以[分周期盈利保护](research/subing-quality.md)的 `far_before` 为对照，下一次只验证一个变化（`skip_surge`）。当普通顺势信号的成交量达到或超过前一根的三倍时，放弃这次入场。日内短做和放量延伸保持原判。这个过滤条件来自历史回测后的归因，尚未得到独立样本验证。

用已完成的 60 分钟收盘判断方向，EMA21 上方只看多，下方只看空，碰线不做。收盘须突破前四根的同向极值，再结合交叉、日线、开盘区间、交易空间和风险条件区分三类机会。

| 入场类型 | 处理方式 |
| --- | --- |
| 日内短做 | 近交点、非延伸、至少两倍前量才可试一手。尾盘不开新仓，日内清仓，不交日线。 |
| 普通顺势 | 按 60 分钟管理。待验的三倍量过滤只作用于这一类，放弃的信号不改做日内。 |
| 放量延伸 | 同时达到前根量和此前 20 根成交量中位数的三倍才可试一手。交接前首次反向收破前根极值就退出，交接后按日线管理。 |

[回测中心逐项结果与复算入口](research/subing-breakout.md#事后补验结果)按品种独立核算。两个历史窗口、两档滑点下，过滤后净胜率和已平净额都提高，但只有生猪四组已平净额都为正，且生猪后窗一跳的盈利几乎都来自一笔交易。迁移组未触发该过滤条件。暂不据此确定品种名单或修改共享 Paper。

[课程原件核对](research/subing-course-replication.md)、[动态决策推演](research/subing-dynamic.md)和[14 张图的批注复核](research/subing-breadth.md#入场方向与持仓批注)保留当时的依据。后续先自动核对本周期均线，只集中提交仍需人工判断的图。

### 60 分钟独立验证预登记

[登记文件](../data/research_protocols/subing_60m_2027.json)只比较上述两组。既有历史已见或无法证明独立，[2027 年第一季度已有用途](research/subing-quality.md#结果)。选随后两个完整季度，增加闭合样本，减少因单季交易稀少无法评价的风险。按中国交易日纳入 **2027-04-01 至 2027-09-30**，包含归属首日的夜盘。两季合为一个窗口，末日结算后一次评价。不得依据中途表现缩放日期、更换品种、重调规则或提前看成绩。

- 20 个品种各自 100 万元，空仓、无未决意图起步，实月同合约预热，沿用原来的手续费、换月与下一可执行分钟成交规则。各跑原组与过滤组，单边 1 跳为主，2 跳做压力测试，合计 80 个独立回测账户。期末持仓估值与已平交易分列。
- 按[第一阶段评价协议](research/phase1-evaluation-protocol.md#c4--样本划分与防过拟合)，主检验只取 1 跳下每日 20 品种等权的日结收益率差，含空仓日。每组至少 30 轮已平且连续配对至少 60 个交易日，断档或常数序列不给确认性结论。品种分项各自标记样本量。两档都要影响实际闭合交易，提高净胜率、已平净额与含未平净额，两种盈利品种数均须增加且过半。过滤组两种净额均须为正，回撤中位数不增，去最佳品种后两种净额、另去最大盈利单后已平净额仍为正。
- 遵守[前向窗口和解封条件](research/subing-phase2-sample-split.md#前向窗口和解封条件)。首个交易日最早时段前须有可独立核对时间的代码与登记原件。逐日保留当时的主力映射、交易时段和实时原件，核验未提前访问结果的记录。最后按实际输入绑定两组回测编号和日结。缺证时保留缺口，盘后修订不能补证实时可知性。

下列命令依次核对登记、复查已公开的 300 日与 484 日账户、用回测中心重演铁矿石的四个历史账户。`forward` 是已开封历史目录名，日期为 2024-07-01 至 2026-06-30。三条命令均不能解封新窗口。

```sh
services/quant-api/.venv/bin/python scripts/run_research.py scripts/research/subing_prospective.py check
services/quant-api/.venv/bin/python scripts/run_research.py scripts/research/subing_prospective.py history
services/quant-api/.venv/bin/python scripts/run_research.py scripts/research/subing_prospective_pilot.py forward i
```

[原件留存工具](../scripts/research/subing_prospective_capture.py)只提供手动入口，不注册消费者、不计算策略、不启用定时任务。按[离线研究说明](DEVELOPMENT.md#离线批量研究)，从开发工作区用同一启动器加 `--frozen-root` 指向登记提交的固定副本。保留该副本中 `output/subing-prospective-2027/observations/` 下的逐日原件。后续代码变更不可重签覆盖本登记。

1. 当日主力映射就绪且最早时段尚未开始时，运行 `scripts/research/subing_prospective_capture.py --day YYYY-MM-DD --preopen`。盘前快照记录数据库时钟、20 个品种的主力实月、日历和时段。当日有夜盘时须在夜盘前留存。
2. 全部收盘 30 秒后、Redis 三天保留期内，运行 `scripts/research/subing_prospective_capture.py --day YYYY-MM-DD`。核对盘前归属、逐条索引和聚合一致性，保留当日 1 分钟和 60 分钟原件、来源代次及缺口。缺少盘前快照不可从盘后补签。

真实前向另有两项待核。其一，收盘后 2 秒是旧模型的可用时间假设，Redis 入流毫秒只能给出下界。即使毫秒相等也不能证明及时收到。旧回放的分钟时间不能代替实时确认与接收时刻，需用原始时钟逐项证明决策和成交顺序。其二，只订阅当日主力，换月另列旧实月待核清单，仍须取得旧约执行数据、同合约预热与逐日成本证据。缺证不能用新主力价替代。留存工具尚未接通前向账户执行，也不证明未提前查看结果。

## 焦煤独立研究

策略页已有的焦煤 JM 双向 V5 + ATR（`subing_jm_v5_atr`）保留为历史比较基准。15 分钟入场，30 和 60 分钟趋势至少一个支持，另一个不反向。空头还需同一实月严格在先的牛哇 60 分钟蓝色趋势。只在新开仓时检查已完成 5 分钟 ATR14 与收盘价的比值，高于此前 60 个比值的中位数才通过。沿用原研究的预热和未知处理，退出不受此过滤影响。

研究账户独立使用 100 万元和每次 4 手，回测中心按实月下一可执行分钟开盘撮合。2023 年至 2026 年一季度是开发窗。2022 年历史留出两档成本均亏损，仅 18 笔闭合，少于预设的 30 笔。两个窗口分别读回，单边 1 跳为主，2 跳为压力测试。策略详情的研究编号不能作为 Paper 运行编号。

原版、V2/V7、单向、多品种及其他过滤方案退出候选。Original、Adaptive 和早期实验只保留历史依据及现有依赖。旧独立派发入口已关闭，历史报告中的派发命令仅适用于当时提交。保留原始 Run、成交、日结和历史复核。15 品种共享 Paper 原账继续运行，不继承研究收益、手数或规则。

[选品、入场和持仓复核](research/subing-atr-validation.md)记录当时两档成本的原生对照与 20 品种历史归因。共享账户继续采用原政策。

从开发仓库读回焦煤研究的四个固定 Run，校验原件和日结权益。缺失或身份不符即停止，不新建回测。

```sh
services/quant-api/.venv/bin/python scripts/run_research.py scripts/research/subing_jm_atr.py
```

## 范围、资金与时序

`guiyi_quant.trading_universe.TRADING_PRODUCTS` 提供现役范围 `shared_fifteen_products_v2`，顺序为
JM、LC、RB、SA、FG、MA、EC、V、TA、UR、SH、SC、CJ、OI、I。
现役政策身份为 `subing_portfolio_one_lot_v3`，100 万元共享初始资金、每品种最多一手、单笔预算 5000 元、
组合日亏预算 20000 元、保证金上限 70%。同刻先处理退出，再按固定品种顺序分配新增风险。
旧 16 品种政策 `subing_portfolio_one_lot_v2` 与旧 14 品种结果保留原身份。

记录真实启动时刻。启动前历史和完成观察只用于指标预热，不恢复历史持仓或补开旧信号。
新实时账本 `subing_portfolio_minute_journal_v2` 使用 `strict_after_pending_and_current_facts_capture_v1`：
成交Bar必须严格晚于原意图的实际知识时点与当前执行事实captured_at两者；较晚才获知的当日约束不能回填此前收盘价。
事件保存执行事实的canonical内容 `payload_sha256`、捕获时间和费用来源；旧v1事件按原身份重放，不回写。
实际知识边界之后的下一合规 completed 1m 收盘使用不利1 tick撮合；分别保留决策Bar、成交Bar、
实际确认/处理时刻和物理合约。检查成交量、OHLC、涨跌停、手续费、保证金及保护退出；不回填开盘价成交。

1m、30m、60m按权威Session核对下一预期端点，同端点先60m、30m再1m。
新交易日使用MDS完整前一交易日的物理指标前缀，不跨品种、跨合约、跨周期替代。
缺口、过期游标、原件冲突、换月或执行事实不足时停止相应提交，保留账目及退出义务，不重置账户。
旧物理合约持仓不能按新主力价格退出或自动搬仓。跨日仍持仓但没有当日可信事实/mark时，保留旧估值时间并暂停组合新增风险，保护退出继续；空仓品种不因此阻断其他品种。

## 持久化与恢复

继续使用本机独立 `guiyi_subing_development` 数据库的既有ModelStore，不迁移其他生产业务表。
run identity、政策、原输入、当时执行事实、真实知识时间、决定、模拟成交、状态及hash链一起保存。
事件不可UPDATE/DELETE/TRUNCATE，运行identity不可改写；sequence、进程排他锁和单worker advisory lock防止并发写入。
重启从原 run 完整重放并逐事件核验投影。提交结果不明时先读回，失败的内存对象停止消费。
运行代码的源码哈希必须与旧 run 身份逐项匹配。策略退役涉及共享源码路径和哈希清单，进行中的 run 继续使用原精确发布副本。
新源码接管前需单独验证从原事件重放及账目一致性，并按既有账本身份合同处理。旧范围仍被正式绑定时，
状态为 `SCOPE_HANDOFF_PENDING`，等待核对旧仓、未决意图、退出义务与估值证明。

原始观察无从补证时，空仓且无未决意图、估值缺口或退出义务的已完成日可成为新运行的封存前序。
先核对现役及保留的原始流和归档，再从旧源码执行 `scripts/ops/macos/prove-subing-paper-restart.py`，显式绑定缺失交易日。
新 worker 在写入前重新核对旧账本序号、尾哈希和投影，证明缺失交易日紧接旧账本，并用正式完成流检查缺口。
仅在后续交易日的 15 品种预检通过后建立新 run。`--restart-from-proof` 经 `install-subing-paper.py --restart-proof` 传给 worker。
验证证明、数据库唯一链头及正式流缺口后，先移除匹配的旧活动指针，等待期间按未建账展示。中断后由同一证明重新核验，提交后丢失指针时只恢复已存在的后继。建账前再次核对证明、前序、链头和登记。
完成流只读 `market-minute.env` 绑定的正式分钟库，必须与执行事实采集的 `project.env` 共用数据库和 Canonical 根。实时执行事实采集不占用离线研究名额。
配置文件留在私有目录并保持 0600。旧 run 保留其账本身份、资金、收益和估值时间，新 run 记录前序身份并使用独立资金起点。

私有运行状态独立于发布树：`~/Library/Application Support/GuiyiQuant/subing-paper`。
其中数据库连接权限0600，active指针、心跳和逐品种facts登记随原run保留；发布切换不移动或重置原账本。
旧JM的启动器、托管器和 `/api/v1/subing-model/status` 返回明确退役状态，不再消费旧账户。

## 当日执行事实

首次创建前，15 品种必须全部通过精确 rank1、Session、完整物理预热和当前执行事实检查。
其中无夜盘品种在新交易日尚无合法快照时，组合保持NOT_STARTED/等待事实，不能以旧日事实或虚构余额启动。
启动后缺事实仍保护原run，不因单次采集失败创建新run。

复用 `scripts/research/subing_model_facts.py` 的 `rqdata_current_constraints_model_fee_v2` 采集器。
参数不传日期读取当前有效分支并核对交易日；昨结算和涨跌停只取同物理合约当前快照的静态字段，
用权威Session包络验证来源，不用快照last/OHLC生成策略输入或成交。
每品种/交易日最多三个持久slot、每attempt最多六次逻辑provider调用；UNKNOWN/失败attempt不重跑。
成功资产以绝对路径和SHA登记逐品种facts index，登记可恢复但不重复provider请求。

首次建账时，等全部品种开盘满一分钟、预热及正式完成流前缀通过，并且每个品种都有已确认分钟线，才开始第一次采集。
每品种最多三次。采集器明确返回失败后，第二次距首次至少 4 分钟，第三次距第二次至少 15 分钟，限本交易日该品种交易时段内。
迟到、休市或重启不跳过未使用次数，结果不明时停止该品种后续采集。已建账组合仍按各品种原时段独立采集。

费用身份保持 `current_complete_else_previous_trading_day_v1`：优先完整当日手续费；不足时仅取同物理合约、
权威前一交易日完整开/平/平今四字段整组替换，不混用、不搜索更早日期。当前保证金及价格约束不能回退。
费用假设及真实来源日期进入不可变输入，不能称为已知当日费率，既有事实不回写。

## 托管、检查与只读页面

正式exact-tag代码安装唯一 `com.guiyi.quant-subing-paper`，旧 `com.guiyi.quant-subing-development-model` 停用。
持续托管按权威日历/Session准备下一交易日，读取既有完成流，单owner管理原共享run；
闭市等待与输入不足不表示业务已就绪。心跳、run推进和自然业务分别验证。

```sh
PYTHONPATH=.:services/quant-api:packages/quant-core services/quant-api/.venv/bin/python \
  scripts/ops/macos/install-subing-paper.py --root /absolute/exact-release-root
# 首次安装时显式传已有私有数据库连接文件；不打印连接内容
PYTHONPATH=.:services/quant-api:packages/quant-core services/quant-api/.venv/bin/python \
  scripts/ops/macos/install-subing-paper.py --root /absolute/exact-release-root \
  --database-url-file /absolute/private/database.url --install
```

`GET /api/v1/subing-portfolio/status` 和 `/history` 只读快照，不在HTTP中建表、创建run、捕获行情或驱动模型。
无 active 且无启动心跳时显示 NOT_STARTED，未知权益显示未知。首次建账前，缺日历、主力映射、正式观察前缀或当日执行事实时，由同一进程在原门槛内等待。正式观察前缀缺失时先等待原件，避免消耗执行事实采集次数。心跳陈旧时显示 STALE_OR_STOPPED，保留最近可读的启动状态码和心跳时间。读取失败返回 503。
历史回放使用独立登记和原政策身份。历史 API 展示经核验的结果、登记时的成员列表和政策，旧 14 或 16 品种结果保留其历史标签。

15 品种的 OOS、自然成交、跨日与长期运行各需对应的新证据。
实际启动、自然信号/成交和待验事项只记录在 `STATUS.md`。

## 15 品种组合历史回放

在仓库根目录显式指定已冻结的 15 品种执行事实和新输出路径。命令经 MarketDataService
只读核对同物理合约的行情、交易时段与证据，随后生成带输入和源码哈希的回放原件。

```sh
PYTHONPATH=.:services/quant-api:packages/quant-core services/quant-api/.venv/bin/python \
  -m scripts.research.subing_portfolio_replay --facts-dir /absolute/frozen/facts --output /absolute/new/result.json
```

工作台读取独立登记的结果和 SHA。缺少任一品种的必要事实时保留缺口。

### 2026-12-23 SH2703 断档接续

`subing_observation_gap_carry_v1` 仅适用于已核验的第 868 条原账本尾部。
核对原代码、事件链、完整投影、未决动作、V2705 一手多仓和新代码摘要后，收盘至下一场前
在原 Run 原子追加一条断档事件。它记录 22:31 到日盘收盘未处理的 465 个组合分钟批次。
不生成行情、收盘事件、开盘检查、交易决定或成交。保留原仓、成本、保护义务和最后估值时间。
中断连续统计、旧入场窗口和未完成开盘观察，直至下一场用正式完成分钟和当日执行事实恢复管理。
缺少新估值时屏蔽权益及保证金，断档日不作为完整日。其他缺口和持仓换月仍停止并待核验。

### 2026-12-24 夜盘确认超时

同一 Run 在第 982 条后空仓且无未决动作。V2705 在北京时间 12 月 23 日 22:54
结束的分钟于 22:54:33 确认，保留原件，禁止用于实时交易。仅在核对两段事件链、
原投影、写入代码及当晚 1,607 条相关完成流原件后，允许在夜盘收盘至日盘开始之间
原子追加一次 `subing_flat_night_interruption_v1`。22:54 至 02:30 共 217 个组合分钟批次
不补决策、成交或推送。原始时间和已发生成交保留，两个断档日分别标为不完整。
合格的 30、60 分钟线只用于恢复指标，日盘首个候选端点为 09:01，仍须通过正式实时资格、
完整批次与执行事实校验。其他迟到事件不适用此规则。
