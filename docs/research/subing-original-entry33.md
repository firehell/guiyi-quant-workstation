# 苏冰 Original 第 33 批较长交点背景

复算前固定假设。取同一实月、目标线之前最近 20 个已完成并已确认的 15 分钟 MACD 交点，金叉、死叉及零轴两侧均可入样。每个交点的绝对值除以各自收盘价，以其中位数代表该段背景。目标距离不高于中位数的一半判近，不低于两倍判远，中间弃权。连续覆盖到前一完成线、足够交点与严格确认时点都需要证据。只验证了两个参考交点的旧前缀，不据此推断另外 18 个。倍数为固定研究选择，未使用人工答案或回测盈亏设定或调整。

## 第 32 批逐题对照

| 案例 | 第 32 批局部往返 | 第 33 批较长背景 |
| --- | --- | --- |
| A29 | 弃权 | 距离约为 20 个交点中位数的 2.20 倍，判远并拒开，与人工偏远一致。 |
| A28 | 弃权 | 约 4.13 倍，判远并拒开，与人工近例分歧。 |
| A34 | 判近并开多 | 约 1.78 倍，几何与开仓均待证。 |
| A33 | 弃权 | 同实月已验证到前根的背景只有 11 个交点，仍弃权。 |
| A4 | 判近并开多 | 实量、持平、90% 假设量均保持开多。 |
| J3 | 判远，各量档拒开 | 已展示的连续图证明此前两处交点，缺完整 20 个交点。89.19% 实量及其他档均等待。 |
| A12b、A12c | 分别弃权、判远 | 拼接后的长背景均判近，与人工近例一致。上级条件仍待证，两个动作均等待。 |
| 1 月 19 日 10:15 的 15 分钟死叉 | 弃权 | 背景判近且严格此前的 30 分钟 EMA21 条件满足，实际量判断开空。该图未有人工开仓标签。 |

43 日训练行情和较晚原图归档在 2 月 5 日完整重叠，23 根的 OHLCV、DIF、DEA 逐项一致。按同实月接续以复算 A12 和 MAR02。已答 25 个多头几何标签仍为 8 同判、4 分歧、13 弃权，逐图判断有变化。两张已答空头图仍弃权。已开放 43 日训练窗的 71 个交叉中，43 个拒开，21 个待证，4 个开多，3 个开空。每一行还保留第 32 批判断，供同一批输入的离线回放对照。

D3 仍未通过。较长背景补上 A29 的正侧远例，却把 A28 判远、使 A34 从开仓转为等待，也没有解决 J3 的已答缩量入场。旧图分歧用于缩小后续研究问题，当前结果不进入账户或独立盲验评分。

[纯评估入口](../../packages/quant-core/guiyi_quant/subing_original_entry33.py)与[复算入口](../../scripts/research/subing_original_entry33.py)使用相同规则。复算脚本的 `training_signals(work, signals)` 直接接收既有 71 行交叉输入。

```sh
export PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=.:services/quant-api:packages/quant-core
services/quant-api/.venv/bin/python -B -m scripts.research.subing_original_entry33
services/quant-api/.venv/bin/python -B -m pytest -q -p no:cacheprovider tests/unit/subing_original/test_original_entry33.py tests/unit/subing_original/test_original_entry32.py
```
