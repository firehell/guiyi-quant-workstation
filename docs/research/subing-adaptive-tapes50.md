# 苏冰第 50 批八个已开放历史折的焦煤实月带

## 固定协议

锁定第 46 批既有滚动行情快照和原 12 个月训练、3 个月历史测试、每季推进的日历。仅焦煤 JM，固定其第 2–9 折，测试期依次为 2024Q2、2024Q3、2024Q4、2025Q1、2025Q2、2025Q3、2025Q4、2026Q1。最早训练自 2023-04-01 起，最后测试以 2026-03-31 所属的最后已完市场时段为上限。已经核对的其他合约盘口前史只可作为该物理合约上市预热。第十折、2026-04 及后续、独立未答、旧封存标签和输出、隔离与前向均不读。2026Q1 只使用第 46 批已经打开的物理行情范围，旧行情环境封存资产及标签继续保持封存。

先用第 46 批日历与主力实月合同核查本机已存 Catalog，复用第 47 批四频和同源指标、上市预热质量及严格完成时钟。该段每个频率必须遍历预期的所有完成端点。卡在质量或覆盖的段保留完整边界和受影响折，不补造、不替换且不改官方源。15m 重算后逐条对齐第 46 批原物理闭合时刻、价量底稿摘要及 DIF/DEA。数据只读本机，不访问外部数据源、不下载、不产生生产副作用。

物理段按 47A 同构写入完成行情、均线与 MACD、交易日归属、质量、来源和确认时刻。每折只返回截至该折测试最后端点的实月视图。训练以前的上市历史仅用于指标。折内半倍参照严格从该折训练起点开始，对同实月同周期过去 20 个已知交叉的价格归一距离取中位数，保留原 46 几何阈值、目标恰零和缺据弃权。测试锚点只在当日已经是 rank1 的物理合约上登记。原参照可以用训练起点后的同约非主力历史作为该约背景，另外显式列出仅在训练期为 rank1 的交叉作为后续 A 的原料。A 使用这些训练原料及其规范另行允许的测试前缀时，仍须严格截断在目标交叉完成以前，排除当前交叉、受限制的物理合约和先前训练起点以外的交叉。原料只交出市场几何与指标，不训练择优、不计算收益或交易。

## 结果

第 46 批归档的 10 个 JM 实月归属段均通过本机只读核对，覆盖 JM2305 至 JM2605。四频所有应有端点均完整。15m 的原始价量摘要、MACD 有效前缀和每根时钟逐项与第 46 批封存源相同。八折均为 `HISTORICAL_DATA_VERIFIED`，合计 483 个测试交易日、1,545 个测试交叉。原半倍的 806 个测试期 15m 交叉均与第 46 批逐交叉重算一致。

| 折 | 测试季 | 训练／测试交易日 | 15m | 30m | 60m | 日线 |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| 2 | 2024Q2 | 241 / 59 | 109 | 63 | 29 | 4 |
| 3 | 2024Q3 | 241 / 64 | 111 | 58 | 44 | 5 |
| 4 | 2024Q4 | 241 / 61 | 109 | 65 | 27 | 2 |
| 5 | 2025Q1 | 242 / 57 | 81 | 50 | 21 | 7 |
| 6 | 2025Q2 | 241 / 60 | 98 | 52 | 34 | 5 |
| 7 | 2025Q3 | 242 / 66 | 98 | 50 | 34 | 5 |
| 8 | 2025Q4 | 244 / 60 | 105 | 58 | 33 | 5 |
| 9 | 2026Q1 | 243 / 56 | 95 | 56 | 27 | 5 |
| 合计 | 八个测试季 | — / 483 | 806 | 452 | 249 | 38 |

[第 2 折](../../output/subing-adaptive-50/tapes/folds/2/receipt.json) · [第 3 折](../../output/subing-adaptive-50/tapes/folds/3/receipt.json) · [第 4 折](../../output/subing-adaptive-50/tapes/folds/4/receipt.json) · [第 5 折](../../output/subing-adaptive-50/tapes/folds/5/receipt.json) · [第 6 折](../../output/subing-adaptive-50/tapes/folds/6/receipt.json) · [第 7 折](../../output/subing-adaptive-50/tapes/folds/7/receipt.json) · [第 8 折](../../output/subing-adaptive-50/tapes/folds/8/receipt.json) · [第 9 折](../../output/subing-adaptive-50/tapes/folds/9/receipt.json)

`load_fold(number)` 校验指定折的固定摘要、12 个月训练与 3 个月测试日期、首个测试 Session 以及成员。成员保存原归属段起止、原段是否可见换出、每频最后一次确认以及独立的训练和测试交叉。最后的 JM2605 段在本次读取上限右截断，标记未观察到换出。候选如要求训练截止前已完成的旧主力段，使用成员的实际尾端确认，不能以折内裁剪后的末根代替。

`iter_fold_segments(number)` 离线读回经内容摘要绑定的 47A 同构实月段，完成行情裁至该折测试末，测试交叉在 `crossings`，训练期 rank1 交叉在 `training_crossings`。读回的完成线还区分 `LISTING_PREHEAT`、`PRE_TRAIN_WARMUP`、`TRAIN` 和 `TEST`。原 46 半倍参照允许训练起点后的同约物理历史参与计算；另供 A 使用的 `prior_rank1_crossings(number, frequency, as_of)` 默认只给 12 个月内的 rank1 训练交叉，按确认时刻严格截断。是否收入同折测试中当时已确认的交叉须由另行登记的候选决定。

九项定向测试通过。实际将八折 1,545 个交叉全部送入第 47 批入场事实读取入口，逐点检查目标日、价带身份、测试末裁剪、无重复以及参照确认早于当前端点。资格仅表示行情和指标可离线复算，未在本任务建立执行条款、持仓或成交。

```sh
export PYTHONPATH=.:services/quant-api:packages/quant-core
services/quant-api/.venv/bin/python -B -c "import site,runpy; site.addsitedir('/opt/anaconda3/lib/python3.13/site-packages'); runpy.run_module('scripts.research.subing_adaptive_tapes50',run_name='__main__')"
services/quant-api/.venv/bin/python -B -c "import site,runpy; site.addsitedir('/opt/anaconda3/lib/python3.13/site-packages'); runpy.run_module('scripts.research.subing_adaptive_tapes50',run_name='__main__')" --folds-only
services/quant-api/.venv/bin/python -B -c "import site; site.addsitedir('/opt/anaconda3/lib/python3.13/site-packages'); import pytest; raise SystemExit(pytest.main(['-q','-p','no:cacheprovider','tests/unit/subing_original/test_adaptive_tapes50.py','tests/unit/subing_original/test_adaptive_universe47.py']))"
```
