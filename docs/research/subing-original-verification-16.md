# 苏冰 Original 第十六批复核

沿用[固定验收表](subing-original-acceptance.md)和[第十五批](subing-original-verification-15.md)。**30/40，75%**。至 36 项还差 6 项。历史研究与已封存的独立判断分开，本轮没有新增独立人工答案，未触及 2027Q1、Candidate 或现役账户。

| 类别 | 已通过 | 未通过或缺证 |
| --- | --- | --- |
| 规则 | R1 R2 R3 R4 R7 | R5 R6 R8 |
| 因子 | F1 F2 F3 F4 F5 F6 F7 F8 | — |
| 决策 | D1 D4 D6 | D2 D3 D5 D7 D8 |
| 持仓 | H1 H2 H3 H4 H5 H7 | H6 H8 |
| 执行 | E1 E2 E3 E4 E5 E6 E7 E8 | — |

[第一期原课](</Volumes/扩展盘/期货学习资料/苏冰一二三期合集/1.第一期训练营课程（27集）>)补查 010、019、020、026 共 [44 段转录索引](../../output/subing-original-evidence-16/course-index)。按视频秒数定位，课件由模型读帧，机器转录未经逐字听核。每个复算入口只读归档，已核课图及其后续不作新独立样本。

## 课程来源去重

用[课程核对脚本](../../scripts/research/subing_original_course_overlap.py)只读比对三期 65 个 MP4，完整文件摘要各不相同。第一期 008–022 与第二期 001–015 一一对应，分别取第一路视频与第一路音频的编码数据计算 SHA-256，15 对的两路均相同。合计 50 组不同的主音视频流。保留所有文件身份和两期目录，不把重复内容当作独立支持，也不据此推断其余课程互不重复。检验的是媒体流，未推定文件封装、时间戳和附加轨相同。[逐文件结果](../../output/subing-original-evidence-16/course-overlap.json)的 SHA-256 为 `654a7d209e5a92c091faa8bbe971f9051ee0ea3604bf035a804244b23cd738cf`。

## R5　开盘追高纪律

[第三期原卡](</Volumes/扩展盘/subing-knowledge-foundation-data/third-camp-v2/refined/rules/c008_r05.md>)中缺失的数字，通过[本人第 4 条补证](</Volumes/扩展盘/subing-knowledge-foundation-data/third-camp-v2/refined/research/user-confirmations-20261108/CONFIRMATIONS.md>)和第一期 015 的 1922 秒课件、1944–1973 秒转录交叉核对。开盘 15 分钟内期价向上偏离均价至少 1% 且均价无力上冲时不要追高。已进入等待时，20 分钟以后还要确认行情稳定，才复核轻仓跟随。没有由此推出开空、退出旧仓或直接开多。

[条件判断](../../packages/quant-core/guiyi_quant/subing_original_avoid16.py)以完成分钟为输入。个别交易日的假突破和均价无力须单独有当时证据，首个达到 1% 的时点不自动产生禁止追高判定。20 分钟整不解除已确认的限制，之后收到绑定同根的稳定证据仅重新检查。本次历史原件不提供主观形态证明。均价相邻一分钟上涨也不能证明上冲有力。

[只读取数](../../scripts/research/subing_original_avoid16_inputs.py)经 MarketDataService 重建 JM2605 已开放训练段的 43 个交易日，每日完整来源摘要与原训练档相同。取成交额与原分钟逐时配对，核成交量和乘数。按累计成交额除以累计成交量及合约乘数试算成交均价。用整数比例比较 1% 边界，另以分数重算各命中时点。课程未指定交易日首开与盘中休市后复开是否同等处理，也未给出均价复位时点。[两路复算](../../output/subing-original-evidence-16/opening/report-v2.json)把每个连续交易时段当成独立观察窗口，未模拟自动复开。

| 成交均价累计范围 | 检查分钟 | 检查时段 | 首 15 分钟达数值条件的时段 | 达数值条件的分钟 | 原 35 个金叉中同节有待核条件 |
| --- | ---: | ---: | ---: | ---: | ---: |
| 每节重新累计 | 14,715 | 171 | 4 | 12 | 3 |
| 交易日内累计 | 14,715 | 171 | 29 | 180 | 7 |

其中 4 个时段在交易日首节达到条件。两路差异对应四次判断。2025-12-18 14:30、2026-01-07 11:15 原已待证，另两次原有研究开仓请求。北京时间如下。

| 交易日 | 同日累计首次触线 | 原信号时间 | 当时收盘 | 本节均价 | 交易日均价 |
| --- | --- | --- | ---: | ---: | ---: |
| 2026-01-09 | 10:33 | 10:45 | 1195 | 1196.71 | 1187.06 |
| 2026-01-12 | 13:31 | 14:30 | 1242 | 1231.08 | 1220.63 |

触线时点与原信号时点不同。前者均缺无力上冲的独立证明，后者还涉及稳定确认。上述观察只记录开仓前缀，未拒绝或更改原指令。所有命中分钟的累计均价均未出现相邻持平或下降。仅凭单步方向无法拟定通用力度阈值。

2026-01-06、01-07 的 15:00，成交额反推单分钟均价分别约 1094.999927、1152.835443，对应最低价 1095、1164。两根原始金额各自保留，相关均价从该分钟起缺证。两处均在收市，先前分钟的结果保持，不以收盘价替换，不据此断言供应商原因。对其他品种或未核窗口不外推。

## 其他缺口

- [D5 周期选择](subing-original-period16.md)。2023 年首折 171 组同端交叉有 8 组方向相反，均涉及日线。焦煤另有 5 组同向。逐组保留当时可知上级背景，与本批同步完成的日线分列。没有一组证实两个周期各自达到独立开仓条件，不能用这些交叉确定同向合并或反向取舍。
- [H6 空头保护](subing-original-protection16.md)。给定短空后，2025-12-09 22:15 完成线收 1083，高于 SMA21、低于 EMA21，尚未突破入场前日高。课堂均线分支提出全平 4 手，22:16 报价超出分钟范围未成交，22:17 才清仓。原先确认的日高保护分支仍持有 4 手。两条结果均保留，不用课例替换个人规则。
- [R6 风险定仓](subing-original-capital16.md)。菜油课堂假设每手名义损失 500 元，同日费用对照后为 504 元，预算 5000 元的名义上限从 10 手变为 9 手。课图无法证明当时的下单时刻及完整事前约束，不输出可执行手数。第一期 026 的 1041–1056 秒同时提到每日 2% 与 10 万元日损 5000 元两例，仍需明确个人预算范围。

## 给定空头开仓时钟修正

独立复核发现，给定空头的内部待开意图曾把 K 线结束时间与确认时间的参数传反。现将结束时点绑定行情，确认时点绑定接收时间加一微秒。补测了延迟 3 秒才收到的情形。原账户委托从一开始就按确认时点提交，两份模拟账本均逐字节不变。修正前的[日高保护](../../output/subing-original-evidence-15/short/report-v2.json)与[均线对照](../../output/subing-original-evidence-16/protection/report-v3.json)留档，现行核验分别读取[日高 V3](../../output/subing-original-evidence-15/short/report-v3.json)与[均线 V4](../../output/subing-original-evidence-16/protection/report-v4.json)。

## 验证入口

```sh
export PYTHONPATH=.:services/quant-api:packages/quant-core PYTHONDONTWRITEBYTECODE=1
services/quant-api/.venv/bin/python -B -m pytest -p no:cacheprovider -q tests/unit/subing_original tests/unit/subing_macd/test_original_feature_profiles.py
services/quant-api/.venv/bin/python -B -m scripts.research.subing_original_verification --batch16
services/quant-api/.venv/bin/python -B -m scripts.research.subing_original_course_overlap
```
