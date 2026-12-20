# 苏冰 Original 第十三批复核

按[初始验收表](subing-original-acceptance.md)和[事前约定](subing-original-allocation-protocol.md)核对。[第十二批](subing-original-verification-12.md)通过 27 项。本批新增 H1 和 E8，累计 29/40，72.5%。最低目标为 36 项，尚差 7 项。独立人工盲验一致率未定，尚不能冻结原版。四手和十点探针沿用历史研究假设。

| 类别 | 已通过 | 未通过或缺证 |
| --- | --- | --- |
| 规则 | R1 R2 R4 R7 | R3 R5 R6 R8 |
| 因子 | F1 F2 F3 F4 F5 F6 F7 F8 | — |
| 决策 | D1 D4 D6 | D2 D3 D5 D7 D8 |
| 持仓 | H1 H2 H3 H4 H5 H7 | H6 H8 |
| 执行 | E1 E2 E3 E4 E5 E6 E7 E8 | — |

## H1　首破与二破的次数、实际余仓

原来 30 分钟持仓恢复时，手填首破和已减标记可能被当作完成首减。[成交核对](../../packages/quant-core/guiyi_quant/subing_original_break_ledger.py)要求匹配开仓回报、持仓段、管理周期、首破义务、各次实收数量与时刻。首破后反弹不清零。部分成交只扣实际手数。前低与独立背离分别记账。[定向测试](../../tests/unit/subing_original/test_break_ledger.py)覆盖 B2、B3、B10、B11、未成交、部分成交、零手、交接和旧标志误用。

[复算原件](../../output/subing-original-allocation-13/holding.json)分别列训练、开发、共享和给定持仓。训练与开发段共 23,910 根分钟，分别 22、2 笔模拟成交。共享段与训练段有重叠，不重复计算样本。三组原决策、指令和资金投影均可复现。

- 训练段 15 分钟首破 7 次、二破 3 次，分别有中间守住 3 根、连续收破、相隔 5 根。30 分钟首破 1 次、二破 1 次，中间守住 2 根。4 次二破恰好也收破均线，不能据此推断间隔 5 根后单独收破前低必然全平。
- [B10 给定持仓复算](../../scripts/research/subing_original_break_ledger.py)单独证明只破前低。北京时间 2025-12-18 21:30 首破，21:31 模拟减 1 手。22:00 和 22:30 均守住前低。23:00 再破时均线仍在，提出一次清 3 手，次日 09:02 完成模拟成交。3 个物理截点核查一致。入场来自题设，未声称本人真实开过这笔仓。
- H1 只确认上述已审持仓段的计数和余仓。2 月 4 日下午第一破的题设与夜盘自行开仓分列。15 分钟间隔超过三根的独立前低动作、30 分钟首减未足额成交时单独二破、60 分钟前低动作仍待证。15 分钟小仓首减为零仍可按 O3 已证二破全清，不外推到 30 分钟。

## E8　15 品种按同一账户连续回放

[新入口](../../scripts/research/subing_original_allocation.py)从原行情冷启动，重新计算冻结模型，逐实月维护四周期背景、持仓和待办。2 月 4、5 两个交易日 9,810 根实月分钟合并为 1,110 个时点，60 组数据完成复算。15m、30m、60m、日线交叉分别 30、28、23、2 次。其中金叉 38 次，死叉 45 次。交叉的 169 条上级已完成背景中，58 条同向，111 条反向。同刻收线另存，不提前充当前序方向。

- [账户与核对点](../../output/subing-original-allocation-13/report.json)逐条保留 83 次模型判断、纪律和处置。79 次缺适用范围，3 次缺近远边界。剩余 1 次 JM2605 15m 多头进入研究账户，依次模拟开 4 手、减 1 手、全平 3 手。信号、8 次持仓判断、3 笔成交、费用和逐日权益与[原基准](subing-original-verification-12.md)一致。终态现金 996,823.504 元。数据与交易窗口已见，仅供执行核对。
- [准入](../../packages/quant-core/guiyi_quant/subing_original_admission.py)消除了单品种白名单。按实月可用信息和原手数核对单笔计划、订单上下限、预留资金、已有保证金与风险。组内可比性缺证不排序，已证排序资金不足则顺延。普通持仓的待退出只影响本品种，日损清仓义务由全账户保留。
- [撮合顺序](../../packages/quant-core/guiyi_quant/subing_original_ranked_account.py)在保护退出之后沿用核准入队顺序，重新核对下一可执行分钟。6 个截断前缀使用独立进程重建，另比终态。将同分钟行情和信号逆序输入后核对相同。账本按新执行版本还原待开、两笔待退、中点和终态，检查队列顺序与资金持仓。
- [竞争回归](../../tests/unit/subing_original/test_allocation.py)单独构造两个合格请求。报价变化后只能容纳一笔时，旧版先成交品种表靠前的 FG，新版按已审顺位先成交 RB，另一笔明确记录保证金不足。另用 JM、V 同刻 60m 的物理行情给定两项资格验证联合路由。这两例只证明工程行为，均排除在上面的历史统计外。

E8 验收的是完整品种集、同刻自主判断及其实际产生的委托在共享账户上的连续执行。仅 JM 在此窗有自主开仓，其余弃权不计判断通过。多品种同期真实竞争、全品种开仓规则及跨市场决策准确性缺证。UR、CJ、SH 单笔上限仍未核实。D8 单独保留。研究假设没有替代本人止损、预算或停手规则。

## D2　补证与保留项

从[原视频和相同物理合约](subing-original-course-13.md)复核第 5、6、9 课。第 5 课 JM2405 在 2024-01-04 09:35 的开空说明对应 5 分钟图。图上 MA21 为 1956.12，与 21 根简单平均一致，EMA21 为 1956.93045。按用户既有说明继续用 EMA21 复算个人焦煤 15 分钟持仓。课程图不覆盖其规则。仅给行情仍不能完整决定开空，保留待证。[9 条复算记录](../../output/subing-original-allocation-13/course.json)含一个仅作画面核对的后续截点。回看结果仅由课程复算命令产生，不进入历史组合回放。

另在上述联合路由测试中对 I2605 30m 给定空头资格，以检查前高证据时钟和两个多头请求的方向隔离。原模型当时弃权，测试不会使 D2、D8 或 H6 通过。未使用 2027Q1、额外人工答案、现役账户或优化候选。

## 复算

在仓库根目录使用已归档的本地输入。累计入口校验固定分母、原件、历史回归、本次持仓及共享账户结果，缺证时停止。

```sh
export PYTHONPATH=.:services/quant-api:packages/quant-core PYTHONDONTWRITEBYTECODE=1
services/quant-api/.venv/bin/python -B -m pytest -p no:cacheprovider -q tests/unit/subing_original tests/unit/subing_macd/test_original_feature_profiles.py
services/quant-api/.venv/bin/python -B -m scripts.research.subing_original_verification --batch13
```
