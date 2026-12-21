# 第 39 批苏冰 Original 独立对照

按[固定验收表](subing-original-acceptance.md)的独立人工题窗口径，本批从 [34 项](subing-original-verification-38.md)增加 D7、D8 两项，合计 **36/40**。规则 6/8，因子 8/8，决策 7/8，持仓 7/8，执行 8/8。此处计量完成了哪些验收工作，实际动作分歧仍大。

## 计分依据与限制

- **D7** 要求新窗有开与不开的独立人工判断，并逐题记录结果。按第 35 批事先排除过往题目和展示上下文、彼此不重叠的六个新题窗计算。本人实量开空 2、观察 2、放弃 2。六题均有先封存后展示的模型判断和独立答复，实量 2 一致、4 分歧、0 弃权、0 缺证。详见[逐题比较](subing-original-short39.md)及[预登记](subing-original-short35-protocol.md)。
- **D8** 要求跨周期、品种及空头自主判断并独立对照。JM2305 的 30、60 分钟及 SA2305 的 30 分钟各两张，均有实月输入及方向否决。模型六次全部拒开，未复现两次实际开空。几何六次均弃权，等量动作另列。模型没有正确开空的独立正例。
- 两项使用同一组六题，分别核对动作类型和市场范围，不把样本数翻倍。**新窗按新抽取的独立人工题窗解释**。行情来自已开放的 2023 年首折，不能视为新样本外行情。若单独要求[四月焦煤 15 分钟题组](subing-original-independent-window.md)自身同时出现开与不开，该组两次均为本人开多、模型观察，仍缺独立不开仓，按这一较窄范围只到 35/40。保留两种范围的结果。
- 未通过项为 D3 跨图近零和量能边界、R5 开盘及恢复纪律、H8 双方自主入场到退出的完整盲验、R8 原版基准冻结。当前不调整策略，候选规则、开发回测和 2027 年一季度样本外窗口均保留原状。

## 4 月 15 日持仓 07

[原答第一行](../../output/subing-original-owner-review/24f1b6bb3cf19db735322514e1da89ef12a572a663b1905c895b745baec53e05.txt)单独对应[交接后的首根完整 30 分钟线](../../output/subing-original-independent-07/continuation/management/73dcf3943055e047b4ec9a36e6ee4e3dde0065ede0a9121b02cd9a54c296ed24/public/0007-t5.html)。13:45 交接，14:00 只作技术前根。14:30 收盘 1079，等于前低，盘中最低 1078。本人减 1 手，模型按给定 4 手判断持有。保留分歧，未推定减仓动机或确认首次收破。给定持仓累计 6 同判、1 分歧。自主模型入场时观察，七次均无自主仓位可比。

先在 14:30 完成线确认减仓义务，后在 14:31 经研究账本按 1079.5 模拟成交 1 手，余 3 手，30 分钟管理。14:50 按当时真实余仓及单独保存的 20 根实月分钟核对 P14，未新增清仓义务。旧封存模型和账户保持原身份。读回后续题包时逐根核对前 20 分钟与这次检查完全相同。下一题只展示[15:00 已封存的 30 分钟图](../../output/subing-original-independent-07/continuation/management/73dcf3943055e047b4ec9a36e6ee4e3dde0065ede0a9121b02cd9a54c296ed24/public/0008.html)，不展示或提前评分下一次预测。

## 复算

本机已有封存材料，以下命令只复算已登记范围。

```sh
export PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=.:services/quant-api:packages/quant-core
services/quant-api/.venv/bin/python -B -c "import site, runpy; site.addsitedir('/opt/anaconda3/lib/python3.13/site-packages'); runpy.run_module('scripts.research.subing_original_owner39', run_name='__main__')"
services/quant-api/.venv/bin/python -B -c "import site, pytest; site.addsitedir('/opt/anaconda3/lib/python3.13/site-packages'); raise SystemExit(pytest.main(['-q','-p','no:cacheprovider','tests/unit/subing_original/test_original_owner39.py','tests/unit/subing_original/test_original_short39.py']))"
```
