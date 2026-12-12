# 苏冰 Original · 第八批复核

2026-12-12。按[原定 40 项](subing-original-acceptance.md)复核至 `d53b9e241`。[上次通过 25 项](subing-original-verification-07.md)，本次新增 R7 和 E7。累计 27/40，67.5%，距离最低目标 36 项还差 9 项。独立人工一致率未定。仅离线研究，未变更现役版本或使用 2027Q1。

| 类别 | 已通过 | 未通过或缺证 |
| --- | --- | --- |
| 规则 | R1 R2 R4 R7 | R3 R5 R6 R8 |
| 因子 | F1 F2 F3 F4 F5 F6 F7 F8 | — |
| 决策 | D1 D4 D6 | D2 D3 D5 D7 D8 |
| 持仓 | H2 H3 H4 H5 H7 | H1 H6 H8 |
| 执行 | E1 E2 E3 E4 E5 E6 E7 | E8 |

## 新增依据

**R7 已答案例可检索。** [索引](../../scripts/research/subing_original_casebook.py)从 79 项原件重建[案例库 v2](../../output/subing-original-casebook/v2/casebook.json)。38 条批注、27 条训练图记录、8 条旧答、3 条早期盲呈现、4 条给定持仓、3 月 2 日整链和 10 月回顾共 82 条，存在同图复用。35 张嵌入图逐张校验，含 C3–C5 的合约、方向、时点及条件判断。两条 C01 分开，C04 保留更正，3 月 2 日 14:15 仅留参考。无原判、未作答、已看草案、给定持仓或答后重放的范围逐项注明。不能从这 82 条计算新增独立盲验一致率。

**E7 同输入时序一致。** 按[事前范围](subing-original-clock-protocol.md)，[逐分钟进程](../../scripts/research/subing_original_clock_check.py)只接收历史预热和截止当前分钟的行情。先核对模型、实月、交易日和会话端点，量价逐根从 1m 核回。信号直接取已完成 DIF/DEA，结构确认延后一个时钟单位。批量和逐根的候选、持仓动作、账户指令、成交及投影逐项比较。新进程逐个仅读前缀，摘要一致后才接收余段，再比终态。原始数据哈希和完整复算结果由[验证入口](../../scripts/research/subing_original_verification.py)逐项检查。早期输出曾受集合顺序影响，最终以固定顺序的 verified-v2 为准，换进程哈希种子逐字节复核。

| 输入 | 分钟 | 金叉 | 模拟成交笔数 | 恢复点 | 检查重点 |
| --- | ---: | ---: | ---: | ---: | --- |
| [原训练段](../../output/subing-original-clock-08/verified-v2/training-base.json) | 14715 | 35 | 22 | 7 | 9 笔闭合，4 笔有减仓，另 2 次滑点越界拒绝 |
| [3 月 4 日至 4 月 10 日](../../output/subing-original-clock-08/verified-v2/development-base.json) | 9195 | 19 | 2 | 5 | 交接 30m、60m，2 根技术动作待证 |
| [同段单笔限制](../../output/subing-original-clock-08/verified-v2/development-trade_cap.json) | 9195 | 19 | 0 | 2 | 风险额度 1，开仓被拒 |
| [同段日损限制](../../output/subing-original-clock-08/verified-v2/development-daily_cap.json) | 9195 | 19 | 2 | 5 | 日损 500 触发清仓义务并停手 |

开发段 19 个交叉中，开仓分类 1，观察 6，排除 3，缺证 9。北京时间 3 月 6 日 09:45 出信号，09:46 模拟开多 4 手，11:30 交给 30m，22:30 交给 60m。3 月 9 日 14:30 和 22:00 都收破前低，仍在 60m EMA21 上方。当前只明确该周期均线保护，两处保留待证。3 月 10 日 10:00 触发均线保护，10:01 模拟全平。这是程序在缺证未发指令下的条件路径，不能据此确认用户会持有到次日。训练拟合有后验，开发段也有已见样本。固定四手、十点风险探针和压力限额均为工程输入。行情可知时间用完成端点代理，交易条款首次可得时间缺证。E7 只验证给定模型与账户条款下的行情前缀和恢复，不证明当年真实可执行或获利。

## 余下 13 项

- **R3、D5**　[多周期复算](../../scripts/research/subing_original_period_review.py)核对 12 月 17 日、1 月 15 日的反向背景及 2 月 2 日已有清仓义务。旧方向或晚确认的方向不能充当当前 5m/15m 共振。待证同刻独立信号的优先级、合并和例外。
- **R5、R6、H1、H6**　日损和连亏恢复、初始保护与预算、2 月 3 日夜盘至次日的持仓身份、空头保护与交接尚缺原始判断。60m 前低两处也需核对。
- **D2、D3、D8、E8**　2023 首折 15 品种 90 个方向组共 4,692 个交叉。4,427 个没有匹配模型。另有 JM 30m 空 108、JM 60m 空 58、SA 30m 空 99。三个范围各有一近一远，未形成可用边界和量能规则。必要条件检查已排除全部自主开仓可能，未把空账户算作自主组合通过。JM 15m 不在这批 30m、60m、日线事件内，其缩量边界也需更多证据。[换月复核](../../output/subing-original-roll-check/verified-2023.json)共 46 日，新腿全部完整，旧腿 40 日缺 1m。旧研究 6 个切换日有 43 条路径受影响。Original 须在产生自主持仓后逐日另核，旧腿缺据不能以新腿代平。
- **D7、H8、R8**　[独立首题](../../output/subing-original-independent-07/public/review-04.html)仍待本人判断。按原协议对照开与不开、逐根持仓链，归档后再判断能否冻结唯一基准。

## 复算

本机仓库根目录执行。第二条业务命令连同第七批、案例库和 19 个新进程恢复点一起核验。换月使用已锁定的只读快照并重建本地归档部分，当日 Catalog 状态需用 [roll_check](../../scripts/research/subing_original_roll_check.py) 单独复查。

```sh
export PYTHONPATH=.:services/quant-api:packages/quant-core
services/quant-api/.venv/bin/python -B -m pytest -p no:cacheprovider -q tests/unit/subing_original tests/unit/subing_macd/test_original_feature_profiles.py
services/quant-api/.venv/bin/python -B -m scripts.research.subing_original_verification --batch08
services/quant-api/.venv/bin/python -B -m scripts.research.subing_original_casebook --query C3
```
