# 苏冰 Original 第 33 批多手训练回放

[回放入口](../../scripts/research/subing_original_replay33.py)在同一 43 个交易日、14,715 根已开放实月分钟上接收各版本已经给定的 JM2605 实量判断。已对齐范围内 71 个 15 分钟交叉，其中 35 个金叉。只有这些完成金叉上的 `OPEN_LONG` 会提交多头开仓申请。缺少给定判断的时点不下单，其他动作保留在输入和结果里。错周期、错时间以及把死叉当作多头入场的输入被拒绝。

每组使用独立的百万初始权益模拟账本，按 P6 从实月最低委托量求多手，沿用 P7 日损、整笔连亏与恢复检查。退出执行采用现有主管 EMA21 的 B19、P9 保护及前低、反叉和交接规则。完成线之后才允许尝试撮合，费用、滑点、平今平昨及报价证据沿用同一历史账本口径。P11、P14、T6 的专门时间纪律另有独立案例回放。每组保留输入动作哈希、市场摘要、订单终态、逐笔回执、已平轮次、期末权益及逐分钟权益最大回撤。档案结束时仍持仓的仓位和未成交义务按实际状态列示。

新账本扩大开启许可后复现了一个接管边界。1 月 7 日 14:45 转交 30 分钟管理，15:00 的线包含接管前行情。它只用于核实 21:30 首根完整主管线的物理前根，未计为接管后的主管收盘。用所有金叉作给定许可的压力复算验证了此边界及 P7 拦截。该压力输入用于回放校验。

2 月 3 日 21:15 单一给定案例复现次分钟开 4、21:46 减 1、次日 09:16 清 3，模拟净额 −3,176.496 元，与同撮合口径的既有回执一致。回放逐项核对现金，并由命令日志重建各次账户。对照用于观察已开放训练窗里不同入场判断对同一账户规则的影响。

调用时提供已完成信号端点及既定动作，由调用方留存策略版本及动作产生时使用的市场前缀。

```python
from datetime import datetime

from scripts.research.subing_original_replay33 import run

report = run(
    {datetime.fromisoformat("2026-02-03T21:15:00+08:00"): "OPEN_LONG"},
    run_label="given-example",
)
```

```sh
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=.:services/quant-api:packages/quant-core \
  services/quant-api/.venv/bin/python -B -m pytest -q -p no:cacheprovider \
  tests/unit/subing_original/test_replay33.py
```
