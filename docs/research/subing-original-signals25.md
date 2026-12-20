# 苏冰 Original 第 25 批共享信号复算

`subing_original_signals25.replay(data=None, until=None)` 复用第 12 批封存物理行情，并与第 13 批逐信号档核对。入口按同一完成时点分组，保留每个实月、方向、周期、当前及相邻量、原模型动作、当前严格状态和理由。EMA21 证据同时给出值、物理端点、确认时刻与同合约同周期 `clock.Series.source` 摘要。`until` 接受带时区的含尾时点，先裁切分钟和完成线，再运行判断。传入外部行情时，必须与已封全量或该时点的精确前缀一致。 [复算入口](../../scripts/research/subing_original_signals25.py) · [第 13 批封存口径](subing-original-verification-13.md)

| 两日复算 | 结果 |
| --- | --- |
| 行情范围 | 15 个品种、1,110 个物理分钟时点、29 个交叉时点、83 个交叉 |
| 原冻结判断 | 1 开多、82 待证 |
| 当前严格判断 | 83 待证。其中 79 超出已证范围，3 个空头使用严格 Original 规则仍待证，1 个 JM 15m 多头只证实必要条件。 |

原冻结唯一开多为北京时间 2 月 3 日 21:15 的 JM2605 15m 金叉，归属 2 月 4 日交易日。按原冻结模型从完成行情重算，结果与旧封存逐项一致。实量 159,873 手，15m EMA21 为 1165.08603，本周期斜率 +1.941396，严格先前 30m、60m 斜率分别 +0.164971、+0.425895。J2 和 A16 的必要条件具证且无阻断，旧开多可作条件对照。当前规则仍缺独立近零及入场充分条件，保持待证。适用范围内的空头复用严格原版入口。所有输出的 `intent` 为空。

两个判断列均是已见样本的研究复算。最新规则在此作答后回看，完成行情的确认时间仍沿用封存端点。此入口为 R8 提供统一的判断与证据索引，D2、D3 的独立开仓和边界缺口保留。

```sh
export PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=.:services/quant-api:packages/quant-core
services/quant-api/.venv/bin/python -B -m scripts.research.subing_original_signals25
services/quant-api/.venv/bin/python -B -m pytest -q -p no:cacheprovider tests/unit/subing_original/test_original_signals25.py tests/unit/subing_original/test_shared_signals.py
```
