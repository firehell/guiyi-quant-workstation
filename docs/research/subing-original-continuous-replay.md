# 苏冰 Original · 焦煤连续离线回放

同一命令对 JM2605 从 2026-02-03 21:15 至 02-04 21:15 的 24 个 15m 完成时点推进。入场、持有依据、订单意图和账户数量分别记录。历史完成端点代理当时可知时间，归档费率和保证金的实际首次到达未证。上一级背景只取严格早于当前时点的已完成线。

| 独立路径 | 结果 | 证据边界 |
|---|---|---|
| Original 默认 | 首个 15m 机会等待规则证据。余下 23 个时点观察时均空仓。 | 后验图例中的“会开多”没有输入决策，本路径没有开仓或成交。 |
| O5／O6 研究对照 | 21:15 产生意图，21:16 按下一分钟模拟开多 4 手，1183.5，费用 28.404 元。后续六次请求退出依据复核，期末仍是 15m 持有 4 手。 | 用独立 O5 数值对照、O6 固定四手和信号收盘下方 10 点的计划风险探针。10 点仅用于本次入场预算核对，未设置为止损成交规则。没有把分钟 EMA、前低和死叉的未决语义强制平仓。 |
| 事后用户案例条件诊断 | 在明确假设持有 4 手到白天且仍由 15m 管理的路径中，原案例 13:45 的首个有效减仓于 13:46 模拟减 1 手，1218。14:00 的再次有效收破于 14:01 模拟平 3 手，1210.5。账面费用 57.501 元，末笔后空仓。 | 只用于检验逐规则顺序、部分平仓和账本。重新计算时使用该例单独的用户标注，不进入前两个路径。 |

2 月 3 日 21:45 的完成收盘 1175 低于紧邻前低 1176.5。次日 09:15 同时收破前低和 EMA21。两者都是客观价格候选，后验人工确认 13:45 才是本例第一项有效触发。O5 路径按原时间推进，记录早期候选并继续保存逐时刻观察。账户只响应已经成立的退出义务，已清仓后不源于后续图形自动补开。

[完整时点及撮合原件](../../output/subing-original-jm-replay/final/c01-continuous-20260203-04.json) · [独立进程恢复读回](../../output/subing-original-jm-replay/final/restart-readback.json) · [本轮用户规则和时点](subing-original-owner-calibration.md) · [共享资金与换月见证](subing-original-account-witness.md)

## 持仓状态

本页的三条归档结果对应第四批提交 `4fad51862`。随后，四图复核补足了焦煤多仓的交接判据。现行逐根入口直接比较收盘与前低，C 第六根转到 30m，D 第二根失守后留在 15m。最新复算可运行 `tests/unit/subing_original/test_jm_calibration_archive.py`，使用该机已审校准归档。[四图答复](subing-original-owner-calibration.md#四张图的追加答复)

15m 仓的交接状态按已分别确认“同向”和“没有有效减仓或平仓”的完成 K 线累计。可证连续达到六根才切至 30m，切换时点是第六根可知后，切换前的技术判断使用原时钟。数据或规则缺证会中断可证的累计。量与 MACD 柱延续分别有输入和记录，当前路径没有把强度当隐藏开关。既有退出及其剩余量优先于发生新的交接。30m 向 60m、回退、分钟 EMA 的量化适用范围仍有独立证据缺口。

15m 案例对照不把原始收盘涨跌、柱子出现与事后人工有效性强行合成连续六根。较大周期仍作为逐时刻解释。聚焦测试检验六根前后时钟、资料不连续、缺证、同刻原周期平仓、部分成交后义务保留及同一前缀结果一致。

[交接校准](subing-original-handover.md) · [持有周期](../../packages/quant-core/guiyi_quant/subing_original/holding.py) · [离线决策入口](../../packages/quant-core/guiyi_quant/subing_original/decision.py)

## 复算

按已登记本地原件运行。输出路径须为新文件。第二条命令独立进程重新校验账本前缀及续段的哈希链、现金、费用、模拟成交、持仓与待办。

```sh
mkdir -p output/subing-original-jm-replay/recheck
PYTHONPATH=.:services/quant-api:packages/quant-core services/quant-api/.venv/bin/python -B \
  -m scripts.research.subing_original_jm_replay \
  --archive output/newow-full-execution-inputs-20261202 \
  --journal-dir output/subing-original-jm-replay/recheck \
  --output output/subing-original-jm-replay/recheck/case.json

PYTHONPATH=.:services/quant-api:packages/quant-core services/quant-api/.venv/bin/python -B \
  -m scripts.research.subing_original_jm_replay \
  --restore-report output/subing-original-jm-replay/recheck/case.json \
  --output output/subing-original-jm-replay/recheck/restart-readback.json
```
