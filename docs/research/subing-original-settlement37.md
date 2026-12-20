# 第 37 批焦煤空头结算与停手恢复复核

**补齐了两日空头保证金的同源结算复算，独立结算费率仍待证。** 原账本在 2026-01-19、01-20 的日末各持有 JM2605 空头 1 手。已封存的成本档两日均有明确的 `settlement_margin.short_margin_ratio=12%`。按实月乘数 60 吨/手和各日结算价复算。 [第 36 批独立对账](subing-joint-audit36.md) · [本批逐日原件、摘要和时钟证据](../../output/subing-original-evidence-37/settlement/ed3b221ac9141b577818794fdf377c55e34616efbc94c063ecdc88e81334040e.json)

| 交易日 | 结算价 | 结算权益（元） | 同源空头结算保证金（元） | 日末分钟保证金（元） |
| --- | ---: | ---: | ---: | ---: |
| 01-19 | 1177.0 | 983,732.92 | 8,474.40 | 8,524.80 |
| 01-20 | 1150.0 | 985,352.92 | 8,280.00 | 8,474.40 |

- 内容寻址成本索引中的 JM2605 成员明确保留了空头结算字段。两行的上游 SHA-256 均为 `cc9490…`，与第 36 批执行行情用的 RQData `jm-00.json.gz` 全文件摘要一致。本机 Plus 参数时间线指向同一个成本成员，且两个目标日均无结算阶段费率调整。读取的是空头字段；12% 与多头恰好相同。 [本机成本索引](</Volumes/扩展盘/.rqalpha-plus/historical-terms-2023-2026-v2/index.json>) · [Plus 参数时间线](../../services/quant-api/app/backtest_center/inputs/dce-jm2605-2023-2026-timeline.json)
- 既有回测中心日结原件保存结算价和 `settlement_long_margin`。现存大商所结算时点的 38 条见证中，没有 JM2605 两个目标日的记录。苏冰第 2 阶段已登记的 2023 训练范围及 2024Q1 历史对照均不覆盖这两日。从本机回测 API 只读复核 Run d7f02e7774e6420cb7b5e34cd91c7ae3 的两日结算，逐日投影均与封存原件相符。两日结算中保证金字段均只有 `settlement_long_margin`。独立空头结算费率与柜台账户实际保证金均保留缺证。 [回测中心日结封存](../../output/subing-original-evidence-33/456ca93045a894b1a2e91e8d85339636aa516e769724fa5847d95fb038313ef8.json) · [大商所时点见证](../../output/newow-history-followup-20261204/dce/settlement-time-witnesses.json) · [第 2 阶段结算口径](subing-phase2-shared-replay.md)

## P7 休市边界

12 月 29 日、1 月 19 日北京时间 10:15 都是真实 15 分钟死叉，也是当时会话的结束端点。信号按既定代理时间在 10:15:00.000001 确认，已经超出该会话。10:15 的端点本身满足完线条件，但当时尚未到信号确认时钟。10:30 复市，第一根可用实月分钟在 10:31 完成，新会话首根 15 分钟线在 10:45 完成。复市后用原信号复查仍不满足现有会话和当前完成线条件。本人原答确认跨交易日、出现机会才可恢复，没有界定休市边界如何处理。保留待证符合当前执行合同。 [P7 原答](../../output/subing-original-owner-review/f4bc24c2df950004dd9d2b33da0a5d0c25a4f9c5021b34578a8b7787d9a7d071.txt) · [完成线合同](../../packages/quant-core/guiyi_quant/subing_original_risk22.py#L67)

| 休市端点 | 半倍参照后续复查 | 一倍候选后续复查 | 双上级对齐候选后续复查 |
| --- | --- | --- | --- |
| 12 月 29 日 10:15 | 12 月 29 日 10:45 多头 | 12 月 29 日 10:45 多头 | 1 月 9 日 10:45 多头 |
| 1 月 19 日 10:15 | 至窗口结束仍暂停 | 该时点前已恢复，未受此门槛影响 | 1 月 26 日 14:30 多头 |

影响共 5 条账户判断，每条保留暂停且没有开仓请求。安全可用的路径是等下一笔独立合格信号，复查命令只解除暂停，后续委托与成交另按各自时钟执行。休市端点若要开放复查，需要明确完成归属、确认时刻、机会有效期及恢复后是否还需新信号，并有可追溯案例支持。本次保留原账本和评分。

```sh
export PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=.:services/quant-api:packages/quant-core
services/quant-api/.venv/bin/python -B -m scripts.research.subing_original_settlement37
services/quant-api/.venv/bin/python -B -m pytest -q -p no:cacheprovider \
  tests/unit/subing_original/test_original_settlement37.py tests/unit/subing_original/test_original_risk23.py
```
