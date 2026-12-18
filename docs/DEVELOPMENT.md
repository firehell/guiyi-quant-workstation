# 个人开发与本地验证

任务边界与协作方式只看 [AGENTS.md](../AGENTS.md)，当前状态看 [STATUS.md](../STATUS.md)。
本页保留代码定位、必要验证和本地联调入口，不另设开发阶段或审批流程。

## 讨论、开发与真实操作

owner 控制任务、架构与节奏，Codex 负责定位、实现、必要验证和交付。目标清楚就直接推进；
已讨论方案交办实施后不重开设计审批。只读、讨论、Plan-only 或仅编码限制继续有效。

## Codex 模型调度

新线程默认 **GPT-6 Sol Medium**，单次显式选择优先。按任务需要选模型，不固定分工接力。

| 任务 | 默认模型 / 推理强度 |
|---|---|
| 边界清楚的机械修改、文档和简单测试 | GPT-6 Luna / Medium |
| 普通工程、指标与策略实现 | GPT-6 Sol / Medium |
| 根因复杂、并发/恢复、OOS/Walk-forward、未来函数、重绘、参数稳定性与候选评价 | GPT-6 Sol / High |
| 架构、跨域语义争议、高风险独立 Review | GPT-6 Astra / Medium 或 High |
| 上述层级仍无法可靠收敛的极端复杂问题 | Ultra，例外使用 |

量化公式与回测实现至少 Sol Medium；研究方法争议用 Astra High。GPT-5.6 Sol/Terra 仅作历史续接或回归备用。
模型等级不增设 owner 审批，也不替代必要测试。

## 日常 develop 流程

功能改动在 `develop` 集成，`main` 承载工作站正式发布。发布使用实际验证过的功能提交和组件锁，从最新正式线保留已经生效的运行、部署及迁移修复。两个分支可有独立提交。正式验收使用 GitHub Release 的精确 tag、commit 和清单，本机状态以各服务实际绑定和业务读回为准。

```text
交办 → 快速核对工作区与相关实现 → 开发 → 必要测试与自审 → 提交/按目标发布 → 确认实际生效
```

- 默认使用合适的现有工作区；有实际冲突再从 develop 隔离。不固定要求 task branch/worktree、Issue、PR 或分支收尾。
  遵守远端实际限制，保留用户与其他任务修改，不全量暂存无关内容；集成后顺手清理本任务临时资源。
- 不设候选冻结、解冻或 release candidate 阶段，不因修复产生新 commit 重走整套验收。
  owner 控制本次范围；Codex 补验受影响部分，普通发布不等待未受影响历史数据或全部自然业务场景。
- 小任务用聊天和 diff，复杂架构才写必要设计；不固定写 Spec/Plan、验收矩阵、报告与收尾清单。
  工具需要的精确输入和执行记录保留，不再另做同内容材料。
- 先定位代码、数据、运行或证据问题，再修对应原因；不能用页面默认值掩盖不足，不能以体验修复名义顺带改公式或收益。
  实际缺陷要修，不将其改名为“已知限制”。新增需求说明影响，重要范围或语义变化由 owner 决定。
- 实现者负责必要验证和自审；仅实际高风险或任务要求时独立 Review。不强制多代理、固定 TDD 或全仓测试套餐。
  独立工作可并行，共享生产状态、补数与运行切换按依赖和锁串行，不抢占自然维护。

## 文档与版本的唯一入口

- [README](../README.md#工程入口)索引现役入口；执行、状态、产品、架构、业务与验证各归原有权威文档，不复制规则或待办。
- 被现役合同取代的计划、实现笔记和旧代码先检查消费者/引用再删除，历史从 Git 找，不建 archive、backup 或 legacy-copy。
  已完成 OpenSpec change 的 delta 同步到 active spec、实现集成后移除；来源、研究输入/结果、账本及必要恢复记录按用途保留。
- 牛哇公式与最新对照只维护[唯一手册](research/newow-v3.2.82/REPLICATION_MANUAL.md)，不因应用发版另建版本手册或常驻导出件。
- 只维护当前应用实现，不维护旧应用兼容矩阵、历史发布分支或常驻回滚源码。旧发布树解除实际运行与恢复引用后清理，
  具体引用检查见 [部署合同](../deploy/README.md#发布工作树存储)，不固定执行完整封存链。
- [现行版本和运行身份](../STATUS.md)记录实际发布和生效版本。维护分工如下。

  | 版本线 | 职责 | 版本来源 |
  | --- | --- | --- |
  | 应用 `v1.x` | 工作站 Web、API、安装与运行控制器。应用发布锁定本次集成的组件版本，正式部署另记录运行 commit 与代次。 | [APP_VERSION](../services/quant-api/app/version.py) |
  | Market Foundation | 米筐接入、Calendar、Session、主力映射、Canonical、Catalog、统一读数、完成分钟 Feed/Live 与盘后行情归档。维护独立组件 tag。 | [MARKET_RELEASE_VERSION](../services/quant-api/app/market_version.py) |
  | Quant Core | 通用指标、Compute Registry 和计算执行。API 由发行记录与消费锁选择精确 wheel。策略专属公式继续各自管理语义版本。 | [Core 包版本](../packages/quant-core/pyproject.toml) · [API 消费锁](../services/quant-api/quant-core-release.toml) |
  | Strategy Center | 策略目录、领域只读适配和策略工作台。组件 tag 记录精确源码，工作站随正常应用构建集成。 | [组件版本](../services/quant-api/app/strategy_center/catalog.py) |
  | Backtest Center | Plus 历史研究 Run、增量续跑、逐笔回放及实验。组件 tag 记录精确源码，工作站随应用构建集成。 | [组件版本](../services/quant-api/app/backtest_center/__init__.py) |
  | Simulation Center | SimNow 账户只读证据、模拟交易工作台、隔离的火天大有执行验收。组件 tag 记录精确源码，工作站随应用构建集成。 | [组件版本](../services/quant-api/app/simulation_center/__init__.py) |
  | Trade Journal Center | 交易计划、执行案例、复盘和已保存的来源证据。组件 tag 记录精确源码，工作站随应用构建集成。 | [组件版本](../services/quant-api/app/trade_journal/__init__.py) |
  | Workstation UI | 八页导航、个人看盘交互、图层配置和跨页复盘上下文，按 `workstation-ui/vX.Y.Z` 发布。 | [组件版本](../apps/quant-web/src/utils/workstationNavigation.ts) · [交互合同](../openspec/specs/workstation-ui/spec.md) |
  | Quant Chart | 图层、Renderer、Pane 和 Indicator Catalog。Web 构建使用锁定的 Chart 包。 | [Chart 包版本](../packages/quant-chart/package.json) · [Web 锁文件](../apps/quant-web/pnpm-lock.yaml) |

- 应用 API、Python 应用包和 Web 共用 `APP_VERSION`。各组件按自身变更维护版本。应用发版记录本次选用的组件版本，
  组件发版后由消费端更新锁并按实际绑定核对。编号、tag/commit 和构建检查由发布流程处理。
  改应用版本时运行版本一致性检查、`uv lock --check --offline --project services/quant-api` 和受影响构建。
- 策略中心使用 `strategy-center/vX.Y.Z`，回测中心使用 `backtest-center/vX.Y.Z`，模拟交易中心使用 `simulation-center/vX.Y.Z`，
  交易日志与复盘中心使用 `trade-journal-center/vX.Y.Z` 独立 tag 和 GitHub Release。
  工作站在同仓精确源码构建中采用组件，应用启用和运行身份按应用发布流程确认。
- 复盘的 TQKQ 历史可配置 `GUIYI_TRADE_JOURNAL_TQKQ_ARCHIVE`，指向同一退役账户的私有归档目录。
  需要原始 `account.sqlite` 及 `dispatch.sqlite`，交易日须可由关联的原生读回核验。
- 现役组件合同见 [策略中心](../openspec/specs/strategy-center/spec.md)、[量化计算](../openspec/specs/quant-compute-core/spec.md)、[图表](../openspec/specs/chart-indicator-system/spec.md) 和 [独立发布](../openspec/specs/independent-package-release/spec.md)。
- 不移动已发布 tag、不将 dirty 源码冒充原版本。运行代码保留可核对的 commit；公式、数据和账户历史所需身份继续保留，
  不为此维护旧应用代码或人工版本材料。研究比较固定输入、规则和评价口径；普通工程不套用研究冻结流程。

## Web 支持与验收范围

当前仅支持 **PC 浏览器 Web**。页面、图表、弹窗、文字与交互按 PC 窗口验收；根据实际使用检查桌面窗口尺寸、浏览器缩放和高 DPI 显示。
手机、移动端布局、移动视口和触摸手势不属于开发或验收要求，不为这些场景新增适配、缺项或阻断。
既有移动端样式、测试及历史截图不构成持续维护承诺；后续只有 owner 明确交办才扩大支持范围。

## 按影响验证

- 文档/注释：引用与格式、`git diff --check`，按内容做 secret/OpenSpec 检查；不跑无关业务测试。
- Web/API/后端：先验证直接受影响功能，再决定是否扩大 unit、E2E、pytest、lint、typecheck、build 或 smoke。
- 数据、公式、migration、并发、成交与账本：保留对应正确性、隔离集成和必要独立 Review；隔离库按 [TESTING](../TESTING.md) 使用。
- 不固定 TDD 顺序，不重复验证未受影响部分，不放宽质量断言或截图阈值制造通过。
  当前实际运行身份和功能需现场确认，fixture、dry-run、health 与历史成功不能替代真实业务结果。

## 发布与运行确认

目标包含发布或上线就连续完成，不另停在候选阶段。工程、发布、服务生效及自然业务结果如实说明即可，
不强制逐级状态枚举或分阶段报告。普通发布确认新代码和受影响功能/服务生效即可交付；自然行情或通知尚未发生单独注明，
仅当本任务明确以自然闭环为验收目标时等待对应事实，不拖住无关工作，不擅自补发或重放。

问题默认在当前代码向前修复再发布，不常驻维护回滚版本。数据和账本变更仍要有可验证恢复办法；
生产结果不明先查清，现有安装器的原子失败恢复、互斥、幂等和禁重试合同不因流程简化取消。

## 按任务定位

- Web/图表：`apps/quant-web/src/`、相关 API/OpenSpec 与 unit/E2E。
- 后端/CLI/仓储/Runtime：`services/quant-api/app/`、[架构](ARCHITECTURE.md)及对应业务 canonical。
- RQData、Canonical、Catalog、MainContractMap 或 `guiyi data`：项目 futures-data skill 和 [数据合同](DATA_CENTER.md)。
- 发布、运行切换、发布树清理：项目 release-agent skill 和 [部署合同](../deploy/README.md)。
- 验证命令只从 [TESTING](../TESTING.md) 选本次需要的部分；按需协作见 [角色清单](AGENT_ROLES.md)，不强制角色组合。

## 本地联调

### develop Web 联调

在 `apps/quant-web` 运行 `pnpm dev:develop`，八个中心都从 `http://localhost:5175/market` 进入。
Vite 为该 checkout 启动一个只读 API。各中心的 HTTP 和 WebSocket 都经由同源端口进入此 API。
API 响应带有 `X-Guiyi-API-Source: develop-local`，运行总览和数据与系统保留 `#runtime`、`#quality`、`#versions` 锚点。

开发 API 读取本机 Catalog、Canonical、Redis 和账户只读连接。回测中心和统计研究的回测读取使用
`.run/backtest-preview/runs.sqlite3`。牛哇图表通过同一个 API 独立查询预览库和本机已发布回测库，按品种、策略、周期选择最近完成的结果，成交读取绑定该结果的来源与摘要。
本地依赖未配置或接口缺少证据时按实际状态显示。
Python 后端源码变化时 Vite 重载同一工作区的 API，默认解释器为 `services/quant-api/.venv/bin/python`，
可用 `GUIYI_DEVELOP_PYTHON` 指向其他本机环境。

策略中心的候选评审及 Shadow 证据可引用运行目录内 owner 登记的 `strategy-research-records.json`。
文件采用当前用户所有的 0600 权限，字段由 `strategy_center/research_records.py` 校验。
`reviews` 按策略、实验及成员身份登记人工判断，`shadow` 按策略版本、Run、覆盖区间和原件 SHA256 登记观察证据。
页面展示登记及其来源，登记内容不参与策略晋升或运行授权。

在 develop checkout 的仓库根目录启动独立 API：

```sh
PYTHONPATH=services/quant-api:packages/quant-core services/quant-api/.venv/bin/python -m app.develop_preview api
```

首页控盘复用确认 Bar 的现有控盘指标；日线收益展示现有 ordinary 页面参考收益及参考交易数，零手续费与滑点，不是牛哇私有最佳周期准确率或账户收益。目标／吸筹空间以确认收盘价计算；日周综合信号与日线参考价格分别表达。缺失或身份不匹配的数据继续显示待确认。


使用其他 API 启动器时，首页策略联调先显式执行 `guiyi home build --output <开发派生文件>`，
并设置 `GUIYI_HOME_PROJECTION_PATH` 指向该文件。首页GET只读投影，不自动计算。
正式默认投影与开发文件分离；不要为预览启用盘后任务或切换正式Runtime。

开发预览入口使用既有严格读取器加载 `~/Library/Application Support/GuiyiQuant/project.env` 的
DB、Canonical 和 Redis 依赖，不输出或修改配置；按正式启动器规则补齐 Redis URL 认证。
`python -m app.develop_preview api` 启动 HTTP 后，通过 API lifespan 管理的单个恢复线程持续调用统一 `HomeRecovery`，每轮后等待60秒。只更新 `.run/develop-newow-home.json`，身份未变的周期不会重算；已有单次构建持锁时只等待，不抢占或重置任务。退出时请求停止并等待原生子进程回收。
开发恢复状态可只读查询 `/api/v1/develop/home-recovery`；初始化或非锁忙异常使用固定错误码并停止，不能把进程存活当恢复健康。
同前缀的 `python -m app.develop_preview build` 也可单独更新该文件。只写本地开发派生文件，
不下载行情、不覆盖共享正式资产，不启用后台任务；构建未成功的周期保留真实失败状态，GET 不自动构建。
工作状态与开发资产同根隔离；只读子进程有120秒/周期硬截止，仍验证来源和完整代次。
开发输出须在 Canonical 之外，禁止覆盖正式资产。正式工作站已退役首页投影，开发预览配置仅用于本分支。

首页日周图标旁的“历史”及展开原因说明发布有效性；正常已完成日周线不会因分钟报价变化而重算。
参考收益显示累计页面收益与笔数；距离始终按日线参考收盘价计算，正常卡片在悬停说明中提供基准及日周各自截至时间；历史／失败状态保留可见原因。

### HTDY 60m 冻结历史参考联调

独立 develop API 与 Web 启动方式沿用上节。首次显式构建（只读行情、写开发派生目录）：

```sh
PYTHONPATH=services/quant-api:packages/quant-core services/quant-api/.venv/bin/python -m app.reference_trading.htdy_snapshot build --symbol jm --since 2025-10-30 --through 2026-10-30
```

普通历史查询展示窗口最多一年，底层仍从权威物理前缀预热；显式构建使用 `--full-history` 可从权威 product_start 冻结全部现有历史，换品种替换 `--symbol`。构建安全加载既有受保护依赖，
不连接Broker、不下载行情。快照在 `.run/htdy-snapshots`，GET不会构建；未生成时明确不可用。
主图默认回放参考，来源切换联动独立记录区；SimNow和首次观察缺公式身份时并列，不用当前常量补造历史证据。

全品种现有历史回放采用单次串行队列（同上 PYTHONPATH/python 前缀）：

```sh
python -m app.reference_trading.htdy_snapshot_batch run --through 2026-10-30 --seed-jm-snapshot <已核验的JM全历史快照ID> --preflight
python -m app.reference_trading.htdy_snapshot_batch run --through 2026-10-30 --seed-jm-snapshot <同一ID>
```

队列冻结 active/operational 同一60品种、各自权威维护起点、公式/模型/展示及相关执行文件hash；
JM优先，其余按清单顺序。每品种600秒只读构建，进度在 `.run/htdy-full-2026-10-30.json`。
续接先核对进度文件未被修改，且manifest与执行文件一致；只处理pending，已成功项只读核验，
失败和中断不自动重试。单项证据失效标为interrupted，继续其他pending；finished只表示队列结束，
只有全部60项succeeded且快照分别读回通过才可报告全品种构建完成。该入口不下载或修复行情。

已定位并修正失败原因后，可显式用 `--inherit-state <旧进度绝对路径> --state <新进度绝对路径>`
创建新尝试；必须先取得旧批次锁确认其已停止。旧文件保留，成功快照校验后继承，只有明确 failed 项恢复 pending，未知中断仍不重试。
显式 HTDY builder 只保留每物理段全部 owned bars 及首个 owned Bar 前至少31根的整交易日上下文；
预算预检和读取共用权威 endpoint，不改变完整历史计算区间、质量校验或普通查询默认行为。
闭合参考收益摘要和曲线统一按退出时间及交易ID累计 Decimal，避免不同展示顺序产生尾差误报。

### 工作站研究与发布验证

#### 离线批量研究

从仓库根目录运行，保留原脚本的品种、日期和实验参数。可用多周期研究的帮助入口检查解释器交接。

```sh
services/quant-api/.venv/bin/python scripts/run_research.py scripts/research/lxj_period_native.py --help
```

同一用户的各工作区共享 `~/Library/Application Support/GuiyiQuant/research-slots` 下的两个计算名额。
排队时尚未读取行情或取得 Plus 共享锁。普通研究使用一个名额，固定双进程或双线程任务同时取两个。
启动器设置 nice 19 和单线程计算库环境，代管支持 `--workers` 的脚本。不要传内部解释器切换参数。
入口文件排队期间变更会停止，重新确认研究版本后再启动。进程退出由系统释放名额，勿删除占用中的锁文件。

开发环境也可以直接运行研究。每份工作区新建或重建 API 虚拟环境后，在该工作区执行一次安装并核对状态。

```sh
services/quant-api/.venv/bin/python scripts/research_env.py install
services/quant-api/.venv/bin/python scripts/research_env.py status
```

安装器仅写本工作区 API 开发虚拟环境的 `guiyi_offline_research.pth`。用同一命令的 `remove` 可卸载。
旧版显示 `upgrade-required` 时再次执行 `install`。安装器只升级内容完全匹配的旧检查。
显示 `installed` 后，该解释器直接启动本工作区或可识别冻结副本 `scripts/research` 中的离线 Python 文件或用 `-m` 启动对应模块，
会在研究代码执行前自动排队。普通库导入、测试、实时观察、Paper 观察和预览服务保持原有入口。
切换到没有启动器的分支前先卸载检查，否则离线研究启动会失败。安装不修改系统 Python、用户配置或已发布环境。

**冻结副本**与开发工作区共用上述两个名额。在开发工作区运行以下命令，将路径换成本人持有的可信副本真实绝对路径。

```sh
services/quant-api/.venv/bin/python scripts/run_research.py --frozen-root /private/tmp/my-study scripts/research/lxj_period_native.py --help
```

副本需保留 `scripts/research`、`services/quant-api/app/backtest_center` 与 `packages/quant-core/guiyi_quant`，
后两个包需包含原有的 `__init__.py`。启动器不要求副本自带限流代码。排队前后复核根目录身份和入口摘要，
以副本为工作目录，按副本路径导入研究、API 和计算包。相对参数从副本根目录解析，外部输入建议传绝对路径。
只有调度从开发工作区加载，不向副本复制文件。冻结内容和输入的完整性继续由各实验校验。
批量派发时每个计算进程单独调用上述入口。不要把整批研究包装成一个名额再自行并行，也不要直接派发 `--native`。

独立解释器从本仓启动研究模块，或离线脚本首次导入本仓研究包、回测中心时，也会检查名额。
这些入口共用 `app/offline_research.py`，只有开发虚拟环境的启动检查能在脚本第一行之前覆盖独立文件。
同进程切换解释器会验证继承的锁文件描述符，不重复占位。同步校验子进程核实父进程 PID 和持锁记录后，
沿用原名额，每级只允许一个同步子任务，最多三级。父进程退出后独立存活的子进程不再受根名额约束。
已启动的进程不会被重新排队。绕开这些入口直接使用外部解释器、禁用 site 初始化或以内联代码计算，没有自动限流保障。
这里不改变正式服务、Web 任务队列、策略参数或计算身份。实时行情受压时先核对 Feed、Live 心跳、消费游标及逐分钟确认时间，
优先降低离线研究的资源占用。恢复缓存只用于补齐观察历史，不能回放为当时的实时决策。

#### 研究与发布资料

研究优先跟踪[火天大有共享资金](research/htdy-shared-study.md)和[苏冰 V5](https://github.com/firehell/guiyi-quant-workstation/blob/82236ab79d76da1ad5cb259ec6b90215b994cd2b/docs/research/subing-v5-revision.md)。[牛哇止损研究](research/newow-loss-atr.md)和[雷行健持仓研究](research/lxj-position-management.md)保留独立的验证口径。发布树须使用锁定计算包，核对每个现役组件的源码、消费锁和实际部署身份。共享计算包改变时，按[部署合同](../deploy/README.md)核对行情依赖和交接窗口。
