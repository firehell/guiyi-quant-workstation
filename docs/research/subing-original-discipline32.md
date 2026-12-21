# 苏冰 Original 第 32 批持仓纪律复核

[联合复算](../../scripts/research/subing_original_discipline32.py)把 B19 的严格收盘均线退出接入既有 P9 管理周期保护和 P7 账户停手，在已开放的 43 日焦煤 JM2605 实月训练归档上重新执行。入场仍用原条件研究规则。时间均为北京时间，回执均来自离线模拟账本。

- **B19 与 P7** 共 8 笔 B19 清仓成交，合计 20 笔成交、8 个完整轮次，时间、数量、价格、费用和现金流与旧条件回放相同。1 月 9 日 11:17 和 1 月 19 日 09:32 的第三笔扣费净亏分别在最后退出成交时暂停品种。1 月 12 日、1 月 26 日均在 14:30 的当前合格条件信号上复查。复查前旧仓、待单已清，交易日已过去，且账户日损未锁。复查命令本身不挂单。分别重建复查前账本，重复复查保持相同的风险投影。 [P7 原答及合同](subing-original-risk22.md) · [B19 原答和首笔](subing-original-holding31.md)
- **交接、B19 与 T6** 1 月 14 日 10:15 空头持仓转交 60 分钟后，10:30–11:30 是首根完整线。收 1204，高于主管 EMA21 1202.582352，余 4 手浮亏 1,320 元。T6 只计第 1 根，由 B19 建立唯一全清义务，13:32 在同实月以 1198.5 成交 4 手。重放账户日志得到相同终态。 [T6 时钟](subing-original-risk29.md)
- **时间全清优先级** 1 月 22 日的给定 30 分钟仓在 14:50 余 3 手浮亏 720 元，P14 在 14:51 以 1127 平完。独立的直接 60 分钟管理路径在 15:00 第六根浮亏 1,080 元，P11 以全清覆盖同根首减，下一交易日 21:01 以 1130.5 平 4 手。日线的 16 段可观察第三日路径中，10 段按当下不盈利全清并结清。 [P11 与 P14 原复算](subing-original-risk28.md) · [固定盘尾时点](subing-original-risk29.md)

这批补齐了新退出义务、第三笔净亏停手、后续复查和交接计时之间的组合证据。给定或条件历史回放均未自然触发账户 5% 浮亏全清，已有隔离故障测试覆盖达到日损后的撤待开、替换待减、零量等待和跨日续平。R5 的早盘开仓与恢复准入范围另看相应区间证据，本批未增加独立样本。 [R5 固定验收口径](subing-original-acceptance.md) · [P7 故障测试及边界](subing-original-risk23.md)

```sh
export PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=.:services/quant-api:packages/quant-core
services/quant-api/.venv/bin/python -B -m scripts.research.subing_original_discipline32
services/quant-api/.venv/bin/python -B -m pytest -q -p no:cacheprovider \
  tests/unit/subing_original/test_discipline32.py tests/unit/subing_original/test_original_risk23.py
```
