# 苏冰 Original 第 25 批复核

按[固定验收表](subing-original-acceptance.md)接续[第 24 批](subing-original-verification-24.md)。可审计通过 31/40 项，完成度 77.5%，距最低要求 36 项还差 5 项。以前的模拟成交和通过项保留当时版本及范围。最新严格规则在本次两日窗口内没有独立开仓，不能据旧模型的成交冻结新版 Original。

| 类别 | 已通过 | 未通过或缺证 |
| --- | --- | --- |
| 规则 | R1 R2 R3 R4 R6 R7 | R5 R8 |
| 因子 | F1 F2 F3 F4 F5 F6 F7 F8 | — |
| 决策 | D1 D4 D6 | D2 D3 D5 D7 D8 |
| 持仓 | H1 H2 H3 H4 H5 H7 | H6 H8 |
| 执行 | E1 E2 E3 E4 E5 E6 E7 E8 | — |

## 更正一笔空头减仓

[空头复算](subing-original-holding25.md)更正上批对两次回箱减仓的解释。12 月 10 日开仓的例子可以保留给定箱体后减一手的证据。1 月 15 日 15:00 连续第二次收破前高时，尚无本人明确的数量依据。21:30 已有连续三根收回给定箱内，只记录触发，不能默认下午没有操作再减一手。新研究账户 21:31 没有这笔成交。次日管理均线失守，09:31 按账上 3 手一次全清。该段的本人实际余量仍未确定。七个给定起点、两个给定接管分支逐笔重放，其余八条路径成交不变。

## 共享账户和单品种对照

[信号复算](subing-original-signals25.md)与[共享账户](subing-original-portfolio25.md)使用 2026 年 2 月 4、5 日交易日的 15 品种实月档。9,810 根分钟线、1,110 个时钟、29 个有交叉的时点，共 38 次金叉和 45 次死叉。

- 严格口径下 79 个信号缺对应适用范围，3 个空头缺确切开仓依据，1 个多头通过斜率条件但入场资格仍待证。全部 83 个均无委托。弃权不能记作本人选择不开。
- 条件口径下保留冻结分类器，按实际量复算并核对旧档。只有 2 月 3 日夜盘 21:15 焦煤 15m 一例通过，使用 P6 定仓与 P7 风控。21:16 模拟开 4 手、21:46 减 1 手，次日 09:16 平 3 手。与 B13 的夜盘和下午分段口径相符，入场资格没有因此得到独立验证。
- [账户输入检查](../../scripts/research/subing_original_basis25.py)按同一实月、同一周期逐根重建至开仓端点，对应 EMA21 及输入摘要均需匹配。伪造均线并同时改保护价、缺时段依据、掉一分钟或替换委托下限均会中断核验。重启恢复的是账户账本。另用截断行情检查策略前缀。
- [交叉核对](../../scripts/research/subing_original_combined25.py)逐项核查所有 83 个交叉的 EMA21、来源摘要和实量。共享窗口与 43 日焦煤历史研究重叠的全部 690 根实月分钟、8 次管理判断和 3 笔模拟成交逐项一致。两个账户及指令身份独立，费用均为 56.496 元。只计一段历史，不增加盲验分母。

## 仍需证据

R5 的开盘与尾盘纪律、D5 的部分周期与反向信号、H6 的空头手数和自动交接可在[批注 11](../../output/subing-original-evidence-24/public/review-11.html)集中说明。D2、D3 仍欠可跨图执行的交点和量能判据，D8 的[空头对照 10](../../output/subing-original-evidence-23/short/public/review-10.html)尚无独立答案。D7、H8 继续按[原逐根协议](subing-original-independent-window.md)等待本人判断。R8 需要上述关键差异有结论后再冻结。新复算未接入现役账户、Candidate 或 2027Q1。

```sh
export PYTHONPATH=.:services/quant-api:packages/quant-core
services/quant-api/.venv/bin/python -B -m scripts.research.subing_original_combined25
services/quant-api/.venv/bin/python -B -m scripts.research.subing_original_verification --batch25
```
