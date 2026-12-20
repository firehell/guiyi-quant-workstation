# 苏冰 Original 第 23 批复核

对照[固定验收表](subing-original-acceptance.md)与[第 22 批](subing-original-verification-22.md)，已通过 31/40 项，完成度 77.5%，距最低要求差 5 项。已验证的条件交接、研究推断、故障注入及待答图均不加分。未评价收益，2027Q1 留出，未启用 Candidate 或更改现役账户。

| 类别 | 已通过 | 未通过或缺证 |
| --- | --- | --- |
| 规则 | R1 R2 R3 R4 R6 R7 | R5 R8 |
| 因子 | F1 F2 F3 F4 F5 F6 F7 F8 | — |
| 决策 | D1 D4 D6 | D2 D3 D5 D7 D8 |
| 持仓 | H1 H2 H3 H4 H5 H7 | H6 H8 |
| 执行 | E1 E2 E3 E4 E5 E6 E7 E8 | — |

## A 组 · 空头开仓

[已答 14 张图](subing-original-entry23.md)逐图剔除同品种、同交易日全部参照。近远推断 7 一致、7 弃权。此前 K01–K08 唯一实量开空的 K02 被留出后，缺少独立的同范围实量开空依据。真实量八题均弃权。等量推断 1 一致、2 分歧、5 弃权。这是答后校准，原封存评分保留。

[对照 10](../../output/subing-original-evidence-23/short/public/review-10.html)按 [6f6660937 事前约定](subing-original-short23-protocol.md)从已开放 2023 年实月完成线中取题，涵盖焦煤 30 分钟、60 分钟及纯碱 30 分钟。9 个预设位置有 6 张合格，缺位未替补。排除了 C3–C5 和 K01–K08 题图的本周期与上级上下文涉及的交易日。保留已见标记，用于排除其他接触。每张独立假设空仓，按图逐项确认，末尾一次复制。本地浏览器记录允许清除，不能证明本人此前从未见过图。只在核对本人回传、摘要和时序后对相应栏评分。

北京时间 2026-12-13 10:54:29 固定输入与算法，10:54:35 封存判断，10:54:41 生成题面。[回执](../../output/subing-original-evidence-23/short/public/receipt.json)绑定封存摘要 `5926b413df313632b2c8e2cba939dcbb63f14fe942b9f30486b2d395151fbde7`。不同进程种子读回一致。隔离浏览器验证 1300 和 390 宽度、6 图解码、未选拦截、跳过、已见、刷新与一次汇总。测试内容未入库。新图独立评分未定，D2、D8 仍待证。4 月 14 日 10:45 的多仓题单独等待本人判断。

## B 组 · 空头持仓

[43 个交易日复算](subing-original-holding23.md)发现，4 个候选箱的首次收破箱顶均同时收上管理 EMA21。4 次破箱顶和 2 次候选底背离后金叉之前，给定研究仓都已由原保护清掉。这 6 个情境只有 4 个不同的入场起点，空仓后不追认减仓。12 月 8 日 22:45 满足六根要求后，若等到 23:00 共同端点，首破前高已触发，减仓优先。另两段只在明确给定接管时才能走到新的完整上级线，仍需确认空头自动交接根与形态依据。H6 保留缺口。

## 持仓与定仓的交叉复算

[初始保护对照](../../scripts/research/subing_original_protection23.py)把上述 6 个情境及交接的 4 条比较路径按入场周期和完成时刻去重，共 7 个给定起点。两组使用同一个 P6 请求，即开仓周期 EMA21 加 15 点、最小手数乘 4。按开平手续费和双侧各 1 跳估算，总风险每笔 5,214.204 至 10,376.352 元。第 17 批收盘加 10 点的情境仍单列。

在旧研究账户的单笔 5,000 元上限下，7 次均因风险限额被拒。这个固定金额缺少本人的原版依据。其执行时风险按模拟开仓报价到公式保护价的距离、开仓费和一跳预留计算，7 笔为 5,411.01 至 10,376.26 元，与上段决策时双侧费用估算分列。另一组只在独立的单笔实验里按 P6 定仓，保留报价、保证金、滑点、费用、日损、下单手数和成交时间检查，7 次均在下一可执行分钟模拟开 4 手，含午休与夜盘。该组未加入额外 P1 金额，未修改旧账本或现役上限。各组均从空研究账户开始，对照止于初次成交，不沿用旧假设的后续持仓结果，不记作独立信号或收益。

## C 组 · 账户纪律

[P7 复算](subing-original-risk23.md)把日初权益 5% 的未平仓浮亏保护接到 15 品种共享研究账户。重放 1,110 个时点、9,810 根分钟，与旧账本 3 笔成交及权益一致，3 个挂单检查点可恢复。自然最大浮亏 2,700 元，未触发账户清仓。实际只有焦煤整轮交易，独立故障测试另验同钟先退盈利仓后浮亏触线、撤待开、保留待平、零量和跨日。R5 的开盘和尾盘纪律仍待本人确认。

## 只读复算

```sh
export PYTHONPATH=.:services/quant-api:packages/quant-core
services/quant-api/.venv/bin/python -B -m scripts.research.subing_original_review10 --verify
services/quant-api/.venv/bin/python -B -m scripts.research.subing_original_owner23
services/quant-api/.venv/bin/python -B -m scripts.research.subing_original_protection23
services/quant-api/.venv/bin/python -B -m scripts.research.subing_original_verification --batch23
```
