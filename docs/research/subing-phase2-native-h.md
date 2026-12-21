# 苏冰第二阶段 H 原生一手对照

H 使用 `subing_portfolio_one_lot_v3`、现役 15 品种顺序和 `app.subing_model.factors.Factors`。开户资金 100 万元，单笔预算 5,000 元，组合日亏线 20,000 元，保证金上限 70%。同刻优先处理原生待平，再按原顺序分配资金。H 的入场、风险、前根极值及 MACD 普通减仓、退出及亏损暂停恢复均由原生模型运行。研究适配身份为 `subing_phase2_h_native_v3_with_historical_facts_v1`。 [现役合约](../SUBING_DEVELOPMENT_MODEL.md) · [H 入口](../../scripts/research/subing_phase2_native_h.py) · [单品种历史回测](subing-phase2-single-product-results.md) · [共享资金与退出归因](subing-phase2-shared-replay.md)

原生技术观察由已验证的同物理历史前缀重新生成，日线严格早于 1m 观察，已完成 60m、30m 在同端点依序处理。历史确认及处理时点用收盘端点代理，执行事实使用当日回顾资料，首次可知时间待证。模型成交仍采用严格后续的同物理完成 1m 收盘及不利滑点。研究文件另按逐日订单上下限、报价合法性和数量独立复验实际模型 Fill。订单范围未证时拒绝受影响的新增请求。持仓执行事实缺失、未决退出订单上限未证或带仓换月无法核实时，保留旧仓、未决义务和最后可证估值，停止后续组合路径。 [数据资格](subing-phase2-market-qualification.md)

资金和风险直接使用原生完成收盘盯市。归档交易所结算价提供额外日终权益读数，由收盘原生权益加持仓结算价差独立导出，不反向改变原生风控和撮合。费用和滑点三档与共享研究对照采用同一档位定义。H 保留一手、原生开仓事件和原生风控，A–G 使用两手研究政策和独立结算，因此两类账户曲线只按各自身份展示。 [共享资金研究口径](subing-phase2-shared-replay.md)

离线逐分钟批次先校验价格、顺序、端点及物理身份。已完成批次可从模型快照中丢弃用于重复事件检测的临时副本，保留业务状态、意图、动作、实际模型 Fill、闭合轮次和日结。双品种工程用例用同一原生引擎比较保留和丢弃临时副本两种读取方式，原生动作、两笔开仓、两笔平仓、现金和风险逐项一致。 [H 定向测试](../../tests/unit/subing_decision/test_phase2_native_h.py)

## 2024 年第一季度历史诊断

三档各完成 58 个交易日、281,430 条实际物理 1m，均处理至 2024-03-29 15:00 北京时间。独立读回逐笔重算价格方向、费用、平今平昨、闭合损益及账户现金，核对冻结源代码、24 份归档输入身份与输出哈希。三档均以空仓结束，现金、原生收盘权益及归档结算投影一致。 [H 原件](../../output/subing-phase2-first-batch/h-native-2024q1-reviewed.json) · [独立对账](../../output/subing-phase2-first-batch/h-native-2024q1-crosscheck.json)

这批原件另行独立核齐 49 项冻结源码依赖和 24 项逐窗归档输入身份。后续复算使用包装入口，在首次读取该窗行情前比对冻结依赖及归档，结束后核对实际源码、归档、结果指纹、范围与档位，再发布新文件。首折训练复算使用 `--window train`。 [冻结原件](../../output/subing-phase2-s05-fold01-freeze.json) · [复算入口](../../scripts/research/subing_phase2_h_frozen.py)

从开发仓库根目录调用[首折冻结副本](subing-phase2-shared-replay.md#首折冻结副本)，将 `FROZEN_ROOT` 设为该副本的真实绝对路径。输入和输出均相对于副本。

```sh
services/quant-api/.venv/bin/python scripts/run_research.py --frozen-root "$FROZEN_ROOT" \
  scripts/research/subing_phase2_h_frozen.py \
  --freeze output/subing-phase2-s05-fold01-freeze.json --window historical \
  --output output/subing-phase2-first-batch/h-native-2024q1-reproduced.json
```

| 成本档 | 模型 Fill | 闭合轮次 | 期末净额（元） | 最大分钟权益回撤（元） |
|---|---:|---:|---:|---:|
| 基准 | 34 | 17 | −14.322 | 1,257.015 |
| 压力 1 | 18 | 9 | −104.551 | 1,647.020 |
| 压力 2 | 8 | 4 | −196.300 | 669.400 |

三档闭合轮次均低于第一阶段 30 笔的最低样本，完整评价日也少于 60。按历史诊断报告。 [样本与检验下限](phase1-evaluation-protocol.md#c4--样本划分与防过拟合)

原生模型在三档都接受 V2405 于 2024-02-27 11:30 发出的开仓意图，午休后于 13:31 成交。A–G 登记的日内开仓意图限同一 Session。这个实例和原生收盘盯市与研究每日结算的差别一并保留，供读回不同政策的账户结果。 [原生成交](../../output/subing-phase2-first-batch/h-native-2024q1-reviewed.json) · [研究撮合合同](subing-phase2-shared-replay.md)
