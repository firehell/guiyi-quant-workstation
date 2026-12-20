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
`/Volumes/扩展盘/worktree/release-vX.Y.Z/guiyi-quant-workstation`。行情与应用共用这一棵正式源码树，分别使用 `services/market-foundation/.venv` 和 `services/quant-api/.venv`。
各服务使用其正式绑定的发布树，不另建Application Support中的runtime克隆；安全配置、共享launcher和日志保持Git外既有位置。
数据服务的 launchd 标准流写入 `~/Library/Logs/guiyi-<service>.launchd.log`，结构化日志仍写入 `~/Library/Logs/GuiyiQuant/`。数据服务重新安装或交接后，即使结构化日志目录此前被移除，launchd 仍可启动任务，服务会在写日志时重建目录。本机不再安装定时日志轮转任务。现有日志保留，后续需留意磁盘占用。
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

在已构建的精确应用发布树中，同一解释器可交接当前七项服务中的 API 与 Web。先检查六项共享合同、行情服务 PID 与定义、
其余登记服务的状态和初始化的默认回测库，再按 API、Web 顺序预热候选、排空原进程、CAS 和读回端口。
仍保有发布树的旧日历服务须核对精确版本、已加载定义和空闲 PID；已经退役的服务仍需证明旧路径与启动状态符合退役合同。
独立苏冰 Paper 运行时，端口交接核对同仓正式标签、启动参数、工作目录、运行进程、持有的账户锁和接续证明摘要。
保留原进程，交接期间上述身份漂移即停止。该核验只适用于端口交接，不允许冷启动工具接管账户。
API 排空期间为 SQLite 持有写入保留锁，要求单次回测与实验都已结束。已有队列时等待其自然完成。
每个新端口核验实际监听子进程、版本或页面构建字节；其它服务保留登记和进程。以下命令都使用本次发布的 tag 和 commit。

```bash
services/quant-api/.venv/bin/python -I -B -m app.workstation_port_release check --tag "$RELEASE_TAG" --commit "$RELEASE_COMMIT"
services/quant-api/.venv/bin/python -I -B -m app.workstation_port_release apply --tag "$RELEASE_TAG" --commit "$RELEASE_COMMIT"
services/quant-api/.venv/bin/python -I -B -m app.workstation_port_release check --tag "$RELEASE_TAG" --commit "$RELEASE_COMMIT"
```

`check` 输出 `pending`，两项已生效时返回 `switched`。API 交接已结束而 Web 尚未开始时，重新执行同一命令只处理 Web。
原生交接记录为未知时，先核对 `deployment-outcome.json`、登记、plist、owner 与端口，再决定恢复动作。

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
同范围交接可在已登记交易日的夜盘结束后、跨休市日的白盘开盘前执行。须逐品种核实原交易日、下一时段、订阅、原件及游标，保留原日进度。
周六已执行的周审计须结束后才交接。原身份保留在交接历史中，用于当周防重，不充当新版运行结果。
API 始终一个进程，短暂重启会失效旧 snapshot token。UI/API 发布不会切换未受影响的 Feed/Live。
正式 API 交接先核对旧 owner 启动时的回测库路径摘要，并确认回测和实验均已结束。排空期间持有默认 SQLite 两库的写入保留锁。旧 owner 缺少启动证明时，端口交接停止在排空前。
同一工作台版本的 API/Web 使用同一代次。如果只完成其中一个端口，先读取现有交接记录和 owner 事实。终态明确后重建计划，已验证的端口保持原绑定，只交接剩余端口。

交接后的未知结果写入 `deployment-outcome.json` 并请求候选协作停止领取，不恢复旧发送权，不重试 provider。
全部正式副作用受 OS 锁与新代次二次核对约束；TTL、健康标签或候选预热不授予发送权。
新绑定存在后，旧一根安装器的 mutation 模式拒绝执行；只读状态按各服务根检查，不能用 API 根代表全部 Runtime。

一次交付简述实际测试、发布与运行结果，不为每个阶段重复生成报告。普通发布确认新代码与受影响功能/服务生效即可交付；
自然信号尚未发生单独注明，仅当交办目标要求自然闭环时以该事实验收，不拖住无关任务。
专用 Redis/PostgreSQL 测试不发送真实推送，也不能用启动或health冒充自然业务完成。

## 配置与变更 Gate

- [`deploy/launchd/`](launchd/)：Mac 服务模板；验证命令见
  `TESTING.md`。
- [`deploy/frp/`](frp/)：FRPC/FRPS 隧道配置与分段验收。
- [`deploy/nginx/`](nginx/)：腾讯云 HTTPS/Basic Auth 反代模板。

安装器会把渲染时 checkout SHA 写入每个 plist 的 `GUIYI_RUNTIME_COMMIT`；只读状态脚本同时核对已加载
`GUIYI_PROJECT_ROOT`、该 commit 与当前 supervised checkout，避免把移动后的工作树 HEAD 当成已运行版本。

`--render-only` 可用于本地无副作用验证。任何 launchd 加载/重载、Runtime switch、腾讯云配置应用或
Nginx reload 都是真实外部操作，须属于交办目标并核对环境、服务范围与现场身份；无需逐项再次请示。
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
新版本按 API、Web、Live、Feed、日历的依赖启动。旧 Alert 连同其未决任务退出执行，审计原件保留。

失败先使用 `--read-runtime-cutover --plan <absolute-plan>` 核对绑定。证实为新绑定时使用
`--resume-runtime-cutover` 继续启动同一版本。若仍为旧绑定，保留停驻和安装回执供向前处理。

#### Tick V2 同源休市整组发布（历史入口）

以下命令对应退役前的 Tick 发布树。旧 Tick V2 在同一 Redis 上升级时，从已构建的候选发布树运行
`install-local-services.sh --plan-tick-cohort --candidate-root <absolute-release-root> --tag <annotated-tag> --commit <peeled-commit>`。
先按 lock 安装 API、Quant Core 与 Market Foundation 依赖。计划有效 15 分钟，覆盖已启用的常驻服务及盘后、晚到恢复、周审计。Paper 与柜台宿主沿用自身绑定。

同一 Redis 的整组升级可在权威 Calendar/Session 认定的 `CLOSED` 或盘中休息 `BREAK` 执行。任一品种有活动 Session、仍处于末 Bar 60 秒确认宽限、距下一次开盘不超过 660 秒，或交易日身份不明，均停止切换。盘中休息和下一段 Session 必须属于 Redis 已登记的交易日；逐次重验既有订阅、Feed 排空和消费水位。历史冷停切换入口继续要求 `CLOSED`。
收盘归档完成后，下一段 Session 属于新交易日时，同一 Redis 计划增加 `--after-archive`。
入口要求上一交易日的正式归档和订阅清理已经通过 Canonical 读回，下一交易日全品种 Catalog 和 Session 已就绪且实时流尚未建立。
Redis 曾重启时，现役正式绑定和涉及品种切换的原计划配置必须一致，留存源流、完成流和索引按已封存摘要逐项复验。
切换沿用已有消费水位，并保留日历注册和在途准备记录。

盘中重启 Feed 后，下一段 Session 的首根 1m 若缺少 Tick 端点证据，将保留为缺口，依赖该分钟的聚合桶同样不发布。通过既有晚到恢复与盘后归档核对缺口。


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



新的预热失败状态保留固定service/condition及白名单公开码，区分子进程超时、无效输出和候选拒绝；不保存异常原文。
Newow与SuBing forward共用MDS发布边界：Session完成不等于Canonical已发布，18:05前仅当日未发布尾部可等待；
旧欠期、物理源、owner及质量异常仍阻断，W1仍使用完整自然周。普通页面窗口及真实前像/seed预热不变。

卸载每项仅请求一次；在既定停机预算内等待真实label缺席与旧PID退出。CAS前恢复须先等待本控制器已请求的teardown完成（独立有界恢复等待），再取消drain，按原loaded前像恢复，不把异步仍loaded误当恢复成功。

若CAS前进入`restore_unknown`，先恢复并只读核对原态；`install-local-services.sh --resolve-cohort-restored --plan <original-plan>`仅审计历史计划身份，不执行过期计划。它要求exact旧registry/SHA、原plist及loaded前像、fresh owner/实际PID/OS锁、空闲日历、Scope/config哈希与本attempt不同目标label缺席，写唯一私有恢复receipt并fsync后才更新global指针。原attempt/state.json逐字保留；postCAS unknown、新registry或任何漂移均不能使用此入口。之后切换必须全新plan/attempt，全局工作树引用另按retention核查。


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

### 正式工作站服务

正式绑定为 API、Web、Feed、Live、盘后归档、晚到恢复和周审计。牛哇四副图由看盘请求按需复算，无需独立进程或归档文件。历史记录保留。

## Market Foundation 构建与按服务交接

组件版本由 `services/quant-api/app/market_version.py` 声明，保留 `market-foundation/vX.Y.Z` 形式的 annotated tag。
联合发布时在未启用的应用发布树内运行 `bash scripts/ops/macos/build-market-foundation.sh --data-only`。
构建核对应用标签及行情来源。行情升版时两者指向同一提交。沿用已发布行情时，核对标签祖先、行情源码、依赖和 Core，进程绑定当次应用标签与提交，组件清单保留原行情标签。
不创建行情专用发布树，也不在运行中的树内覆盖环境。制品位于 `services/market-foundation/.venv`，其中
`market-artifacts/build.json` 提供精确提交、Market 锁和 Core wheel 摘要。
工作站清单引用实际候选构建输出。采用前对所有受影响且启用的 Market 服务检查环境，
按适用的同源或协调交接流程执行。[构建和复验入口](../services/market-foundation/README.md)

首次采用前，先按应用发布流程更新读取 registry 的服务和部署控制器，
使它们识别 Market tag 并采用新的合同基线。独立计划比对各服务已安装提交，
仅为已明确归属的 Feed、Live、盘后实现改动生成候选绑定。Catalog、Bar、Session、
Redis/journal、归档凭证和其他共享运行代码变更需要协调发布。盘后定时任务交接前保留旧版清理证明
及迟到重试状态，迟到任务按现役盘后绑定读回状态。
沿用 `--plan-release` 和 `--apply-release-plan` 按服务交接。兼容的应用独立发布保留已采用 Market tag 的服务绑定。
分批交接期间保留仍被引用的旧树。待最后一项服务迁出，核对绑定、启动配置、进程、消费进度和本地状态后再清理旧树。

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
从已证实的旧或新注册继续，保留原始注册前像和排空请求。新启动失败会停驻本次七项；修复依赖后沿原计划继续。
新交易时段如已开始，需按现场验证新的业务边界，不能重做首次注册。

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

### 正式分钟版本交接

完整的本机发布默认使用以下交接。兼容的分服务交接可先行，剩余服务在权威静默窗口交接。GitHub 单独发布不触发本机变更。
运行 `--apply-market-direct-start --plan <private-plan>` 时，正式分钟升级会自动执行收尾。计划核对已安装的苏冰和火天大有 Paper，停机前重新检查。
七项服务运行验证通过后，依次核对 Paper 的原进程、账户锁与账本，保留原启动身份、重启证明及账户，更新启动路径与运行提交，检查连续健康心跳。
JM SimNow 已退役，历史试点记录只读，不安装守护进程或领取晨间任务。

仅清理本次交接前像中的旧发布树。验证盘后与周审计状态、启动引用和被忽略文件，在部署锁内重新核验精确清理计划后非强制移除，保留 Git 标签。
若主服务已切换而收尾受阻，先读回原计划，确认状态后用同一树的 `--finish-workstation-release --plan <private-plan>` 接续。
旧绑定未迁出、账本变化、进程不明、窗口不足或存在独有文件时保留旧树。不得强删、清空账户或通过重试跳过核查。

43 品种已启用时，从精确应用发布树运行
`--plan-market-direct-start --upgrade-formal-minute --candidate-root <absolute-release-root> --tag <application-tag> --commit <commit> --trading-day YYYY-MM-DD`。
同交易日休息时，传入已注册的当日。要求所有品种处于权威静默窗口、无时段尾部宽限、下一 Session 超过 660 秒。
原 43 品种订阅须与 Catalog rank1 一致，Live 游标须追到源流末尾。计划固定 Redis 实例、订阅、两个流的原件及索引、Live 游标和合约预热进度。

当日全部末场结束、尚未执行盘后归档时，显式加 `--before-archive`，`--trading-day` 仍传已注册的当日。
要求全名单处于 CLOSED，末场结束至少 60 秒，最后已开始的交易时段属于当日。逐品种核验下一场开始时点和所属交易日一致性，
距 18:05 归档及最早下一场均须超过 660 秒。按当日 rank1 和已有订阅、两个流与索引、Live 游标、预热记录交接。
不创建下一交易日订阅，不提前触发归档。已归档、已清理、窗口不明或任何原件不一致时停止。原日历交由新版接管。

上一交易日已完成归档时，显式加 `--after-archive`，`--trading-day` 传入下一交易日（夜盘按 Session 归属）。
全部品种须处于 CLOSED，上一日末场结束至少 60 秒，下一场须为目标日首场且距今超过 660 秒。
核对上一日归档回执、清理记录、源流与完成流、Live 游标、Redis 实例及预热进度。目标日须有完整 rank1 和时段，且订阅、Bar、流与游标未建立。
出现 `MINUTE_RELEASE_NEXT_DAY_RANK1_PENDING` 时保持原服务，等待 Feed 预备完成后重新生成计划。
交接不预写目标日订阅，新旧 Live 和 Feed 均须读回上一日 `CLOSED_CLEANED`。若 CLOSED 所示日期非空且与已清理日不符，拒绝交接。
已提交绑定但错过静默窗口时，禁止按原计划补启。read 只核对绑定与 Redis 身份，另查现场进程、订阅与实际消费进度。
跨日和同日共用以下流程。两个新 tag 使用同一提交和应用发布树，Market 使用独立锁定环境。沿用上文同一 apply、read 和提交前取消入口。
新 Feed 和 Live 必须在静默窗口内完成读回，开盘后仍可核查绑定和现场进程。归档继续按原日历自然执行。

### V2 直接首启

在精确应用发布树使用 `install-local-services.sh --plan-market-direct-start --candidate-root <absolute-release-root> --tag <application-tag> --commit <commit> --trading-day YYYY-MM-DD`。
计划验证正式品种在开盘前的 Session 与 rank1、现有 Catalog schema、已安装 Core/Chart 和独占空 Tick Redis。
新服务从私有 `market-tick.env` 读取 Market 配置。计划用现有 `project.env` 复核同一 Catalog 和 Canonical，以独立 Redis 服务新源。

交易日已开盘时，可以显式加 `--active-session`。计划确认正在交易的品种属于指定交易日、全部正式品种的 Session 和
rank1 齐全、旧实例该日订阅和观察原件为空，且下一时段边界前留有部署时间。启用后读回新采集的真实完成分钟。
当日开盘至启用的观察缺口保留。权威历史行情由盘后米筐流程发布，历史分钟不进入实时观察流。

用 `--apply-market-direct-start --plan <private-plan>` 执行。部署锁下校验原 registry 字节、确认旧注册服务空闲并停驻其 launchd 定义，
保留 registry 和安装前像，在空 Tick Redis 建立新代次和水位，再原子更新服务绑定。启用 API、Web、Feed、Live 和盘后。
迟到恢复、周审计沿用原启用设置。快期和苏冰账户不进入本次启动。
旧工作树、旧 Redis 游标和原账户水位不参与首启。旧观察、账本及行情资产继续留在原处。
共用 Catalog 的未决提交和同日元数据写入保护继续有效。

中断后用 `--read-market-direct-start --plan <private-plan>` 读回 registry 和 Redis。Redis 已精确初始化或 registry 已提交时，
对原计划显式使用 `--apply-market-direct-start --resume --plan <private-plan>`。开盘窗口过后只核验已经在运行的行情服务，
允许补注册空闲的既有日历任务。旧 registry 字节仍匹配且目标 Redis 可证为空或匹配未使用的初始基线时，可用
`--cancel-uncommitted-market-direct-start --plan <private-plan>` 关闭该次尝试。取消保留已停驻的旧服务、安装前像和已初始化的目标 Redis。
若目标已初始化，新计划须使用另一个可证为空的目标实例。

58→57 范围变更使用同一计划入口，加 `--preserve-tick-journal` 并指定下一交易日。
此模式要求旧范围正式归档和缓存清理凭证已落定，旧源 Live 游标已到尾。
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

### 读取当前工作站身份

运行 `scripts/ops/macos/local-services-status.sh` 时，已存在的服务绑定表优先。用检查树的隔离解释器解析 API 登记并核对各项实际进程、版本和 HTTP 响应。绑定损坏时停止并报告失败。只有没有登记表时才检查旧固定标签。加 `--business` 可分别查看历史研究、行情、苏冰 Paper 和 SimNow，周审计保留在历史研究与日志中。

火天大有组合的受检本机输入和已登记报告位于发布树的 output，部署前需核对[研究原件](../docs/research/htdy-shared-study.md)。不得将缺失读数当作无持仓，不向 Git 提交账本或行情。
