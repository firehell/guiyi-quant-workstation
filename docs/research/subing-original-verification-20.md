# 苏冰 Original 第二十批复核

按[固定验收表](subing-original-acceptance.md)接续[第十九批](subing-original-verification-19.md)，30/40 项，75%。D7、D8、H8 均需新增独立人工证据。没有用旧例、测试答卷、已见行情或研究账户的模拟成交替代。

| 类别 | 已通过 | 未通过或缺证 |
| --- | --- | --- |
| 规则 | R1 R2 R3 R4 R7 | R5 R6 R8 |
| 因子 | F1 F2 F3 F4 F5 F6 F7 F8 | — |
| 决策 | D1 D4 D6 | D2 D3 D5 D7 D8 |
| 持仓 | H1 H2 H3 H4 H5 H7 | H6 H8 |
| 执行 | E1 E2 E3 E4 E5 E6 E7 E8 | — |

## 历史复算与独立判断分开

[3 月 2 日旧例](../../scripts/research/subing_original_follow_check.py)核对原入场、两份逐根答复、连续图上四根持有批注、一次 15m 转 30m 的批注及三个夜盘答案。使用同实月 JM2605 已开放的 181 个信号后分钟，逐次从原件重建账户和已知指标。历史数据已公开，按后续确认的规则重算只用来检查实现。以下时间为北京时间。

| 原题时刻 | 人工轨及研究成交 | 证据性质 |
| --- | --- | --- |
| 11:30、13:31 | 实量选择开多，下一物理分钟以 1088 模拟开 4 手 | 旧版模型入场弃权，独立账户保持空仓 |
| 13:45、14:00 | 均继续持有 | 两份早期逐根答复 |
| 14:15、14:30、14:45、15:00 | 均持有，15:00 后由 30m 管理 | 同一张连续图答复及另一次交接确认 |
| 21:30、22:00、22:30 | 前两根持有，最后一根清仓 | 人工接管后的三份答复 |
| 22:31 | 以 1079.5 模拟平 4 手 | 严格晚于决定的研究成交 |

重算与上述 9 个持仓时点的动作一致，含交接。这里比较的是在你当时的持仓上应用已知规则的结果。原模型未开仓，旧档 22:30 原预测也没有直接给出明确清仓动作。复核无权追改首答或改写原预测。独立一致率仍未定。

## 答复后的行为

- [入场](../../scripts/research/subing_original_entry_path.py)按[原窗口](subing-original-independent-window.md)日序取首个合格交叉。只看已登记的本人实量答复。等量不驱动下单。空仓时只走到下一道题。跨日持仓已覆盖的入场信号不再单独出题。
- [持仓](../../scripts/research/subing_original_holding_path.py)首题沿用第十八批已固定的 V2，后续按已确认的 V3 管仓规则。确认人和独立模型各自按成交更新，模型在相同人工前状态下的判断另列。交接后只在本方管理周期完成时比较。若对方更早完成，独立保存其同一时段的判断。首个研究申请尚待成交时，[原单接续](../../scripts/research/subing_original_pending_open.py)核对已消费分钟后继续，不申请第二笔。缺证、无法执行的交接和仓位尚未结清均不当作已平仓。
- [统一入口](../../scripts/research/subing_original_follow.py)先将题面行情和预测一起封存，另一步按摘要读回后只展示人工账户的已知状态与完成线。收到的原话与人工复核后动作、题面摘要和时间绑定。对照时已见、不确定、缺证分别保留。出现同一题不同答复不得覆盖。先核验前序再访问下一根。当前无独立实量首答，入口停在原题，没有研究订单和后续盲窗读取。
- [原批注页面](../../output/subing-original-evidence-17/transfer/public/review.html)仍是首题及其余校准问题的入口。保留 2027Q1，不涉及正式订单、现役策略或 Candidate。


## 复算入口

```sh
export PYTHONPATH=.:services/quant-api:packages/quant-core PYTHONDONTWRITEBYTECODE=1
services/quant-api/.venv/bin/python -B -m scripts.research.subing_original_follow
services/quant-api/.venv/bin/python -B -m scripts.research.subing_original_follow_check
services/quant-api/.venv/bin/python -B -m scripts.research.subing_original_verification --batch20
services/quant-api/.venv/bin/python -B -m pytest -p no:cacheprovider -q tests/unit/subing_original tests/unit/subing_macd/test_original_feature_profiles.py
```

第一条仅检查已登记的进度。第二条仅复算公开旧例。第三条按固定分母重核前序证据、两份第十九批实月报告和 3 月 2 日持仓复算摘要。登记真实答复后，研究入口由 `capture()` 封存下一题，仅在读回成功后以 `render(sha256)` 生成题面。未答、答复不确定、已看过后续和输入不足时，保留各自状态。

独立复核发现开仓单终止且未成交后不能继续下一题。已修复并加入回归。只有从原申请逐分钟重放确认订单终止、两个研究账户均无成交、仓位及待办，才允许按最后已读时刻继续。此类记录进入 `unfilled`，不进入 `completed`。持仓已跨越后续入场题时，逐日记录并跳过清仓成交时刻及以前的信号。独立仓与人工仓的管理历史一旦分歧，即便当前手数再次相同，也不能自动恢复为同路径一致。

本地第四条命令共 704 项通过。累计复核为 30/40，剩余 10 项中至少还需 6 项。旧例 9 个管理时点，原独立模型成交 0，新增可计分项 0。独立窗口等待批注 04 中的 N2。
