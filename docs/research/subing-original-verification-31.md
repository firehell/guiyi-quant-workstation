# 苏冰 Original 第 31 批复核

[批注 15 原答](../../output/subing-original-owner-review/3afe89314cce84074018950d0404d2ae8da95a4d52a1e44bf8e93e4c31a27612.txt) · [11:00 持仓原答](../../output/subing-original-owner-review/3595557a7c0ae351bdf589ac490eb6f760fcaedcec5ec32c9c111a6d01673257.txt) · [固定验收表](subing-original-acceptance.md) · [上批记录](subing-original-verification-30.md)

常规规则批注到 15 结束。本批只处理已开放的历史研究材料和独立图 02 的一个新端点。未使用 2027Q1，未变更现役策略、运行进程和账户。

## 已落实与验证

- [A 组](subing-original-entry31.md)核对 69 个开仓案例。5 分钟开空看同实月严格在先的 15 分钟 EMA21，两例均被拦住。其中一例收盘在 SMA21 下、EMA21 上，能区分两条均线。A33 和 A34 均登记为近例。1,323 个历史交叉用于无标签的前缀实验，单用双距离外四分位会把两图都判远，未纳入原版决策。
- [B 组](subing-original-holding31.md)落实严格收盘均线保护。4 月 14 日给定开仓场景下，10:15 收 1063，低于主管 EMA21 的 1063.084762。休市后 10:31 模拟以 1062.5 清余 3 手，从待成交处重启仍一致。保留原来先减 1 再清 2 的个案。
- [C 组](subing-original-risk31.md)复算 43 日、135 个多周期交叉和旧账本的停手、恢复检查。开盘首 15 分钟定区间，以之后首根严格收出区间的 15 分钟完成线认定越界。P18 的 11 根开多、16 根等待是给定其他条件合格的两张图原判。时长单调外推只作诊断，保留中间和未覆盖范围。整日留出时两题均缺少另一例支持。

## 联合观察

[联合入口](../../scripts/research/subing_original_combined31.py)在同一段 JM2605 实月数据的 981 根 15 分钟完成线中核对了 35 次金叉和 36 次死叉。每次只在本周期确认后读取信号，30、60 分钟背景严格在先。每根分别用全历史输入和移除当日及以后数据的输入计算历史距离，结果一致。两列均按本次 P17 复算，分别隔离 P18 人工标签与使用其他交易日校准。两列在这一段的动作计数相同。

| 研究判断 | 加区间限制前 | 加区间限制后 |
| --- | ---: | ---: |
| 开多 | 5 | 3 |
| 开空 | 4 | 4 |
| 拒开 | 45 | 45 |
| 近零或方向等条件缺证 | 17 | 17 |
| 区间条件等待 | 0 | 2 |

12 月 19 日 21:15 刚完成定区间，尚未看到后续完成线。12 月 22 日 11:30 为 P18 图二，移除本交易日标签后没有足够依据放行。两处均等待，后者不能算独立复现本人判据。此表使用未获验证的距离假设，不产生交易意图或模拟成交。

## 验收与独立盲验

保持 **34/40**。D3 的无标签距离假设有 9 项同判、7 项分歧、9 项弃权。结合人工近远例和历史中位数的另一项事后对照为 16 项同判、9 项弃权。R5 已落实明确的禁止条件和恢复复核，但区间内何时算无力以及重新放行仍缺足够证据。两项都保留部分覆盖。D7、D8、H8 需新窗人工独立对照，R8 待冻结。未按代码量、测试数量或答后拟合增加得分。

4 月 15 日原模型观察、人工开多的分歧不变。按人工开仓给定 4 手，10:15、10:45、11:00 均继续持有，三根条件判断一致。自主模型三次无仓。11:00 答复核验后只封存并展示[11:15 持仓图](../../output/subing-original-independent-07/continuation/management/73dcf3943055e047b4ec9a36e6ee4e3dde0065ede0a9121b02cd9a54c296ed24/public/0004.html)。后续仍按既有逐根协议。

从仓库根目录使用已封存的本机输入和绘图依赖复核，不请求下一根行情。

```sh
export PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=.:services/quant-api:packages/quant-core
services/quant-api/.venv/bin/python -B -c "import site; site.addsitedir('/opt/anaconda3/lib/python3.13/site-packages'); from scripts.research.subing_original_combined31 import replay; print(replay())"
```
