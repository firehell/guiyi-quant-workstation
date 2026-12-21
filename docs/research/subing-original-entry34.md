# 苏冰 Original 第 34 批焦煤 15 分钟近零与量能复核

A33 人工原答允许参照以前交叉离零轴的距离，例子是此前约 70 点、当前约 15 点。试验取同一实月、目标前已完成的最近四次交叉，按时间组成两对交替交叉。每对分别取绝对点差及点差除以该根收盘价的较大值。目标在两个尺度上都不超过两对峰值中较小者的一半，判近。目标在两个尺度上都超过两对峰值中较大者，判远。中间区域、两种尺度分歧、缺连续前缀或缺两对交叉时弃权。半幅和两对为事先选定的研究假设。历史尺度、目标几何、成交量和方向条件均按目标确认时点复算，原答用于事后比对。 [A33 原答](../../output/subing-original-owner-review/3afe89314cce84074018950d0404d2ae8da95a4d52a1e44bf8e93e4c31a27612.txt)

成交量使用相邻完成根。对已有桶时长证据的五张图，时长相同才按相邻原始量标记缩量、等量或放量。时长不同保留总量和每分钟量两种比值，量能分类弃权。无桶时长证据时仅保留已知原始比值。A23 明确更正 A4 早期 90% 观察。在本级斜率同向、近零且上级条件满足时，缩量不单独拒开。A9/A15 的 95%、97% 观察和 99% 开多仍按早期同一底图保存。J3 的 89.19% 实量开多排除了单一跨图缩量阈值。对任何几何、方向或上级缺据，假设放量和等量均不能补证。 [A23 原答](../../output/subing-original-owner-review/207f744004685dc796a3d63ef70d2bbe8395236c00b702e6a756abac198d8f40.txt) · [原量档和时段](subing-original-entry24.md)

## 逐图对照

复算 33 张旧图。25 个已答多头几何中，8 同判、2 分歧、15 弃权。第 33 批同一分母是 8、4、13。两张已答空头近例仍弃权。两处明确分歧为 A3、A7a，人工判近，本批判远。

| 案例 | 复算结果 |
| --- | --- |
| A28、A29 | 两图均落在前两对峰值确定的区间，弃权。原答分别为近、远。 |
| A33 | 目标距零轴 19.111 点，前两对峰值为 9.745、19.368 点。这四个前置交点未达到原答举例的 70 点量级，模型仍弃权。 |
| A34 | 目标 19.459 点，前两对峰值 20.547、19.477 点，判定区间内弃权。 |
| A4、J1 | 均独立判近。A4 假设 90% 仍开多，符合 A23 更正。J1 三个缩量档、实量及等量均开多。 |
| A9/A15 | 判近，但严格此前 30 分钟与 60 分钟 EMA21 一升一降，A16 否决所有量档。旧答保留 95%、97% 观察，99%、等量和实量开多。此差异无法由单一缩量阈值解释。 |
| J3 | 已证前缀有两个交点，几何及 89.19% 实量开多均弃权。 |

五张图共 23 个实量或假设量档，对早期原判为 12 同判、6 分歧、5 弃权。其中 14 个缩量档为 6 同判、4 分歧、4 弃权。A4 已知更正仍保留在来源对照中，未改写旧答分数。D3 维持未通过。减少两处几何分歧的同时，增加两处弃权，且正侧远例、两张空头近例和 J3 实量开仓依然缺无标签判据。

本批限定已开放历史校准，最晚为 2026 年 3 月 17 日的旧图。未使用四月盲验或样本外窗口，未生成订单意图。定向回归 10 项通过。 [纯评估入口](../../packages/quant-core/guiyi_quant/subing_original_entry34.py) · [逐图复算](../../scripts/research/subing_original_entry34.py) · [逐图结果](../../output/subing-original-evidence-34/entry/report.json)

```sh
export PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=.:services/quant-api:packages/quant-core
services/quant-api/.venv/bin/python -B -c "import site; site.addsitedir('/opt/anaconda3/lib/python3.13/site-packages'); import runpy; runpy.run_module('scripts.research.subing_original_entry34', run_name='__main__')"
services/quant-api/.venv/bin/python -B -c "import site; site.addsitedir('/opt/anaconda3/lib/python3.13/site-packages'); import pytest; raise SystemExit(pytest.main(['-q', '-p', 'no:cacheprovider', 'tests/unit/subing_original/test_original_entry34.py', 'tests/unit/subing_original/test_original_entry33.py', 'tests/unit/subing_original/test_original_entry32.py']))"
```
