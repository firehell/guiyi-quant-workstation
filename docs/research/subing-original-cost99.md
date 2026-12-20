# 第99批 · 焦煤实月逐日执行成本

`cost(index, contract, day)` 通过回测中心的 `read_cost_slice` 读取同实月同交易日的单条成本。路径取 `default_index()`，内容核对受审索引 SHA、压缩成员 SHA、成员内单行 SHA 及上游 provider SHA。读取后验证文件身份未变。持有旧腿时也须明确传旧实月及实际交易日。字段缺失、无当日覆盖或来源不符均抛出 `CostBlocked`，其 `.code` 给出原因。三种开平操作分别把原始费率或每手金额转成 `FeeSchedule`。

`minimum_order`、`maximum_order` 保存 provider 当日通用数量字段。研究路线若使用市价成交，调用者须取另行受审的 `market_minimum_order` 和 `market_maximum_order`。单日累计开仓上限单列在 `daily_opening_cap`。市价条款缺证时这三个值为空，状态由 `market_order_status` 提供。读取成本不产生次日回填、市场报价、成交或结算价。

`require_as_of(at, trading_day=day, phase='trading'|'settlement')` 要求传入权威交易日和带时区的时刻，并核对对应阶段的可知时间。存在变化时还需证明变化生效和当时已知。历史索引中的 `preceding_close_settlement` 是阶段及后继交易日标记。该字段不能替代发布时间或接收时钟。北京时间2026-12-31 15:00之后才开放日界检查中已完成的2026-12-15至31范围，继续按指定日要求同日原件。当前只读三月演练；后续窗口的时间门禁仅用隔离测试时钟验证。

## 三月十二日读回

JM2605在2026-03-16至31实际对照了12个交易日、4,140根第94批冻结分钟。两套档案的执行阶段双边保证金、开仓／平昨／平今费率及 provider 通用批量字段逐日一致。日内保证金只有03-24为16%，其余11日为13%。12日三种费率均为万分之一。两档案的交易条款数值来自同一 RQData 值链，读回一致不构成来源独立佐证。

受审交易所市价规则为每单1至1,000手，单日累计开仓2,000手。第94批的2,000来自 provider 通用字段。它可用于保持原演练的输入身份，作为市价委托上限时会比受审值多1,000手。

| 交易日 | 交易阶段双边保证金 | 结算阶段双边保证金 | 第94批结算价 | 按结算保证金率复算单手双边各自保证金 | 按第94批交易保证金率对同一结算价估算 |
| --- | ---: | ---: | ---: | ---: | ---: |
| 2026-03-23 | 13% | 16% | 1,250.5 | 12,004.80 元 | 9,753.90 元 |
| 2026-03-24 | 16% | 13% | 1,263.5 | 9,855.30 元 | 12,129.60 元 |

每手按60吨复算。两条变化均与下一交易日的双边交易保证金和受审阶段记录相符。03-25恢复到13%。第94批价格档案提供结算价；成本成员只有保证金率。原成员引用的结算核对中间文件在登记位置未找到。本机独立的大商所阶段见证对这12个JM2605合约日无记录。第94批会话前一微秒的成本时钟仍是历史回放代理。此批的12个交易与结算可知时间均留缺证，按阶段输出拒因。

[逐日复算证据](../../output/subing-original-99/cost/2f30fd1bc458f742e2cc8ec21c4f47d5b71908d6ddf8bdcf9ee8f2b9a52ac534.json) · [第94批输入档案](subing-original-execution94.md) · [本机受审DCE条件](../../services/quant-api/app/backtest_center/inputs/dce-jm2605-2023-2026-timeline.json)

```sh
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=.:services/quant-api:packages/quant-core \
  services/quant-api/.venv/bin/python -B -m scripts.research.subing_original_cost99
```
