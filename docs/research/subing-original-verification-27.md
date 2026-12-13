# 苏冰 Original 第 26–27 批复核

按[固定验收表](subing-original-acceptance.md)接续[第 25 批](subing-original-verification-25.md)。已通过 31/40 项，77.5%，离最低目标差 5 项。当前核对指向离线研究版本。严格判断、事后研究、给定仓位三类分列。保留 2027Q1，未切换现役策略，未进入 Candidate 或收益优化。

| 类别 | 已通过 | 未通过或缺证 |
| --- | --- | --- |
| 规则 | R1 R2 R3 R4 R6 R7 | R5 R8 |
| 因子 | F1 F2 F3 F4 F5 F6 F7 F8 | — |
| 决策 | D1 D4 D6 | D2 D3 D5 D7 D8 |
| 持仓 | H1 H2 H3 H4 H5 H7 | H6 H8 |
| 执行 | E1 E2 E3 E4 E5 E6 E7 E8 | — |

## 复算和恢复

[第 26 批复算](../../scripts/research/subing_original_restart26.py)从第 25 批的实月归档重建 15 品种严格及条件账户。2 月 3 日 21:15 待开、21:45 待减、2 月 4 日 09:15 待清，均按北京时间。各自以截断行情取得状态摘要，另启新进程仅重放至断点，比对信号、指标、结构、持仓、风险、挂单、账本，验证后继续至第 1,110 个时钟。下一笔模拟回执和末端报告均与整段一致。该复算固定在旧条件入场及其原保护口径。

## 原答和独立结果

[归档入口](../../scripts/research/subing_original_owner27.py)校验批注 09 的 L1–L3、空头对照 10 的 U01–U06 和批注 11 的 8 项规则。保留“全凭”“减1瘦”原文，分别按全平、减一手理解。L1–L3 仅有实量判断，K1–K8 仍未审，与早先 K01–K08 分开。

- 4 月 14 日 JM2605 人工开多，模型观察。给定相同仓位的五次判断有四次一致。10:15 人工减 1，模型清 3。10:45 人工清 2，给定仓位模型也清 2，10:46 按 1062.5 模拟成交，账户归零。独立模型无仓，H8 仍缺双方均开仓的完整链。没有因视觉贴线创建通用容差。
- [空头对照 10 原封评分](../../scripts/research/subing_original_owner23.py)的近远、实量、等量各有 6 个回答，严格模型各弃权 6 次。研究列近远 5 同判、1 弃权，实量 1 同判、1 分歧、4 弃权，等量 1 同判、5 弃权。新答复未回填原封模型。
- [批注 12](../../output/subing-original-evidence-27/public/review-12.html)先给 4 月 15 日 10:00 这一张独立图。原封存摘要以 `cac27cb49ee0` 开头，题图和回执独立保留。另有 12 项规则和形态校准，最后折叠 8 张历史补图。只记录本人回传，未提供的判断不代填。D7 尚缺不开仓对照。

## 规则实现与分歧

[A 组](subing-original-entry27.md)实月核对 23 张已答图前后两根的实际时长。U04 前根 30 分钟、当根 15 分钟，总量比 70.86%，单位时间量比 141.71%。本周期 EMA21 上升时拒开空，17 张实量标签中 5 次拒开与本人相符，12 次依据不足。其他量能和近零推断均保留研究身份。D2、D8 仍缺严格口径自主开空、观察、放弃的完整证据，D5 还缺部分周期同向时的选择和加仓细则。

[A19 诊断](../../scripts/research/subing_original_slope27.py)只用已开放焦煤 15 分钟旧图。排除必要条件已否决图，整交易日留出，同侧、同日线背景，实量与假设量分开。若斜率与量比均不低于开多例则推断开多，均不高于观察例则推断观察，两者冲突或无支持即弃权。31 个量档中 9 同判、6 分歧、16 弃权。再匹配本周期形态后为 4 同判、27 弃权。A4 斜率和量比均略高于 J3，却分别观察和开多，且前者为假设量。这两维不足以直接确定 D3。

[B 组](subing-original-holding27.md)完成 8 段给定空仓的成交与恢复，复现 S3、S4 及 5 次 T5 交接。1 月 15 日是 30 分钟连续二破，不能直接套用 60 分钟 S3。H6 尚缺原箱和底背离的独立判形，候选图已按首次可知时点列入 S6、S7。

[C 组](subing-original-risk27.md)落实 P9 管理周期收盘保护和 A20 当期反叉，判断与模拟成交分开。1 月 22 日 60 分钟第六根亏损与首次破前高同根，按当下亏损全清和按连续亏损保留首减的模拟余量分别为 0 与 3 手。[日线分支](../../scripts/research/subing_original_daily27.py)复核 43 根独立日线及 14,715 根实月分钟。16 段给定仓位能完整观察三天，第 3 天当下不盈利有 10 例，逐日均不盈利有 5 例。以当下判定的 10 例均能在后续合法分钟模拟全清。未据此替本人选取规则。

[P10 均价核对](../../scripts/research/subing_original_intraday27.py)通过只读行情入口将成交额与原分钟逐项比对。分时均价可能为[现有分时页面的分钟收盘累计均值](../../apps/quant-web/src/utils/newowMinuteFormula.ts)或成交额除以合约乘数与成交手数。只作比较，未知本人所用软件。1 月 6 日、7 日 15:00 的成交额折算均价越出分钟高低价，相关两根不参与。其余分钟中，交易日累计成交均价与会话重算成交均价使“高出 1%”判断不同的有 1,009 根，这只是一个条件。R5 待确认计时、均价及适用周期。R8 等关键规则和独立对照补齐后再统一冻结。

## 离线验证

```sh
export PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=.:services/quant-api:packages/quant-core
services/quant-api/.venv/bin/python -B -m scripts.research.subing_original_verification --batch25
services/quant-api/.venv/bin/python -B -m scripts.research.subing_original_restart26
services/quant-api/.venv/bin/python -B -m scripts.research.subing_original_combined27
```
