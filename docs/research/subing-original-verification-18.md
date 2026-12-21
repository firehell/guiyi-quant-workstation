# 苏冰 Original 第十八批复核

[固定验收表](subing-original-acceptance.md)沿用[第十七批](subing-original-verification-17.md)的 30/40 项，75%。至 90% 仍差 6 项。当前能从已有原件回放下一步，新增真实人工答案为 0，独立一致率未定。没有读取 4 月 14 日首题以后的行情，也没有用模拟回答推进窗口。保留 2027Q1。现役策略、账户、Candidate 无变更。

| 类别 | 已通过 | 未通过或缺证 |
| --- | --- | --- |
| 规则 | R1 R2 R3 R4 R7 | R5 R6 R8 |
| 因子 | F1 F2 F3 F4 F5 F6 F7 F8 | — |
| 决策 | D1 D4 D6 | D2 D3 D5 D7 D8 |
| 持仓 | H1 H2 H3 H4 H5 H7 | H6 H8 |
| 执行 | E1 E2 E3 E4 E5 E6 E7 E8 | — |

## 一次回传与独立判分

[原集中页面](../../output/subing-original-evidence-17/transfer/public/review.html)未变。[回传入口](../../scripts/research/subing_original_owner18.py)核对批次、时间、已填与未填分组、题号、实量和替代量档。只有本人明确回传的原文按摘要和收到时刻登记。程序不读取浏览器草稿。摘要证明文件未改，提交人及独立性仍需结合原消息确认。原题可分次作答，相同内容只保留首答时刻。改变首答的内容必须作为新校准另行处理。自由文本留给核对，不自动改规则。

- [04、05 判分](../../scripts/research/subing_original_blind_score18.py)分开列近远、实量和等量。04 的 N2 决定这笔交易。05 固定严格原版、受限推断、镜像假设三列，不择优。已见、跳过、不确定、缺行情和未答均独立记录。只有人工明确的独立答案与齐备行情能进入分母。模型弃权仍进分母。全部跳过只能算处理完，不能算已有独立判断。
- 04 的规则栏和 06 的自由批注只进入待核清单。07 历史图仅用于校准。未答时不披露对应判断。04 同图任一项已见，整图排除，备注待核和分次回传时保持排除。
- [接续入口](../../scripts/research/subing_original_continue18.py)只处理已登记的独立首题。实量选择观察或放弃，按[第七批窗口](subing-original-independent-window.md)逐日扫描到下一题即停止。实量明确开多，才允许[四手研究回放](../../scripts/research/subing_original_blind_holding18.py)核对下一物理分钟和第一道 15 分钟持仓题。模型没有自行开仓时，持仓题仅属于给定仓位。未成交、资料不足或退出未决时，不凭空生成下一题。封存和出图分步，出图仅复读已锁原件。

## 已验范围

- [旧例持仓回归](../../tests/unit/subing_original/test_original_blind_holding18.py)使用已开放的 3 月 2 日原件。11:30 收到信号，13:31 人工选择对应的研究账户模拟开多 4 手，价 1088，13:45 停在第一道持仓题。独立模型账户没有成交。首次判断、重放、复验和旧档一致。旧例不进入新窗分母。
- [无仓接续回归](../../tests/unit/subing_original/test_original_continue18.py)仅使用先前开放的开发档。3 月 18 日起保留所有无信号日及休市日，到 25 日出现首题即停止。26、27 日不会被取用。重复运行复读已封原件，摘要错配拒绝继续。
- [量档独立复算](../../scripts/research/subing_original_calibration18.py)由 35 个训练交点和 19 个开发交点逐项核对两种参照范围，共 108 组。19 个同日已答候选端点排除，公开三张图共 18 个判断。A9 和 A15 的同一张图在 85,899 手观察、87,670 手开多，中间 1,770 个整数手数没有直接答案。单用价格形态不能同时解释该图的两种动作。只取等量且同环境，限更早图可复现 3/12，整图留出可复现 7/12，其余弃权。此对照不能代替缩量边界。

尚未实测新窗下一步、未取得独立人工开与不开、跨品种空头或完整持仓链。后续仍逐根封存，需按各根的实际批注和成交回报推进。D2、D3、D5、H6、R5、R6 仍需适用规则证据，D7、D8、H8 需独立答案，R8 未冻结。

## 只读复核

```sh
export PYTHONPATH=.:services/quant-api:packages/quant-core PYTHONDONTWRITEBYTECODE=1
services/quant-api/.venv/bin/python -B -m scripts.research.subing_original_owner18
services/quant-api/.venv/bin/python -B -m scripts.research.subing_original_verification --batch18
services/quant-api/.venv/bin/python -B -m pytest -p no:cacheprovider -q tests/unit/subing_original tests/unit/subing_macd/test_original_feature_profiles.py
```

累计复核保留第十八批空答卷状态。回传入口单独报告当前已登记答案。本机工作站虚拟环境不含 Matplotlib，系统 Python 缺少工作站依赖。两边均为 3.13，使用以下临时进程环境验证两类 PNG，不改全局配置。

```sh
MPLCONFIGDIR=/private/tmp/subing-original-mpl PYTHONDONTWRITEBYTECODE=1 \
PYTHONPATH=.:services/quant-api:packages/quant-core:services/quant-api/.venv/lib/python3.13/site-packages \
python3 -B -m pytest -p no:cacheprovider -q tests/unit/subing_original/test_original_continue18.py tests/unit/subing_original/test_original_blind_holding18.py
```

定向复核包括项目环境下第十八批 64 项，以及上述绘图环境重跑其中 9 项。临时浏览器另以“不确定”、跳过及多行测试备注核对 04 至 07 四栏的实际汇总文本。8 个字段原样读回，只运行格式解析，不进入登记、判分或行情入口。
