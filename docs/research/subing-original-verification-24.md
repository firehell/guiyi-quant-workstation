# 苏冰 Original 第 24 批复核

按[固定验收表](subing-original-acceptance.md)与[上批](subing-original-verification-23.md)核验，31/40 项，完成度 77.5%，离最低目标 36 项还差 5 项。给定仓、引用旧分类器的条件交易与独立判断分别记录。未将历史收益、测试数量或未答题折算为完成度。2027Q1 保留，Candidate 和现役账户不变。

| 类别 | 已通过 | 未通过或缺证 |
| --- | --- | --- |
| 规则 | R1 R2 R3 R4 R6 R7 | R5 R8 |
| 因子 | F1 F2 F3 F4 F5 F6 F7 F8 | — |
| 决策 | D1 D4 D6 | D2 D3 D5 D7 D8 |
| 持仓 | H1 H2 H3 H4 H5 H7 | H6 H8 |
| 执行 | E1 E2 E3 E4 E5 E6 E7 E8 | — |

## 开仓和账户

[五图 23 档](subing-original-entry24.md)有 10 档能用已确认斜率条件排除，其余 13 档待证。A4 约 90% 量观察，J3 实量约 89.19% 开多，两对相邻 K 线均各有完整 15 分钟，按每分钟平均量比较也解释不了这两个决定。保留原判，未将跨休市或盘中回踩加入开仓条件。

[43 日多头](subing-original-long24.md)共 35 个金叉，按最新明确条件拒绝 16 个、待证 19 个。另以已冻结分类器提供入场前提，重新得到 9 个申请、8 个完整轮次。两次扣费后整笔三连亏在后续交易日出现条件机会才恢复。没有把这两次恢复当作新版独立信号。

[七个给定空仓](subing-original-holding24.md)及两个另给交接时间的分支均逐分钟模拟走到平仓。复算覆盖 4→3→1→0 和三根回箱减一手。箱体、底背离和空头交接时点的独立依据仍不足。

[账户](../../packages/quant-core/guiyi_quant/subing_original_risk24.py)使用 P6 入场周期 EMA21 多减 15、空加 15，最小委托量乘 4。该比较未附加旧研究单笔 5,000 元限额。沿用研究账户完成 1m 收盘触线后在下一可执行分钟模拟退出的规则，未确认影线触及时如何处理。账户接受调用方提供的 EMA21，不能自行证明其来源。[联合复核](../../scripts/research/subing_original_combined24.py)另用归档实月收盘价从预热起逐根重算三周期 EMA21，按原档六位小数核对，并核对实际进入账户的保护价和来源。P7 只按日初权益 5% 的未平仓浮亏全清，日内已实现及费用均不进入该比较。

## 尾盘与未定手数

依照 [b404665b9 登记范围](subing-original-close24-protocol.md)，[日内给定空仓复算](../../scripts/research/subing_original_close24.py)为 43 日各 3 个周期共 129 段。26 段给定空单的初始保护价不在开仓价格上方，15 段申请未成交，64 段模拟成交后清仓，24 段日末仍有仓位。不同周期与不同交易日各自从空账户开始，不是连做 129 笔。

| 北京时间 | 空仓 | 数量未定 | 已知余仓毛盈 | 毛平 | 毛亏 | 整笔计入已发生费用后亏损且可做对照 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 14:50 | 105 | 2 | 20 | 1 | 1 | 2 |
| 14:55 | 105 | 2 | 20 | 1 | 1 | 2 |
| 14:58 | 105 | 2 | 20 | 0 | 2 | 2 |

原研究每个时点 64 段手数未定。本次只剩 1 月 21 日两段。30m 于 14:00 第三次收破前高，已减至 1 手。60m 于 14:30 连续第二次收破前高，首减后有 3 手，中间没有回落。两根都未收上各自管理均线。保留手数争议，未在任一时点追加尾盘订单。新旧差异同时包括准入、持仓与保护，不能把数量变化全部归因于已解决的减仓规则。

1 月 22 日 60m 的 4 手空仓在 14:50、14:55 浮动毛损益为零，扣开仓费后为 −27.048 元，14:58 转为毛亏 240 元。30m 同日余 3 手，三个时点均毛亏。两段各试三个时点，共六条独立分支，全部在随后一分钟模拟平仓。分支从当时账本重建，互不继承。尾盘开始时间、单笔亏损口径和早盘防追高仍待明确，不修改原纪律。

## 等待本人判断

[4 月 14 日 10:45 持仓图](../../output/subing-original-independent-07/continuation/management/73a73203712beac155f0be966a84c187f8e4699bf1ddab894360fb5e25cdf7c0/public/0005-count-v2.html)仍停在本人余 2 手的状态。未将上一根的条件说明当作本根答复。[空头对照 10](../../output/subing-original-evidence-23/short/public/review-10.html)保留未审。新窗不在本批历史试算范围。

[批注 11](../../output/subing-original-evidence-24/public/review-11.html)为单独的历史校准，题面编号 `8461a91d04f3`。S3、S4 两张图分别截到 1 月 21 日 14:30 的 60m 完成线和 14:00 的 30m 完成线。P8 对应 1 月 22 日的费用差异。P9、T5、A19、A20、P10 可单独备注。题面没有默认答案，未审仍留空。页面摘要为 `c66d99d6414582510cf03fa93cd6911bf2bfef4063f93d1883399b9bef1aac31`。

## 复算入口

```sh
export PYTHONPATH=.:services/quant-api:packages/quant-core
services/quant-api/.venv/bin/python -B -m scripts.research.subing_original_review11
services/quant-api/.venv/bin/python -B -m scripts.research.subing_original_combined24
services/quant-api/.venv/bin/python -B -m scripts.research.subing_original_verification --batch24
```
