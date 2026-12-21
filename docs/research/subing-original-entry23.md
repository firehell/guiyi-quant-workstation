# 苏冰 Original 第 23 批空头交叉复核

范围为焦煤 30m、焦煤 60m、纯碱 30m，各自空头。已确认来源为 C3–C5 的六张实月图与批注 05 的 K01–K08 八张答卷。C3 量能答复附有大周期支持等前提，原话留在条件证据列。C4、C5 的答复只提供交点证据。05 原判断与页面身份经旧入口复核，原分数保留。 [原版题证](subing-original-owner-calibration.md) · [05 原封存方法](subing-original-short-predictions.md)

## 输入与输出

`freeze_model()` 返回可用 `short_comparison.encoded` 封存的模型字典。模型包含原答、代码、市场摘要及 14 张来源图的合约、周期、时点、交易日与原始输入摘要。`predict(event, model=model)` 接收原 05 `short_inputs` 形状，重新核对同实月、同段、前后完成时点与前一交易日背景。模型和预测都可确定性序列化。预测仅用行情，同品种目标交易日所有已答图、原图本身和其全部量档自动排除。

结果分别提供 `strict` 和 `research`，每列独立包含 `actual`、`equal`。状态为 `OPEN_SHORT`、`OBSERVE`、`DO_NOT_OPEN` 或 `WAIT_EVIDENCE`。交点为 `NEAR`、`FAR` 或 `UNPROVEN`。所有格的 `intent` 为空，只有 `equal` 标记反事实。严格列延用既有 Original 空头入口。

## 研究判断

交点仅在同品种、同周期、同方向、同符号图之间比较，同时检查绝对点数和相对收盘距离。目标比认可近例更贴近零轴，或比认可远例更远，才得到对应的研究分类。证据相反或中间区域保留待证。远点放弃另需同量场景的本人放弃锚，且目标在两种距离上至少同样远。

近点动作要求本周期及严格前置日线分别收于下行 EMA21 下方。实际量依缩量、持平、扩量分档。只从同一档的已答实际量借用动作，目标比动作锚更近，并限制实际量在已答比值与持平基准之间。实际开空限定焦煤 60m 负侧扩量，且两张以上独立近零锚在两种距离上均支持。这个条件沿用第 22 批 K01/K02 的同范围研究约束，K02 是唯一实际开空证据。等量列独立使用已答等量锚，遇动作冲突弃权。历史邻接量未按时段长度重写，执行与波动等其他差异尚无通用判据。 [第 22 批 60m 证据](subing-original-short22-protocol.md)

## 已答图留日结果

14 张图的交点研究判断为 7 一致、7 弃权。K01–K08 的严格实量、严格等量、研究实量均为 8 弃权。研究等量为 1 一致、2 分歧、5 弃权，分歧为 K04、K07。留出 K02 当日后无等价实量开空证据，模型弃权。C3 的给定开仓前提和其他仅几何图不纳入动作对照。此处为答后校准，D2、D8 仍待独立验证。

```sh
export PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=.:services/quant-api:packages/quant-core
services/quant-api/.venv/bin/python -m scripts.research.subing_original_entry23
services/quant-api/.venv/bin/python -m pytest -q tests/unit/subing_original/test_original_entry23.py
```
