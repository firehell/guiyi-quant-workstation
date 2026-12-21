# 苏冰 Original · 2023 首折 MACD 初始化对照

冻结首折的 4,692 个交叉均从原实月前缀逐值重建。两种备选口径在共同就绪范围内均得到 4,697 个交叉。共同保留 4,683 个原时点和方向，移除 9 个原时点，新增 14 个时点，同一时点没有方向翻转。时点变化只出现在欧线、碳酸锂和烧碱。 [复算结果](../../output/subing-original-evidence-15/seed/report-v2.json)

## 物理前缀与比较口径

使用原 `load_tape` 的 15 品种 61 个 rank1 段，每段分别取 30m、60m、日线，共 183 个实月周期块。324,206 根完成线包括 262,606 根同实月预热和 61,600 根首折归属线。归档时逐块核对原训练 Catalog 分区证据、全行摘要和逐品种事件摘要。合约切换后使用新实月自己的可证前缀，旧实月状态不接入。红枣 CJ2305、CJ2309 各有一个原日线质量复位点，照旧从随后首个有效完成端点初始化。45 个行情格无缺口，90 个品种周期方向的事件分母均单列。 [原训练读取](../../scripts/research/subing_phase2_signal_study.py) · [本次采集](../../scripts/research/subing_original_seed15_inputs.py) · [输入封存](../../output/subing-original-evidence-15/seed/inputs-seal.json)

原 30m 经 `subing_macd` 读入 12/26/9 SMA 窗口初始化，60m 和日线经同 MACD 核使用相同参数，柱值统一为两倍 DIF 与 DEA 之差。运行第 14 批的 `first_value` 和 `screen_probe` 时，两者均与原版吃同一实月、同一端点起始前缀。`screen_probe` 同时改变了初始化和中间运算精度，是二进制单精度课图试算，原证据只确认 LC2401 日线两处课图显示值。主比较要求原 SMA 窗口当前与上一根均就绪。306 根归属线在此前，各备选在这些线上出现的 33 次早期交叉单列。 [第 14 批口径](../../scripts/research/subing_original_seed14.py) · [离线复算](../../scripts/research/subing_original_seed15.py)

| 周期 | 原交叉 | 各备选交叉 | 保留同刻同向 | 移除 / 新增 | 蒙版外各备选早期交叉 |
| --- | ---: | ---: | ---: | ---: | ---: |
| 30m | 2,808 | 2,808 | 2,805 | 3 / 3 | 12 |
| 60m | 1,661 | 1,664 | 1,660 | 1 / 4 | 9 |
| 日线 | 223 | 225 | 218 | 5 / 7 | 12 |

共同交叉中，`first_value` 的插值交点在 280 个端点变化，`screen_probe` 在 4,683 个端点变化。两种口径均未改变共同交叉对既有 ±4 点工程线的内外归属。最大的共同交叉偏移是 LC2401 2023-11-07 日线死叉，原 −5,403.70795 点，单精度试算 −5,180.78257 点，相差 222.92538 个本品种报价点。LC2401 由上市首日开始，无先于归属窗口的预热。此处按本品种尺度记录，移除与新增时点也未强行配对。

## C3–C5 原图

六张图的逐根 OHLCV、MACD 及相邻量比与原封存前缀一致，三种口径均维持同一端点的死叉。`first_value` 六处交点与原值逐值相等，`screen_probe` 的最大偏移 0.00016932 点。三对图的交点远近排序均保持。

原口径近远标签逐图绑定批注 03 的已认可答复，记录原题、图和答复摘要，及答复生效时间 **2026-12-12 21:38:05（北京时间）**。原行情信号时点标签为空。两个备选口径保留各自交点数值，人工标签均为空。C3 真人答复中的量能条件与假设仍按原题适用。 [原答复](../../output/subing-original-owner-review/owner-review-03.json) · [独立批注复算](../../scripts/research/subing_original_review03_profiles.py)

```sh
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=.:services/quant-api:packages/quant-core \
  services/quant-api/.venv/bin/python -B -m scripts.research.subing_original_seed15
```
