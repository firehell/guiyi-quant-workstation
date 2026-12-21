# 苏冰 Original · 第七批复核记录

2026-12-12。按 [事前登记的 40 项判据](subing-original-acceptance.md) 核查至 `0b9296f7a`。本页是离线复算记录。工程范围内通过 25/40，共 62.5%。距离最低目标 36 项还差 11 项，独立人工一致率未定。每项 2.5 分，部分验收记零。规则来源可定位、档案可重建与交易规则获本人逐项确认分别判断。

| 类别 | 已通过 | 未通过或缺证 |
| --- | --- | --- |
| 规则 | R1 R2 R4 | R3 R5 R6 R7 R8 |
| 因子 | F1 F2 F3 F4 F5 F6 F7 F8 | — |
| 决策 | D1 D4 D6 | D2 D3 D5 D7 D8 |
| 持仓 | H2 H3 H4 H5 H7 | H1 H6 H8 |
| 执行 | E1 E2 E3 E4 E5 E6 | E7 E8 |

## 通过依据与限制

- **R1、R2、R4**　[来源索引程序](../../scripts/research/subing_original_evidence.py) 核对 23 课 132 卡、568 次引用、563 个证据 ID 和三轮 18 + 10 + 10 项批注。02 未审六项到 03 才进入校准。[底稿](subing-original-baseline-inventory.md) 保留转录限制和非主线。[批注](subing-original-owner-calibration.md) 区分用户原话、假设、研究分支及历史结果。训练回看与独立题严格分列，推断不回写现役。
- **F1–F8**　[逐项证据](subing-original-factor-audit.md) 包括完成线交叉、均线、量能、回撤与结构、箱体及背离。四周期 7,655 根与原档一致，58 个真实截点前缀重算。15 品种 × 3 周期资格可核，90 个方向组 4,692 次交叉可重建。F8 按版本维护正反例和缺口。仅 JM 30m 空、JM 60m 空、SA 30m 空有本轮成对人工标注，余 87 组缺证。JM 15m 多头另册，未混进 90 组。统计分布不能当作人工边界。
- **D1、D4**　[预测报告](../../output/subing-original-entry-study-v2/report.json) 将交点、上级背景、量能、形态分开。A10–A12 对照刚收回、已站稳、深踩和低点抬高。仅单图支持的低点抬高不自动开仓。27 张已答图，整图留一的实量 6 同、0 反、6 弃权，几何 14 同、0 反、10 弃权，单改量 12 同、0 反、4 弃权。留一仍可能使用其他更晚图，只作工程诊断。旧报告有 10 条带历史时间的意图字段，保留供追查。新版 56 次分类均无意图，判断不变。
- **D6**　[登记窗口](subing-original-independent-window.md) 后封存模型，提交 `0b60cc6b8` 固定其摘要。开发段 03-16 至 04-10 共 26 个日历日，7 天休市，10 天无金叉，9 次日盘首金叉中观察 3 次、不开 1 次、弃权 5 次。独立窗 04-13 无交叉，04-14 09:15 取得首题即停止。答前摘要 `cc0c91ffacc173fd5caef84c5c663ac0af688a5b6c864e5f63882b38b17a6fc1`，封存和出图相隔约 20 秒。重验原链时仅比较预测，旧封存不改写。题目待答，历史可能已被其他研究使用。2027Q1 留存。
- **H2–H5**　[持仓回归](../../tests/unit/subing_original/test_jm_research.py)、[独立后续减仓](../../tests/unit/subing_original/test_jm_research_v4.py)、[取整与顺延](../../tests/unit/subing_original/test_position_v3.py) 核对 B4–B12、T1–T4、P3。30m→60m 的正例以题设浮盈、无待退出为限，非正或无证不擅自延长。该次真实行情回放未触发 60m 接管。
- **H7**　[已开放训练回放](../../output/subing-original-training-chain/verified/report.json) 逐个扫描 JM2605 主力段 2025-12-05 至 2026-02-05 的日夜盘。43 日、171 个交易时段、14,715 根 1m，回聚合端点双向核对 15m 981、30m 512、60m 299 根。35 个金叉，11 开、7 观察、4 拒绝、13 弃权。模拟账户另构建实量研究请求，2 笔因下一分钟滑点价越出 K 线被拒。[9 笔交易链](../../output/subing-original-training-chain/verified/chains.json) 合计 22 次模拟成交，4 笔先减一手再平三手，1 次 15m→30m。终仓零。按原始分钟重建全部 14,739 条指令与行情记录。7 个截点重放包含交接后余 4 手与减仓后余 3 手。未输入任何当根人工动作。只验技术决策和仓位变化。4 手及 10 点风险探针为固定研究情境，未启用自动价格止损。不能据此证明定仓、盈利、泛化或同期可交易。
- **E1–E6**　[账户证据](subing-original-account-witness.md)、[账户用例](../../tests/unit/subing_original/test_account.py) 和 P4/P5 验证物理腿、交易成本、拒绝、待办、部分成交、可比机会排序与顺延。8 个原账户输入共 5,752 条，原提交独立恢复、当前版本连续和重启及新进程读回一致，含两条旧腿缺证待平义务。3 组共享账户复算收盘和交易所结算价两种估值。15 品种资金竞争采用显式注入，结算价只作并列估值。E8 单独验自主信号。

## 未计分的 15 项

| 编号 | 剩余工作 |
| --- | --- |
| R3 R5 R6 | [方向与纪律](subing-original-discipline.md) 仍需核准冲突例外、连续亏损触发及恢复、不同仓位预算和初始保护。 |
| R7 R8 | 汇合旧访谈、课程图、给定仓位与独立盲验的逐案差异和可评分范围，最后冻结唯一可重放基准。 |
| D2 D3 D5 | 补空头自主判断、缩量临界与周期冲突。A9 约 99% 只获一图支持，系统弃权。不能推广固定门槛。 |
| D7 D8 H8 | [独立题和可选批注](../../output/subing-original-independent-07/public/review-04.html) 需要本人判断，后续核对开与不开、完整持仓链和跨品种空头。 |
| H1 H6 | 旧图 D 对应的连续仓在 02-03 21:45 触发首减、次日 09:15 触发全平，与给定 13:45 首破的题设不能直接合并。空头前高、均线、箱体、底背离、交接仍待独立动作依据。 |
| E7 E8 | 完整风险与组合还需统一的逐步、批量、重启验证。2023 年 46 个换月日有 40 个旧腿分钟缺口，按受影响持仓保留义务。不能用注入信号替代 15 品种自主回放。 |

## 复算

在仓库根目录运行。使用本机已核对的研究原件，缺件时不得沿用本次得分。第一行仅设置本次终端的导入路径。

```sh
export PYTHONPATH=.:services/quant-api:packages/quant-core
services/quant-api/.venv/bin/python -B -m pytest -p no:cacheprovider -q tests/unit/subing_original tests/unit/subing_macd/test_original_feature_profiles.py
services/quant-api/.venv/bin/python -B -m scripts.research.subing_original_verification
```
