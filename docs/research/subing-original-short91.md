# 苏冰第 91 批空头新主管首破手数对照

第 89 批管理处理作参照。在同一本仓前态比较两种未有 Original 动作确认的假设。固定焦煤实月空头初始四手、实余三手，且唯一平仓成交为旧主管按原 S1 首次收破前高减一，成交严格先于当前实有的 P9 交接。新主管为 30m 或 60m，消费当期第一条严格收破紧邻前高的已完成线，且没有严格上破主管 EMA21、反向金叉、在途委托、同根已成立的其他保护、独立结构待证或时间保护。以当前旧判只有 S1 首减背景或手数未确认作为触发。

`zero` 把该根按 P3 条件式记零手，无委托。`one` 申报减一，依既有执行及实际模拟回执改变余仓。两臂都保留第一处前高已触发，并且只消解当前根已由本假设回答的等待。任何候选回执均不计作本主管的原 S1 首减回执，不能让后续 S3/S5 越过已经确认的前置动作。其他持仓、风险、时间和换月按原逻辑运行。仅作已开放训练历史的独立研究，截止 2026-03-31。

## 接口与验证

`install(run, arm)` 在 `management87.install(run)`、`quarter89.install(run)` 后以及第一条市场输入前安装。调用者在空账构造时为 `run.policy` 绑定 `POLICY` 与 `arm`，此入口不再重建账号。`run.short_reviews` 记录原本的待证原因、前根、当根、P9 接手回执、旧主管 S1 的完整减仓回执、应下单手数和实际提交的候选义务。`zero` 的 `order` 为空。`one` 只提交一条待成交义务，候选触发时实余仍为三手。

两臂只消解当前首破的 S1 待证，使用相同的已见前高计数和保护优先级。从实月上市起累计的去重 ID 在每次实际开仓前取前缀，`v2` 用该前缀与现有去重 ID 的差证明当前仓恰有两条成交。这样可以核实唯一的旧主管减仓，也能防止此前其他轮的成交被当成当前仓的减仓。未成交的 `one` 保留真实余仓和挂单。实际成交后按原回执扣减一手，后续原版规则只能按当时余仓，以及确实属于当前主管和原义务的回执判断。

测试覆盖 30m、60m 两种主管、跨轮保留的去重 ID、首破回放恢复、零手与实减、后继相邻二破没有原 S1 回执、额外成交和缺 P9、A20 金叉、严格 B19 与同钟 T6。两臂自然恢复原规则后，后来能否发出 A20 等义务仍取决于当根前态和实际挂单，不能把这一变化一概归给减一手本身。

```bash
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=.:services/quant-api:packages/quant-core:services/market-foundation \
  services/quant-api/.venv/bin/python -B -m pytest -q -p no:cacheprovider \
  tests/unit/subing_original/test_original_short91.py tests/unit/subing_original/test_original_quarter89.py \
  tests/unit/subing_original/test_original_management87.py tests/unit/subing_original/test_original_management84.py
```

## 封存账户读回

| 固定成本 | `zero` 首破只记零 | `one` 后续模拟减一成交 | `one` 相对 `zero` 日结净额 | 改善／变差的同前态轮数 |
| --- | ---: | ---: | ---: | ---: |
| 一跳 | 8 | 8 | −6090.609 元 | 4／4 |
| 两跳 | 9 | 9 | −5880.588 元 | 4／5 |

两档 8／9 个目标均匹配到第 89 批的同轮前缀，两臂没有额外触发。逐根检查每个 `zero` 时点无退出委托，每个 `one` 的一手减仓均严格在决策确认之后成交。原 P9 回执和旧主管 S1 一手的订单身份均吻合，两个候选都没有针对同一新主管写入 S3／S5 的后继动作。账户净额之差完全由同前态轮次解释。

`zero` 两档分别比第 89 批少 3990.399 元，差额来自候选认定首根已处理后，两处后续原 A20 得以评估。2023-04-26 JM2309 当天 09:30 首破只记零，**当天 10:31** 按独立 A20 成交减一，5 月 5 日终态 B19 少平一手，整轮相对基准为 −6780.678 元。JM2405 2023-12-29 11:30 首破只记零，随后 2024-01-02 10:01 按 A20 减一，10:31 B19 少平一手，整轮差额 +2790.279 元。时点均以北京时间表达。这两项变化反映已解待证状态对原规则的影响。`one` 与 `zero` 在同一假设根的差只来自多出的一手义务和后续真实状态。

两档 `one` 相对 `zero` 的最大单轮差均为 JM2309 的 −7140.714 元。扣除此轮，其他对照合计反而为 +1050.105／+1260.126 元。历史结果对个别轮的依赖仍然存在。本人对这个首破究竟是否应减仓的规则仍待确认。

[一跳只记零](../../output/subing-original-91/replay/accounts/c9af83d8d6925986453c748738925809ca0fd33fc1365366fff70e4e3bf0b7c2.json) · [一跳减一](../../output/subing-original-91/replay/accounts/eddd8aa3c865c099dee64ba1c1ea38df9762add5299909a05953f46e2eda4b3c.json) · [两跳只记零](../../output/subing-original-91/replay/accounts/314068cad6a07a9ee49465541a8b43c987abc844aecaa0250138b17cce8e4a9e.json) · [两跳减一](../../output/subing-original-91/replay/accounts/91804ed99e7f5021fb875265be45872ef2adaca9b06c3244af557bbe25423aeb.json) · [第 90 批前态审计](subing-original-short90.md)
