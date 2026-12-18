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
