# 苏冰 Original 第十七批复核

按[固定 40 项](subing-original-acceptance.md)逐项回看[上批](subing-original-verification-16.md)，**30/40，75%**，达到 90% 还需 6 项。下列新证据只缩小未知范围。未获得新的独立人工答案，盲验一致率未定，研究模拟金额只用于对账。保留 2027Q1 和现役版本，未启动 Candidate。

| 类别 | 已通过 | 未通过或缺证 |
| --- | --- | --- |
| 规则 | R1 R2 R3 R4 R7 | R5 R6 R8 |
| 因子 | F1 F2 F3 F4 F5 F6 F7 F8 | — |
| 决策 | D1 D4 D6 | D2 D3 D5 D7 D8 |
| 持仓 | H1 H2 H3 H4 H5 H7 | H6 H8 |
| 执行 | E1 E2 E3 E4 E5 E6 E7 E8 | — |

[离线集中批注](../../output/subing-original-evidence-17/transfer/public/review.html)保留原来的独立题、空头题和规则栏，增列三张已开放历史校准图，支持一次回传。独立题只看当前时点，实量决定开多后才续封下一根。只作答第一题也可以。下列复核与未审题面独立。

## 焦煤 15 分钟的量能与交点

按 `f283ec55c` [事前取样](subing-original-transfer17.md)先锁[市场输入及模型判断](../../output/subing-original-evidence-17/transfer/lock.json)，再生成[中性图页](../../output/subing-original-evidence-17/transfer/public/review-07.html)。[推断代码](../../packages/quant-core/guiyi_quant/subing_original_transfer17.py)把近远边界限制在同侧最远近例及最近远例之间，分别用绝对点数和交点相对收盘价计算。两者不能给出同一判断则留空。量能按同一价格环境，检查所有与已答例相容的单调分界。只在交点可判且量比在所有相容分界下结论相同时给出条件判断，缺证或矛盾保留。这里允许单侧证据推断，较[第十一批](subing-original-verification-11.md)的双图支持条件宽，两种均为研究解释，不按哪个能多答题替换原版。

| 复算方式 | 近远 18 项 | 实量 12 项 | 改量 16 项 |
| --- | --- | --- | --- |
| 留出整张图 | 一致 15，弃权 3 | 一致 9，弃权 3 | 一致 12，弃权 4 |
| 再限于较早完成且确认的图 | 一致 11，弃权 7 | 一致 6，弃权 6 | 一致 8，弃权 8 |

两行已判项中分歧均为 0。全部 21 张均来自已答历史，模型设计已见这些判断。两行都只用于校准。更早行情不等于当时已获得批注。日线严格使用之前的交易日。对照另剔除同日较早批注底图，仅 ZERO-A 的参照集有变化，三项统计均不变。新题已排除全部已答交易日。

A9 与 A15 共用一张底图，连同全部量档一起排除。其他图只能约束最小开多量比大于 47,713 / 53,014 且不超过 1，95%、97%、99% 三档均无法唯一推断。54 次归档金叉中，排除已答日后，符合量能取图条件的有 9 张，按实量比距 1 最近选 2 张。另有 1 张负侧空白带图。正侧超过已知最远近例的可选图为 0，不另选替补。D3 暂不通过。

## 三组复核

- [A 组空头判断](subing-original-short17.md)。留出课例交易日与 C3 两张完整原图后，共 107 个实际死叉。3 个时点与未答批注 05 重合，只保留封存复算。其余 104 个的研究判断为观察 17、拒绝 42、待证 45，未获可独立开空的实例。D2、D8 保留。
- [B 组空头持仓](subing-original-holding17.md)。43 日的 129 个给定场景有 113 个模拟开仓成交，28 条日高全平义务在后续分钟成交。67 段存在手数未知的先前保护，110 根后续日高触发留作对照。按持仓游标保存未决原因，阻止遗忘后以旧手数退出。课例只确认底背离后减仓、站上均线平空的分层动作。未补设数量，未把候选形态或交接提示当正式动作。H6 保留。
- [C 组纪律与定仓](subing-original-risk17.md)。11 次请求、9 轮闭合、22 次模拟成交逐笔核回，11 次都缺齐全的个人多手定仓依据。修复同日权益基数漂移、资金来源错配与重复使用成交回报的风险。专项一手规则和四手研究账本分别保留。R5、R6 保留。

D5 仍缺各周期同时独立合格时的优先级与已有仓位的处置。D7、D8、H8 需要本人独立判断，不能用回看、给定仓位或训练模型替代。R8 须在关键规则和对照有结论后冻结。累计复核按已验事实计分，不以测试条数加分。

```sh
export PYTHONPATH=.:services/quant-api:packages/quant-core PYTHONDONTWRITEBYTECODE=1
services/quant-api/.venv/bin/python -B -m pytest -p no:cacheprovider -q tests/unit/subing_original tests/unit/subing_macd/test_original_feature_profiles.py
services/quant-api/.venv/bin/python -B -m scripts.research.subing_original_verification --batch17
```
