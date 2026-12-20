# 苏冰第二阶段第一批行情资格

2026-12-11 本机只读复核现役 `shared_fifteen_products_v2` 的 15 个品种。MDS 源码基线 `2a3b337ee14e30bf80a9c0d99fc1abbcade49613`，Catalog schema `20261203_0062`。使用 PostgreSQL `REPEATABLE READ, READ ONLY`，经 MainContractMap 和权威 Calendar、Session 取得实际主力，再用 MDS 核对物理合约的 Canonical 端点、价格质量和内容 SHA-256。30m、60m 沿用已发布的 Canonical 1m 派生周期，1d 沿用 RQData 日线。交易日负责归属，夜盘端点可能在前一自然日。[45 格交付表](subing-phase2-market-qualification.csv) · [样本登记](subing-phase2-sample-split.md) · [JM 首折训练](phase2-jm-zero-axis-learning.md)

| 请求交易日区间 | 逐品种周期行情通过 | 实际 rank1 物理区段 | 30m / 60m / 1d 价格端点 |
| --- | ---: | ---: | ---: |
| 2023-01-01 至 2023-12-31，首折训练窗 | 45/45 | 61 | 36,756 / 21,670 / 3,174 |
| 2024-01-01 至 2024-03-31，首折历史测试窗 | 45/45 | 21 | 9,816 / 5,806 / 870 |
| 2023-01-01 至 2026-08-18，历史回顾窗 | 45/45 | 208 | 144,594 / 85,438 / 12,714 |

三个窗口各自逐端点核对，实际主力段的价格缺口、重复端点、额外端点和质量中断均为 0。CSV 的来源 SHA-256 聚合该品种周期各物理区段逐月内容与质量指纹，逐区段的有效交易日哈希和实际读取的 Bar 哈希保存在复核原件。第一阶段的行情证明覆盖至 2026-12-02，仍保留自身窗口和基线身份。2024Q1 只核行情与物理预热，前向观察窗 2027Q1 尚未发生。[第一阶段行情证据](phase1-data-execution-runtime.md)

## 同合约预热

预热与实际主力样本分别按同一物理合约核对。前缀截至所选实际主力段首个 Session 的开始，训练窗前和成为主力前的同合约已完成 Bar 可以进入预热。30m 的 34 根前缀对应现有 MACD 交叉的机械下限，当前苏冰 MACD 状态入口只接受 30m。60m 的 24 根、1d 的 25 根对应现有 EMA21 与 5 点斜率趋势因子，日线需要严格早于使用时点。新 MACD 跨周期状态的实现支持、预热下限和研究资格仍须按品种、周期逐格复核。结构确认取决于候选实际规则和可见事实。

- LC 从 2023-07-21、EC 从 2023-08-18、SH 从 2023-09-15 进入训练窗。挂牌前不适用。LC2401、EC2404、SH2405 进入首个主力段时，三个周期的同合约前缀均为 0，合计九处 `WARMING`。LC2407 的三周期前缀达到机械下限。
- 训练窗 CJ2305、CJ2309 的 D1 前缀分别在 2022-05-19、2022-09-29 观察到质量断点。各断点后的同合约连续价格前缀为 154、130 根。达到机械下限时仍需在断点重置状态。历史回顾窗另有五个 SH 合约的 D1 前缀具备同类边界。三个窗口的实际主力价格端点均没有质量断点。
- 2023 年的 JM 四段为 JM2305 01-03 至 04-13，JM2309 04-14 至 08-11，JM2401 08-14 至 12-07，JM2405 12-08 至 12-29。30m、60m、1d 各段均通过同合约连续前缀机械复核。

## 2023 年执行输入

- 现有 rank1 完整 1m 共 1,055,070 根，15/15 品种通过，197 根为零成交量。归档的 3,174 个 rank1 合约交易日与当前 Catalog 的实际合约交易日哈希逐段一致。已核验对应 RQData 静态合约规格、开/平/平今费用、双向保证金和最小单量原件，以及 Plus 冻结日线的昨结、当日结算和上下限。2,342 个主力合约交易日及 30 个旧腿切换日的归档字段未给最大单量，保留未知。
- 按回溯归档的最低委托量，一手低于约束的 rank1 交易日共 180 个，包括 SA 20、UR 16、CJ 144。旧腿还包含 SA 1、UR 1、CJ 2 个切换日。此标记只表示档案列值与一手大小的比较，费用、保证金和委托限制在信号时点的实际生效及可知时间仍待验证。
- 46 个切换日中，旧物理合约的切换日 1m 完整通过 6 个，JM、TA 各 3 个。其余 40 个按 MDS 返回 `DATASET_OR_PARTITION_MISSING`，阻塞须在切换日从旧物理合约退出的路径。换月时已空仓的路径无需旧腿成交，仍取决于新腿的后续合规时点和有效执行事实。CSV 的 `training_rank1_minute_status` 和 `training_outgoing_1m_verified` 分别记录这两份证据。执行列按品种共享，每个周期行会重复，按品种汇总时去重。

本批完成行情资格核查和执行输入盘点。交易时点的知识边界、持续旧仓、滑点与撮合、真实费用和结算重放尚未验证。交付只含覆盖、合约区段、预热计数、数据版本和输入约束。

## 复算

在仓库根目录执行，`--output` 使用新的本地文件路径。历史测试窗和历史回顾窗使用对应 `--since`、`--through`，省略 `--execution-minutes`。

```sh
PYTHONPATH=.:services/quant-api:packages/quant-core services/quant-api/.venv/bin/python \
  -m scripts.research.subing_phase2_coverage --since 2023-01-01 --through 2023-12-31 \
  --execution-minutes --output /tmp/subing-phase2-2023.json

PYTHONPATH=.:services/quant-api:packages/quant-core services/quant-api/.venv/bin/python \
  -m scripts.research.subing_phase2_execution_inventory \
  --market-report /tmp/subing-phase2-2023.json --archive output/newow-full-execution-inputs-20261202 \
  --output /tmp/subing-phase2-2023-execution.json
```

首跑的四份复核原件保存在本仓 Git 忽略目录 `output/subing-phase2-first-batch/`。

| 复核原件 | 文件 SHA-256 |
| --- | --- |
| `coverage-2023-final.json` | `8c078d991ad6d17280b92ac001aafef9543f5235b8e6aae6f160c18a0061dc33` |
| `coverage-2024q1-final.json` | `4473af1c23a02e70480365d1f03080395050e88d5dac321c55110bd4e1dfcda0` |
| `coverage-historical-final.json` | `40c777cd5897b64bededc2d67429de35f30a9651a42ead723e3c4b07d6ab9b54` |
| `execution-inventory-2023-final.json` | `56c793f2038dd5468ad8894ab16dac4c1147126e012875c699b6c3cb95c84cde` |
