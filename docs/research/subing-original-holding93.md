# 苏冰 Original 第 93 批主管反叉与管理一致性

## 固定口径

固定第 84 批 Original 管理版的一跳、两跳 Rank59 候选入场研究账及截至 2026-03-31 已开放焦煤实月。候选入场只提供已实际模拟成交的持仓前态。每条管理线以同实月物理前根和收盘、当前主管、已成交余仓、既有与同根订单、P9 接手回执为准。分别验证 B17 主动多头死叉、B19 严格主管 EMA、T5 首个上级合法完成桶、T6 接手后足六根整小时亏损及 S1/S3/S5 各自的成交边界。已有强退出视为覆盖，晚到成交只核已成立的义务。

先查有无实际错单或漏单。通用 A20 与 B17 数量、时钟相同仅能证明经济动作相同，再分别检查政策身份和证据是否确实来自 B17。只在原话明确与同前态回放能够重现的范围修正，对未决空头前高、反叉与其他结构冲突保留原判。给定持仓与真实研究成交分开。本批不触及未答、隔离或样本外，不写正式策略和已封存旧账。

## 结果

**已统一 30m、60m 多头死叉的 B17 归因。第 84 批没有漏做本批可确认的减仓或全清。** 一跳／两跳分别有 30／20 根主动多头死叉已有独立一手减仓。其中 11／9 根是 15m，原账已记 B17；其余 19／11 根由 30m、60m 旧入口按通用 A20 提交同样的一手。这一分叉导致已确认的 B17 来源只覆盖了 15m。93 只将另外 19／11 条已决定的一手义务通过既有 B17 构造器绑定批注 14 原答。同根已有的原减仓、全平、在途义务和只等主管均线的最后一手保持原处理。空头反叉继续使用自身确认范围。

| 用第 84 批真实研究账复核 | 一跳 | 两跳 |
| --- | ---: | ---: |
| 15m 主动死叉已按 B17 发一手且成交 | 11 | 9 |
| 已成交且需统一 B17 来源的 30m／60m 一手 | 9／10 | 5／6 |
| 多头死叉已有全清覆盖／同量已确定减仓／仅余末手 | 34／1／7 | 28／1／3 |
| 严格收越主管 EMA21，均有足量全清义务 | 195 | 157 |
| P9 已获批准／实际观察到首根接手主管完成线 | 85／84 | 66／66 |
| T6 接手后整六根亏损并产生独立清仓 | 0 | 0 |
| 空头二破已按 S1 回落再减二、S3 紧邻再减一、S5 紧邻再减一 | 9／2／1 | 8／1／2 |
| 空头已完成反向金叉、余仓大于一但原前序保护待协调 | 30 | 22 |

T5 一跳唯一未观察到上级主管线的是 JM2601。2025-09-25 北京时间 14:45 已获 15→30 交接，14:50 由 P14 产生亏损全清，14:51 实际模拟清四手。原账在上级事实可用之前已平仓。T6 核过实际 60m 主管时间、整小时数、余仓毛浮盈及更早已有退出，本批没有独立 T6 正触发。空头 52 个待协调时点仍缺能授权与前高或结构争议独立处理的证据。多头 B17 和 S8/S9 已答个案没有用于改写该片段。

### 固定入场全量重放

从首分钟重建两档，仅替换管理器。分别对齐 270,720 条输入分钟与 671／550 条模拟成交，逐笔确认价、量、时钟、毛额、手续费及平今平昨不变，管理事件除 B17 来源外逐项重合。每日现金、结算权益、回撤、最终 3 手余仓和挂单均与 84 对齐。结算净额分别为 5,934.1722 和 −138,609.3624 元。比如 JM2305 在 2023-02-22 10:00 的 60m 主动死叉，一跳旧账在 10:01 以 1960.5 卖平 1 手，换为 B17 来源后同样成交。这个实验证明的是管理证据统一及原账户语义一致性。

`holding93.ManagementReplay` 沿用 84 的实例化、逐根决策和模拟成交回执接口。`install(run)` 接受已完成 84 构造的空 Replay，不重新分配入场或账户身份。调用者将 `POLICY` 加入新账户身份，并可直接封存 `run.b17_reclassifications` 中的前根、当前主管根和新旧义务。只在已有历史研究入口使用。

[批注 14 原答](../../output/subing-original-owner-review/31c88086219be58043e59651372dc751ed92f0377de3b651c43c77bad79554d6.txt) · [原 B17 实现及案例](subing-original-holding30.md) · [第 84 批原账核查](../../output/subing-original-93/holding/298a0b43c01dd5ed2f646e184c7a055585cc0403fae558759133a13611cff66b.json) · [93 替换后回放一致性](../../output/subing-original-93/holding/c6b1ba1923ae9cf0dfe376ce879d4b3ca59d0f5d88e09064dc83c98de722adde.json)

```bash
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=.:services/quant-api:packages/quant-core:services/market-foundation \
  services/quant-api/.venv/bin/python -B -m scripts.research.subing_original_holding93 --replay
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=.:services/quant-api:packages/quant-core:services/market-foundation \
  services/quant-api/.venv/bin/python -B -m pytest -q -p no:cacheprovider \
  tests/unit/subing_original/test_original_holding93.py tests/unit/subing_original/test_original_management84.py \
  tests/unit/subing_original/test_original_second92.py
```
