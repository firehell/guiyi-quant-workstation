# VeighNa P1-B macOS 离线验证

本目录锁定 Apple Silicon 上的 CPython 3.13.3、VeighNa 4.4.0 和 PortfolioStrategy 1.3.0。CTP 使用官方为 Mac 推荐的 6.7.7.2 GitHub 发布源码，锁定提交 `fa199f70dac9e242c20e925c17e2241b877e694f` 及归档 SHA256 `de298bfd8c917d99fb84bf4177909cf98b791d701c056683d239546fc8f9eb6b`。[官方发布](https://github.com/vnpy/vnpy_ctp/releases/tag/6.7.7.2) · [上游问题 #91](https://github.com/vnpy/vnpy_ctp/issues/91)

同版本的 PyPI 源包缺少框架符号链接，签名资源及 `Info.plist` 与 Git 归档存在字节差异。在目标 Mac 上，两份 Git 归档框架均可原样加载，返回 `v6.7.7_MacOS_20240716 15:00:00`。对同版本 PyPI 框架做相同加载时，dyld 返回签名无效。Git 归档中的原始签名与系统安全设置均保留。系统的独立 `codesign --verify --strict` 信任链检查返回 `CSSMERR_TP_NOT_TRUSTED`，本次实际加载由目标 Mac 上的 dyld 验证。

按 [gateway_smoke.py](gateway_smoke.py) 开头的命令，从锁定归档用 Apple Clang／Meson 构建，然后在新的私有目录和系统禁网沙箱中执行 smoke 或 pytest。验收包含两个 ARM64 扩展导入、未连接的 CTP 网关初始化，以及六类事件经具体 Python 回调进入 VeighNa EventEngine 后的顺序、字段和身份。回调输入是固定测试数据。MD 权限与订阅、TD 连接与对账、原生回报传输及 P5 恢复需独立验收。

## P5 共享账户离线宿主

`TradingHost` 消费 P2 completed 输入。`VeighNaOfflineGateway` 复用 headless `MainEngine`、`EventEngine`、持仓转换器、PortfolioStrategy 模板和 CTP 回调。部署、账户仲裁、领取及审计记录由隔离 PostgreSQL 保存。账户、持仓和成交来自读回与回报。fixture 报撤单只记录请求。所有真实连接和真实报撤单入口均关闭，`auto_order=false`。

装配顺序为创建私有目录和网关，启动宿主并绑定账户/交易日/连接代次，对账后用 `activate` 校验范围、为物理合约登记风险参数，再送入 P2 预热和前向事实。`receive_observation` 接收带源代次的 completed journal 原件，`receive_publication` 接收 P2 的日周首次发布证据。调用方提供 Market 已证明的下一端点与时间。调用 `advance` 在超过截止时刻后封闭同端点批次并分派已落盘意图。同一截止时点仍处理已有输入的冲突。回报沿单一 EventEngine 队列进入 PG，可随时处理。期末已发布的 D1/W1 仍可产出观察决策，闭市或过期的动作无报单资格。

启动和回报变化后，须提供同身份、同代次、同水位的资金、持仓、订单及当日成交四段完成证据。读回绑定本次查询身份，决策按各段事实已知时点读取。已知原生委托身份可在重启时进行精确对账。缺关联证据的未知提交不重发、预留不释放。持仓退出只进入 DRAINING，释放名额须有更新的空仓及无未决义务读回。旧约可用有界 `ManagementPermit` 离线演练撤余单和按可平量减仓。共享范围默认使用 P2 的正式 60/16 验证器，70/20 仅隔离容量用例。

只读 API 可将独立的 `build_newow_trading_router` 绑定到 `TradingStore.projection` 或 `read_projection`。独立应用挂载 `GET /api/v1/newow/trading/{status,account,positions,decisions,orders,fills}`，默认服务入口不挂载。记录按固定查询上限翻页，资金和持仓显示最后一次读回与状态。

### 隔离验证

沿用 P1-B 的解释器、CTP 归档和签名。已存在的 P1-B 环境可在独立 venv 复用锁定产物，只补 P5 源码和新增依赖。使用一次性 PostgreSQL 16 的空库 `guiyi_p5_test`，只绑定本机动态非 5432 端口，无正式卷或凭据。以下由仓库根启动，传入本次独立解释器路径和 PG 端口，禁止继承 PG 环境变量。原生测试沙箱仅允许访问该测试 PG。

```sh
p5_root="$PWD"
p5_python="$p5_root/services/newow-vnpy/.venv/bin/python"
p5_port=49607 # 替换为本次隔离 PG 的实际本机端口
p5_run="$(mktemp -d /private/tmp/guiyi-p5.XXXXXXXX)"
mkdir -m 700 "$p5_run/.vntrader"
p5_existing_vntrader="$HOME/.vntrader"
(
    cd "$p5_run" && /usr/bin/env -i PATH=/usr/bin:/bin PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 \
        GUIYI_VNPY_PROBE_DIR="$p5_run" \
        GUIYI_P5_ISOLATED_DATABASE="host=127.0.0.1 port=$p5_port dbname=guiyi_p5_test user=postgres" \
        PYTHONPATH="$p5_root/services/newow-vnpy:$p5_root/services/quant-api:$p5_root/packages/quant-core" \
        /usr/bin/sandbox-exec -D "P5_PG=localhost:$p5_port" -D "P5_TRADER=$p5_existing_vntrader" \
        -p '(version 1) (allow default) (deny network*) (allow network-outbound (remote ip (param "P5_PG")))
            (deny file-read* file-write* (subpath (param "P5_TRADER")))' \
        "$p5_python" -s -B -m pytest -q -p no:cacheprovider "$p5_root/services/newow-vnpy/tests"
)
```

P6 保留证书信任链、独立行情读取、SimNow 权限与无结算写入的只读通道、原生四段查询完整性及实际提交关联的验收。实际报撤单、自然成交及本机容量以 P6 对应证据为准。

## 模拟交易中心 · SimNow 账户观察

`simulation_observer.py` 以一个独立进程绑定一个明确授权的 SimNow 账户。它复用锁定版原生 TD 登录与查询，
将成功资金、持仓、委托和成交读回写入专用 PostgreSQL schema。它跳过默认结算确认，不连接 MD，报撤单入口拒绝调用。
Web API 通过只读事务查询数据库，连接柜台由宿主负责。

仅在获得相应环境和账户的连接授权后，使用私有账户目录与权限 0600 的 JSON。配置字段为
`alias`、`environment`（`SIMNOW_FIRST`）、`account_id`（已登记的钥匙串账户指纹），以及可选的
`deployment`（策略 ID、公式版本、参数 Profile、风险政策与物理合约）。宿主沿用已有 SimNow 第一套前置、
钥匙串凭据加载器和跨宿主账户锁。首次现场验收使用 `--verify`，要求同一连接内两轮四段读回一致，完成或失败后退出。
持续观察模式收到柜台认证错误 `NOT_INITED`（CTP 7）时，保留账户锁和最后完整样本，关闭旧连接后依次等待
1 分钟、5 分钟，再以至少 15 分钟的间隔尝试原前置。取得新的完整读回后重置退避。其他认证或登录拒绝保持停止。
数据库由操作员显式应用 [simulation_schema.sql](simulation_schema.sql)。写进程使用
`GUIYI_SIMULATION_WRITER_DSN`，API 使用 `GUIYI_SIMULATION_READER_DSN`。两者按相应 schema 使用独立角色权限。

正式验收把锁定的原生环境放在独立于发布树的版本化目录，并向观察器传递 0600 的 `--writer-dsn-file`。
`--preflight` 核对 SDK、排他锁，以及写入库和工作站正式 reader 的数据库身份与权限。通过后以同一参数运行
`--observe --verify --query-diagnostics`。诊断只含请求序号、段名、原生返回码、回包匹配、末包和耗时。
正式观察器使用已有账户登记，只更新 `accounts.status`、`accounts.status_at`、`accounts.last_readback_failure`，并追加 `readbacks` 和 `fills`。

已有专库切换新版观察器前，以库管理员执行 [读回诊断增量](simulation_readback_failure.sql)，将 psql 变量 `writer_role` 绑定到现行专用观察器角色，`reader_role` 绑定到工作站只读角色，并重新执行原生预检。失败记录仅保存段名、代次、时钟及诊断码。

从已构建的发布根执行，`$SDK_PYTHON` 指向锁定的原生 SDK，私有文件与目录使用实际绝对路径。

```sh
PYTHONPATH="$PWD/services/quant-api:$PWD/packages/quant-core" "$SDK_PYTHON" \
    services/newow-vnpy/simulation_observer.py --preflight \
    --account-config /absolute/private/account.json --workdir /absolute/private/account-runtime \
    --writer-dsn-file /absolute/private/writer.dsn
```

[验收与后续阶段](../../openspec/changes/add-simulation-center/tasks.md)。

## 火天大有离线执行演练

`simulation_execution.py` 的 `OfflineExecution` 先接受离线双轮柜台结构样本，再收取 HTDY completed 信号与有物理合约证据的执行输入。
它以 PostgreSQL 记录 reducer 命令、风控决定、VeighNa 请求领取和原生结构证据。`prepare()` 返回 `OrderRequest` 或 `CancelRequest`。
`reconcile()` 需要输入已匹配的离线回包和有来源的样本费用；同日快照缺已知委托或成交时保留上一次通过读回。
`realized_trades()` 从可重放账本计算已对账平仓样本损益，统一标记 `OFFLINE_CTP_REHEARSAL`。

测试在一次性空库依序应用 `simulation_schema.sql` 和 `simulation_execution_schema.sql`。使用隔离测试 DSN，
运行 `tests/test_simulation_execution.py` 和 `quant-api/tests/simulation_center/test_execution_store.py`。离线表独立于现有 SimNow 验收数据库。

## 苏冰和火天大有共享 SimNow 焦煤仿真

前台宿主 `subing_simnow_host.py` 固定使用已登记的 SimNow 第一套账户 `simnow-first`。
从 2026-12-08 重置生效后的两轮一致柜台快照建立仿真运行，读取正式 `rqdata-minute-v1` 完成流和同库 Canonical。
焦煤仅使用核验通过的 DCE 当日 rank1 实月。苏冰读取 1m、30m、60m，火天大有读取已确认的 60m
原件及截至该原件的 32 根窗口。每笔委托只由一个策略发起，并由同一进程领取报单。

同一账户只有一个仓位归属，同一时间最多有一笔未决委托。空仓时优先处理先确认的合规开仓信号，同时间苏冰优先。
开仓采用 CTP 当日合约回报的最小限价报单量，平仓采用该策略已对账的全部手数。另一个策略继续计算信号，等恢复空仓并收到新信号才可开仓。
组合日亏达到原预算后同时禁止两套策略新增风险。柜台资金、冻结、持仓及报价所需的执行参数均须在发送前核对。
一手使用限价 FAK，多手使用限价 FOK。多笔成交按柜台成交编号保留，合计数量对账通过后更新仓位。
原 Paper 和历史回测继续按原入口读取。

启动前核对两轮账户资金、持仓、委托和成交。首次运行要求到账金额准确，空仓、无委托、无成交且无冻结。
结算先查询，再按交易日领取单次确认请求。执行前核对柜台合约的可交易状态、最小报单手数、乘数和 tick。
策略归属、发送前领取及原生回报持久化到专用目录的 `jm-shared-simnow.sqlite3`。
柜台四段读回追加到同一账本。原模拟交易中心证据库继续保存原件。缺逐笔原生手续费时保留缺项。

`$SDK_PYTHON` 为上文锁定的原生环境，`$API_PYTHON` 为本机工作站 API 的 3.13 环境。
三条命令使用同一个待验交易日 `$PILOT_TRADING_DAY`，以柜台实际交易日和正式行情交易日双证核对。
`$RESET_BALANCE` 填写已确认的重置金额。试点固定使用 `~/Library/Application Support/GuiyiQuant/simnow-jm-shared-pilot`，目录权限为 0700。
账户配置和本地证据账本权限为 0600。账本必须与钥匙串的既有账户身份一致。

```sh
pilot_api_site="$("$API_PYTHON" -c 'import sysconfig; print(sysconfig.get_path("purelib"))')"
export PYTHONPATH="$PWD/services/newow-vnpy:$PWD/services/quant-api:$PWD/packages/quant-core:$PWD:$pilot_api_site"
"$SDK_PYTHON" services/newow-vnpy/subing_simnow_host.py --market-check --day "$PILOT_TRADING_DAY"
"$SDK_PYTHON" services/newow-vnpy/subing_simnow_host.py --verify-reset --day "$PILOT_TRADING_DAY"     --expected-balance "$RESET_BALANCE" --account-config "$ACCOUNT_CONFIG"     --workdir "$PILOT_WORKDIR"
"$SDK_PYTHON" services/newow-vnpy/subing_simnow_host.py --run --day "$PILOT_TRADING_DAY"     --expected-balance "$RESET_BALANCE" --account-config "$ACCOUNT_CONFIG"     --workdir "$PILOT_WORKDIR" --capture-facts
```

`--verify-reset` 登录并写入本地核验快照，连接退出前无结算确认、报单或撤单。
`--run` 先校验已到期正式完成原件，建立账户基线后才处理启用后的新信号。
盘中接续时，启用前已提交到正式 Live 的修复分钟线可以补齐预热。缺口必须通过统一行情读取核对当日实月、端点和恢复水位。
恢复线只参与预热。启用后的策略决策要求对应周期内符合既有准入条件的新确认 RQData 推送完成原件。
盘前可附 `--wait-market-until` 指定带时区的截止时间。等待期间仅查询正式行情，行情通过后才连接柜台。
缺当天执行参数时，`--capture-facts` 复用现有有界采集器和原登记目录。
核对到委托终态及已关联成交时，宿主输出 `SIMNOW_ORDER_RECONCILED`，带策略、委托、成交和持仓。

行情迟到或分钟缺口会暂停报单，保留柜台连接、持仓、退出义务和日亏保护。
已核验的补线只参与预热。核对完整前缀、同一时段连续两根新的及时分钟线与新一轮双次柜台读回后，才接收恢复时刻之后的新信号。
未知委托、行情冲突、资金或持仓异常仍需人工核对。

上一交易日因迟到已人工锁定且缺少收盘读回时，经授权可在下一交易日开盘前两小时内运行
`simnow_continuous.py --reconcile-incident <事件序号> --day <新交易日>`。
此入口只查询原日盯市结算单并对账，要求原日无成交、空仓、无资金变化、无未决义务，新日双轮一致，保留原账本。
不确认结算、不报单。成功后等待开盘，正式接管再次检查柜台和行情。证据不足时保持锁定。

错过夜盘首次开盘后，JM 共享守护优先处理明确授权的单次日盘核账。
私有试点目录中权限 0600 的 `morning-reconciliation.json` 绑定交易日 `day`、锁定事件序号 `incident`、
账本文件 SHA-256 `book` 和执行代码摘要 `code`。守护启动时读取，北京时间 08:45 当分钟独占认领，
认领记录 `morning-<序号>.claimed` 防止重启重试。过期、摘要变化或已认领均不可补跑。

`simnow_jm_night_to_day_v1` 要求原日历记录的下一次开盘与新交易日夜盘一致，夜盘完整行情只作预热。
开盘前查原日结算单和新交易日全量双轮柜台，保持人工锁定。日盘须有两根连续及时的新分钟原件，
再建连接核对双轮柜台，原账户、账本和写入锁保持独占。09:08 前仍需在同一进程完成正常接管双轮、
合约和行情原件复核。仅 `query_warmup` 后恢复原有执行流程，只处理新信号。
核账后接管前中断仍拒绝自动重启，保留全部样本和事件供人工复核。

长期自动恢复由同一守护进程执行。私有目录中的 `morning-policy.json`（0600）绑定
`simnow_jm_market_interruption_v1`、账户指纹、原 Run、执行代码摘要和启用事件下界。
交接已有单次任务时，另校验原任务文件完整摘要，原事件、交易日、账本和领取标记保持不变。
升级执行代码时需核对新的代码绑定。停用长期规则后不能领取新自动任务，不删除已领取记录。

- 仅对启用后的行情迟到、分钟缺口、预热恢复晚于启用时间、已完成行情前缀未齐生效。
  先尝试盘中恢复。收盘仍暂停时保持锁定，按账本下一时段和正式交易日历登记下一交易日 08:45 的核账。
  周末、节假日按实际交易日推进。无夜盘日校验日盘首开，有夜盘日必须完整核对夜盘。
- 未决委托、持仓或退出义务、当日成交、风险锁定、人工停机、未知错误和核账中断均不自动解除。
  已核清的更早交易日记录保留，过期信号不补单。上日盯市结算单必须完整且无资金变化。
- 自动任务按事件单独冻结为 `morning-<序号>.json`。08:45 当分钟独占认领，重启、超时或校验失败不重试。
  沿用盘前和开盘后双轮柜台核对、两根连续及时分钟及同锁接管检查，09:08 前通过才进入正常执行。
  日志 `SIMNOW_AUTO_MORNING_ENABLED` 表示规则启用，`SIMNOW_MORNING_ARMED` 表示已安排某次核账。
  实际恢复须核对 `query_warmup`、执行启动和新的行情进度。

同日重启先重放原日志并核对原持仓、委托。提交结果未知时保留原领取和仓位义务，无明确结果时停止新报单。
下一交易日继续使用同一工作目录，先验证前一交易日已结束、同一实月仍为当前主力，并完成柜台对账。
从旧版执行接续尚无策略观察或委托的账本，可传 `--adopt-empty-run-from` 指定旧版代码摘要。
原账户、合约和基线身份须匹配，两轮新柜台快照须证实空仓、无委托成交且资金相符。接续记录追加到原账本，新信号从接续后开始处理。
试点因行情中断且从未领取报单时，可用 `--resume-flat-run-from` 指定账本最后一次执行版本的代码摘要。
两轮新柜台读回和原账本均须证明空仓、无委托成交，接续后重新计算策略状态，原观察和结算记录继续留存。

`simnow_pilot_projection.py --writer-dsn-file /absolute/private/writer.dsn` 只读接续账本，把尚未发布的柜台快照追加到工作站模拟中心。
正式工作站读库与写入角色经原生权限预检后才运行。单次同步保留停用状态。前台同步可加 `--follow` 随账本发布新快照。

共享试点投影需要在专用模拟库执行一次 `simulation_pilot_evidence.sql`，沿用现有 writer_role 与只读 reader_role。
该增量脚本可重复应用，不改柜台原件。未升级时 API 继续读取原始柜台记录，试点投影在领取写入权前核验表与授权。
部署时确认账户独占、原账本、执行代码摘要和同步水位。观察器已写入更新快照且历史交接点无法精确匹配时停止同步，
保留现有快照并核实交接，不能清空证据或强制重播。执行宿主与普通观察器不得并行接管。

### 共享仿真持续运行与交接

已核验的原账户与原账本使用 `simnow_continuous.py --previous-code <旧执行摘要>`。只在权威焦煤交易时段启动，
日终和夜盘结束须先处理最后完成线、对账且无未决委托。下一时段重新核验交易日、主力实月、已完成行情、账户、结算和执行参数。
普通观察器须先退出并解除自启。共享进程独占原生连接与专库写锁，直接同步快照和逐笔归因，不同时启动独立投影。
原观察快照缺少冻结明细，仅用于交接区间核验。按共同原件和全段摘要验证后，再由两轮完整读回证明空仓接续。
交接中断重入时逐对核对已提交的双轮及交接摘要。只补齐与原账本完全一致的完整双轮，禁用覆盖写入和旧信号补报。只有同一账本首次切换执行代码使用旧摘要。
若双轮读回前已锁定，人工确认同一锁定事件且账户、原代码、完整快照区间及摘要不变时，只追加新目标代码的接续凭证，保留原件。
共享宿主使用 simnow_recovery_v4。四段只读查询串行执行，单段 8 秒记录慢查询，最多等待 20 秒，整轮最多 25 秒。超时后原连接须先收到匹配的终包，迟到结果不入账，未结束则只消耗既定重试机会，不叠加请求。合约、结算及独立只读观察器的超时不变。四段只读查询同步返回 -1 时进入有限重连。查询超时或同步返回 -2（积压）、-3（限频）即丢弃该轮，等待 3、10 秒分别重取完整双轮。断线、登录超时、CTP 7 或同连接重试耗尽时关闭旧连接，按 15、60、180 秒重连。休市暂停倒计时。恢复前重查账户、主力、行情、结算和合约执行参数，原领取结果未知时只对账，35 秒仍未知则暂停。未确认的结算和报单均禁止重发。
柜台暂不可用时，技术观察写入原账本，资金及风控缺项保持未知。未决委托后的行情等待原委托对账再推进账户模型。接续后只允许新完成线触发开仓，已有退出义务保留。
苏冰、火天大有共用 simnow_flat_rank1_v1。JM 按交易日读取唯一 rank1，核对上个交易日已结束、原账本与柜台空仓、无未决义务。上次收盘至今的读回必须连续相符，新交易日双轮读回须同一连接、无委托成交、无资金变动或冻结。接续追加 contract_roll，保留原账户、历史成交与归属，丢弃旧合约信号，重验合约参数与结算，仅处理就绪后新信号。持仓换月不自动平仓或搬仓。

开盘时，来源、索引和时序可证的迟到原件只用于预热。必须等后续及时的正式分钟到达。相同合约跨日空仓需要重新预热时追加 delayed_warmup。重建模型使用独立的决策编号，沿用原账户运行身份、苏冰连续亏损及暂停状态。执行中的失格输入不准用于交易。

重试耗尽、业务冲突或持仓换主力时写入持久的 MANUAL_REQUIRED。重启仍锁定。处理原故障后，先停现有宿主并核对唯一账户、账本和未决义务，人工在单次宿主命令上带上与本次日志匹配的 --acknowledge-hold <事件ID> 才能重新核验，常驻启动项不携带该参数。结算日期与交易日不一致且已经领取过确认时停止，保留回包证据，不以历史确认替代新连接核验。
资金查询超时锁定后，如需盘后接续新版，单次维护须核对同一锁定、完整收盘线、同日收盘后原柜台双轮及原账本与投影。仅允许无成交、资金未变且已知委托全部零成交终止的空仓账户。原账本追加 query_resume，保留原决策和委托身份。下一交易日须重验新双轮与前日收盘，按 query_warmup 或 contract_roll 重建策略，仅允许之后的新行情触发交易。
启用后迟到行情引起的人工锁定，仅在同一交易日末场后、下次开市前使用单次 `--seal-delayed-from` 和本次 `--acknowledge-hold`。核对原账户与代码、实月、时段、最近检查点以来的全部柜台记录和新双轮，要求空仓、无成交、无未决义务、资金未变。封存事件 `delayed_close` 分别保留最后消费时刻与末场结束时刻，缺失区间不补信号、成交或收盘线。登录失败、跨日或证据不足时保留锁定。次日仍须通过空仓双轮与新行情预热后才能继续。
恢复只读观察前先确认宿主退出、无未知委托或未处理持仓，保留所有快照及领取原件。真实交易开关保持关闭。
