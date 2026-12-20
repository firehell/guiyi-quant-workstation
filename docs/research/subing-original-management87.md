# 苏冰第 87 批空头交接候选

## 固定口径

第 86 批显示旧研究的上级 `DIF < DEA` 可独立挡住已有毛浮盈且价格处于下行均线下方的空仓。此次只在原有 S2 六根条件成立的空头 15→30 和 30→60 交接，放开这个上级 DIF 方向条件。仍要求严格在先的实月上级完成线、收盘在下行 EMA21 下方、余仓正毛浮盈、原主管规则、无更强退出或未成交退出、首根后续完整上级线及 P9 实际账本回执。下行 EMA21 继续严格比较。回执分配新研究身份，原始上级 DIF 和 DEA 原值一起保留以供核对。

只在 84 回放的独立账户里安装，沿用固定输入、手续费、信号与其他管理条件。已经答过的图只作 86 批依据，在 87 路径上不驱动决策。只用已开放的焦煤实月历史至 2026-03-31。

## 结果

第 86 批同前态的 8／4 个 DIF 单门分歧，87 两档全部获得研究交接回执。连续重放另各增加一次，实际为 **9／5 次**。新增的是同一轮 JM2509 在首次改用 30m 后到达的第二次交接。两档共享以下时钟，均为北京时间。

| 时间 | 第 84 批原账户 | 第 87 批候选账户 |
| --- | --- | --- |
| 2025-05-12 22:16 | 开空 4 手 | 同样开空 4 手 |
| 05-13 09:45 | 15m 的 S2 被上级 DIF 否决 | 通过 P9 从 15m 交给 30m，首根 30m 完整线在 10:15 |
| 05-13 白天 | 10:15 的 15m 收破前高，10:33 成交减 1。后续 15m 二破未确认 | 11:00 的 30m 收破前高，11:01 成交减 1。余 3 手随后连续六根 30m 无更强义务 |
| 05-13 22:00 | 仍由 15m 管理，前高二破义务未决 | 30m 的第六根完成，P9 接手 60m，首根 60m 完整线在 23:00 |
| 清仓 | 当晚 22:16 清 3 手 | 次日 09:01 清 3 手，两档本轮均比各自原账户多亏 810.081 元 |

第二次交接在原路径上没有相同前态。候选在 22:00 的前一根可用 60m 为 15:00，收 870.5，EMA21 879.253827 低于前值 880.129210。DIF −7.649530 高于 DEA −8.335855，剩余毛浮盈分别为 +1080／+990 元。22:00 同刻完成的上级线未参与决定。第二次交接由首次换主管后的 S1 实际减仓和重新累计六根产生，属于同轮路径传导。

`install(run)` 在 Rank59 的 `replay84.Replay` 子类构造完成且账本为空时调用。它注册候选身份并重建空账，沿用原管理和 P9 收据。`run.dif_overrides` 仅含通过账本校验的新增接手，记录上级原始价格、EMA、DIF、DEA、临近的前一根上级线、主管时钟和 P9 证据。已有正向上级判断继续记原回执。毛浮盈为零、缺严格上级、均线平走或已有退出均不派生新的候选回执。

[一跳账户原件](../../output/subing-original-87/integrated/accounts/245eedabd5066fe2d42e918b71a4c2bf470e646d8e7ce8e2fe79d22259032fce.json) · [两跳账户原件](../../output/subing-original-87/integrated/accounts/ad572cf2588c0b443705b95eeecbb5752ec6ce95bc4dbfa72b20c0115c221291.json) · [第 86 批同前态核查](subing-original-basis86.md)

```bash
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=.:services/quant-api:packages/quant-core:services/market-foundation \
  services/quant-api/.venv/bin/python -B -m pytest -q -p no:cacheprovider \
  tests/unit/subing_original/test_original_management87.py \
  tests/unit/subing_original/test_original_management84.py tests/unit/subing_original/test_original_basis86.py
```
