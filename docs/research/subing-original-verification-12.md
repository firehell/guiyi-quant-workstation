# 苏冰 Original 第十二批共享账户复核

[事前约定](subing-original-shared-protocol.md)由 `d55360aea` 固定。使用已经开放的 2026-02-04、02-05 两个交易日，第一根夜盘属于 02-04。沿用[第十一批](subing-original-verification-11.md)冻结模型与冲突暂缓口径。原见证的开仓请求、持仓、成交和资金结果均排除，研究账户从空仓起算。没有启用 Candidate、现役服务或 2027Q1 数据。

**[固定验收表](subing-original-acceptance.md)仍通过 27/40 项，67.5%。** E8 缺少多品种自主入场的完整能力。15 品种已在同一账户时钟逐根复算，但当前准入只处理 JM 15m 多头。若另一个品种产生合格判断，或同刻有两个可入场判断，现有入口会停止，避免未经确认的定仓和排序。要补的是按各自规则接收和处理合格机会的能力，无需强造 15 笔交易。弃权不能替代拒绝，旧注入单不能补入。独立人工一致率仍未定。

## A 与 C　行情和判断

[实月输入](../../scripts/research/subing_original_shared_inputs.py)从原时段和主力映射核对 9,810 根 1m，按 1,110 个完成时点合批。分钟聚合与目标周期量价逐根核对，日线单独读回。15 品种 × 4 周期的 60 组均有同实月预热和完成线。下表为[信号报告](../../output/subing-original-shared-12/signals/report.json)中金叉与死叉合计次数，0 表示未发生交叉。手数范围来自本次归档执行条款，缺上限时不能推为无限制。

| 品种 | 15m | 30m | 60m | 日线 | 单笔手数 |
| --- | ---: | ---: | ---: | ---: | --- |
| JM | 2 | 2 | 2 | 1 | 1–2000 |
| LC | 1 | 1 | 1 | 0 | 5–400 |
| RB | 2 | 3 | 2 | 0 | 1–32000 |
| SA | 3 | 2 | 2 | 0 | 1–10000 |
| FG | 2 | 2 | 1 | 1 | 1–25000 |
| MA | 1 | 1 | 2 | 0 | 1–25000 |
| EC | 4 | 0 | 2 | 0 | 1–200 |
| V | 1 | 2 | 2 | 0 | 1–18000 |
| TA | 1 | 1 | 2 | 0 | 1–30000 |
| UR | 2 | 2 | 2 | 0 | 最少 1，上限缺证 |
| SH | 2 | 2 | 0 | 0 | 最少 1，上限缺证 |
| SC | 3 | 3 | 1 | 0 | 1–3200 |
| CJ | 1 | 2 | 2 | 0 | 最少 1，上限缺证 |
| OI | 2 | 1 | 2 | 0 | 1–10000 |
| I | 3 | 4 | 0 | 0 | 1–2000 |

[判断程序](../../scripts/research/subing_original_shared_signals.py)在 29 个时点识别 83 次交叉。79 次超出已审范围，3 次有同范围图例但无法判定近远，1 次为自主开多分类。唯一通过的是北京时间 02-03 21:15 的 JM2605 15m 金叉。同一时点 FG、I、SA 都缺证，未参加资金排序。没有自然发生资金竞争、平昨、换月、跨交易日持仓或订单拒绝。

## B 与联合回放　账本核对

[联合程序](../../scripts/research/subing_original_shared_replay.py)用 100 万元、4 手和 10 点风险探针作为研究情境。未取得个人预算、初始止损、连亏状态。完成线端点作为可见时间代理，使用下一可交易分钟模拟成交。归档费用和滑点不证明历史本人交易条款。

| 北京时间 | 触发原因 | 模拟成交时刻 | 成交手数及价格 | 余仓 | 手续费 |
| --- | --- | --- | --- | ---: | ---: |
| 02-03 21:15 | 近零金叉，量能与局部趋势支持 | 21:16 | 开多 4 手，1183.5 | 4 | 28.404 |
| 02-03 21:45 | 首次收破前低 | 21:46 | 减 1 手，1173.5 | 3 | 7.041 |
| 02-04 09:15 | 同根失守 EMA21 和前低 | 09:16 | 平 3 手，1169.5 | 0 | 21.051 |

[账户与前缀](../../output/subing-original-shared-12/account-v2/report.json)和[独立对账](../../output/subing-original-shared-12/reconcile/report-v4.json)一致。两次退出均按平今计，毛损 3,120 元，费用 56.496 元，240 元滑点已在成交价内。最高盯市保证金 34,070.4 元，终态现金与权益均为 996,823.504 元。金额仅用于对账。给定 13:45 为首次破位的原题仍独立保留，不能以这笔模拟交易推定本人下午仓位。

账户运行结束后才与原单品种记录比较，1 个候选、8 次持仓决策和 3 笔成交的 14 个成交字段逐项吻合。7 个物理截断前缀以新进程重算，待开、待退及账本中点各恢复一次，另从[归档账本](../../output/subing-original-shared-12/account-v2/ledger/journal.json)重建终态。核验入口同时检查 5 份来源代码、独立对账、信号和账户原件。

## 人工补证

[集中批注](../../output/subing-original-shared-12/public/review.html)只嵌入原来公开的两份题面，按原摘要校验。焦煤首题与空头 8 题分别保留原题顺序，空头只汇总确认或跳过的记录。规则讨论与独立图分开。A16、A17、B14、A18 为可选校准，不能作为新盲验。原单页本地草稿不会自动迁入。尚未收到的回答不计分。可用[生成程序](../../scripts/research/subing_original_owner_review.py)核验本地文件。

## 本地复算

在仓库根目录使用原封存文件。运行累计核验不写入正式账户。

```sh
export PYTHONPATH=.:services/quant-api:packages/quant-core PYTHONDONTWRITEBYTECODE=1
services/quant-api/.venv/bin/python -B -m pytest -p no:cacheprovider -q tests/unit/subing_original tests/unit/subing_macd/test_original_feature_profiles.py
services/quant-api/.venv/bin/python -B -m scripts.research.subing_original_verification --batch12
```
