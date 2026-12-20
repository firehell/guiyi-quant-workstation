# 苏冰 Original 第 30 批复核

[集中填写批注 15](../../output/subing-original-evidence-30/public/review-15.html) · [固定验收表](subing-original-acceptance.md) · [第 29 批](subing-original-verification-29.md)

批注 14 收到 [7 条历史校准](../../output/subing-original-owner-review/31c88086219be58043e59651372dc751ed92f0377de3b651c43c77bad79554d6.txt)及[单独的 10:45 持仓回答](../../output/subing-original-owner-review/4c9d2ba82614389610e90a1ec883a1b4e7882ca343d511d348e5f13d30337794.txt)。P17、P18、A32、B19 留空。本轮只复核离线 Original，未改动运行策略和账户，未使用 2027Q1。

## 独立图 02

4 月 15 日 JM2605 10:00，人工开多，封存模型观察，开仓分歧保持原样。以人工开仓为条件，10:01 模拟成交 4 手，10:15 和 10:45 均为持有，两次与给定仓位下的模型判断一致。自主模型两根均无仓，不能增加自主命中数。收到 10:45 回答后只封存下一根 11:00，核对封存摘要后才出图。尚未展示后续行情。

## 历史案例

- [A 组开仓](subing-original-entry30.md)复算 62 个案例，按历史当时可知、当前规则只参考较早交易日、答后跨日复看三种口径分列。A28 支持旧图 ZERO-A、ZERO-B 判断近零并开多。A30 支持 1 月 19 日 10:15 的负侧死叉开空，1 月 15 日 11:00 仍待证。A31 的正侧标签不用于负侧。A29 后的 24 个正侧金叉里，无一在点数与相对距离上都超过 A29。较早的 JM2501 只能在事后复看时借 A29 判远。没有把这次人工答复用于同图评分。
- [B 组持仓](subing-original-holding30.md)以主管周期完成线死叉触发减 1 手，保留最后一手的均线保护和既有更强退出义务。B17、B18 各减 1 手，均余 3 手，背离标记不额外减仓。B16 到 B20 同仓同周期，第二次减仓已成交，紧接着第三破前低，22:31 模拟以 1124 平余 2 手。两个待成交断点重启后账本均一致。其他间隔不直接套用该例。
- [C 组风控](subing-original-risk30.md)核对 43 日的首次收盘越界。与 1 分钟相比，15、30、60 分钟分别有 39、41、42 日的时点或是否越界发生变化。P14 的 86 条给定路径仍有 1 条按 14:50 浮亏全清。T6 的 88 个起点中 10 次交接，6 段持到第六根，均未触发亏损全清。1 月 14 日交接后首根完整 60 分钟线浮亏 1320 元，退出原因是均线保护。

## 进度及下一次批注

沿用固定 40 项，研发侧复核从 33 项恢复到 **34 项，85%**。规则 6、因子 8、决策 5、持仓 7、执行 8。H2 的主管死叉、区间破位、均线保护与同根优先级有回放及回归支持。贴线边界仍待确认，保留 4 月 14 日原判差异。计分衡量复刻覆盖度，独立一致率和盈利能力另行评价。

还差 2 项到 36 项的最低目标。未通过的 6 项为 R5 开盘纪律、D3 近远与缩量的跨图复算、D7 独立不开仓对照、D8 跨品种周期与方向的独立对照、H8 双方均开仓的完整逐根对照、R8 原版基准冻结。达到最低目标也需单独判定冻结条件。

[批注 15](../../output/subing-original-evidence-30/public/review-15.html)集中收回 11:00 持仓及六项校准。P17、P18 对照真实收盘时点和区间内的两个金叉。B19 复用已答贴线原图，A32 对照两种上级均线。A33、A34 分属不同交易日，用近似交点和不同价格尺度补足正侧判断。均未预填，不要求给通用阈值。

## 离线复核

在原工作站使用已封存输入与原绘图依赖运行[联合入口](../../scripts/research/subing_original_combined30.py)，未开放问答不需连接行情服务。

```sh
export PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=.:services/quant-api:packages/quant-core
services/quant-api/.venv/bin/python -B -c "import site; site.addsitedir('/opt/anaconda3/lib/python3.13/site-packages'); from scripts.research.subing_original_combined30 import replay; print(replay())"
```
