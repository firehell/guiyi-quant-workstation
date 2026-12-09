# Market Foundation 独立运行与发布设计

> 历史候选设计。Tick 采样、聚合与接管仅作取证参考。正式分钟来源运行方式见[部署合同](../../../deploy/README.md#正式分钟来源接管)。

## 1. 起点和事实源

设计核对点为本地 develop 提交 `dd26f5e08`。该提交的组件声明是 0.1.7，本地已有的 `market-foundation/v0.2.8` 对应提交 `70724ec49`。两者是源码比较起点；实施时另查正式发布记录和各服务的实际绑定。对比选中源码、已发 Market 修复和现役服务所用修复后再确定新组件身份，不按数字大的一侧覆盖另一侧。[版本声明](../../../services/quant-api/app/market_version.py) · [部署合同](../../../deploy/README.md#market-foundation-独立发布)

| 已有入口 | 实施时需要覆盖的事实 |
|---|---|
| [Market 构建脚本](../../../scripts/ops/macos/build-market-foundation.sh)及 [API 项目](../../../services/quant-api/pyproject.toml) | 现有 `--data-only` 校验正式 tag 和发布根，用 API 锁同步 API 虚拟环境，另校验 headless vn.py wheel；无参脚本还构建 Web。 |
| [运行入口](../../../services/quant-api/app/runtime_entry.py)及[组件服务集合](../../../services/quant-api/app/market_release_identity.py) | market-feed、live、after-market、late-provider-recovery、weekly-audit；周审计含 scheduled 调用形式。可选服务的安装和启用取决于现役绑定。 |
| [服务启动脚本](../../../scripts/ops/macos/run-local-service.sh)、[稳定分派器](../../../scripts/ops/macos/runtime-service-dispatch.sh)及[部署计划](../../../services/quant-api/app/runtime_bindings.py) | 分派器按发布根找启动脚本。启动脚本选 API Python。启动、绑定代码参与共享指纹；未知文件保守影响全部服务，当前 Market 私有发布识别的是明确归属的文件。 |
| [盘后任务](../../../services/quant-api/app/runtime_entry.py)及[Plus 日更](../../../services/quant-api/app/backtest_center/plus_bundle_daily.py) | 正式归档成功后才调用 Plus，校验 after-market owner、API 绑定、配置和写入锁。Plus 有独立结果，异常可能只出现在子结果中。 |

## 2. 第一步：在候选目录建立独立环境

**构建单元。** 新增 `services/market-foundation/pyproject.toml` 和同目录 `uv.lock`，环境置于候选根的 `services/market-foundation/.venv`。通过专用旁路构建入口调用；首批可用同目录独立脚本，现有脚本的无参、`--data-only` 和正式 tag 校验语义均保留。候选源码取自明确的干净提交，研发验证无需先发布 tag。将实际需要的 Python 版本、直接依赖和延迟导入列入核验；固定 rqdatac 与 headless EventEngine 的适用版本、wheel 哈希。如入口需要 Quant Core，安装并核验固定 wheel，避开 API 项目现有的 editable 路径。共享第三方库优先沿用基准版本，逐项解释必要差异。

**源码装配。** 第一步从精确、只读候选源码根加载现有 `app` 实现，可以使用该根的 `services/quant-api` 源码路径。运行依赖全部来自 Market 环境；禁止借用 API 虚拟环境、用户 site-packages 或其他工作树。选取该布局是因为 [PROJECT_ROOT](../../../services/quant-api/app/core/env.py) 目前由模块路径推导，运行还会读取仓库内的品种列表等资源。校验 Python 前缀、模块来源、资源根和制品身份。首次隔离不复制一套行情实现；后续拆包必须随包验证资源定位和消费者。

**旁路与现场隔离。** 构建或启动前解析实际路径，拒绝占用任一现役服务绑定根或指向其环境的链接，无法查明绑定时停止。测试进程只获得白名单环境、私有临时运行目录、专用 PostgreSQL 及独立 Redis 实例；校验 Canonical 与状态目录实际位于沙箱内，并排除源码根自动加载正式 dotenv 的路径。阻断外部行情连接、账户、通知和正式子任务，五类入口仅在隔离装配中触达代表性工作分支，不能为做 smoke 裸跑正式启动器。现场只读观察由候选进程之外的既有查询工具完成。[原隔离复演](../guiyi-v2-market-foundation/cutover.md) · [验证入口](../../../TESTING.md)

**对照方法。** 先用同一候选源码分别搭配已证明的基准依赖和新锁，控制变量；有现役源码差异时再单独比对。输入固定到物理合约、交易日、Session、rank1、源记录摘要、起始游标与累计量基线。以既存真实原件重放同一批次，比较端点集合、OHLC、量额与持仓量（按原口径）、完成状态、业务身份、顺序及末水位。重启前后应与一次跑完的结果一致。进程 PID、采样墙钟、不同隔离实例分配的技术标识独立记录；涉及当时可知性的确认时序和重复判定仍需验证。日盘、夜盘跨日、休市边界、源缺口与重启分别标明是真实样本或隔离场景。原仓库的[采样说明](../guiyi-v2-market-foundation/evidence/tick/README.md)包含摘要和合成容量数据；先证明原件可读且哈希匹配，缺哪一类真实样本就列为待验。第一步不为补证连接生产或发起新订阅。

**通过条件。** 在无 API 环境的干净候选树完成两次锁定安装，比对依赖版本、制品摘要及导入来源。验证五类入口（含周审计调度别名）、懒加载工作分支、缺依赖显式失败、源与完成流回放、隔离归档及 MDS 读回；测试基线与候选使用独立的相同初始状态。盘后另断言归档成功后触发 Plus、归档失败时跳过、Plus 失败与归档结果分别呈现，所有写操作仅在隔离目标。重现实机约束需要的集成测试跳过时，标明未证范围。

**行情连续性。** 在候选构建前后读回正式绑定的 root/tag/commit/generation、常驻 Feed/Live PID 和 owner；调度任务以启用状态、调度与最近结果核验。用当日实际订阅、Session 与 rank1 固定逐合约预期范围，比对 source、completed 两条流的进度、已存在的首缺、观察期间新增的缺口或重复，不用全局 tail 代替逐合约证明。盘后核对同交易日、同范围的归档凭证及 MDS 可读窗口。尚未开盘或归档未到时分别记录“工程通过”和“自然窗口待观察”；既有缺口保留原因，未知缺口不得写成连续。旁路失败时只停候选并保留差异，现役无须恢复。

**可复用的测试入口。** [运行入口测试](../../../services/quant-api/tests/test_runtime_entry.py)已有导入与 Feed 分派检查；[Tick 运行](../../../services/quant-api/tests/data_foundation/test_tick_runtime.py)、[观察流](../../../services/quant-api/tests/data_foundation/test_observation_stream.py)、[隔离 PostgreSQL 盘后提交](../../../services/quant-api/tests/data_foundation/test_after_market_closeout_postgresql.py)和 [Plus 包更新](../../../services/quant-api/tests/backtest_center/test_plus_bundle_update.py)提供针对性回归。用候选解释器启动待验子进程，测试工具可留在独立开发环境。回放时为基准和候选提供相同起始快照或两份等价的一次性实例；串用同一已推进的 Redis 或 Catalog 会使第二轮读取错误水位。

Live 内部还有[主力切换历史准备线程](../../../services/quant-api/app/market_data/contract_preparation.py)。旁路复演用固定日切需求、隔离 Catalog 与冻结来源触达这一分支，检查维护锁、请求前预算预留、attempt 和中断后的 `READBACK_REQUIRED`。冻结输入无法覆盖的供应商分支列为未证；即使没有正式 Tick 连接也必须证明此线程无法下载或写生产 Canonical。

## 3. 第二步：按绑定采用环境，完成首次交接

解释器随服务的精确发布根和已核验制品选择。复用服务绑定及原 CAS（校验旧值后原子切换）机制，缺失身份或环境时拒绝启动。沿启动、只读预热、候选进程、定时任务及恢复逐条检查，包括 [cohort 预热](../../../services/quant-api/app/runtime_market_cohort_host.py)、[macOS 适配](../../../services/quant-api/app/runtime_market_macos.py)、[Feed 恢复](../../../services/quant-api/app/runtime_feed_session_recovery.py)。区分部署控制器自身的 Python 与被接管数据服务的 Python；非 Market 服务仍按其绑定定位，不全局替换路径。

首次采用改变 launcher 或共享指纹，按发布时实际影响选择协调发布。现有连续交接只接受相等的共享合同指纹。新增项目或构建文件在现有归属规则中可能影响全部服务，第一步的源码提交不能据此直接执行上线；第二步为实际使用方验证归属，未知变更仍保守处理。回归包括锁单改、私有实现、纯 Web 改动、共享合同变更和未知路径。将制品及 SHA、Market tag/commit、应用采用的精确组件写入既有 release-manifest；软件发布不改变 Catalog 指针。安装后读回实际解释器、模块来源和有效绑定。

制品从精确源码、Market 锁及校验过的依赖包重建，在目标发布根创建专属环境；不复制带有旧绝对路径的虚拟环境。工作站继续引用同一 Market 组件身份。构建、清单和服务预检核对同一组输入与哈希，运行后从进程读回实际来源。Market 安装、加载及读取历史数据可脱离正在运行的 Web/API；本机 PostgreSQL、Redis 和数据盘仍为明确的运行依赖。

首次交接前，在隔离拓扑关闭 Web 和 API 前台并确认端口无人监听。保留隔离库、Redis、固定输入、运行绑定与本地数据盘，从冷态按目标绑定启动 Feed 和 Live，输入已捕获的数据，到指定游标停止并重启，逐合约验证继续完成分钟线且无漏重；再运行隔离盘后归档，从独立进程调用 MDS 读取该日对应窗口。Plus 需要的 API 绑定文件及其执行前提单列。这个用例专门验证工作站停机时 Market 仍可启动和恢复，避免只验证原先已经运行的进程。

盘后有一项跨中心写入依赖。首次采用前，沿既有归档成功分支在隔离目标证明 Plus 更新与现役 API 的锁检查可用，分别核验两种结果。目标是保留已有触发时机、幂等边界与失败可见性。若独立运行需要解开调用，采用既有归档凭证作为回测侧输入，由经证明的现有回测执行边界承接日更，先证明领取、防重、在途保护和重启续接。接管尚未证明时保留原盘后绑定，不得静默删除调用、绕过 owner 校验或新增第二个写入者。

正式交接只涉及实际启用且受影响的服务。执行时从受测发布树按[部署入口](../../../deploy/README.md)针对现役拓扑生成只读计划。核验交易时段、旧 Feed 心跳及会话、订阅、末 source/completed 记录、各实际消费者游标与未决写入。盘后核对维护锁、最近提交/清理凭证、迟到任务及既有一次重试状态。共享合同切换先停齐受影响的旧服务并证实退出；在权威 Session 静默窗口，确认旧写入者释放后按原生计划的依赖顺序接管，不并行连第二条正式行情源。保留未受影响服务绑定及已关闭可选项。

交接中止依原生恢复入口：CAS 前失败且旧前像可证明，取消本次交接并核对原 owner 续接；CAS 是否提交未知时，只读核验绑定、进程、journal 尾与消费进度，保留原 attempt；已证明提交后按新代次前向恢复。遇到 Canonical/盘后提交未知同样先读回，不重发归档、重置游标或把盘后修订补成盘中事件。首次实际接管另验下一有效 Session 的逐合约首个合格端点与其后连续窗口，并读回盘后凭证、Catalog 和 MDS。所有结果按实际窗口注明。

Live 停驻前另查 `contract_preparation_v1` 的在途单元、维护租约、预算和持久 attempt。让正在提交的安全单元完成；若有中断或提交结果不明，保护原身份和预算，由独立新事务查明结果，沿[已有准备合同](../../../docs/DATA_CENTER.md#正常主力切换的历史准备)处理。源流游标稳定不能证明这项历史写入已经结束。

## 4. 第三步：验证两个独立升级方向

沿用 [MDS 历史查询合同](../../specs/market-series-query/spec.md)、既有 completed 观察入口和[Canonical 存储合同](../../specs/canonical-market-storage/spec.md)。下游读取物理合约、交易日、端点、确认时间、质量/缺失和历史修订。预览与 completed 分开，夜盘和换月以 Calendar/Session/MainContractMap 解释。已有回测引擎的专用 Plus 数据包继续按其合同取数；检查的是与 Market 的已声明交界。按真实消费者检索直读 provider、glob、复制 resolver 或绕过确认状态的调用，只收敛违反既有合同的入口。

| 场景 | 计划和现场应分别证明 |
|---|---|
| 兼容的纯 Web/API 应用发布 | 计划排除全部数据服务；应用实际换版，常驻行情 PID、绑定、写入者保持，按自然时段验证行情推进与盘后归档。 |
| 仅数据实现升级且业务合同相同 | 计划只涉及实际依赖该实现的服务。数据版本可从现场读回，已锁定的旧消费者从原游标继续读取，相同修订的历史窗口和 completed 身份一致。 |
| 改 Bar、Session、rank1、Redis/journal、Catalog schema 或凭证 | 识别所有读写方和不兼容版本，拒绝私有实现发布路径；按原生协调发布流程验证，没有足够兼容证据时停在只读计划。 |

保留四类身份：Market 软件 tag/commit/制品、每服务实际绑定与代次、数据合同语义版本、不可变 Parquet SHA 与 Catalog 修订指针。同一软件可发布新数据修订；旧观察、策略决定及历史研究输入保留原身份。

**应用发布的额外反例。** 在当前实现中，Plus 写入会逐字节核对两个发布根内的 `api/backtest_center.py`、`backtest_center/plus_bundle_access.py`、`backtest_center/worker.py` 和 `backtest_center/store.py`。即使接口和行情均兼容，单改其中一项仍可能导致 `PLUS_BUNDLE_API_LOCK_UNAVAILABLE`。预检应把这类改动识别为需要协调的影响，除非已按第二步证明回测侧独立承接。纯应用发布的正例需读回下次到期且已配置的 Plus 子结果；未配置或未到期按原状态单列，不能用 Market 归档成功补证。

## 5. 第四步：诊断与恢复

复用[数据中心](../../../docs/DATA_CENTER.md)、[精确窗口覆盖变更](../expose-contract-data-coverage/proposal.md)和[运行进度变更](../trace-operational-business-progress/proposal.md)的读面。给定品种、物理合约、交易日和端点，依次查供应商可用证据、接收记录、完成事件、归档凭证/Catalog、MDS 和消费者游标。每阶段显示最后已证时间、来源与缺失原因；证据不足时明确未知。运行状态可经现有只读工具独立查询，Web 只展示结果。

用已捕获输入分别复演断线重启、单品种缺口、供应商晚到和归档结果未知。依既有锁、重试上限、幂等身份、质量校验和独立读回区分可续跑与必须停止的状态。核实后的 RQData 历史修订按既有历史发布链处理并重算受影响派生周期，盘中 Tick、事件和决策保留原件。备份恢复演练在隔离位置验证同一修订的 Catalog 指针、Parquet 内容和 MDS 读回。此步不另建数据仓库、自动调度或修复权威。

### 历史未知项的隔离交接

本次授权范围固定为现役准备账本绑定和 16 个原始需求与周期。校验覆盖每条完整身份、当前状态、预留计数和 attempt 历史。只允许历史记录随已验证的目标进程继续保留，逐条保持 `READBACK_REQUIRED`，同合约同源周期仍由已有依赖门禁阻断。缺记录、篡改、额外未知、在途或候选保护代码不一致均拒绝交接。运行侧在任何准备计划前校验留存，同一绑定的缺失文件视为无效。旧账本已过期的日汇总保持缺省，单元内 45 次来源请求额度和 4,926 根预期 Bar 的原预留保持。

### 使用现役单连接采样

Feed 候选从现役源码派生，仅变更 Tick 收包旁录和组件版本。发布控制器单独验证，对所有启用的绑定检查共享指纹，对所有启用的 Market 根检查私有路径与未知差异。只读计划的唯一受影响服务必须是 Feed。

一次性私有请求固定候选提交、物理合约、交易日、已核实 Session 和最长十五分钟的跨午夜窗口。仅实际装载并持有对应 owner 的 Feed 进程可旁录。收包线程只向有界队列入队，候选保持原订阅和发布。后台只写市场字段与接收时刻、连接代次。溢出、失败或没有午夜两侧交易所 Tick 的文件不成为完成原件。回放校验封口、顺序、覆盖和 SHA，并与该窗口的正式 source/completed 和 Canonical 对照。
