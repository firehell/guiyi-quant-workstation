# 运维拓扑与只读检查

本页描述安装顺序、现场校验和恢复条件；是否执行由 `AGENTS.md` 的交办任务范围决定。
文中“执行意图”指已交办目标与当前精确对象一致，不要求每个 phase 再向 owner 请示。
日常交付不设候选冻结或版本收尾：完成必要验证后按目标连续发布、切换并确认生效，问题向前修复。
下文的 plan/hash、锁和状态校验用于绑定实际副作用，不是独立管理阶段；只有本次适用的步骤才执行。

仓库唯一 active 运维链为：Mac launchd 受监督 Runtime → FRPC 本地隧道 → 腾讯云 FRPS → Nginx
HTTPS/Basic Auth 公网入口。腾讯云不运行第二套 API/Web 应用副本。

API 入口固定一个 Uvicorn 应用进程（显式 `--workers 1`，不受 `WEB_CONCURRENCY` 覆盖）。
Newow 的 snapshot token、重型门禁与在途去重都由该进程持有；同一入口的多 worker、多 API 副本
不属于当前支持拓扑，不能依靠连接粘滞或增加重试弥补。单进程仍通过既有同步路由线程池处理并发请求。
进程重启后旧 token 失效，返回既有分类 409，由客户端按既有规则清除关联状态并最多重建一次。
缓存和逐事实校验、取消、重型预算保持不变。启动参数检查不代替真实多连接 HTTP、浏览器和负载响应验收。
部署契约变更提交并验证后直接按目标发布；不挪动旧 tag 或临时修改 Runtime checkout。切换后核对实际进程与受影响请求链路。

## 三段只读检查

按链路从内向外执行；以下脚本只读取状态，不启动、停止、重载服务，也不运行 migration 或数据任务：

```bash
# Mac：按每个服务绑定核对实际 root/tag/commit/generation 与监督进程、
# 已加载进程 commit 身份与本地 HTTP/Runtime health
./scripts/ops/macos/local-services-status.sh

# Mac：读回历史审计、行情、苏冰共享 Paper 和 SimNow 的业务状态
./scripts/ops/macos/local-services-status.sh --business

# Mac：本地端口与 FRPC
./scripts/ops/network/local-tunnel-healthcheck.sh

# 腾讯云：FRPS 端口与隧道 upstream
./scripts/ops/network/tunnel-healthcheck.sh

# 公网：HTTPS、Basic Auth、Web/API/WebSocket 与关闭端口
PUBLIC_BASE_URL=https://<your_domain> ./scripts/ops/network/public-healthcheck.sh
```

隧道检查入口依赖同目录的 `http-probe.sh`；单独分发到 ECS 时须同时复制两个文件，见
[FRP 验收与分发说明](frp/README.md#验收)。

未认证公网检查预期 HTTP 401；提供 Basic Auth 后，页面/API 预期 200，
`/api/v1/market/ws` WebSocket Upgrade 预期 101。

业务状态从本机既有只读 API 读取，每项独立展示范围、当前进度、受阻原因和可证明的最后成功。
历史研究行使用独立的周度全历史审计，行情行保留实时覆盖和盘后发布两项进度，提醒行分别列计算成功与服务商接收时间。
苏冰 Paper 使用已提交观察和组合序号，SimNow 以已核验的原生采样时间作为账户读回证据。
字段为空表示现有来源没有对应证据，例如周度审计仅保留当前尝试、只有登记的 SimNow 账户没有读回，或苏冰尚无正式 run。
可以附加 `--research-result /absolute/result.json` 检查 `subing_exit_comparison.py` 已完成的三品种或十四品种历史 A/B 回放结果。
`offline_replay` 单列结果文件的可读性、范围与字节摘要。它不受实时 API 断连影响，周度历史数据审计状态仍来自既有 Runtime 来源。

## 发布工作树存储

发布与正式运行源码统一使用扩展盘的linked worktree，默认路径为
`/Volumes/扩展盘/guiyi-quant-workstation/.worktrees/release-vX.Y.Z`，按版本命名。
最新发布树兼作正式服务源码根，不另建Application Support中的runtime克隆；安全配置、共享launcher和日志保持Git外既有位置。
数据服务的 launchd 标准流写入 `~/Library/Logs/guiyi-<service>.launchd.log`，结构化日志仍写入 `~/Library/Logs/GuiyiQuant/`。数据服务重新安装或交接后，即使结构化日志目录此前被移除，launchd 仍可启动任务，服务会在写日志时重建目录。采用新标准流路径时，运行包含此变更的日志轮转版本才能覆盖两处。
常驻正式服务使用普通Git发布工作树，不把可随聊天归档删除的宿主管理任务树作为运行根；定时任务绑定主项目会话。
归档聊天前也必须核对其关联工作树的运行引用。聊天归档可能同时移除工作树和heartbeat，源码快照不保证保留被忽略的
`.run`启用配置或构建依赖；恢复源码不等于恢复服务或定时任务，须分别读回验证。
宿主管理的linked worktree可采用其原生目录结构；新布局须与当前工作站共用Git common目录，并继续校验精确annotated tag、detached commit、完整clean源码与真实路径，目录名不充当版本身份。
外接卷launchd访问须通过宿主权限与真实启动/读回验证，安装器沿用`GUIYI_ALLOW_EXTERNAL_VOLUME_LAUNCHD=1`选项并核对所有required服务。

保留所有仍被 service-bindings、磁盘 plist 或现场进程引用的发布树；解除全部引用并完成现场读回后才清理。 SimNow还须检查installed/loaded的`--config`私有配置、稳定monitor身份锚中的API环境/SDK/账户根及许可路径；未知结构、不可读、链接或读前后漂移阻止清理。限定路径下的未决SimNow切换/恢复意图同样保留依赖；只有完整计划及正式终态证明闭合的记录才能作为历史，不能仅凭COMPLETE字样放行。只读 `python -m app.runtime_retention cleanup-plan /exact/root...` 汇总 binding/plist/loaded/进程引用；未知结果阻止清理，删除前重新扫描。未引用旧树不作为常驻回滚树。
只读引用盘点还覆盖AppSupport下已知的SimNow准备恢复、单层`pre-native-resume`、独立诊断、Feed恢复、带日期的稳定迁移及基础设施恢复/启动continuation候选目录。
现有`infrastructure_recovery_permit`必须属于完整受检库存；库存外的现存许可阻止清理，候选与配置前像也参与最终校验。
未安装的候选JSON/plist也会保留其源码、SDK/API环境和配置引用；候选plist只接受既有renderer的已知字段与参数形状。
发现未知执行覆盖、缺配置、额外嵌套、文件/目录库存或身份漂移即阻断，扫描不修改材料。
这些稳定恢复记录中的`UNKNOWN`或`COMPLETE`字样均不单独解除依赖；无适用闭合证明时仍保留命名的发布路径。
SimNow v7普通完成记录的发布路径来自冻结的`snapshot.preimage.release`，须与原plan同字段及candidate的release身份逐值相等，tag/commit须与candidate及其code身份相等；candidate本身不要求存在root字段，若存在则须相等。原意图/plan/hash及完整闭合条件不变，不修改历史记录来解除引用。
创建新树、构建、render/preflight、切换和健康读回完成后，逐树核对精确路径、版本、dirty/untracked、已集成状态、配置/loaded服务与进程引用；有用户修改或引用时停止该树清理。
保留必要运行JSON与日志证据，不保留整棵旧源码；不删除tag/Release历史，不触碰develop/main、普通任务树、行情、DB、Scope或安全配置。

应用管理的worktree使用Codex archive工具，普通Git worktree使用non-force的`git worktree remove`；独立旧clone只有在精确清单与引用复核通过后才能清理。

只维护当前应用实现，不维护旧版兼容矩阵或常驻回滚源码。修复在开发工作区完成、提交并验证后向前发布；现有工具要求的编号/tag由Codex处理，不单开版本管理任务。正式服务绑定受测commit，不移动旧tag或把dirty源码冒充原版本；必要历史源码从Git恢复。
安装器的原子失败恢复、preflight、身份校验继续保留；结果不明先停止相关mutation并只读核对，不能因清理而盲目重试。

## 仅工作站 API 与 Web 的前向安装

本入口适用于两端口正式服务与原释放目录均已缺席的工作站。它从六项合同和已发布 Git 对象复核原登记，逐项核对本机定义、PID 和 owner 锁，并在部署锁下对整份原登记执行一次 CAS。只有 API 与 Web 的 root、tag、commit、generation 和 label 更新。其他角色原登记与启动状态原样保留。

在已构建、已打 annotated 应用 tag 的独立发布树内运行。正式库须先通过独立迁移流程达到 `20261128_0060`。计划检查 13 张新增表的列、主外键、检查约束和索引，以及六个迁移文件的摘要。

```sh
./scripts/ops/macos/install-local-services.sh --read-workstation-host --root "$PWD"
umask 077
./scripts/ops/macos/install-local-services.sh --plan-workstation-forward --candidate-root "$PWD" --tag "$RELEASE_TAG" --commit "$RELEASE_COMMIT" > "$PLAN"
./scripts/ops/macos/install-local-services.sh --apply-workstation-forward --plan "$PLAN"
./scripts/ops/macos/install-local-services.sh --read-workstation-forward --plan "$PLAN"
```

计划有效十五分钟。CAS 前保存原始登记与精确计划，CAS 后通过所有者、监听进程、API 版本和 Web 构建字节核验结果。若中断先使用只读入口。已证实原登记仍在、定义未变、目标端口空闲时，`--cancel-uncommitted-workstation-forward --plan "$PLAN"` 关闭该次尝试。已证实新登记生效时，`--resume-workstation-forward --plan "$PLAN"` 仅继续当前两项的启动。状态与两份登记均不匹配时需核实现场。计划与恢复材料只保存在当前用户私有文件中。

### 已启用行情工作站的 API/Web 配置与交接

研究 worker 与本地模型使用独立的 `workstation-research.json`。把锁定的 worker 和验收过的模型放在发布树外的版本化目录，
用 `python -I -B -m app.api.workstation_settings install-research --source "$PRIVATE_JSON"` 安装。worker 路径成组提交，
推理执行器、权重及其 SHA-256 一起提交。清理检查读取此配置中的路径和实际目标，仍有依赖时保留该发布树。

正式 API 从当前用户的 `~/Library/Application Support/GuiyiQuant/workstation-api.json` 读取专用设置。
配置目录权限为 0700，文件权限为 0600，文件和路径必须由当前用户安全持有。JSON 对象支持四项 Plus 设置
`GUIYI_BACKTEST_PLUS_PYTHON`、`GUIYI_BACKTEST_PLUS_BUNDLE`、`GUIYI_BACKTEST_PLUS_COST_PROFILE`、`RQSDK_LICENSE`，
四项一起提供。已单独核准的只读数据库连接可用 `GUIYI_SIMULATION_READER_DSN` 单独配置。
将设置放在同等权限的输入文件中，通过应用虚拟环境安装。已有键的值冲突时操作中止，仅输出配置摘要和键组状态。
牛哇历史回测的 `GUIYI_NEWOW_BACKTEST_READ_DSN` 单独放入一份只含该键的输入 JSON。安装器将其写入
`workstation-newow-archive.json`，让 `v1.16.167` 回退时继续读取原 `workstation-api.json`。
跨版本正向检查要求档案角色对正式档案库的四张结果表具备读取权限，并在只读事务中验证表结构和写权限边界。

```bash
services/quant-api/.venv/bin/python -I -B -m app.api.workstation_settings install --source "$PRIVATE_JSON"
services/quant-api/.venv/bin/python -I -B -m app.api.workstation_settings read
```

在已构建的精确应用发布树中，同一解释器可交接当前八项服务中的 API 与 Web。先检查六项共享合同、行情服务 PID 与定义、
其余登记服务的状态和初始化的默认回测库，再按 API、Web 顺序预热候选、排空原进程、CAS 和读回端口。
正式 Tick 首页投影可持续运行。API 与 Web 交接期间核对它的精确发布、已加载定义、启用标记、配置摘要和独占进程，
并保留原登记与进程。仍保有发布树的旧日历服务须核对精确版本、已加载定义和空闲 PID；已经退役的服务仍需证明旧路径与启动状态符合退役合同。
API 排空期间为 SQLite 持有写入保留锁，要求单次回测与实验都已结束。已有队列时等待其自然完成。
每个新端口核验实际监听子进程、版本或页面构建字节；其它服务保留登记和进程。以下命令都使用本次发布的 tag 和 commit。

```bash
services/quant-api/.venv/bin/python -I -B -m app.workstation_port_release check --tag "$RELEASE_TAG" --commit "$RELEASE_COMMIT"
services/quant-api/.venv/bin/python -I -B -m app.workstation_port_release apply --tag "$RELEASE_TAG" --commit "$RELEASE_COMMIT"
services/quant-api/.venv/bin/python -I -B -m app.workstation_port_release check --tag "$RELEASE_TAG" --commit "$RELEASE_COMMIT"
```

`check` 输出 `pending`，两项已生效时返回 `switched`。API 交接已结束而 Web 尚未开始时，重新执行同一命令只处理 Web。
原生交接记录为未知时，先核对 `deployment-outcome.json`、登记、plist、owner 与端口，再决定恢复动作。
若 Reference 已按同代请求有意停驻，正向端口交接可在三条命令中都附加
`--reference-drain <当前 request_id>`。工具核对原停驻请求、launchd 进程、锁空闲及前后文件身份，
并保持 Reference 停驻及登记。其它行情服务仍按原条件核对。

现役 V2 的 `v1.16.159` 六项行情与提醒服务可与通过验证的退役候选并行。仅端口交接命令接受这组精确的公式包和启动器指纹变化，
核对候选读取源码和依赖、六项服务各自的 tag、commit 和登记指纹。候选的真实指纹只写到 API 和 Web 登记。
可从退役候选的虚拟环境显式检查并回退到已构建的精确 `v1.16.167` 发布树。回退使用相同端口交接与更高代次，
即使正向只完成一个端口也能恢复配对。历史档案连接只参与正向检查。

```bash
services/quant-api/.venv/bin/python -I -B -m app.workstation_port_release check-rollback --root "$V167_ROOT" --tag v1.16.167 --commit 625623d9c1eb8ee759656200b4b368b549700454
services/quant-api/.venv/bin/python -I -B -m app.workstation_port_release rollback --root "$V167_ROOT" --tag v1.16.167 --commit 625623d9c1eb8ee759656200b4b368b549700454
```

## 按服务连续交接

新增稳定目录 `~/Library/Application Support/GuiyiQuant/service-bindings.json` 是启用新拓扑后的唯一身份入口。
每项固定 exact annotated tag、commit、发布根、代次、启用状态、合同内容指纹及实际 launchd label。
共享 `run-local-service.sh` 只做稳定分派，业务 launcher 保留在各自发布树。普通发布不覆盖共享分派器。
API/Web 配套影响；未知依赖按全服务受影响。v1 对共享合同只接受内容指纹相等，不能证明兼容时阻止混合版本。
所有已启用服务都参加兼容检查，即使它们全部在本次受影响集合中，也不默许顺序制造未知混合版本。

纯离线研究在隔离环境验证，无需停启运行服务。共享合同兼容的独立消费者改动使用下方 `--plan-release`，以计划中的受影响服务、预检与交接证明为准。
共享合同不能与现有消费者并行时，使用[休市窗口整组发布](#休市窗口整组发布)的 `--plan-cohort`。

安装器的四个新入口在 legacy render/mutation 之前分派（计划文件需当前用户独占 0600）：

```bash
./scripts/ops/macos/install-local-services.sh --plan-topology --candidate-root /absolute/release-tree --tag vX.Y.Z --commit EXACT_SHA
./scripts/ops/macos/install-local-services.sh --apply-topology-plan --plan /absolute/topology-plan.json
./scripts/ops/macos/install-local-services.sh --plan-release --candidate-root /absolute/release-tree --tag vX.Y.Z --commit EXACT_SHA
./scripts/ops/macos/install-local-services.sh --apply-release-plan --plan /absolute/service-plan.json
```

拓扑初始化按候选安装器的精确身份和只读预检执行。旧 Tick V2 使用对应发布树的历史整组入口。首次接管已完成分钟来源按下文单独核对来源、账户和保留边界。

后两项只交接受影响的服务。候选使用临时 label，最多 120 秒纯读取/计算预热。
旧版停止领取，最多 10 秒收尾并释放 OS 独占锁；超时取消，旧版恢复领取。
候选取得新代次后，从原提交进度续接。现场核对 plist、loaded PID/env、心跳、实际 ready、冻结输入边界与消费进度；
API/Web 还读回 HTTP。定时服务仅在维护锁与无运行 PID 证明成立后重新注册日历，不 kickstart 业务任务。候选 label 晋升后继续由 KeepAlive 监督，直到下次被精确退休。
采集器本身的交接仍限于权威休息段、实际 pending=0 与 source cursor=tail。
API 始终一个进程，短暂重启会失效旧 snapshot token。UI/API 发布不会切换未受影响的 Feed/Live/Reference。
正式 API 交接先核对旧 owner 启动时的回测库路径摘要，并确认回测和实验均已结束。排空期间持有默认 SQLite 两库的写入保留锁。旧 owner 缺少启动证明时，端口交接停止在排空前。
同一工作台版本的 API/Web 使用同一代次。如果只完成其中一个端口，先读取现有交接记录和 owner 事实。终态明确后重建计划，已验证的端口保持原绑定，只交接剩余端口。

交接后的未知结果写入 `deployment-outcome.json` 并请求候选协作停止领取，不恢复旧发送权，不重试 provider。
全部正式副作用受 OS 锁与新代次二次核对约束；TTL、健康标签或候选预热不授予发送权。
新绑定存在后，旧一根安装器的 mutation 模式拒绝执行；只读状态按各服务根检查，不能用 API 根代表全部 Runtime。

一次交付简述实际测试、发布与运行结果，不为每个阶段重复生成报告。普通发布确认新代码与受影响功能/服务生效即可交付；
自然信号尚未发生单独注明，仅当交办目标要求自然闭环时以该事实验收，不拖住无关任务。
专用 Redis/PostgreSQL 测试不发送真实推送，也不能用启动或health冒充自然业务完成。

## 配置与变更 Gate

- [`deploy/launchd/`](launchd/)：Mac API/Web/Live/after-market、默认未安装的 weekly audit/reference worker 与日志轮转模板；验证命令见
  `TESTING.md`。
- [`deploy/frp/`](frp/)：FRPC/FRPS 隧道配置与分段验收。
- [`deploy/nginx/`](nginx/)：腾讯云 HTTPS/Basic Auth 反代模板。

安装器会把渲染时 checkout SHA 写入每个 plist 的 `GUIYI_RUNTIME_COMMIT`；只读状态脚本同时核对已加载
`GUIYI_PROJECT_ROOT`、该 commit 与当前 supervised checkout，避免把移动后的工作树 HEAD 当成已运行版本。

`--render-only` 可用于本地无副作用验证。任何 launchd 加载/重载、Runtime switch、腾讯云配置应用或
Nginx reload 都是真实外部操作，须属于交办目标并核对环境、服务范围与现场身份；无需逐项再次请示。
Reference worker 默认只在 `--render-only` 中渲染。`--confirm-reference-worker` 仅加载该 label，
要求已安装 API 的 root/commit 与候选完全一致、共享 launcher 字节一致，并创建权限为 0600 的
exact `.run/reference-worker-enabled` marker；失败时恢复 marker、原 plist 与原加载状态。
`local-services-status.sh` 对已启用的 worker 核对 marker、loaded root/commit 和运行状态，
对无 marker 的残留 plist 报错。安装模式不创建/激活 forward 流、不执行 0048 migration，
也不代表 Runtime 已切换或模型已接受；这些仍按 P9 精确批次分别验证。
交办目标覆盖发布、切换及必要恢复时可连续完成，分别核验对应 Gate；跨会话恢复与有界重试按 `AGENTS.md`，
不增加逐命令审批，不放宽 exact identity、preflight、兼容性或安装器失败恢复合同。

### Weekly operational full-history audit

`com.guiyi.quant-weekly-audit.plist.template` 从每周六 09:00 开始至 23:00 每小时提供一次有限触发机会，
用于覆盖休眠/唤醒或短时不可运行；应用层以本周六 09:00 为身份，整周最多建立一次真实审计尝试。
后续触发只返回 `already_attempted`，不会覆盖 `passed/findings/failed/skipped_busy`，因此不是失败 retry。
任务仍是 `operational_full_history` 只读审计，不含 `RunAtLoad/KeepAlive`，也没有 provider/data write 或通知能力。
`--render-only` 会渲染该模板，但不安装或启用它。

每周 label 只能在获得该次安装的明确外部操作意图后，从目标 exact Runtime checkout 执行：

```bash
./scripts/ops/macos/install-local-services.sh --confirm-weekly-audit
```

安装器在任何外部 mutation 前要求已安装 API plist 是非 symlink 普通文件，其
`GUIYI_PROJECT_ROOT` 与当前 checkout 完全相同，`GUIYI_RUNTIME_COMMIT` 与当前 40 位 Git SHA 完全相同。
此模式原子写入独立的 `.run/weekly-audit-enabled` marker，并只替换/加载
`com.guiyi.quant-weekly-audit`：不 bootout/kickstart 其他 label，不写 Market marker，
不替换共享 launcher/log rotator。weekly plist 直接指向该 exact checkout 中的
`scripts/ops/macos/run-local-service.sh weekly-audit-scheduled`，避免使用其他 checkout 的启动器。

`local-services-status.sh` 只从既有 Runtime health 打印有界的盘后 stage/attempt/symbol/成功操作数，
及独立 weekly status/through/findings。未安装显示 `disabled`，本周时点前显示 `not_run`，已过时点且没有本周尝试显示
`missed`；诊断不会自动运行审计、修复数据或通知。weekly label 不是现有 operational health 的 required service；安装成功也不证明
首次自然审计已通过、release 或 Runtime promotion。

### Market Runtime promotion preflight

#### Interrupted-run closeout before promotion

先使用已审查的新 CLI 对现役 root/commit 和原状态字节 SHA-256 执行一次只读核验：

```bash
guiyi data close-interrupted-after-market --runtime-root /absolute/current-runtime \
  --runtime-commit EXACT_40_HEX_COMMIT --expected-status-sha256 EXACT_64_HEX_SHA256
```

只有交办目标包含该收尾、且现场身份与精确计划一致时才追加 `--apply`。该操作只将原运行记录为 interrupted，
不证明更新完成，不修复行情、不安装调度。blocked/结果不确定立即停止，不删 JSON、不重跑；明确写入不确定时
须重新只读核实。旧 Runtime reader 不认识 schema v4/v5 会降级；新候选 reader 可以读取，但 promotion 的
phase/Live snapshot Gate 完全保留。安全收尾、发布、五服务同步和周审计安装仍是各自受控操作。
现役 v1.10.5 writer 下次自然运行会写回 schema v2，不能承接 v5 中断摘要；reader 降级不阻止覆盖。
收尾 apply 前须核对下一次旧任务窗口，确认届时使用任务目标内的新 writer，或任务范围确实包含暂停旧盘后调度；
保留收尾读回证据。不得仅凭收尾结果推导暂停调度或切换 Runtime。
旧 Runtime 在五服务解除引用前不得清理。

#### Compatible recovery proof and failed-install boundary

部署前的恢复候选必须是已经发布的 exact annotated tag、该 tag 的 peeled 40 位 commit，以及位于独立绝对
路径、detached 且内容不变的目标 root；候选代码必须能读取 schema-v5 盘后终态并保留规范化
`last_interruption`。v1.10.5 与 v1.10.6 不支持这个状态合同，schema v5 写入后不得将它们列为 rollback
或恢复候选。

候选代码可先对现役 Runtime 做一次只读兼容性证明：

```bash
guiyi data compatible-recovery-proof \
  --candidate-root /absolute/candidate-root \
  --candidate-commit EXACT_CANDIDATE_40_HEX_COMMIT \
  --runtime-root /absolute/current-runtime \
  --runtime-commit EXACT_RUNTIME_40_HEX_COMMIT \
  --expected-status-sha256 EXACT_64_HEX_STATUS_SHA256 \
  --expected-operational-products-sha256 EXACT_64_HEX_PRODUCTS_SHA256
```

该命令复用 `RuntimeDataBinding`，重新核对现役五服务、root/commit、精确 status 字节、operational
集合及 DB/Redis/Canonical/RQData 配置身份，只输出候选 commit/tree、hash/count、规范化中断摘要与配置
类别，不输出配置值。它没有 provider、DB/Canonical 写入、网络、通知、launchctl mutation、marker/plist
mutation 或安装能力；结果中的 `recovery_ready` 固定为 `false`，直到发布 Gate 另行证明 exact tag/peeled
commit 和 immutable recovery root，并确认恢复属于交办目标。

Market 安装固定先加载 idle 的 `com.guiyi.quant-after-market`，再加载并 kickstart
`com.guiyi.quant-live`；新 writer 的 root/commit 与 status ownership 因而先于新 Live 建立。新 root 不继承旧
root 的 `.run`，安装器不复制或改写旧 schema-v5 terminal status；旧 status 仍留在旧 root，作为 D 的不可变
审计事实。新 writer 首次自然运行才在新 root 建立自己的 status。

health 的跨版本历史证据另存 `.run/after-market-history.json`。Market 安装在只读 preflight 通过后
从精确旧 authority 保留有界终态摘要和原 commit/hash，不创建新 `after-market-status.json`，也不改
promotion predicate。历史成功在 API 中标为 `retained_success`，历史失败为 `retained_failure`；
当前失败、last_failure、卡住和不可读状态始终优先。相同源的重复保留幂等，冲突失败关闭。
Market 安装器由 Python wrapper 以不创建文件的方式独占旧 writer 既有 OS guard，继承同一 fd
并校验 inode/uid/锁排他性，从 preflight、证据保留一直持有到服务安装或失败恢复结束。
guard 忙、缺失或不安全时停止；genuine first-install 没有旧 writer 才不需要该锁。
旧树退休前仍封存原状态字节；历史证据不是新版本自然验收。首次补回已归档的历史证据使用
`python -m app.market_data.after_market_history --target-root EXACT_ROOT --source-status EXACT_FILE
--source-commit EXACT_COMMIT --expected-source-sha256 EXACT_SHA`，默认只读；精确校验后才加 `--apply`。

安装器在 candidate mutation 前只为 shared launcher、log rotator、after-market/Live installed plist 和两者
loaded/absent 状态保存有界精确前像，不复制或修改 status。此后从 shared launcher/rotator 的 copy/chmod、
activation marker 准备到 plist/load 的整个 mutation 区间都使用同一个失败恢复出口。部分失败时先按已尝试
label 的逆序 bootout candidate，再恢复文件并按原状态仅重载先前 loaded 的服务。安装器通过 Python
`runtime_status_authority` 取得所有 launchd loaded/absent 结论，shell 不解析 launchctl 输出；仅 exit 113 加
exact requested label/user 缺席可成为 absent，其他结果一律 unknown/fail-closed。除逐字节和 loaded/absent
状态外，每个恢复为 loaded 的服务还必须由 Python authority 精确核对进程 root、commit、arguments、working
directory 与 environment，全部通过后才恢复 activation marker 前像，并明确输出
`partial market install is blocked`。该恢复不会重试安装，也不会加载原本 stopped 的旧 writer；下一次安装仍需
新的 promotion preflight 与交办目标内匹配的安装操作。任一 candidate label 仍 loaded、bootout/print 不是当前请求
label 的 exact not-found、恢复或读回结果不明时，marker 保留且状态为 unknown/blocked，不能声称 stopped 或
recovered，也不切换到 v1.10.5/v1.10.6。

两个 market label 已成功启用且 marker 已提交后，前像或 marker backup 的删除只是 post-commit cleanup。
cleanup 不确定时不回滚已经提交的 Runtime，安装器以成功退出并显式输出
`cleanup=unknown retry_safe=false`，同时警告 `do not retry`；调用方必须把它解释为“安装已发生、清理状态未知”，
不能按普通安装失败自动重试。

#### Read-only promotion predicate

`install-local-services.sh --confirm-market-runtime` 只会执行一次
`run-local-service.sh market-runtime-preflight`。该 preflight 是只读检查，发生在外部 activation marker 准备、
runtime script 写入、已安装 LaunchAgent plist 替换以及任何 `launchctl` mutation 之前；仓库内 plist render
不属于这些外部 activation mutation。若 preflight 阻断，安装器非零退出，且不触碰 marker、runtime directory、
installed plist，也不执行 `launchctl` mutation；为解析 supervised authority 而进行的只读 `launchctl print`
可能已发生。

针对 stopped-terminal 的受控安装调用必须由外部受审 receipt 提供 SHA，而不是从现场 status 临时自算：

```bash
GUIYI_EXPECTED_AFTER_MARKET_STATUS_SHA256=EXACT_REVIEWED_64_HEX_SHA256 \
  ./scripts/ops/macos/install-local-services.sh --confirm-market-runtime
```

该变量缺失或与现场字节不符时 stopped 分支失败关闭；genuine first-install 不需要也不消费 status。

preflight 只读取 operational universe、权威 Calendar/Session phase、既有 immutable Live subscription snapshot 与
公开 after-market status。允许的通过原因只有：完整且 identity 有效 snapshot 的 `snapshot_ready`；所有品种真正
最早权威 Session start 前的 `before_first_session`；同日 after-market 已 passed、且 products 与 operational
顺序完全一致的 `after_market_complete`；以及无 current trading day、无 active Session 的
`non_trading_interval`。它不会把“下一段 session 尚未开始”误作 `before_first_session`。

跨 checkout 时，preflight 只调用 Python status authority，不在 shell 重复解析 terminal JSON。正常 loaded
分支从当前 supervised after-market launchd root 读取 status，并与 installed plist 声明交叉校验。D 后的
stopped 分支只接受 exact schema-v5 interrupted terminal、保留且未变的 installed plist/root/commit/config、
launchd domain 可读且 after-market label 明确 not-found、其他所有者身份精确，以及 Live heartbeat
新鲜且 recovery guard 已启用；调用方还必须在 source runtime env 之外提供受审 terminal bytes 的 exact
SHA-256，缺失或不匹配均阻断。读取前后重检任一 status/plist/root/process/config/heartbeat 漂移或 writer
重现均阻断。仅 genuine first-install 可使用 candidate root，并同时要求 label 明确 not-found、没有 installed
plist 且 candidate status 不存在；该模式不会读取残留或预置 `.run` status。任何 domain/permission/label 命令
错误，或 root 缺失、畸形、不一致，均以 `MARKET_RUNTIME_PROMOTION_STATE_UNAVAILABLE` 阻断；runtime env
不能覆盖 Python 选定的 status path、account HOME 或 caller 提供的 expected terminal SHA。

stopped-terminal 只解决 status ownership；不会把 promotion 判为通过。`snapshot_ready`、
`before_first_session`、`after_market_complete` 与 `non_trading_interval` 四个独立 predicate 原样保留。

已开始后的缺失 snapshot、无效/部分 snapshot、未知或分歧的 phase/session authority，以及 running、corrupt、
unreadable 或 chronology 不可能的 after-market state 一律阻断；公开 block reason 仅为
`MARKET_RUNTIME_PROMOTION_LIVE_SNAPSHOT_REQUIRED`、`MARKET_RUNTIME_PROMOTION_LIVE_SNAPSHOT_INVALID`、
`MARKET_RUNTIME_PROMOTION_STATE_UNAVAILABLE`。没有 override、repair、synthetic snapshot、retry、replay 或
fallback；通过预检本身不构成 Runtime promotion、release、Runtime ready 或 production verification。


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

### 持续记录的跨版本恢复状态

Market正常日切准备与Newow历史刷新分别使用既有稳定运行目录
`~/Library/Application Support/GuiyiQuant/market-day-metadata-preparation-minute.json` 和
`~/Library/Application Support/GuiyiQuant/newow-historical-refresh-state.json`，不放在release `.run`中。
对应独立锁、0600文件、原子提交及fsync保持；切换版本、退休worktree不得删除或重新初始化。
`inflight/blocked`仍须读回，不因新版本重新消费provider或重建资产；不兼容状态版本须显式迁移或阻断。
本次首次启用没有旧运行状态需迁移，initial历史receipt继续保留在任务证据目录。

Reference 历史刷新只在前台健康轮授予本地许可后领取一个工作单元，且 operational 品种
均由既有 MarketPhaseResolver 确认为 BREAK/CLOSED、下一 Session 距今超过 140 秒时才开始。
交易中、临近开盘或权威未知时保留 pending 意图并延后，线程等待不表示历史资产已完成。
单次许可最多一个已提交批次，保存现有恢复状态后在既有批次边界让出；完整输入读取仍保持
Canonical 维护锁。普通扫描不会反复取消长输入读取，真实 completed 观察与收尾会协作请求退出。
本地许可和两秒等待不授权接管源锁，超时仍按真实 SOURCE_BUSY 阻断。
只有服务明确证明在任何写入之前中断，才可恢复 pending；写入后的裸取消及未知状态保存
保持阻断与原始意图，不凭已有旧 resume token 盲重试。

首次拓扑切换的旧launchd KeepAlive可能在正常SIGTERM后复活；收尾必须确认原PID退出，在完整发送锁持有期间重新验证复活定义并卸载，不能把label出现新PID视为原PID仍在发送。真实print-disabled同时支持enabled/disabled及旧布尔格式，未知值阻断。

仅当旧拓扑已经局部停用、schema仍0050且没有新registry/观察基线/owner/安装preimage时，`python -m app.runtime_bootstrap recover-readback --output <absolute-plan>`冻结有限恢复计划；`recover-legacy --plan <absolute-plan>`重新校验后恢复原loaded Web启用状态和原空闲日历服务，不kickstart。原未知journal按原字节保留，失败恢复attempt禁止盲重试；恢复终态通过后另生成新的拓扑计划。该入口不处理已经迁移、安装或候选发送过的未知结果。


### Plus 回测包增量与补跑

正式盘后归档通过后，以当天已验证的主力映射和完整分钟端点执行 Plus 包增量。
验证暂存包后，在回测任务空闲时原子切换，保留同级 `.guiyi-plus-previous`。
`plus_bundle` 单独记录在盘后任务输出中。补跑从现役盘后发布目录使用同一经验证的 Market 环境，
先只读预案，再用 `--apply` 执行。

```bash
services/quant-api/.venv/bin/guiyi data update-plus-bundle --trading-day YYYY-MM-DD
```

### 旧版本历史交接

以下仅用于对应旧发布树的恢复和审计。

#### v2.0.12 停启切换

对 API 和 Web 已为 v2.0.10、底层仍为 v2.0.0 的现场，从精确的发布树使用
`install-local-services.sh --plan-runtime-cutover --candidate-root <absolute-release-root> --tag <annotated-tag> --commit <peeled-commit>`。
保存私有计划后，用 `--apply-runtime-cutover --plan <absolute-plan>` 停止旧服务并确认退出，再写入绑定。
新版本按 API、Web、Live、Reference、Feed、日历的依赖启动。旧 Alert 连同其未决任务退出执行，审计原件保留，首页投影维持关闭。
下一段开市可属新的交易日。已冻结的旧 Reference 回执只延期计算，原件与 ACK 原样保留，新回执按现行流程处理。

失败先使用 `--read-runtime-cutover --plan <absolute-plan>` 核对绑定。证实为新绑定时使用
`--resume-runtime-cutover` 继续启动同一版本。若仍为旧绑定，保留停驻和安装回执供向前处理。

#### Tick V2 同源休市整组发布（历史入口）

以下命令对应退役前的 Tick 发布树。旧 Tick V2 在同一 Redis 上升级时，从已构建的候选发布树运行
`install-local-services.sh --plan-tick-cohort --candidate-root <absolute-release-root> --tag <annotated-tag> --commit <peeled-commit>`。
先按 lock 安装 API、Quant Core 与 Market Foundation 依赖。计划有效 15 分钟，覆盖已启用的常驻服务及盘后、晚到恢复、周审计和日志轮转。首页投影按现役启用状态随组交接，Paper 与柜台宿主沿用自身绑定。

同一 Redis 的整组升级可在权威 Calendar/Session 认定的 `CLOSED` 或盘中休息 `BREAK` 执行。任一品种有活动 Session、仍处于末 Bar 60 秒确认宽限、距下一次开盘不超过 660 秒，或交易日身份不明，均停止切换。盘中休息和下一段 Session 必须属于 Redis 已登记的交易日；逐次重验既有订阅、Feed 排空和消费水位。历史冷停切换入口继续要求 `CLOSED`。
收盘归档完成后，下一段 Session 属于新交易日时，同一 Redis 计划增加 `--after-archive`。
入口要求上一交易日的正式归档和订阅清理已经通过 Canonical 读回，下一交易日全品种 Catalog 和 Session 已就绪且实时流尚未建立。
Redis 曾重启时，现役正式绑定和涉及品种切换的原计划配置必须一致，留存源流、完成流和索引按已封存摘要逐项复验。
切换沿用已有消费水位，并保留日历注册和在途准备记录。

盘中重启 Feed 后，下一段 Session 的首根 1m 若缺少 Tick 端点证据，将保留为缺口，依赖该分钟的聚合桶同样不发布。通过既有晚到恢复与盘后归档核对缺口。

旧牛哇历史 Reference 自动计算暂停。正式盘后归档与 Plus 增量仍按原生合同执行，已有 Reference 结果、确认和游标继续保留。
如果旧 Reference 已经停驻，预检冻结其同代 drain、进程及锁。绑定提交前保留旧进程停驻以支持安全取消，绑定已读回后才卸载旧定义。
后继角色只处理正式归档下的通用 Canonical Compute。切换读回分别报告旧 Reference 暂停和通用计算的实际状态。

从精确的 v2.0.0 旧 Tick 拓扑首次退役 Alert 时，计划命令额外传入 `--retire-alert`。预检冻结旧注册表、进程、完成流与游标、0050/0052 时代的历史投递表及 0060 Schema 的只读证据。获准后用 `--apply-tick-cohort --plan <absolute-plan>` 按同一计划执行，在权威休市窗口排空并停旧服务，保留旧定义和 Redis/数据库审计事实，在一次绑定提交中移除 Alert。启动顺序为保留的消费者、Feed、定时注册。后续同源升级沿用该旧发布树的正常入口。
RS 退役跨日保留的源流和完成流使用原退役计划与已切换后继回执锚定前缀，再按退役后的映射验证后缀。
前缀条数、末尾 ID、原件摘要或消费水位不一致时，整组预检停止。

异常时先执行 `--read-tick-cohort --plan <absolute-plan>`。精确旧注册表允许
`--restore-tick-cohort` 读取本次原始定义和停驻记录后恢复。精确新注册表仅使用 `--resume-tick-cohort`
核对已有进程并向前完成。定义或启动请求无法读回、边界已移动或注册表未知时保留现场。
Alert 退役计划保留 `unresolved_count`。若原进程重启可能改写未结诊断，旧侧恢复会记录 `restore_unknown`。
保留现场和原件，只读核对精确注册表、进程、锁和 attempt，不清空诊断来绕过恢复校验。
旧发布树须等现役绑定与恢复引用解除。此前 Web/API 若使用独立候选 label，核对其卸载和禁用状态，
按原始 plist 校验值封存旧定义，再按发布工作树清理入口逐棵核对。

### 正式分钟来源接管

正式分钟候选使用私有 `~/Library/Application Support/GuiyiQuant/market-minute.env`，精确标记为
`# guiyi-market-source: rqdata_minute`。`rqdata-minute-v1` 绑定独立、初始为空的本机 Redis、现有 Catalog 和
Canonical 根。候选配置只替换旧来源标记及 Redis 拓扑身份。旧 Tick 停止采集后的源流、完成流、配置前像、游标、事件和决策原件保全；新实例不复制旧游标为新来源进度。

首次切换先校验原来源最后完成分钟、全部消费尾部、实际运行绑定、在用账户所有权、账本及当日归档。旧 Feed 和共享来源的消费者均须确认退出。控制器在锁内封存旧证据，并以经校验的新交易日、rank1、Session 和新游标建立分钟基线。
接管保留原启用服务及账户账本，行情运行品种采用候选发布固定的范围。退役合约原件按原身份留存。
切换后分别核验自然首根分钟、Live 完成流、消费者水位、账户和盘后归档。正式现场以 [STATUS](../STATUS.md) 及实际只读读回为准。

从候选发布树运行
`install-local-services.sh --plan-market-source-handover --candidate-root <absolute-release-root> --tag <annotated-tag> --commit <peeled-commit>`，
以权限 0600 保存计划。通过预检后用 `--apply-market-source-handover --plan <plan>` 执行。若提交结果未知，
先用下述恢复读回入口核验注册表。确认新一代已提交且仍在首个 Session 前，才以同一计划调用
`--recover-market-source-forward --plan <plan>`，并保留原尝试结果。

`install-local-services.sh --read-market-source-first-completed --plan <plan>` 读取已接管的逐品种自然首根，核对
物理合约、分钟端点、接收/确认时间及来源代次。`--read-market-source-recovery` 和 `--read-market-source-accounts`
通过同一精确计划分别读取部署和账户事实。普通同源 `--plan-cohort` 不授予跨来源接管能力。

Market 跨 Redis 交接前，可在候选代码所在 macOS 宿主运行
`install-local-services.sh --read-market-account-handover --trading-day YYYY-MM-DD --consumer tqkq`
和 `--consumer subing` 查询一次性迁移的历史水位。
该入口仅读取服务绑定、私有设置和账本，输出预检证据。已启用账户的 owner 与消费尾部必须逐项读回。
已退役的快期和已停驻的苏冰旧 Run 使用各自归档证据。控制器重新核对宿主缺席、排他锁和原账本身份，
在切换、取消及同代恢复期间保持停用。已启用账户继续核对当日消费末端。

### 既有整组部署的交接与恢复

常规整组向前切换要求现役服务身份、启用状态和 Schema 合同通过预检。
所有 operational 品种须由权威 Calendar/Session 证明休市、无 grace、距离下一 Session 超过660秒；未知仍阻断。
计划有效15分钟，预热后和CAS前重新验证；停机预算600秒。预热只读Canonical，不伪造Live订阅、消费信号或发送通知。
日历先暂停，Feed先排空，全部旧所有者退出后持维护/所有者锁，一次CAS提交全部新绑定；消费者先于Feed启动，最后仅注册原日历。
CAS前失败仅在旧绑定明确未变时恢复原定义；CAS开始后未知结果禁止自动回滚或重试，需只读核对。私有attempt、原件和旧失败记录保留。
整组计划冻结已真实停驻owner的原drain；排空时沿用精确request，失败恢复不得取消或重启该旧owner。
原owner仍存活时保持原PID停驻；若已退出则保持定义缺席并保留`restore_unknown`，等待前向恢复读回，不能将保留drain视为旧读端可安全重启的证明。
闭市空闲证明须另行核对自然 completed Bar、消费者推进和盘后凭证；工程切换成功不声明整体Runtime Ready。

交接保存稳定历史刷新控制文件时，精确稳定目录路径复用该控制读取器既有64,000,000字节上限；原fd、防链接、owner、nlink、权限和读前后身份校验不变，普通配置与其他路径不放宽。

整组预热对已有恢复journal使用限定8MiB读取（仅稳定目录直接子项的generation/deployment/scheduled-update三类），原配置文件上限、防链接及读前后身份校验不变。
仅cohort显式午休预热可对BREAK使用Canonical：逐次fresh Session证明、无current Session、下次开市大于660秒，完整Scope计算前后须通过原生Feed静默证明；证明失败拒绝且不回退实时窗口。



仅cohort Reference预热可对SuBing W1 v2 scan使用`subing_weekly_unavailable_deployment_v1`：
MDS须证明每个owner完整物理前缀的有效W1与`weekly-d1-quality-v2`中断互斥覆盖全部权威端点，
并与独立rank1质量读取一致。明确中断路由仅记录`DATA_UNAVAILABLE`及来源hash，不计calculated、不生成capture/交易；
普通读取/预热、pending原件和evaluator不采用该例外；已保存seed/capture及evaluator完整性仍须通过原验证。
未知缺口、冲突、超时或证明失败仍阻断整组部署。
新的预热失败状态保留固定service/condition及白名单公开码，区分子进程超时、无效输出和候选拒绝；不保存异常原文。
Newow与SuBing forward共用MDS发布边界：Session完成不等于Canonical已发布，18:05前仅当日未发布尾部可等待；
旧欠期、物理源、owner及质量异常仍阻断，W1仍使用完整自然周。普通页面窗口及真实前像/seed预热不变。

卸载每项仅请求一次；在既定停机预算内等待真实label缺席与旧PID退出。CAS前恢复须先等待本控制器已请求的teardown完成（独立有界恢复等待），再取消drain，按原loaded前像恢复，不把异步仍loaded误当恢复成功。

若CAS前进入`restore_unknown`，先恢复并只读核对原态；`install-local-services.sh --resolve-cohort-restored --plan <original-plan>`仅审计历史计划身份，不执行过期计划。它要求exact旧registry/SHA、原plist及loaded前像、fresh owner/实际PID/OS锁、空闲日历、Scope/config哈希与本attempt不同目标label缺席，写唯一私有恢复receipt并fsync后才更新global指针。原attempt/state.json逐字保留；postCAS unknown、新registry或任何漂移均不能使用此入口。之后切换必须全新plan/attempt，全局工作树引用另按retention核查。


### 已完成CAS后的同版本启动恢复

版本CAS已被独立证明完成、但后续启动验收失败时，保留原cohort的 `outcome_unknown` attempt，使用独立 `postcas_forward_recovery_v1` 计划和receipt恢复当前已安装generation。该入口不安装、不CAS、不改配置、不回退版本或接收语义，只取消当前generation的精确drain并按消费者、Feed、原定时服务顺序恢复。混合安装、未知writer、身份/配置漂移或不能证明已完成CAS时拒绝。

旧cohort的完整保护快照仍按原old根逐字校验；当前运行根的完整保护快照独立冻结进新audit并逐阶段固定，共同真实路径、私有配置、DB/Scope及已启用marker均须保持权威，不按basename抹平两个根的历史状态。

恢复控制器从独立精确tag/commit的干净正式发布树执行，计划冻结控制器身份并逐阶段复验；控制器版本与运行服务版本分别记录，不能将控制器新发布冒充消费者已升级。

原cohort已启动Feed、仅在verified以`ReceivingLivenessError`停驻且完整十项effect可证明时，可显式使用
`plan --original-verified-feed-halt --close-feed-only`关闭原Feed，随后以同标志及`--feed-close-plan`生成新的同代恢复计划。
两步各单次执行，绑定原public/private plan、state、global与effect字节；关闭必须证明精确Feed、全部PID退出、owner锁空闲及完整来源/ACK前缀。
关闭receipt不表示恢复完成；只有后续正常恢复成功receipt才关联闭合原attempt与唯一关闭attempt。额外unknown、来源漂移或关闭结果不明均阻断，不循环接纳新失败、不修改原件。
原cohort合法记录history_retained=false时，恢复只接受原保全索引散列一致、旧/新盘后status与history均缺席、原protected无此两路径的严格缺席分支；非布尔值、文件存在或证据缺失仍拒绝。原记录不改写，控制器与运行服务版本分别核对。


当精确当前Live在固定drain下由launchd反复exit1重启、不能稳定停驻时，计划可显式冻结 `live_restart_intent`。只允许部署/维护锁内核对同一label、binding、安装/launcher、drain与实际进程身份后，先持久记录单次effect再发一次原生bootout；确认整个label absent、所有已观察PID退出、owner锁空闲，重验原件/数据库前缀及pending/UNKNOWN后，才可启动原Live和其他消费者。禁止kill、重复bootout、把active冒充parked，或根据未公开日志猜测内部异常。任何退出、锁或提交事实不明即停止相关恢复。

同版本恢复若发现旧日订阅为明确缺席（None），仅接受原生 `_closed_cleaned_idle_proof` 重新验证的全品种 CLOSED、未来 Session、盘后清理证据及 source/completed 全消费者 cursor==tail；不重造订阅。输出独立 cleaned 启动证明，缺席订阅哈希保持 None，合约映射另存哈希；空字典/部分订阅及其他缺失继续拒绝。

同版本恢复使用正常服务启动的权威Session/rank1/注册交易日校验，可处于TRADING、BREAK或CLOSED；不复用版本promotion的休市660秒条件，也不放宽原cohort条件。一般计划和仅关闭 Feed 的计划采用 15 分钟有效期、600 秒总预算。经停机证据确认后重新启动服务的计划采用 30 分钟有效期、1200 秒总预算。所有计划保留部署、维护和 owner 锁以及各阶段独立读回，只恢复原启用集合。

`confirmed_intake_halt` 仅接纳两层原生失败记录：A为Live卸载前缀，B为已确认A后启动消费者、在intake失败并停驻的前缀。新计划同时绑定A/B的public/private plan、state和effect身份；重新证明全部当前消费者精确parked、owner锁可取、Feed与日历absent、pending capture及UNKNOWN为0、完整源/DB/routes和所有当前尾部已ACK追齐。旧接收摘要不可逆时不得用摘要不等推断漂移或直接忽略，须以完整当前前缀校验替代；新快照固定静态context并逐阶段复验。只接受此两层链，不循环接纳新的未知attempt，不执行bootout，成功receipt解析A/B且保留原字节。任一额外effect、第三未决、漂移或未ACK当前尾部均拒绝。

`confirmed_feed_halt`只接纳该A/B之后的精确C：C必须为`confirmed_intake_halt`，仅有同generation的consumers、合法schema2 intake及精确label的Feed bootstrapped三个effect，在verified失败且没有成功receipt。完整冻结A/B/C公共与私有plan、state、effects和保护前像；其他或第四层unknown继续拒绝。
首次用`plan --close-feed-only --predecessor-recovery-plan <C>`冻结`stop_after=feed_close`，该终点进入plan hash。当前Feed须精确loaded且parked，冻结binding/plist/launcher/drain、所有已观察PID/后代及完整source原件/identity索引和completed DB/routes前缀。apply持部署、维护及owner锁，先耐久记录意图，仅调用一次原生bootout；等待label absent、全部观察PID退出、owner锁free及两次前缀不变，期间新增观察PID必须先入effect再验证退出。结果不明保留unknown，不重复卸载、不接纳该unknown为新前驱。
关闭成功只生成`feed_close_readback_v1`及`feed_closed`终态，不启动任何消费者、不修改全恢复成功指针，也不把A/B/C解析为已恢复。后续正常恢复须显式`plan --predecessor-recovery-plan <C> --feed-close-plan <关闭计划>`，冻结关闭计划公共/私有plan、state和receipt字节，并重新现场证明关闭与输入前缀；这些字节在每个后续阶段继续校验。只有正常恢复最终成功才由新receipt关联闭合A/B/C，原件保持不变。缺失heartbeat或单独parked状态不代替此次进程退出关闭证明。

若该close-only D仅有已记录的Feed卸载请求，随后在`feed_stop_intent`以`RuntimeIdentityError/SERVICE_IDENTITY_INVALID`停为unknown且无成功receipt，可显式运行`confirm-feed-close --plan <D>`。这是原件历史审计及新鲜只读确认，不执行过期计划、不调用launch mutation、不生成新恢复attempt。它要求精确C/B/A及D公共/私有plan、state、effect不变，当前Feed label absent、全部观察PID退出、锁free、其他消费者仍精确parked、完整双输入前缀与D意图一致且无其他unknown。仅写一次`feed-close-confirmation.json`关联D原字节和独立控制器身份；D原state及unknown保留。后续E只通过显式D引用读取该确认并逐阶段pin其字节，D不能作为额外递归前驱，任意其他unknown继续阻断。
卸载等待中的PID采样只核对精确root/commit/tag/generation、arguments及合法header PID，不把过渡state冒充ready；最终关闭仍须独立证明label缺席及PID全集退出。新代码不能倒推旧D未留存的具体launchd过渡状态。

接收快照schema2记录采样初始current_tail与结束final_tail。两个新鲜独占接收轮只有在前缀/合同不回退且ACK和DB共同前进，或两轮每分区均ack=current_tail=final_tail时才证明存活；空闲不由Session CLOSED或调用者标志推导。合法零进展且仍有积压只在原预算内等待，完整性或时序错误立即失败。

30秒活性样本过期不等于前缀损坏。等待循环逐次验证全部快照（包括同一owner cycle）的静态context、原件/routes、ACK及数据库前缀非回退；只有这条连续链通过后才能滚动活性采样窗口。两份样本采集时均须在各自owner cycle后30秒内，cycle严格递增且间隔不超过30秒，最终身份核验后最新样本仍须在30秒内；不接受任意旧基线。原120/240秒局部预算、600秒总预算及计划期限不延长。
若owner检查后在完整快照采样前刚超过30秒，仅专用`ReceivingCycleStale`进入上述等待；未来时间、无效时间及任何完整性异常仍立即失败，已形成的快照仍必须通过连续前缀校验。
接收等待先快速采样owner真实就绪，形成完整候选后重证Session、owner、身份及最新时效；Live正常poll暂时not_ready不清除已验证基线，也不授予就绪。
完整候选只在最新30秒、原预算及权威Session/民用日/06:00和18:00边界内，在最多5秒内发起最多25次真实就绪重读；单次读取完成后仍须校验时效与预算。前后均须读到同一进程真实ready，不缓存或合成ready。进程身份变化清除旧候选，保留跨进程的输入/ACK连续性校验，重新取得同一进程的两个新鲜接收轮；换进程与样本过期同时发生也不得回填旧候选。局部120/240秒及总预算不延长。控制器预算中断与来源校验错误分别保留，不把预算回调异常改写为来源冲突。
原cohort Feed关闭已完整证明后，若其正常恢复仅启动同代消费者、以明确intake READY_TIMEOUT停驻且Feed未启动，可复用`reconcile-stopped`生成新鲜停止确认。原close和失败normal的公共/私有plan、state、receipt逐字绑定，额外effect或未决记录拒绝；已闭合历史仅通过原生typed闭合证明排除。该确认不表示旧失败成功，也不执行启动；后续仍为独立的既有stopped恢复计划。
若该恢复已经完成合法schema2 intake并启动精确Feed，仅在只读verified阶段以已知控制/接收错误停驻，则同一入口可确认`feed_state=parked`，不能把它当作已退出。必须显式`plan --stopped-confirmation <确认> --close-feed-only`并单次执行原生关闭；取得完整PID退出/锁/双前缀关闭回执后，再以同一确认及`--feed-close-plan <关闭计划>`生成普通stopped恢复计划。关闭结果不明、额外effect/unknown、来源或身份漂移均阻断，旧记录不改写。
同一停止确认入口也接受严格的定时注册失败前缀：恰有consumers/intake/feed/verified四项完成效果，两个接收证明及verified完整且有效，失败恰为calendars阶段的REDACTED/COHORT_FORWARD_STEP_FAILED。原失败仍UNKNOWN；只有当前四个定时定义均absent、全部owner停驻、保护前像与数据/ACK前缀及pending检查仍通过时才可生成新停止确认。任何已加载定时定义、新盘后状态/历史漂移、额外效果或缺失证明均拒绝，不重放原计划，也不推断过去未发生副作用；后续沿用单次关闭Feed和独立同代恢复。
若同代恢复完成全部五项效果并已写入哈希匹配的回执，仅在 `recovered` 阶段超出原预算而再次停驻，可对该终态执行 `reconcile-stopped`。它验证原结果指针、回执、此前停止确认和 Feed 关闭链，并现场确认全部定时定义禁用且空闲。close-only 计划逐项持久记录原生卸载意图，核验定时定义缺席后再关闭 Feed；任一结果不明阻断后续恢复。新的同代启动计划仍用 15 分钟期限和 600 秒预算，成功回执关联原失败，旧记录保持原样。

新的verified失败在原生attempt中仅补充固定子步骤与合法带时区采样时间；接收异常仅保留精确类型的固定公开码，不记录异常原文或回溯。新诊断不能用于倒推旧attempt未记录的失败原因，也不增加对未决恢复前缀的接纳范围。

接收存活由独立typed证明确定：原冻结SourceProof完整不变、active v2边界与原升级意图匹配、所有已ACK原件及冻结routes在数据库中逐条完整，其他分区不回退；有积压时须两次新鲜有界receiving cycle显示ACK与数据库前缀共同前进。计算等待及BLOCKED分别展示并继续逐流fence，不借此清除失败或重试；接收错误、原件/routes/身份异常、接收提交未知、恢复前未归属pending capture、失权或超时拒绝。旧尾部全部追齐是后续独立验收，不冒充启动完成条件。

若恢复attempt在单次Live卸载后进入unknown，而独立原生读回已确认label缺席、全部观察PID退出、owner锁空闲及其余消费者仍停驻，可用显式 `--predecessor-recovery-plan` 冻结仅此已确认前缀的continuation。新计划绑定原cohort及前驱operator/private plan、state、effect字节hash，前驱effects必须仅为Live卸载意图，target必须同一当前generation；从consumers开始，路径不得调用bootout。其他未决attempt仍阻断。成功的新receipt通过精确关联事实闭环此唯一前驱，两个原unknown文件都不改，不能以通用allow-unknown、清记录或重跑旧计划代替。

恢复成功写新receipt并更新全局恢复结果指针，不能把原attempt改为成功。结果未知时停止相关mutation并独立读回，不盲重试。恢复前缺失的自然原件显式记录，禁止用provider历史补成Live事实；不回放Alert或补发旧通知。

### Reference receiving v2 交接

先升级0053新增两表，发布兼容版时接收协议仍为旧版；`ReceivingProtocol.request` 只在schema可读后登记
稳定的升级意图，不改Redis。原生独占所有权交接后的实际启动冻结现有各日游标/尾部，再原子启用v2。
候选warmup只读，不写升级状态或生产intake_error。不得同时启动两个接收者。
已声明 `reference_backlog_handover_v1` 的精确候选允许保留Reference未确认后缀：计划冻结v2意图、0053与启用流身份、全分区及游标前像；全部旧所有者与Feed停驻后逐条校验原件及identity索引，冻结完整hash、数量、容量与边界，并在停服前和CAS前独立重验。其他消费者仍须追尾，pending capture须为0；未知、冲突、缺原件、容量或原期限不满足仍取消。控制器不推进游标、不激活协议，由新实际所有者独占启动。
首个v2持久接收后禁止回退到旧“计算完成才ACK”的语义；只能用兼容版本或前向修复。
0053原件非空时downgrade拒绝，禁止删除原件以完成回滚。
接收异常持久保留并停止intake；已提交的各流原件仍可计算，health分别呈现二者。

首次激活但未有自然Bar的Reference流，预热只能在完整原始flat seed、receipt、manifest及散列链验证后记为initialized，
不能记为calculated；已计算但缺前像继续拒绝。v2每轮有界接收可发布receiving_cycle，原计算ready/blocked不改。
原生交接仅在独立只读复核protocol/schema/owner/游标及所有当前冻结head后，分别接受durable_receiving、
backlog或waiting_history运行模式；普通PENDING必须无错误，历史等待与worker阻断逐项全等。
身份漂移、BLOCKED/UNKNOWN、接收异常及未证明fusion依赖仍拒绝，所有旧身份与时限Gate不变。
DB队列空不能证明Redis追尾，运行切换及自然业务验收仍分别记录。

### 消费者恢复失败后的停驻确认

控制器退出后若日志精确停在 `intake_complete`、接收已追平且尚未写入 Feed 阶段，可用
`plan --continue-after-intake <interrupted-plan> --output <new-plan>` 只读冻结新计划。
冻结和应用时复核原计划与日志字节、已运行消费者、Feed 缺席和定时任务窗口。
应用从 Feed 接续，保留 Feed 与每项定时任务的意图和读回。接续自身中断后保留已记意图，禁止复跑同一计划。

`python -m app.runtime_cohort_recovery reconcile-stopped --plan <failed-plan>` 仅接纳同一安装generation、
完成consumers后在intake超时且从未启动Feed的失败边界。部署/维护及真实owner锁内重证当前parked、Feed与日历缺席、
观察PID退出、安装/配置前像及完整原件/routes/ACK前缀；使用当前drain，不恢复旧控制文件。追加唯一
`stopped-confirmation.json`，保留所有原unknown/state字节，不改全局成功指针。相同事实重复确认幂等，额外effect、
未关联unknown或漂移拒绝。历史关联按有限扁平文件哈希集合验证，不递归增加特殊前驱模式。

随后使用 `plan --source-plan <original-cohort> --stopped-confirmation <confirmation> --output <new-plan>`
冻结新15分钟计划，预算仍600秒；`apply-plan`一次恢复当前generation的消费者、接收、Feed、综合校验及原定时服务。
成功receipt关联闭合该事故，旧失败不改写。收尾确认本身不代表服务恢复，也不允许重跑旧attempt。
正常cohort与同版本恢复共用完成接收报告及双fresh前缀验证；v14的`cycle`与`receiving_cycle`均可作为完成报告，
不同stage不互相冒充两个轮次；计算pending/blocked独立于接收活性，UNKNOWN及完整性问题仍拒绝。

### 旧发布树清理

运行 `python -m app.runtime_retention cleanup-plan /exact/old-release-root ...`。
按实际服务绑定、安装及加载定义、进程、工作目录和仍可启动的配置核对引用。
旧部署的历史日志保留在原处供现场排查，清理旧源码无需封存。
只对干净、精确且允许清理的发布树执行 non-force `git worktree remove`。
开发工作树、现行发布树和 Git tag 保留。


## 模拟账户来源

工作台通过 [模拟交易中心](../openspec/specs/simulation-center/spec.md) 读取 VeighNa CTP 上报的 SimNow 证据。快期执行已退役，交易复盘通过 `TQKQ_HISTORY` 查询旧证据。历史的账户原件、权限隔离和确切源码引用仍用于审计与部署保留扫描。

### 苏冰 15 品种共享 Paper 托管

新范围为 15 品种共享组合，独立于快期和标准 cohort，`auto_order=false`。正在运行的旧 16 品种组合保留原身份、账户和退出义务，等待核验范围交接。
使用exact-tag发布树的 `scripts/ops/macos/install-subing-paper.py` 安装唯一
`com.guiyi.quant-subing-paper`；私有状态固定AppSupport/GuiyiQuant/subing-paper，不随源码树移动。
旧 `com.guiyi.quant-subing-development-model` 应停用并移除其自启动plist，原账户和事件保留。
安装/业务输入与恢复边界见 [苏冰共享模型](../docs/SUBING_DEVELOPMENT_MODEL.md)。
托管验收分别核对进程身份、15 品种事实和自然业务水位。缺当前事实时保持等待。旧 16 品种运行需先完成范围交接。

### 首页策略摘要恢复任务（可选，默认未启用）

`home-projection` / `com.guiyi.quant-home-projection` 只读取 Catalog/Canonical，发布首页派生资产和
有界工作状态；不下载行情、不发通知、不接触账户。模板存在不代表已安装或启用。
启用后闲时每60秒检查来源，计算子进程120秒硬截止、独占工作锁和可恢复预算详见
[首页合同](../openspec/specs/market-home-overview/spec.md)。owner活性与摘要业务成功分别核验。

已有 service-bindings 的主机使用原生增量计划，精确继承当前 API 的 approved root/tag/commit/contracts：
`--plan-optional-service --service home-projection` 默认仅登记 disabled；只有明确的 `--enable` 才计划启动。
将计划保存在私有文件后，使用 `--apply-optional-service-plan --plan /absolute/plan.json`。
两项均由 `scripts/ops/macos/install-local-services.sh` 转发；计划15分钟有效，CAS/磁盘前像/loaded及
owner读回不匹配就停止。不能通过手写registry、复制marker或额外bootstrap绕过计划。

prepared阶段且尚未请求启动的中断可由 `--rollback-optional-service-plan --plan /absolute/plan.json`
原生恢复。starting/outcome_unknown保留原件和drain，不重复apply、不直接回滚或重启。
旧registry缺少该可选项仍可发布；普通release不自动添加/启用。已启用后的升级走cohort，单服务
selective发布明确要求 `COHORT_REQUIRED`，避免候选Disabled/marker不完整的切换。

首次启用前必须先发布包含该模块的正式版本；仅develop提交不能给旧正式树安装新任务。
正式默认 `guiyi home build` 只读回已启用所有者状态，独立开发构建请显式选择Canonical外JSON输出。
停用不删除 `.derived/newow-home.json` 或 `.work.json`，失败/中断与历史截止仍需如实展示。

正式分钟来源的首页任务从包含正式概览生成能力的精确应用发布树启用。该入口适用于已禁用、未加载、无 owner 且已有可核验
launchd 配置的单一 `home-projection`。目标发布须与所有启用服务的运行合同一致，保持其他服务的版本、绑定和进程。
它沿用现役 `market-minute.env`，只更新首页任务的 launchd 配置和绑定，保留启用前快照及结果。

从目标发布树运行 `services/quant-api/.venv/bin/python -I -B -m app.runtime_formal_home_activation plan --tag <annotated-tag> --commit <peeled-commit>`。
将计划输出保存为权限 0600 的私有文件。用同一入口的 `apply --plan <absolute-plan>` 生效，计划有效 15 分钟。
已运行的正式分钟来源首页任务使用同一入口的 `plan --upgrade`，继续提供精确发布 tag 和 commit。计划固定旧 owner 的
进程和代次。应用时先请求旧 owner 排空，确认已停驻并释放写入锁，再卸载它的 launchd 任务。旧标签和旧进程均退出后，
切换首页任务的绑定并启动新 owner。其余服务与容器保持原有运行状态。

`rollback --plan <absolute-plan>` 可在尚未请求启动新 owner 时恢复。首次启用仅允许恢复 `prepared`；
运行中升级在排空阶段取消本次请求，卸载后须证明旧进程已退出，才能按原绑定和配置恢复旧 owner。
启动结果不明时保留记录，先只读核对绑定、launchd 和 owner，禁止重复启动。业务验收用正式首页接口核对 HTTP 200、
`projection_status=ready` 及现行完整品种范围。

### 牛哇旧观察区间退役（11/19 owner选择）

`scripts/reference_interval_retirement.py --phase execute --exact-root <现役exact发布树> --exact-commit <commit> --inventory <已批准triage.json> --plan <新私有plan.json> --attempt <新私有attempt目录>`
只接纳固定库存hash、59品种236路。脚本要求已发布的新Reference读写端及PostgreSQL；单独请求Reference排空，
持有本次request围栏与持续核验的Catalog租约，不停Feed/Live。计划内每品种首H1来自完整Calendar/Session；
提交前严格校验原件、旧区间、35笔OPEN中断、新空种子/回执及真实期限。一事务全成或回滚，不伪造补算或通知。
整个事故使用固定、排他的business claim；换attempt/plan路径不授予重复写入。写前失败可撤销自身排空；
写入意图后结果未知保持停驻，先用同一脚本 `--phase readback --exact-root ... --exact-commit ... --inventory ... --plan ... --expected-plan-hash ...`
在同一显式只读快照校验终态。独立读回不是再次apply，也不自动取消未知排空。成功写入后只允许有证据的向前修复，
不能删除原件或回改历史交易；新流达到自然预热与产生参考交易须另看实际观察。

## Market Foundation 独立发布

组件版本由 `services/quant-api/app/market_version.py` 声明，使用
`market-foundation/v0.1.0` 形式的 annotated tag。发布树目录使用
`release-market-foundation-v0.1.0`，与应用版本目录并列。切换沿用
`--plan-release` 和 `--apply-release-plan`，按实际变更选择服务。
对精确 tag 的待用发布树运行 `bash scripts/ops/macos/build-market-foundation.sh --data-only`，
安装独立 Market 环境并校验分钟接入模块。采用新 launcher 的工作站发布树
也要先构建该环境。制品位于 `services/market-foundation/.venv`，其中
`market-artifacts/build.json` 提供精确提交、Market 锁和 Core wheel 摘要。
工作站清单引用实际候选构建输出。采用前对所有受影响且启用的 Market 服务检查环境，
按适用的同源或协调交接流程执行。[构建和复验入口](../services/market-foundation/README.md)

首次采用前，先按应用发布流程更新读取 registry 的服务和部署控制器，
使它们识别 Market tag 并采用新的合同基线。独立计划比对各服务已安装提交，
仅为已明确归属的 Feed、Live、盘后实现改动生成候选绑定。Catalog、Bar、Session、
Redis/journal、归档凭证和其他共享运行代码变更需要协调发布。盘后定时任务交接前保留旧版清理证明
及迟到重试状态，迟到任务按现役盘后绑定读回状态。
兼容的应用独立发布保留已采用 Market tag 的服务绑定。

Feed 独立切换使用权威 Session 静默窗口、旧 owner 心跳、source 尾部读回和现有 CAS。
提交前失败按现有取消流程恢复原 owner，提交状态未知则先独立读回绑定和消费水位。
现场读回与首启状态见 [STATUS](../STATUS.md)。范围由当前发布中的 `operational_products.txt` 和实际绑定共同证明；
旧源按其原运行身份留存。
现役范围变更需先确认上一范围的归档、订阅和游标，再生成适用的切换计划。
次日元数据准备使用来源与范围绑定的独立状态文件。旧来源或范围在同一交易日存在未决提交时，先核实原任务结果。
正式 Canonical Compute 的订阅跳过退役品种，并使用新版进度文件保留旧范围的计算水位。
旧范围的盘后状态、成功凭证和迟到处理记录随切换前像留存，新范围的盘后水位从自身首份凭证开始。旧盘后提交结果未明时阻断切换。

### 保留原 Tick 日志的工作站恢复

正式 API/Web 已运行且原行情服务根已失效时，`install-local-services.sh --audit-market-recovery --day YYYY-MM-DD`
只读核验已登记的交易日、57 个 rank1、全量原始流与索引、Live 游标、规则和通知配置。应用发布并构建后，在精确发布根运行
`--plan-market-recovery --root "$PWD" --tag "$tag" --commit "$commit" --day "$day"`，以 `umask 077` 保存输出计划。
`--apply-market-recovery --plan "$plan"` 在休市窗口内原生停驻 API/Web，将八个已选服务切到新代次并读回。
盘后与延迟恢复按原日历装载。保留旧通知开关、其他登记和账户进程。独立核验用 `--read-market-recovery --plan "$plan"`。

中断后先读同一计划的 authority/phase。休市窗口内 `--resume-market-recovery --plan "$plan"`
从已证实的旧或新注册继续，保留原始注册前像和排空请求。新启动失败会停驻本次八项；修复依赖后沿原计划继续。
新交易时段如已开始，需按现场验证新的业务边界，不能重做首次注册。Reference 等待现有或新归档凭证。

已发布控制器可接续前一发布留下的同一份未完成恢复计划。在更高版本、干净 detached 的控制器发布根内，用
`--verify-pending-market-recovery --controller-tag "$control_tag" --controller-commit "$control_commit" --plan "$plan"`
独立只读检查控制器、原计划前像和候选自身解释器生成的目标身份及八份 plist。检查成功后只执行一次对应的
`--resume-pending-market-recovery`，使用相同参数。控制器对每个旧服务提交一次卸载，然后有界等待读回。
若超时，保留原计划与卸载意图，用现场只读状态查明结果。服务继续使用原计划指定的发布根与版本。
完成后可用独立控制器的 `--read-switched-market-recovery` 和相同参数只读检查。Feed 与 Live 每轮会暂时清除 ready，控制器在最多 8 秒内核验同一 PID 的新鲜成功状态，并输出 PID 与对应时间。

### 同一分钟源的 51 或 44→43 品种切换

从已构建的精确应用发布树运行下列只读预案，品种范围来自正式绑定和发布树。

```bash
./scripts/ops/macos/install-local-services.sh --plan-market-direct-start \
  --retire-from-formal-minute --candidate-root <absolute-release-root> \
  --tag <application-tag> --commit <commit> --trading-day YYYY-MM-DD
```

预案校验原 51 或 44 品种已归档并清理、旧分钟流和索引完整、Live 游标追尾，以及次日 43 个品种的权威主力与时段。目标交易日的 Redis 分区应处于尚未初始化的状态。控制器只读保留原 Redis 实例、流、索引和游标，次日订阅仍由 Feed 在开盘时创建。

将预案保存到权限 0600 的文件后，沿用 `--apply-market-direct-start --plan <private-plan>`。旧服务停稳后才安装并提交新版绑定。提交前中断可在原绑定和 Redis 证据都复核通过时使用 `--cancel-uncommitted-market-direct-start` 恢复旧服务。提交结果不明先运行 `--read-market-direct-start`，按原计划读回后再决定能否恢复启动。

### 同交易日的正式分钟版本交接

43 品种已启用并需同时升级应用和 Market 合同时，从精确应用发布树运行
`--plan-market-direct-start --upgrade-formal-minute --candidate-root <absolute-release-root> --tag <application-tag> --commit <commit> --trading-day YYYY-MM-DD`。
要求当日已注册、所有品种处于权威静默窗口、无时段尾部宽限、下一 Session 超过 660 秒。
原 43 品种订阅须与 Catalog rank1 一致，Live 游标须追到源流末尾。计划固定 Redis 实例、订阅、两个流的原件及索引、Live 游标和合约预热进度。
两个新 tag 使用同一提交，Market 继续使用独立发布树与锁定环境。沿用上文同一 apply、read 和提交前取消入口。
新 Feed 和 Live 必须在静默窗口内完成读回，开盘后仍可核查绑定和现场进程。归档继续按原日历自然执行。

### V2 直接首启

在精确应用发布树使用 `install-local-services.sh --plan-market-direct-start --candidate-root <absolute-release-root> --tag <application-tag> --commit <commit> --trading-day YYYY-MM-DD`。
计划验证正式品种在开盘前的 Session 与 rank1、现有 Catalog schema、已安装 Core/Chart 和独占空 Tick Redis。
新服务从私有 `market-tick.env` 读取 Market 配置。计划用现有 `project.env` 复核同一 Catalog 和 Canonical，以独立 Redis 服务新源。

交易日已开盘时，可以显式加 `--active-session`。计划确认正在交易的品种属于指定交易日、全部正式品种的 Session 和
rank1 齐全、旧实例该日订阅和观察原件为空，且下一时段边界前留有部署时间。启用后读回新采集的真实完成分钟。
当日开盘至启用的观察缺口保留。权威历史行情由盘后米筐流程发布，历史分钟不进入实时观察流。

用 `--apply-market-direct-start --plan <private-plan>` 执行。部署锁下校验原 registry 字节、确认旧注册服务空闲并停驻其 launchd 定义，
保留 registry 和安装前像，在空 Tick Redis 建立新代次和水位，再原子更新服务绑定。启用 API、Web、Feed、Live、Reference 和盘后。
迟到恢复、周审计及日志轮转沿用原启用设置。首页投影、快期和苏冰账户不进入本次启动。
旧工作树、旧 Redis 游标和原账户水位不参与首启。旧观察、账本及行情资产继续留在原处。
共用 Catalog 的未决提交和同日元数据写入保护继续有效。

中断后用 `--read-market-direct-start --plan <private-plan>` 读回 registry 和 Redis。Redis 已精确初始化或 registry 已提交时，
对原计划显式使用 `--apply-market-direct-start --resume --plan <private-plan>`。开盘窗口过后只核验已经在运行的行情服务，
允许补注册空闲的既有日历任务。旧 registry 字节仍匹配且目标 Redis 可证为空或匹配未使用的初始基线时，可用
`--cancel-uncommitted-market-direct-start --plan <private-plan>` 关闭该次尝试。取消保留已停驻的旧服务、安装前像和已初始化的目标 Redis。
若目标已初始化，新计划须使用另一个可证为空的目标实例。

58→57 范围变更使用同一计划入口，加 `--preserve-tick-journal` 并指定下一交易日。
此模式要求旧范围正式归档和缓存清理凭证已落定，旧源 Live 游标已到尾，旧 Reference 按盘后凭证运行。
它冻结旧 source、completed 及其索引摘要和同一 Redis 实例，在休市窗口排空旧进程，再按原安装器执行 CAS。
旧流、注册日和游标保留在原处。新进程先从已归档的休市状态启动，下一交易日由正式 Feed 正常初始化 57 品种。
切后原生读回核对正式 API 的版本、完整品种目录，以及 RS 行情和指标端点的退役响应。已有自然验收沿用。

同交易日仍有后续 Session 时，加 `--retire-rs-in-quiet-window` 并指定已注册的交易日。
此入口只接受所有旧品种都已休市、前一时段宽限已结束、下一时段属于指定交易日的窗口。
它确认 57 品种权威映射和时段，排空并停止旧进程，校验源流和完成流的索引及尾端，再以 Redis CAS
保留旧订阅快照并更新正式订阅。流、索引、游标不改动。新一代 57 品种使用原交易日继续运行，盘后按 57 品种对账。
中断后先读回再按原计划恢复。尝试记录保留旧快照和切换时尾端的摘要。
同日流包含两份观测范围，现有单范围历史投影重建工具会拒绝处理该日期。

IC、IM 加回正式采集时，通过 `--plan-market-direct-start --admit-ic-im` 指定下一交易日。
历史研究范围可先包含 IC、IM。只有满足正式接管条件时，待切版本才把它们加入 operational 文件。
计划要求现役旧范围恰为新版 59 品种去掉 IC、IM，旧交易日已通过正式归档与清理读回，
新交易日具备权威 Calendar、Session 和 rank 1，且尚未在同一 Redis 建立订阅或观测流。
交接沿用原生 apply/read/resume，保留旧流中的订阅快照、原始行情、索引和游标，
新交易日由 Feed 正常建立 59 品种快照。验收分别读回运行范围及 IC、IM 的开盘实况。

注册日已建立 57 品种流时，加 `--admit-ic-im-in-quiet-window` 并指定同一交易日。所有现役品种须休市，
旧源流须已确认到尾，两个新增品种的首个时段须尚未开始。控制器冻结并核对旧订阅、流、索引与游标，
原子更新订阅快照。后续整组预检按切换前后两段验证当日流。需要整日单一快照的历史投影重建入口继续拒绝该混合日。
切换后分别读回 59 品种订阅快照和随后自然发生的 IC、IM 采集。
