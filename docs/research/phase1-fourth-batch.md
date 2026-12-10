# 第四批研究结论 · P1-11 统计中心与 P1-12 同条件配对

**JM 2025 年度中，牛哇趋势在三个成本档的平均日收益均低于 Donchian 仅多头。** 共同短窗有 16/43 个品种具备双端证据。按品种等权，基础档的平均日收益差为 +2.35 bp，两个压力档分别为 −0.40、−0.68 bp。短窗只有 12 个交易日，年度窗中基准的闭合交易也少于协议所定的 30 笔。结果用于描述已经见过的历史窗口。 [配对登记](phase1-paired-registration.md) · [评价协议](phase1-evaluation-protocol.md) · [逐档原件索引](../../output/phase1-paired-202612/index.json)

## 在统计与研究中心复查

进入统计与研究中心，依次选择「统计分析 → 策略配对比较」，再按品种、窗口和成本档筛选。选择「查看原始证据」可切换牛哇与 Donchian 的 Run，展开原生成交或逐日结算，并从某个结算日查到当天的成交。每份记录带 Run ID 和结果摘要；证据不足的窗口在单独表内列出预登记成本档及具体原因。 [直接打开焦煤年度基础档](http://127.0.0.1:5175/research/statistics?view=paired&pair=year-jm-60m-tier0)

在 develop 页面实际核对了两个例子。牛哇的 2025-01-21 日结包含前一自然日夜盘 JM2505 买开 3 手，价格 1,152 元，手续费 20.736 元，日结权益 1,000,159.264 元。点击「查看当日成交」返回该日唯一一腿；年度成交列表第二页显示第 51–100 条，共 209 条。Donchian 的 2025-01-02 日结可下钻至 JM2505 买开 3 手、成交价 1,176.5 元、手续费 21.177 元，原生回报于 10:03 可知。两份账户各保留 243 个交易日。 [统计中心验收合同](../../openspec/specs/statistics-research-center/spec.md)

## 焦煤 60m 年度窗

2025-01-02 至 12-31 共 243 个完整评价交易日，依次使用 JM2505、JM2509、JM2601 和 JM2605。每档分别启动两个 RQAlpha Plus 原生模拟账户，日收益先按各自的上一日权益计算，再按同一交易日相减。净收益和最大回撤均按实际日结权益计算。

| 费用 / 不利滑点 | 牛哇 / Donchian 净收益 | 平均日收益差（bp） | 累计收益差（百分点） | 牛哇 / Donchian 最大日结回撤 | 牛哇 / Donchian 闭合数 |
|---|---:|---:|---:|---:|---:|
| 原费 / 1 tick | +0.4253% / +2.8040% | −0.9609 | −2.3787 | 4.3205% / 4.1761% | 104 / 19 |
| 1.5 倍费 / 2 tick | +3.2187% / +6.7207% | −1.3910 | −3.5020 | 3.0712% / 3.1823% | 63 / 14 |
| 2 倍费 / 3 tick | +3.9037% / +6.6873% | −1.1094 | −2.7837 | 3.3843% / 3.2086% | 41 / 11 |

基础档净额为 +4,253.007 元和 +28,039.665 元，手续费为 4,206.993 元和 790.335 元，原生成交为 209 和 38 条。牛哇年末有一笔未平仓，累计权益含该仓的物理日结估值。基础档牛哇每笔闭合净期望为 52.34 元，基准为 1,475.77 元。三次换月逐档核对旧腿先清零和新腿之后首次有效信号。

提高滑点改变了可以成交的分钟和后续账户路径。牛哇三个档的分钟价域拒绝分别为 67、134、251 次，基准为 7、23、52 次，实际成交分别为 209/38、126/28、82/22 条。各档均使用该档的成交和日结计算收益。同一年度的三档属于同一个历史样本。

## 43 品种共同窗

2026-11-16 至 12-01 共 12 个交易日。C、CF、FG、I、J、JM、M、MA、OI、P、PP、SA、SM、SR、TA、V 的三档均有双端原件。等权计算各品种的差值时，16 个账户独立持有各自的 100 万元权益分母。

| 费用 / 不利滑点 | 累计收益差正 / 负 / 平 | 等权平均日收益差（bp） | 等权累计收益差（百分点） | 牛哇 / Donchian 成交腿数 |
|---|---:|---:|---:|---:|
| 原费 / 1 tick | 11 / 5 / 0 | +2.3466 | +0.2817 | 140 / 31 |
| 1.5 倍费 / 2 tick | 8 / 7 / 1 | −0.4042 | −0.0495 | 84 / 24 |
| 2 倍费 / 3 tick | 5 / 7 / 4 | −0.6823 | −0.0827 | 53 / 16 |

| 27 个缺证品种的首个阻塞 | 数量 |
|---|---:|
| 当前成本读取器未取得带事前证据的交易参数 | 11 |
| 缺经核验、适用执行日的手数限制 | 10 |
| 成本文件未覆盖所需执行交易日 | 4 |
| IC2612、IM2612 缺 11-16 事前 rank1 映射证据 | 2 |

整个登记含 44 个窗口、132 个成本配对单元。51 个单元完成双端核验，81 个单元保留固定窗口和具体缺项。完成原件共 102 个原生 Run、853 条成交、2,610 个双端合计结算日，双方各有 16,563 条逐根信号记录（含预热与不同档位）。年窗与短窗结果分别给出，当前样本未支持稳定的牛哇趋势增量或候选晋升。

## 配对口径与复查入口

- 牛哇用工作站原公式与 `newow_trend_completed_one_lot_v1` 的有仓/空仓决策语义。模拟委托手数由共用 ATR 模型逐次计算。Donchian 固定 20/10 仅多头。同一配对双方使用同一个物理合约链、rank1 事前映射、行情摘要和至少 120 根预热，一次开仓风险预算为截至提交时上一交易日结算权益的 0.5%，每手风险尺度为 `2 × ATR20 × 合约乘数`。
- 两侧共用分钟候选撮合、费用、保证金和手数限制、开仓余量撤回、平仓持续义务、换月和逐日日结。完成后两秒是本项目的历史 60m 可知规则。原件保存首个原生回调、意图、提交、候选分钟、拒绝、实际模拟 Fill、模拟 Fill 可知时刻及日结。价格、分钟容量、成本和清算回验锚定各自物理合约。年度 Donchian 三档的实际成交及逐日权益与第三批原件相符。
- 牛哇每根状态及动作与原生公式批量帧核对，并以截断、修改未来后缀、序列化重启复查。Donchian 逐根与收盘通道、独立 ATR 和截断前序复查。逐根账本按原生回报时刻恢复当时已知的有仓/空仓；成交回验重算逐腿费用、风险手数、日末持仓、净权益、保证金与现金。
- 本机索引的 `runs.strategy` 与 `runs.baseline` 提供原件 SHA-256、成交数和结算数。按 `result.report.attempts` 找意图及原生订单，通过 `result.report.native_fills` 查成交，按交易日跟到 `result.report.native_settlements`。`signal_trace` 保留所有已处理的 60m 决策和首次可知时钟。Git 保存登记和复算入口，原件保存在本机研究输出目录。 [原生执行器](../../scripts/research/phase1_paired_native.py) · [成交、因果与日结回验](../../scripts/research/phase1_paired_verify.py) · [本机索引](../../output/phase1-paired-202612/index.json)

```sh
PYTHONPATH=services/quant-api:packages/quant-core:scripts/research \
  /Library/Frameworks/Python.framework/Versions/3.13/bin/python3.13 \
  scripts/research/phase1_paired_index.py output/phase1-paired-202612 '/Volumes/扩展盘/.rqalpha-plus/bundle'
```

单窗重新研究可在一个空的隔离目录操作。将下面的 `$pair_dir` 指向该目录，并使用工作站已有的只读行情连接。在仓库根目录运行第一条命令生成该窗 120 根预热的输入与资格记录，再运行第二条命令，由本机配置的 Plus 解释器重放两个账户。要重建完整批次，使用登记中的全部窗口。

```sh
export PYTHONPATH=services/quant-api:packages/quant-core:scripts/research
services/quant-api/.venv/bin/python scripts/research/phase1_paired_inputs.py \
  jm 2025-01-02 2025-12-31 "$pair_dir/year-jm-60m-input.json" \
  > "$pair_dir/year-jm-60m-eligibility.json"
services/quant-api/.venv/bin/python scripts/research/phase1_paired_run.py \
  "$pair_dir/year-jm-60m-input.json"
```

第四批合并定向测试 **62 通过、2 跳过**。两个既有可选用例分别需要隔离 PostgreSQL 和指定的旧版 Plus 发布样本。浏览器导航回归、生产 Web 构建和统计中心合同校验均通过。原生结果另逐笔验算，第三批 Donchian 的 509 行历史索引重新生成后与原表逐字节一致。

```sh
PYTHONPATH=.:services/quant-api:packages/quant-core:scripts/research \
  services/quant-api/.venv/bin/python -m pytest -q -p no:cacheprovider \
  scripts/research/test_phase1_donchian.py scripts/research/test_phase1_paired_recovery.py \
  services/quant-api/tests/test_paired_research.py services/quant-api/tests/test_statistics_research.py \
  services/quant-api/tests/newow/test_engine_causality.py services/quant-api/tests/newow/test_main_rise_minutes.py \
  services/quant-api/tests/reference_trading/test_newow_native_append_parity.py
```
