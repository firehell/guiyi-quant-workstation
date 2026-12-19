# 43 品种历史研究与共享账户核对

从开发仓库根目录执行。脚本 `scripts/run_strategy_batch.py` 只做顺序调度，每一项都经 `scripts/run_research.py` 申请离线研究名额。使用工作站回测中心的原生研究账户与本机已核验的归档。缺少原始数据、Plus 依赖或输入版本漂移时，先按报错核实相应输入。不能拿另一个目录的近似结果代替。

```sh
services/quant-api/.venv/bin/python scripts/run_strategy_batch.py
services/quant-api/.venv/bin/python scripts/run_strategy_batch.py --scope shared
services/quant-api/.venv/bin/python scripts/run_strategy_batch.py --scope stress
services/quant-api/.venv/bin/python scripts/run_strategy_batch.py --scope all --readback
```

- 默认处理 `active_products.txt` 全集。火天大有 60m 用 726 日历史信号及实月执行切片，苏冰 V5 15m 核验固定的 300 日研究档案，Donchian 60m 20/10 用 P1 的 12 日执行基准。每户初始 100 万元，各跑或核验单边 1、2 跳。各策略沿用原生撮合，禁止跨窗排名。
- 火天原始 36 个品种读 `output/htdy60-43-3y-20261215`。相同窗的补证只接收 `output/htdy43-complete-20261218/summary.csv` 已逐日核验的 A、EB、EG、JD、IC、IM 双档。多晶硅 `ps.csv` 的 461 日与 242 日为重叠短窗，单列，不并入三年总数。股指含申报费，成交级指标未分摊申报费。补证均为研究范围，不代表正式产品准入。
- 苏冰使用受摘要约束的 V5 研究目录和 `output/subing-v5-universe/runs` 原件。已平以开仓成交为单位合并减仓，尚有余仓的整笔不算已平。拆分平仓按最终退出归类，账户净损益计入期末未平仓盯市。Donchian 只接收 v2 及原手续费档，上一候选分钟结束并经过 2 秒才可重新提交。
- `shared` 先准备共享输入副本再运行新版 v2。2023-12-04 至 2026-03-31 共 561 日，每档资金和成本各跑火天六品种、苏冰焦煤 4 手、两者共享及共享限开。七个品种互不重叠，同一时点先处理退出，再按确定顺序逐笔预留开仓资金，退出未成交不释放资金。两策略共用引擎、保证金、日结及独立滑点扣费。限开检查开仓时预估保证金是否超过 30%，持仓中的实际占用可超过此值。资金不足的账户保留失败时点，不给未完成区间计算全年收益。
- `stress` 使用 20 万元火天六品种 A，20 个原生账户。2 ATR20 为估算风险，不承诺止损价。预算不足、板块互斥、冷却期及品种数上限只影响新开仓。按实月、方向及开仓信号可知时间对齐，区分消失、保留和新增交易，包含未平仓盯市。费用与跳数同时改变的案例不能解释成单一费用效应。
- `all` 还核对两个原版与过滤版在已见样本的滚动表现，读取 `output/stage-review-20261218` 和 `output/strategy-gates-20261218` 固定的八个账户。仅用前 242 日两档净增量都为正判为倾向过滤版，观察其后 121 日。221、263 日回看只比较公共测试窗。两个账户持仓不拼接。2022 年独立验证留在原会话。
- `--readback` 不启动引擎，会在本地重新核验和写出研究汇总。共享部分默认读首批 v1，复跑归档加 `--archive-version v2`。对比两个已审计版本可运行 `services/quant-api/.venv/bin/python scripts/run_research.py scripts/research/sprint_compare.py`。
- 模拟复盘独立运行 `services/quant-api/.venv/bin/python scripts/run_research.py scripts/research/sprint_paper.py --publish`，只读原始账本并更新本地日结快照。未结算交易日、缺少配对资格的日结分别处理。没有后台调度，也不更改账户或策略。

## 阅读结果

开发版的统计分析 → 多品种研究（`/research/statistics?view=product-matrix`）读取 `output/sprint43`。点击净损益回查原件、成交、日结、手数与亏损分组。页面不会启动计算。工作站正式服务仅读取自身配置的研究根目录，本地生成结果不会自动进入正式服务。

`matrix.csv` 为主矩阵，缺证行无损益。按两档都盈利、各至少 30 笔完整平仓、去掉最大盈利后仍为正、前后半段均为正筛出“优先复验”。`lots.csv` 按实际开仓手数拆分，`losses.csv` 只统计已平亏损，`factor_folds.csv` 列滚动窗口，`stress.csv` 列风险与成本。单品种日结保证金占比与共享账户分钟峰值不可混用。

`portfolio/` 为初批 v1，`portfolio/v2/` 为新版复算汇总。每版的 `audit.json` 绑定完整表组，`blocked.csv` 单列失败，`comparison.csv` 对比同信号交易，`affected.csv` 逐笔列差异，`overlap.csv` 列日结同时持仓与共同亏损，`attribution.csv` 核对各品种和策略贡献。两个独立账户仅用于成交对照，不能拼成共享账户权益。

## 第八批复核

以下各入口均以 `services/quant-api/.venv/bin/python scripts/run_research.py scripts/research/脚本名.py` 启动，参数跟在脚本名后。输出分开保存在 `output/sprint8`。运行研究需要本机原始归档。研究复算不变更五组账户，也不处理 2022 年留出。

| 内容 | 执行顺序 | 核对重点 |
|---|---|---|
| 火天 A 成分 | `s8a_universe` → `s8a_audit` | 20 万元，最多同时六个品种。逐一剔除、加 PP、加 MA、同时加入，双成本各自与原账户配对。 |
| 共享资金 | `s8b_capital` → `s8b_audit` | 焦煤 1 至 4 手和六种限额组合。1 至 3 手只缩减通过原四手开仓检查的数量，后续按实际持仓管理。100 代表不额外限开，仍有可用资金检查。 |
| 因子增量 | `s8c_bench A`、`s8c_bench I` → `s8c_report` | 同一信号只改变一项开仓过滤。分别核验单因子预测关系与扣费后的实际账户增量。 |
| 原矩阵缺口 | `s8_coverage`、`s8_gaps` → `s8_dated` → `s8_gaps merge` | 原窗重试。补证使用原费用文件，要求市价单、开平下限一致、逐日手数和申报费均可核验。原矩阵不覆盖。 |
| 共享延伸 | `s8tail_inputs` → `s8tail` → `s8tail_audit` | 同一焦煤主力计划，2026-04-01 至 12-02 单独空仓启动。逐合约核对行情中心、原 Run 与 Plus 分钟及成本。输入未通过时停止对应账户，不能拼入原 561 日曲线。 |

用 `sprint_paper.py --publish` 刷新当前工作区的日结快照。在统计分析的模拟复盘页切换原三组与共享两组。两边有各自的交易日、执行版本和起始边界。共享两组未日结时保留空状态。单日明细用 `sprint_paper.py --day YYYY-MM-DD`，查看共享两组时附加 `--shared`。已日结还须核查异常、费率及适用限额。累计有效日和连续有效日分列，连续期中的完整开平剔除期前持仓及未平余仓。30% 拒绝仅按相同实月、信号、方向、条款与候选分钟查另一组的开仓，日结差额包含后续仓位路径和费用。

`s8_reconcile.py` 对照已日结的模拟账本和各自历史账户。按物理合约和原始时刻核实信号窗口、尝试成交的分钟及费用。历史行情与运行时原件分别留存摘要。只有同日同动作可作成交字段比较，历史期末早于模拟日期时标记 `NO_NATIVE_DAY`。相同方向不证明窗口摘要一致，字段相同也不能证明开仓前组合状态一致。共享两组尚未日结时标记 `NO_SETTLEMENT`。本地复盘不触发通知、交易、自动刷新或晋升。

在同一工作区完成 `s8_reconcile.py` 后，若有数值差异，可运行 `s8_bar_review.py`。按交易时段将当时的 1 分钟原件和事后的历史 1 分钟数据分别聚合，对照各自高周期线。查看 `reconcile/buckets.csv` 的缺失时刻和 `minute_deltas.csv` 的字段差异。原件不全标记 `UNPROVEN`，不以历史行情回填。
