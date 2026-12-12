# 苏冰 Original · 第九批空头复核

沿用[固定验收表](subing-original-acceptance.md)和[第八批逐项结论](subing-original-verification-08.md)。本次补充 D2、D8、H6、E8 证据，未新增通过项，保持 27/40。模型判断与人工独立对照分别验收。

## 先封存再出图

- 依据[选图约定](subing-original-short-protocol.md)及[三列预测约定](subing-original-short-predictions.md)，在已开放的 2023 年首折重建 JM 30m 空 108 个、JM 60m 空 58 个、SA 30m 空 99 个交叉。既有 C3–C5 六个锚点的位置与价格从原件核回。旧图与其同品种同交易日不进入新增对照。
- [行情复算](../../scripts/research/subing_original_short_inputs.py)使用同一实月及分段的完成端点，按交易日历单独核定上一交易日。共核 7,420 条本周期和 1,416 条上级输入行，含窗口间重叠。每题本周期 28 根，上级每周期 3 根。265 个交点与相邻量比全部吻合，原量、前量均为正。首次可知采用历史完成端点代理。
- [判断封存](../../scripts/research/subing_original_short_comparison.py)在北京时间 2026-12-12 22:49:32 完成，摘要 `112b1bbe1ba246b8120354adcfecef7d4f6139f0bec0788e951243286ca584ec`。三列分别封存实量和等量，均无交易意图。更换进程哈希种子复算一致。未披露单题判断。
- [中性题面](../../output/subing-original-short-09/public/review-05.html)于 22:51:20 生成，[回执](../../output/subing-original-short-09/public/receipt.json)绑定同一摘要。9 个预定位置选中 8 个，空缺保留。已核桌面、390px 手机布局、未选保护、刷新恢复、跳过和一次汇总。页面离线运行，确认后逐题推进，浏览器本地缓存可清除。各图在同一文件内，无法证明从未提前查看，按本人反馈区分已见和未审。测试输入仅用于隔离浏览器自测，未写入人工案例库。
- 这组历史对照与[原先焦煤首题](../../output/subing-original-independent-07/public/review-04.html)相互独立。D2、D8 仍缺可确认的自主空头动作与新增人工证据。三列的研究推断不会自动成为规则。已有 15 品种账户见证不替代 E8 所需的原版自主组合。

## 空头保护

[底形及回箱识别](../../packages/quant-core/guiyi_quant/subing_original_short_structure.py)在 [JM2605 已开放训练段](../../output/subing-original-short-09/structure/report-v2.json)复算。候选使用左右各两根完成线确认低点，价格严格降低且负 DIF 抬高。之后的金叉另记。仅有事前箱体时才追踪下破与首次收回原箱内部。识别口径属于待验工程推断，前高和 EMA21 的观察保留原独立来源。

| 管理周期 | 逐分钟核对后的完成根 | 底形候选 | 确认后另见金叉 | 收回原箱 |
| --- | ---: | ---: | ---: | ---: |
| 15m | 981 | 13 | 0 | 缺该周期箱体证据 |
| 30m | 512 | 6 | 1 | 3 |
| 60m | 299 | 6 | 1 | 1 |

9 个恢复点已写入复算结果。独立复核发现已有清仓与假设分支可能重复，以及嵌套箱体的合约、周期和分段约束不足。修正后已有清仓独占，跨约、跨段与旧端点证据被拒绝。新版保留旧版对应的市场观察。持空案例起点为给定条件，没有新增模拟成交。H6 仍缺底背离正式确认方式、箱体边界处理、退出数量与交接时钟等原版证据。

## 复算入口

以下只读取本机已封存研究原件，包含第七、八批的逐项复算。缺件或摘要变化会停止检查。未用 2027Q1，未更改现役系统。

```sh
export PYTHONPATH=.:services/quant-api:packages/quant-core
services/quant-api/.venv/bin/python -B -m pytest -p no:cacheprovider -q tests/unit/subing_original tests/unit/subing_macd/test_original_feature_profiles.py
services/quant-api/.venv/bin/python -B -m scripts.research.subing_original_verification --batch09
```
