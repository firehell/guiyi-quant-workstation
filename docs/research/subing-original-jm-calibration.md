# 苏冰 Original · 焦煤入场校准

2026-12-11 四图答复已补入[人工校准记录](subing-original-owner-calibration.md#四张图的追加答复)。下表的 JM15-02 和 JM15-03 已获人工近零正例标注；以下保留提问时的原始记录。复刻依据为金叉交点到零轴的距离，通用数值边界待证。

以 JM2605 的真实 15 分钟完成 K 线为主，30 分钟仅作跨口径对照。九张图例均取同一物理合约的已审 MDS 归档。每个图窗为 28 根，最右栏是问题所指的完成根。夜盘按交易日归属，日线使用该交易日前已完成的同合约日线。2025-12-05 至 2026-04-16 的 JM2605 rank1 归属另有资格原件。这里的最后可见时间是历史 K 线端点，原始观测到达时点未取得。[归档校核](../../output/subing-phase1-20261021/phase-a-closeout-20261022/facts-audit.json) · [物理范围](subing-phase2-market-qualification.md) · [Original 基线](subing-original-baseline-inventory.md)

## 15 分钟原例和临界对照

下表时间均为北京时间。D1 位置为此前完成日线的收盘减 EMA21。每项需分别记录「是否近零」「是否会开」「量能单独变化是否会改决定」。开仓回答用「开多／不开／待确认」，其他两项用「是／否／待确认」。近零评价先独立作答，再结合同期条件回答开仓。

| 图例 | 完成时刻 | DIF／DEA | 当根量比 | D1 位置 | 已有人工原件 |
| --- | --- | ---: | ---: | ---: | --- |
| JM15-01 | 2026-01-12 14:30 | +8.444／+7.723 | 4.080 | +63.36 | 原 C02 的首仓是情境假设。后续三处不加仓的答复不能代填首仓。 |
| JM15-02 | 2025-12-18 14:30 | +10.566／+9.811 | 1.801 | −65.75 | 临界对照。双线一条超出旧 ±10，交点高度 +9.677。新题待确认。 |
| JM15-03 | 2026-01-07 11:15 | +13.104／+12.872 | 4.055 | −18.93 | 远离旧双线范围而量高。新题待确认。 |
| JM15-04 | 2026-02-03 21:15 | −1.088／−2.560 | 3.950 | +17.13 | 10 月 C01 的 A。展示过后续行情后，owner 对该图例答「我会开多」。近零单项与量的反事实仍待确认。 |
| JM15-05 | 2026-01-16 22:15 | −3.202／−3.732 | 2.305 | +15.32 | 与 JM15-04 都是夜盘、日线在 EMA 上、双线为负的金叉。低于旧量比。新题待确认。 |
| JM15-06 | 2026-01-15 09:15 | −2.293／−2.766 | 2.268 | +45.69 | 同侧金叉的日盘低量对照。新题待确认。 |

JM15-01 和 JM15-03 的量比接近，双线距离和日线背景不同，能分开问近零与开仓，不能把入场差异单归给位置或量。JM15-04 和 JM15-05 的量比不同，时段和其他价格行为也有差异。要隔离量能，另问同一根保持 OHLC、两线、方向、已有仓位和时刻，仅改变当前量或量比时是否改判。此为人工反事实，真实案例量保留原值。若低量会改变选择，还可区分「完全不开」「仍会轻试」「继续等确认」。[近零三例图](../../output/subing-original-jm-entry-calibration/near-zero.png) · [量能三例图](../../output/subing-original-jm-entry-calibration/volume.png) · [C01 原始答复](../../output/subing-phase1-20261021/jm-chart-01/owner-response-01.json) · [C02 四锚原件](../../output/subing-phase1-20261021/jm-chart-02/normal-add-checkpoints.json)

O5/O6 的焦煤 15 分钟研究选择为金叉完成根 DIF 与 DEA 各自在含端点 ±10、同周期成交量至少前根的 2.5 倍、前一交易日完成 D1 收盘位于 EMA21 上方。四手及不加仓属于 O6 简化。旧条款可用于限定场景重放。上述图例的人工回答仍按证据来源、原始适用条件与当前可能选择分别保留。[O5/O6 原件](subing-phase1-cases-20261021.md)

## 12 月 11 日答复与限定场景回放

Owner 对 JM15-01 原量回答「会开多」。其他条件相同、当根量等于前根时回答「我也会开多」。问题以近零为前提，独立的近零判断及数值边界仍待标。初版图与未答记录保留，答复和回放另存新版。[初版未答原件](../../output/subing-original-jm-entry-calibration/cases.json) · [答复和复放原件](../../output/subing-original-jm-entry-calibration/owner-review-v2.json)

程序接收带来源、适用合约周期和确认时点的近零技术判断，以及完成根金叉、前日 D1 和本周期收盘均在各自 EMA21 之上的事实，限定为这次核准的 JM 15m 首次开多情境。量达到前根即可复放该情境，低于前根仍待确认。收盘相对两条 EMA 的位置用于约束此次情境，是否普遍必需待证。回放把问题中的近零前提登记为事后假设，开仓答复仅供对照。这里没有可用 OHLCV 自动判断近零的 Original 规则。[入场实现](../../packages/quant-core/guiyi_quant/subing_original/entry.py)

| 给定前提的同场景复放 | Original | O5 |
| --- | --- | --- |
| 真实量 103,087，前量 25,269 | 开多 | 开多 |
| 仅将本根量改为 25,269 | 开多 | 不开 |
| 仅将本根量改为 25,268，人工未答 | 待确认 | 不开 |

九例纯行情重放仍全部等待 Original 规则证据。O5 两例开多、四例不开，三例 30m 超出适用范围。当前限定类别只有原量和等量两项人工答复，尚未逐点核准其他放大量。要外推需独立回答近零临界图例，并确认低量、其他品种和不同价格背景的适用范围。

## 30 分钟对照

| 图例 | 完成时刻 | 相邻两线交点高度 | 当根量比 | 观察用途 |
| --- | --- | ---: | ---: | --- |
| JM30-01 | 2025-12-24 10:15 | +2.608 | 2.284 | 旧 ±4 内的几何对照。 |
| JM30-02 | 2026-01-26 11:30 | +4.021 | 0.940 | 贴近旧 ±4 的边界，取当时相邻两根插值。 |
| JM30-03 | 2026-01-16 22:30 | −4.629 | 1.920 | 和 JM15-05 同夜盘且完成晚 15 分钟，仅用于后来对照。 |

三例均等待人工标注。30 分钟的交点高度和前后根确认合同与 O5 的 15 分钟双线不同。2023 年 JM 原始点数及 ATR14 的 Q25 属后续训练实验。以上三份规则身份各自保留，不能从某一尺度的比较结果推定作者会开仓。[30 分钟三例图](../../output/subing-original-jm-entry-calibration/thirty-minute.png) · [MACD 几何合同](subing-macd-factor.md) · [2023 训练](phase2-jm-zero-axis-learning.md)

## 其他品种与复核预留

课程第八课给出镍五六百点、铁矿五点内、纯碱二十点内的举例，同时要求考虑价位比例、小周期和可视位置，未逐笔提供物理合约、确认时点和双线值。铁矿和纯碱的 2023 小周期几何训练原件可复用作抽取定位。沪镍不在已登记的 15 品种中。跨品种只复用同周期物理行情、指标计算、数据来源字段和图例问法。经验点数、Q25、ATR 宽度和成交量门须各自取得可定位人工判断。[课程 c008_r06](../../../subing-knowledge-foundation-data/third-camp-v2/refined/rules/c008_r06.md) · [多品种训练资格](subing-phase2-entry-factors.md)

预留复核窗为 JM2605 两个不同日盘，2026-02-10 与 2026-02-11，周期 15 分钟。当前图例原件止于 02-05，预留窗没有读取行情或人工标签。后续先以权威日历检查日盘与物理主力，原窗保留。每个窗只取第一处有效完成金叉，公布未出现或资料不足的窗口。资格通过后，先展示截至该根的同一版图，保存人工近零、开仓和量能回答及时间，之后才揭开后续信息并比较程序。已有研究可能覆盖这两日，独立样本资格待证，限定称为后续盲呈现复核。2027Q1 继续封存。[样本登记](subing-phase2-sample-split.md)

## 复算

已校对图例事实、指标归档与原始 OHLCV。程序只用冻结文件生成九个 28 根快照及三组静态图。`cases.json` 保留严格较早 D1、前根量和未答字段。重新导出时使用新目录，并用装有 Matplotlib 的本机 Python。[事实原件](../../output/subing-original-jm-entry-calibration/cases.json)

```sh
PYTHONDONTWRITEBYTECODE=1 MPLBACKEND=Agg MPLCONFIGDIR=/private/tmp/subing-original-mpl \
  PYTHONPATH=.:packages/quant-core python3 -B -m scripts.research.subing_original_jm_calibration \
  --output output/subing-original-jm-entry-calibration-replay

PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=.:packages/quant-core python3 -B -m scripts.research.subing_original_jm_calibration \
  --owner-review-output output/subing-original-jm-entry-calibration/owner-review-v2-replay.json
```
