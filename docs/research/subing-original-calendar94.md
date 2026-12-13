# 苏冰 Original 第 94 批焦煤交易日与主力边界

`rank1(market, first, last)` 接受日期闭区间，成功才返回按交易日升序排列的 `dict[date, str]`。`market` 使用现有只读事务中的 `MarketDataService`。调用只读指定区间的 `calendar_day_facts`、`main_contracts`、按日产品 Session 和需要的前一交易日。日历包含休市日，开闭市均须有权威记录。`main_contracts` 已限定 Catalog 的 rank=1，模块再检查日期、产品、物理合约代码和每个开市日恰有一个所有者。

`ownership()` 同时给出北京时间排程投影到 UTC 的实际 Session，使用日级 RQData 会话原件与 MDS 投影对照，验证夜盘确实锚定前一交易日。`roll_boundaries()` 报告相邻已核交易日的主力变化，以及新交易日首个 Session 开始和第一根合法分钟端点。分钟仍沿现有 `(start, end]` 合同。换月日期属于新交易日，即使该首段落在上一交易日的自然日晚间。旧仓和挂单继续交由账户与执行层处理。以上接口只接受下表两个允许窗口的闭区间或子区间。

## 只读读回

| 固定窗口 | 交易日历 | 主力与 Session | 结论 |
| --- | --- | --- | --- |
| 2026-03-16–03-31 已开历史 | 16 个自然日期，12 个交易日 | 12 个交易日均为 JM2605，48 个 Session 齐全 | 通过，本窗无换月。3 月 16 日交易日的首段为 3 月 13 日 21:00–23:00。 |
| 2026-12-15–12-31 预登记未来窗口 | 仅有 12 月 15–20 日的 6 条记录，已证 15–18 日开市。21–31 日缺日历 | 15–18 日无 rank1。仅 15 日已有 4 个 Session，16–18 日缺 Session。 | 阻断。12 月 14 日 21:00 已确定是 12 月 15 日的会话起点，但无法据此确定新交易日实月。 |

后一个窗口分列 `TRADING_CALENDAR_MISSING`、`MAIN_CONTRACT_MAP_MISSING` 和 `TRADING_SESSION_MISSING`。对日历缺失的 21–31 日，开闭市及其应有 rank1 仍未知。调用抛出 `Calendar94Error`，`.gaps` 给出全部失败代码与日期，不返回部分映射。命令行诊断打印两个窗口，任一阻断时退出 2。

此证据是已经完成的 Catalog 元数据读回。MDS 当前主力行没有历史首次发布时间，闭区间读回只证明当前 Catalog 给出的交易日划分和合约所有者。未来窗口无需读取行情即可识别上述缺口，本次没有查询或下载未来行情、写入正式库或读取隔离窗口。

```python
from datetime import date
from scripts.research.subing_adaptive_universe47 import local_market
from scripts.research.subing_original_calendar94 import rank1

with local_market() as market:
    owners = rank1(market, date(2026, 3, 16), date(2026, 3, 31))
```

```bash
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=.:services/quant-api:packages/quant-core:services/market-foundation \
  services/quant-api/.venv/bin/python -B -m pytest -q -p no:cacheprovider \
  tests/unit/subing_original/test_original_calendar94.py
```
