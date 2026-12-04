# quant-core — 量化核心库

归一量化的共享纯计算库，承载通用指标、Newow 策略与研究计算、苏冰历史参考投影。
当前产品范围见 [PROJECT_SOURCE.md](../../PROJECT_SOURCE.md)，版本与验收见
[STATUS.md](../../STATUS.md)；本页不另存完成状态。

## 模块

| 路径 | 职责 | 合同 |
|---|---|---|
| `guiyi_quant/indicators/` | EMA、MACD、ATR、Range、HTDY original、SuBing 公式，以及 Registry/formal policy | [Indicator Kernel](../../docs/INDICATOR_KERNEL.md) |
| `guiyi_quant/newow/` | 趋势、震荡、主升浪、共享解释与 Hint、参考交易/统计、页面比较器，以及因果研究和 Walk-forward 计算 | [Newow 产品与参考交易](../../openspec/specs/newow-product-reference-trading/spec.md) |
| `guiyi_quant/subing_reference.py` | 同物理合约内的苏冰历史参考信号、双向反手和独立窗口统计 | [稳定产品面](../../PROJECT_SOURCE.md#htdy苏冰与站内消息) |

## 边界

- 输入由应用层通过统一行情入口取得；本库不直接连接 RQData、数据库、Redis 或读取凭据。
- 指标算法与 formal policy 以 Python Kernel 为权威；Web 通用指标镜像不能拥有正式策略或通知权威。
- Newow 页面参考、因果研究与苏冰历史参考分别保留身份和口径；参考收益不是账户收益，
  研究计算存在不表示已经通过 OOS、Walk-forward 或候选晋升 Gate。
- `ReferenceTrade` 不创建 Order、Fill、Position、Ledger 或 AlertEvent。交易数值使用 `Decimal`。
- 旧 `strategies/` 与账户/执行域已退役，不提供 Broker、Gateway 或自动下单入口；历史从 Git 追溯。

验证命令统一见 [TESTING.md](../../TESTING.md)。

## 独立构建

`guiyi_quant.compute.REGISTRY` 是通用指标、趋势特征与公共形态入口。`BarSeries` 绑定物理合约、计算段、源修订、逐 Bar 质量以及完成和可用时间。归一后的分析输出可使用 float64，权限及成交事实仍由所属领域的版本合同管理。专属计算继续接收各自的类型化输入。

在独立目录构建 wheel 与 sdist，并安装验证制品。

```sh
python packages/quant-core/release.py build --output /absolute/new/private-directory
python -m guiyi_quant.compute.manifest
```

应用开发从 Monorepo 的本地依赖读取。隔离验证消费方先从其锁安装其他依赖，再用下面的命令安装精确 wheel。版本、制品 SHA-256 及 schema 必须同时匹配。

```sh
python packages/quant-core/release.py install --record /absolute/build/release.json \
  --consumer-lock services/quant-api/quant-core-release.toml --python /absolute/environment/bin/python
```

### Classic Patterns

`guiyi_quant.compute.PatternEngine.replay(series, as_of=...)` returns point-aligned frames and immutable structure events for one physical owner segment. Use `PatternEngine(series.identity).advance(completed_bar)` for incremental consumption and replay the same verified prefix after a restart. Research and causal backtest callers can request `FeatureRequest("classic_patterns")` from `REGISTRY` for per-type active, confirmation, breakout and retest counts. Consumers making a decision at a timestamp must use events whose `available_at` is strictly earlier.

The default swing requires six Bars on each side. Price comparisons use the last 15 available candle ranges and a 15-Bar simple true-range average. Geometry is searched over up to 120 Bars. Structures age out after 60 Bars without a geometry update, and a breakout can be retested on the next ten Bars. The chart uses the existing month anchor and prior prefix. Historical chart replay uses the completed endpoint as the availability convention. The completed live chart uses the time at which the API first verified the tail in its current process.

The inherited scalar predicates come from [pt-lib at 0e6b590](https://github.com/tan-yang/pt-lib/tree/0e6b590240ab1dee2ce8627b27cfaca67942c3ad). The bundled license and change notice accompany the extracted code. The adapter supplies confirmed pivots and handles breakout state itself. Double tops and bottoms retain the upstream falling-volume test. The upstream triangle classifier evaluates the high/low sequences, and the channel predicate uses the upstream 30% slope-difference limit. The rectangle combines two confirmed touches on each side within the local range tolerance.
