# Indicator Kernel

指标内核只提供确定性、可复算的通用计算，不拥有策略、仓位、下单、Alert 或 Runtime 授权。

- 通用 EMA10/21/60、MACD 12/26/9、ATR14 和其他白名单指标由 `guiyi_quant.compute.REGISTRY` 注册。输入不足或非有限时返回逐点状态，数值留空。
- `ema21_slope_10_bps_per_bar` 只接受恰好 10 个 EMA21 值，公式为 `(ema[-1] - ema[0]) / 9 / ema[-1] * 10000`，结果四舍五入到 6 位；当前 EMA21 为零或输入非法时返回 `None`。
- Range policy 仅允许 `range_detector_readonly_display`，formal backtest、generic strategy/live、Alert 与 notification 均 fail-closed。
- HTDY 为 observation-only/repainting 指标，支持 `1m/5m/15m/30m/60m/1d/1w`；时序边界由 Market 读取层与各研究调用方执行。

使用 `services/quant-api/tests/test_indicator_kernel.py`、`services/quant-api/tests/test_indicator_registry_v1.py`、HTDY contract tests 与 `TESTING.md` 的 backend 命令验证。指标测试通过不能推导自然事件、通知送达或 Runtime 状态。

## 图表通用指标

Free、HTDY 和苏冰图表通过 `GET /api/v1/market/indicators/chart-window` 读取已选中的 EMA10/21/60。Free 的 BOLL20/2 默认关闭，开关保存在浏览器的 Free 偏好中。计算输入为图表窗口内最多 2,000 根通过 MarketDataService 校验的 Canonical Bar，按物理 owner 重新预热。实时观察和未完成 Bar 无通用指标，缺少物理 owner 的连续序列返回不可用。加载更早历史可改变窗口内的 EMA 种子和重叠部分的数值。

牛哇的 MACD 副图使用 `talib_macd_12_26_9_v1`，从各物理 owner 已完成的生命周期前缀计算后裁剪到可见窗口。DIF、DEA 和柱值直接采用 TA-Lib 输出，首 33 根预热。此图层仅供研究展示。

首页与品种研究页的日周趋势、ATR 分位属于既有 `physical_owner_quality_v5` 统计口径。该口径以及
Newow、HTDY、苏冰的专属计算继续使用各自版本的种子和精度，旧通用指标名已从专属注册表移除。

## MACD 人工观察副图（2026-10-25）

`ths_macd_ma21_display_v1` 按 owner 同花顺公式显示 DIFF=EMA(C,12)-EMA(C,26)、
DEA=EMA(DIFF,9)、MACD=2*(DIFF-DEA)，青色 DIFF、黄色 DEA、灰色零轴。
金叉为前一 DIFF<=DEA 且当前 DIFF>DEA 且 C>MA(C,21)；死叉方向相反且 C<MA(C,21)。
MA21 需要完整21根；偏移=max(最近最多60根 abs(DIFF)/abs(DEA) 最大值*0.12,0.01)，
红▲画于 DIFF-偏移，绿▼画于 DIFF+偏移。相等不触发价格过滤。

此版本只负责 KlineChart 观察副图，由 `thsMacdDisplay.ts` 实现，与通用内核和正式苏冰策略版本分开。
EMA 以加载窗口内每个物理合约/calculation segment 的首个 close 为 seed；不跨段计算，非法 close 重置。
加载更早数据可能改变重叠区的 EMA 数值，不宣称与同花顺完整历史逐值一致。
苏冰参考数据仍覆盖主图 EMA21，但不再覆盖独立 MACD 副图；苏冰正式 Event、历史信号、
参考交易和 Runtime 不受此显示版本影响。原公式 NOTICE 在此范围仅由图上金死叉标记表达，
不新增通知、回放、PushPlus 或正式 Alert 规则。此显示公式不是策略、收益或账户事实权威。

## 苏冰量价共振

自由看盘单图的独立主图指标 `subing_cross_volume_v1` 默认关闭，浏览器记住选择。可用于实际主力和实月合约的 5、15、30、60 分钟、日线和周线。只接收历史和盘中已完成 K 线。

苏冰 MACD 使用已注册的 12、26、9 双线及其预热规则。前一根 DIF ≤ DEA 且本根 DIF > DEA 为金叉，反向为死叉。保留所有交叉，不用均线或成交量过滤。价格方向取本根收盘与自由看盘 EMA21 的比较，隐藏均线时仍按同一规则计算。

| 收盘位置 | 金叉 ▲ 在下方 | 死叉 ▼ 在上方 |
| --- | --- | --- |
| 高于 EMA21 | 多 | 减多 |
| 低于 EMA21 | 减空 | 空 |
| 相等或均线未知 | 中性 | 中性 |

前量倍数取本根量除以上一根已完成量，只比较同一实月、同一归属段的相邻有效 K 线。前量缺失或为零显示「—」。缩量淡显，达到 2 倍加蓝点，达到 3 倍改为紫菱形。密集处优先保留箭头，悬停可查明细。

共振固定统计 15、30、60 分钟和日线。金叉看 DIF > DEA，死叉看 DIF < DEA，减仓提示也按交叉方向统计。本周期在集合内只计一次，其他周期只用严格早于交叉时刻、同归属段最近应有的已收盘 K 线。同刻收盘不提前计入。缺口、预热或方向相等不加分。新主力可用自身历史价格预热，但接管前的交叉、前量和共振方向不带入新段。

通过 `chart-window` 和 `chart-tail` 单独请求 `profile=free&studies=subing_cross_volume`。切换品种或周期后丢弃过期响应。原有 MACD · MA21 副图有独立的窗口种子和价格过滤，读数与标记可能不同。「减多」「减空」仅表达图形方向，不判断实际持仓，也不触发策略、通知或订单。
