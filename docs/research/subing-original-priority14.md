# 苏冰 Original 多周期信号顺序与去重

第 14 批核对 [R3、D5](subing-original-acceptance.md#固定验收表)。已证规则能解释方向、择时、量能、风险以及交接后的管理职责。不同周期各有独立开仓依据时，仍缺确定 15m、30m、60m、日线之间优先级的原版证据。

## 原件与适用范围

| 判断 | 证据与适用范围 |
| --- | --- |
| 先选周期和方向，再找独立开仓点 | 第 2 课按所选周期看均线、按 MACD 择时。欧线例中，日线不能空与 5m 某位置可空可同时成立，各用自己的保护尺度。第 1 课把均线用于定向、交点用于择时、成交量用于检查力度。第 3 课先确定可承受的损失和技术止损，再决定仓量。 |
| 小周期冲突有适用范围 | 第 3 课明说当前 5m 已判多、15m 已判空时放弃共振入场。EMA 价格侧只是一项事实。第 6 课要求看清 15m 方向，再切 5m 找机会。原音离线复转录与原文一致。纯碱 SA2405 画面中的 15m 光标结束在 2024-01-04 09:45，5m 光标结束在 09:25。真实 09:25 的严格先前 15m 是 09:15。 |
| 更大周期先确立方向，有例外 | 第 16 课的豆粕例已经给定周线空头共振，日线只查均线下，小周期另找开仓点。原音离线复转录支持这一顺序。M2405 原画 672 秒日线光标是 2023-12-22，收 3322、MA21 3403.33，MACD 双线已在负值。725 秒的 15m 光标是 12-19 09:15–09:30。两幅图各有时点，缺同钟完整开仓证据。焦煤 JM15m 多头另有 A5/A6，弱日线时刚收回本周期线先等，同周期均线转升且明显站稳可复核独立入场。形态证据须在当根已知。 |
| 已有仓位按有效管理周期处理 | 第 12 课用进场周期保护仓位，背离处理原仓时反手须有独立依据。第 16 课已有小周期退出条件时执行，余仓仍合持仓条件才看更大周期。JM 多头 T3/T4 明确交接后小周期转弱只提醒，已交接至 60m 时收破该周期 EMA21 一次清余仓。已提出的退出优先保留至成交。 |
| 发送重复和交易机会有各自的身份 | 第 3 课限制在同一点位反复加仓，保留有独立二次确认的交易机会。程序对同实月、分段、完成端点、周期、角色和方向的同一事实重复投递去重。同收端点的 15m 与 30m 交叉各有自己的周期身份。跨周期两次都可开仓时如何合并，仍缺直接证据。 |

[第 1 课方向、位置与量能](</Volumes/扩展盘/subing-knowledge-foundation-data/third-camp-v2/refined/rules/c001_r02.md:67>) · [第 2 课周期例外](</Volumes/扩展盘/subing-knowledge-foundation-data/third-camp-v2/refined/rules/c002_r01.md:63>) · [第 3 课相邻周期](</Volumes/扩展盘/subing-knowledge-foundation-data/third-camp-v2/refined/rules/c003_r03.md:63>) · [第 3 课同一点位](</Volumes/扩展盘/subing-knowledge-foundation-data/third-camp-v2/refined/rules/c003_r02.md:69>) · [第 6 课共振](</Volumes/扩展盘/subing-knowledge-foundation-data/third-camp-v2/refined/rules/c006_r02.md:85>) · [第 16 课分层](</Volumes/扩展盘/subing-knowledge-foundation-data/third-camp-v2/refined/rules/c016_r02.md:55>) · [第 16 课持仓交接](</Volumes/扩展盘/subing-knowledge-foundation-data/third-camp-v2/refined/rules/c016_r05.md:60>) · [批注 A5/A6、T3/T4](subing-original-owner-calibration.md)

两个原 MP4 的文件摘要及截点写入复算 JSON。第 6 课核原画 1240、1270 秒，原音截 1254–1273 秒。第 16 课核原画 672、725 秒，原音截 666–683 秒。用本机已归档的 `mlx_whisper` 和 `whisper-turbo` 对两段作离线机器复转录，保留机器判断身份。原课片段、交易所完成端点及历史确认代理时钟各有用途。 [原视频目录](</Volumes/扩展盘/期货学习资料/苏冰一二三期合集/3.第三期训练营课程（23集）>) · [第 13 批高清课图逐值核验](subing-original-course-13.md)

## 已开放实月复算

JM2605 训练档覆盖 2025-12-05 至 2026-02-05 的 43 个交易日，含首交易日归属的前夜夜盘。训练输入复用已校验归档与原分钟对账，完成端点加一微秒作为历史确认代理时钟。V2 要求上游在完成所有预期周期计算后提交终结清单，清单绑定实月、分段、端点、交易日及每个周期的角色、方向、确认时点和来源。只有清单与收到的事实逐项一致才评估。两个周期的均线事实先到，而较慢周期的独立开仓尚未到达时继续等待。上级方向仅用严格早于该端点的相应完成线，日线按前一交易日。同端点较大周期已收盘时记录为本批事实。跨过未完成批时检查连续性。

| 项目 | 实证结果 |
| --- | --- |
| 完成数据 | 981 个端点批次，15m、30m、60m、日线分别 981、512、299、43 根。 |
| 真实交叉 | 138 个。15m 金 35、死 36，30m 金 21、死 22，60m 金 10、死 11，日线金 2、死 1。 |
| 多周期关系 | 5 个同端同向交叉时点，0 个同端反向交叉时点。105 个时点至少有一个严格较早上级价格侧冲突，53 个时点有同端上级事实。 |
| 判断和去重 | 167 个交叉或管理时点中，150 待证、4 可复核、13 个已有退出义务保持优先。逐个去掉这 167 批中的最后一条事实，均等待补齐且未锁端点。528 条事实倒序重新投递，重投未产生新判断。首、中、末三个 JSON 检查点均复原并重投。 |
| 真实同向交叉加先前上级冲突 | 2025-12-16 11:30，15m 与 30m 同时金叉。先前 60m 及上一交易日线均在空侧，保留两个交叉及各自先前事实，未选赢家。 |
| 真实低周期警告 | 2026-02-02 10:15，15m 死叉。该训练仓此前已交接至 30m，继续由 30m 管理，保留 15m 警告。 |

训练预测、模拟仓位和原退出义务沿用原归档身份。实际回放没有两周期同时独立提出相反开仓，自动测试覆盖了这种完整批冲突的待证处理。A5/A6 的明确形态保留原题范围，程序使用同约同频、确认时点可追溯的给定形态。D5 要求的跨周期独立动作优先级及归并规则仍待证。下一份证据最有价值的是同一物理合约的同端多周期独立开仓条件均满足、方向相反的已完成图与当时动作。

[优先级研究入口](../../packages/quant-core/guiyi_quant/subing_original_priority14.py) · [复算入口](../../scripts/research/subing_original_priority14.py) · [V2 复算](../../output/subing-original-evidence-14/priority-v2.json) · [V1 历史结果](../../output/subing-original-evidence-14/priority.json)

```sh
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=.:services/quant-api:packages/quant-core \
  services/quant-api/.venv/bin/python -B -m pytest -q -p no:cacheprovider \
  tests/unit/subing_original/test_priority14.py tests/unit/subing_original/test_period_sequence.py \
  tests/unit/subing_original/test_subing_original_period_review.py
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=.:services/quant-api:packages/quant-core \
  services/quant-api/.venv/bin/python -B -c 'from scripts.research.subing_original_priority14 import replay; print(replay()["statuses"])'
```
