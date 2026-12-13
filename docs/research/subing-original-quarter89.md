# 苏冰第 89 批 60 分钟多头首减候选

只在第 87 批管理器和离线 Rank59 账本上比较一个假设。已有模拟开仓，30→60 分钟 P9 接管回执与实月身份相符，现主管第一次严格收破紧邻完成线前低、收盘仍严格在 EMA21 上，且旧路径只报告 `ACTIVE_BASIS_PREVIOUS_LOW_UNCONFIRMED` 时，按实际余仓的四分之一向下取整做普通首减。0 手记录已评估首根，不建义务。首破被既有待单、同根反叉或更强保护挡住、收盘刚好等于 EMA21 时，仍由原完成线累计首破，其下一根不能冒充首次。计数借用已有 60m 序列，服从交易所排时，包括完整覆盖规定时段的短尾。T6 的整小时计数仍沿旧路径。比较只使用开历史至 2026-03-31，不把课例答案或第 88 批的事后索引送入账户。

候选只提交已具成立条件的研究义务，跨分钟等待真实模拟成交回执才改变持仓。保持其他周期以及 P6、P7、P9、A20、B19、P11、T6 的作用。后继前低规则保持未证，现有更强退出得以继续覆盖或清掉候选未成交减仓。原账户和正式策略保持既有版本。

## 接入与结果

先调用 `management87.install(run)`，再对同一个空的 `replay84.Replay` 一次调用 `quarter89.install(run)`，随后按原流程 `run.drive()`。由账户调用方将 `POLICY` 写入新研究账户身份。`run.quarter_reviews` 记录适格首破的当时前根、现根、P9 接手回执、实际余量、旧判、应申请数量及实际提交的候选义务。零手的 `order` 为空。弱减仓尚未成交时，账本和持仓状态均保留原手数。后续实际成交按已有 `Fill` 路径结转；一根被更强义务挡住的收破仍留在原 60m 序列。

| 两档实跑 | 一跳 | 两跳 |
| --- | ---: | ---: |
| 当时前态相符的首破 | 9 | 6 |
| 0 手，只记录 | 6 | 4 |
| 一手，实际模拟成交 | 3 | 2 |
| 同轮已有退出数量变化净额 | +7649.235 | +3509.649 |
| 新增 P7 传导轮 | −1325.832 | 0 |
| 整账户相对第 87 批日结净额变化 | +6323.403 | +3509.649 |

一跳的三次候选减仓分别是 JM2309 2023-05-18 10:01 的 1427、JM2409 2024-07-02 22:01 的 1604、JM2501 2024-10-08 10:31 的 1526。两跳只成交前两笔，价格依次为 1426.5、1603.5。9／6 个首破从同一开仓、订单、主管交接和逐根持仓轨迹开始，三臂同轮前缀一致。此前缀限于该轮，连续账户后续的 P7 变化另做归因。一跳 JM2309 2023-05-24 11:00 的空头信号在第 87 批受连亏暂停，一跳候选改为准入，新增完整轮净亏 1325.832 元。两档期末均仍余 3 手。

JM2501 一跳的 10 月 8 日 10:15 是第一处 60m 首破，成交严格在休市后的 10:31。原本 10 月 8 日 21:01 的 A20 减一如期发生。10 月 9 日 21:01 的 B19 实际平仓由 3 手变成 2 手，保持原时间及报价。该轮净额由 28,162.593 增至 32,302.179，增加 4139.586 元。两跳同信号在入场首分钟因滑点价越界拒单，未触及这项管理候选。以上为已见历史上的假设比较，不能从收益推定本人动作或对新窗口的有效性。

[一跳研究账户](../../output/subing-original-89/quarter/accounts/c38ef3629ba43e29bcf65ea69c081d68fbc92a15f7f8acc3d450cf1d8af5b6b0.json) · [两跳研究账户](../../output/subing-original-89/quarter/accounts/4cbec966b0b342a74cbde6a6bb7c2255618ef16a7d9d0f57a4e6764d92010c39.json) · [第 88 批证据边界](subing-original-protection88.md)

```bash
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=.:services/quant-api:packages/quant-core:services/market-foundation \
  services/quant-api/.venv/bin/python -B -m pytest -q -p no:cacheprovider \
  tests/unit/subing_original/test_original_quarter89.py tests/unit/subing_original/test_original_management87.py \
  tests/unit/subing_original/test_original_management84.py tests/unit/subing_original/test_original_protection88.py
```
