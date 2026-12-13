# 第 38 批苏冰 Original 多头持仓时钟复核

**第 36、37 批连续账户的多头入口缺少 P14 和持仓时间全清检查。** 旧多头已接入 P9 的主管周期收盘保护、B19 均线退出和既有交接。两窗六组原账本有 89 次多头 P9 主管收盘核对，主管实际为 15 或 30 分钟，均未触及 P9 初始保护价。旧实现的多头已可从 30 分钟交接至 60 分钟，但两窗未自然发生；未找到从 60 分钟接手日线的原版判据。日线三天规则只沿用已有给定日线仓的证据。 [P9 和 P8 原件](subing-original-risk27.md) · [P11 余仓口径](subing-original-risk28.md) · [P14/T6 原答和时点](subing-original-risk29.md)

逐笔重建旧账本的 14:50 多头仓量。第 36 批一倍候选和双上级候选在 1 月 26 日各持有 15 分钟多仓 4 手，毛浮盈均为 120 元。第 37 批半倍参照和一倍候选在 3 月 3 日各持有 15 分钟多仓 3 手，毛浮盈均为 1,890 元。每个窗口的其余组在该时点无多仓。实际观察到的多头盘尾仓均没有触发条件，旧回放的技术遗漏没有改变这些具体结果。 [第 36 批账本](../../output/subing-original-evidence-36/joint/8dd32be7cf35ed6e29f475e93051e4be8818069574e680fbd88136ce27f2dfdd.json) · [第 37 批账本](../../output/subing-original-evidence-37/joint/487364df028daa71fb71dc658d2aaca4f7db5e6989a6db4fa1bf1df5ed33d5ea.json)

## 新研究适配器

`TimedLongReplay` 保留原开仓和持仓路径。15/30 分钟当前主管仓的 14:50 毛浮亏可建立全清；同一时点已有全清时保留原义务，已有减仓时由全清替换。P11 对给定 60 分钟仓按第六个主管完成端点及其后检查，对给定日线仓按第三个已完成交易日余仓毛浮盈亏检查。已有 30→60 交接用 T6，只计完全属于新主管的完整小时，会话结束短线和跨接手时点的小时均跳过。计数来自可重放的 P9 已确认管理收盘记录。适配器不增加日线开仓、60→日线交接或原版计分。 [适配器](../../scripts/research/subing_original_timing38.py)

| 给定仓验证 | 实月结果 |
| --- | --- |
| JM2605 1 月 23 日，14:45 给定 15 分钟多头 | 14:46 开 4 手。14:50 余 4 手毛浮亏 120 元，唯一全清义务在 14:51 以 1155.5 成交。旧适配器 14:51 仍持 4 手。另核 1 月 22 日同样给定起点的余仓持平，14:50 不清。 |
| 1 月 22 日给定 60 分钟空头，复用已有管理帧 | 第五个完成端点毛浮亏 120 元，继续按原体系管理。15:00 第六根毛浮亏 1,080 元，全清取代同根首减，21:01 以 1130.5 平昨 4 手。 |
| 12 月 9 日给定接手 60 分钟空头 | 首个完整小时于 22:00 完成。第六根于 12 月 10 日 22:00 完成，毛浮盈 1,560 元，未时间全清。1 月 14 日另一仓接手后的首根亏损 1,320 元，由已成立的 B19 完成退出。 |
| 给定日线仓 | 沿用独立日线回归，16 段能核第三日，10 段全清并获模拟成交。连续账户未产生此路径。 |

以上时间为北京时间。给定起点用于验证风险规则和模拟成交，未进入自主信号统计。 [逐笔探针与封存盘口对照](../../output/subing-original-evidence-38/timing/839b7e89e39f343b7d849c5d699f1afc6787f690e9fac3b19b86a553a491eb12.json)

```sh
export PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=.:services/quant-api:packages/quant-core
services/quant-api/.venv/bin/python -B -m scripts.research.subing_original_timing38
services/quant-api/.venv/bin/python -B -m pytest -q -p no:cacheprovider \
  tests/unit/subing_original/test_original_timing38.py tests/unit/subing_original/test_discipline32.py \
  tests/unit/subing_original/test_original_risk29.py
```
