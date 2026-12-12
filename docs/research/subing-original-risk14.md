# 苏冰 Original · 第 14 批风险纪律补证

11 月 8 日的原始答复补齐了**一手研究候选**的日损、单笔预算和连亏恢复合同。候选明确为单一 100 万元研究账户、每品种最多一手、每笔 2,000 元、全账户日净亏 5,000 元。2% 单手保证金和 5% 账户权益是该日早期答复，最终金额覆盖其分母及比例，保留按事先约定基准计费、亏损到线退出和当天停开的语义。 [阶段 A 原始答复 A-D02–A-D06](</Volumes/扩展盘/subing-knowledge-foundation-data/third-camp-v2/refined/research/strategy-stage-a-20261108/owner-decisions.json>) · [11 月 8 日逐项复核](</Volumes/扩展盘/subing-knowledge-foundation-data/third-camp-v2/refined/research/user-confirmations-20261108/CONFIRMATIONS.md>)

## R5 停手与恢复

| 证据 | 可复算判据与缺口 |
| --- | --- |
| 第 5 课 `c005_r01` 约 194–258 秒转录及人工补证 | `当前可信权益 − 固定日初权益 ≤ −5,000 元` 是一手候选触发。权益含已实现、浮动损益和已发生费用。达到预算后清仓义务持续到回报，当交易日禁止开新仓。课程有“趋势恢复再入”，用户澄清触线当天不开。下一交易日普遍恢复授权仍缺。 |
| 第 8 课 `c008_r03` 约 1534–1685 秒转录及人工补证、A-D04 | 候选按同品种已完整平仓的扣费净额计数。连续 3 笔净亏暂停，零或盈利中断。后续交易日须有清晰同向趋势、有效首仓且原模型接受 OPEN 才清零。交叉有效期沿旧候选 0–5 根。课程自身没有给统一的次数，其他品种与管理周期的恢复尺度未定。 |
| Notion《期货交易系统之原则》《执行力训练》 | 课文明确普通开仓需要预设保护，假突破及时退出；震荡不做和开盘期限制适用于各自场景。均线入场后“不盈利立即平仓”、加仓单不能出现亏损均有文字，判定根、净额口径和例外待证，保留观察。 |

第三期三段原音已核对文件身份和对齐片段，未逐句听核。这里沿用归档转录、Notion 原页与用户答复。 [c005_r01](</Volumes/扩展盘/subing-knowledge-foundation-data/third-camp-v2/refined/rules/c005_r01.md>) · [c008_r03](</Volumes/扩展盘/subing-knowledge-foundation-data/third-camp-v2/refined/rules/c008_r03.md>) · [Notion 原则](</Volumes/扩展盘/subing-knowledge-foundation-data/third-camp-v2/refined/research/notion-refresh-20261108/pages/3715b8452a1a806bb63df413405c30e3.md>) · [Notion 执行力](</Volumes/扩展盘/subing-knowledge-foundation-data/third-camp-v2/refined/research/notion-refresh-20261108/pages/3715b8452a1a80e89db2ff5982d906aa.md>)

另查[第一期第 9 个视频](</Volumes/扩展盘/期货学习资料/苏冰一二三期合集/1.第一期训练营课程（27集）/009.2进场条件10 .14.mp4>)。本机离线转录在 2664–2668 秒出现连续三次止损后先停下、降低频率的讲解。2567–2571 秒还说反复穿越均线进入震荡时平仓，画面课件第七条可以交叉核对。这里计的是连续止损，不能推定每个扣费后净亏的轮次都触发了止损。反复穿线的长度、停手范围及恢复办法仍无统一口径。

## R6 初始止损与单位

纯价差风险为 `手数 × |预计入场价 − 技术止损价| × 合约乘数`。报价点数与跳数以最小变动价折算。Notion 例中的隐含乘数让铁矿 10 手、5 手分别对应 10 点、20 点，螺纹 10 手对应 100 点；第 9 课螺纹 20 手对应 50 点，镍例的 100 点等于 10 跳。教学乘数和最小变动价只用于原例量纲核对。真实模型逐笔用具体交易日的物理执行参数。 [Notion 原则算例](</Volumes/扩展盘/subing-knowledge-foundation-data/third-camp-v2/refined/research/notion-refresh-20261108/pages/3715b8452a1a806bb63df413405c30e3.md>) · [第 4 课风险百分比例](</Volumes/扩展盘/subing-knowledge-foundation-data/third-camp-v2/refined/rules/c004_r04.md>) · [第 9 课以损定量](</Volumes/扩展盘/subing-knowledge-foundation-data/third-camp-v2/refined/rules/c009_r01.md>)

候选复核需要同实月、同向、已确认的 30m 止损及当时已知执行参数。预计入场价已含不利入场滑点，止损估算另加不利退出滑点、开仓费和平今／平昨中较高的费额。过预算按原锚拒绝，获准手数上限一手。课程列出了均线、前一根极值、区间价三种价格依据，背离在 Notion 原文归入减仓止盈。普通情况下该选哪根、跨周期如何选择、初始缓冲和实际触发时钟仍待证。真实损失可受跳空和流动性影响。 [定仓研究入口](../../packages/quant-core/guiyi_quant/subing_original_risk14.py)

## 已见历史模拟账本复核

| 实月 | 重算轮次 | 第三笔亏损的交易日 | 有效恢复交易日 | 观察记录最小日净变动 |
| --- | ---: | --- | --- | ---: |
| JM2505 | 5 | 2025-01-23 | 2025-02-13 | −906.828 元 |
| JM2509 | 7 | 2025-05-14 | 2025-05-23 | −545.277 元 |

重算 12 个完全平仓轮次、24 笔费用、150 个日末权益差值和 12 笔模拟入场止损成本。两次暂停均由实际模拟平仓回报建立，恢复时为 `TREND_DOWN`，独立空向信号在入场意图确认时有效，且已平旧仓。旧存档的重启与逐步结果一致，本次校验了其引用及相关入场、退出和恢复事实。未观察到候选日亏 5,000 元触发，不能补证日亏自然恢复；旧候选以当时冻结旧技术公式产生的止损为研究事实，不能补证 Original 的统一锚和缓冲。R5、R6 仍有固定表缺口。 [阶段 C 已见源档](</Volumes/扩展盘/subing-knowledge-foundation-data/third-camp-v2/refined/research/strategy-stage-c-20261108/REPORT.md>) · [本批复算](../../output/subing-original-evidence-14/risk.json)

```sh
PYTHONPATH=.:services/quant-api:packages/quant-core services/quant-api/.venv/bin/python -B -m scripts.research.subing_original_risk14
```
