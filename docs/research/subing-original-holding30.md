# 苏冰 Original 第 30 批持仓复算

[批注 14 原答](../../output/subing-original-owner-review/31c88086219be58043e59651372dc751ed92f0377de3b651c43c77bad79554d6.txt)确认 B17、B18 都属于策略背离、各减 1 手，并补充多仓出现死叉就可以减 1。B20 确认 B16 后紧接着第三次收破前低时全平余 2。[离线规则](../../packages/quant-core/guiyi_quant/subing_original_holding30.py)只接收当前主管周期完成线的快慢线死叉作为减仓信号，对交点的零轴位置与背离标注独立处理。当前已有退出义务，继续按原优先级执行。最后 1 手保留已确认的管理均线保护；管理均线缺失时仍待核强退出。

[实月复算](../../scripts/research/subing_original_holding30.py)使用已开放焦煤 JM2605 训练行情。均为给定多仓，表内为北京时间，手续费和滑点沿用实月撮合规则。

| 案例 | 完成线和模拟回执 |
| --- | --- |
| B17 | 1 月 8 日 10:15 的 15m 死叉，交点 +24.070，收 1223.5，高于主管 EMA21 1197.860049 和紧邻前低 1221.5。休市后首个可成交分钟 10:31，以 1222.5 减 1 手、费用 7.335，余 3 手。 |
| B18 | 1 月 7 日 11:00 的 15m 死叉，交点 +12.824，收 1138，高于主管 EMA21 1124.120733 和紧邻前低 1132.5。11:01 以 1138 减 1 手、费用 6.828，余 3 手。 |
| B16 → B20 | 12 月 22 日 21:31 开 4 手，21:46 首次破前低减 1 手。22:00 守住，22:15 第二次破前低，22:16 减 1 手。22:30 紧接着第三破，收 1123 低于前低 1126，仍高于 EMA21 1117.168797。22:31 以 1124 平余 2 手、费用 13.488，仓位归零。 |
| B15 | 1 月 23 日，第一次破前低已成交，隔三根后 10:45 再破，10:46 以 1138 清余 3 手，沿用原口径。 |

B17、B18 的人工背离标签仅在回放结束后绑定到各自的原图、交点和复算出的既有退出义务。B16 与 B20 分别在退出待办断点恢复，模拟成交、后续持仓和终态账本一致。第三破若先于 B16 减仓成交，保留已有委托；晚到回报不会把第四破补判为第三破。定向复核覆盖零轴下、零轴上和零轴处死叉，同根区间破位或已确认 EMA21 全清优先，以及最后一手保护。

H2 固定表要求的独立背离核对、原区间破位与管理均线优先级已有回放和定向证据。4 月 14 日贴近 EMA21 的历史分歧仍保留，B19 尚缺可复算的贴线判据。未改变任何封存模型判断或独立样本分数。

```sh
export PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=.:services/quant-api:packages/quant-core
services/quant-api/.venv/bin/python -B -m scripts.research.subing_original_holding30
services/quant-api/.venv/bin/python -B -m pytest -q -p no:cacheprovider \
  tests/unit/subing_original/test_holding30.py tests/unit/subing_original/test_holding29.py
```
