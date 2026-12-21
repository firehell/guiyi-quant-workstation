# 苏冰 Original 第 31 批持仓复算

[批注 15 的 B19](../../output/subing-original-owner-review/3afe89314cce84074018950d0404d2ae8da95a4d52a1e44bf8e93e4c31a27612.txt)确认统一按收盘严格越过管理均线执行，并保留原个案。[离线持仓规则](../../packages/quant-core/guiyi_quant/subing_original_holding31.py)以主管周期完成线的精确收盘和 EMA21 比较。多头收盘低于均线全清，空头沿既有前高与均线规则在收盘高于均线时全清。相等时没有均线退出，即使价格到最小变动价位或图上四舍五入后看起来一样，也用原数值比较。

已成立的全清保留。同根主管均线全清可覆盖尚未成交的减仓，手数取可对账余仓。最后一手遇单独反叉仍等待主管均线。缺少完成线、均线或有效交接前缀时不建立 B19 义务。筹备周期交接时仍用原主管完成线，完成接管后才改用新周期。义务建立后等待合法物理分钟回执，期间账面保持实际余仓。

## 4 月 14 日已答首笔

| 证据 | 北京时间与结果 |
| --- | --- |
| 封存人工路径 | 09:16 模拟开多 4 手，09:46 减 1。10:15 人工按贴线再减 1，10:31 以 1062.5 模拟成交。10:45 人工清余 2，10:46 以 1062.5 模拟成交。 |
| 原封模型 | 给定人工当时仓位的五次判断为 4 同 1 异，分歧在 10:15 的清 3 对人工减 1。自主模型仍空仓，五次均无可比模型持仓。 |
| B19 答后复算 | 保留给定入场和第一次减仓。10:15 收 1063，EMA21 为 1063.084762，生成全清 3 手。休市后首根合法分钟 10:31，以 1062.5 模拟平 3 手、费 19.125。10:45 该复算分支已空，原个案的清 2 回执独立保留。 |

[复算程序](../../scripts/research/subing_original_holding31.py)只读取已答首笔的五道题和终态，另开模拟账本回放 B19。10:15 从待成交断点恢复得到同一成交、仓位和账本。B15、B16 至 B20、两张多头高位死叉及 S5–S9 空头与接管沿已验证旧版本做实月回归。新入口另用定向测试核对同根、未成交、最后一手和接管边界。原封评分及第二笔独立持仓路径保持原状。

```sh
export PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=.:services/quant-api:packages/quant-core
services/quant-api/.venv/bin/python -B -m scripts.research.subing_original_holding31
services/quant-api/.venv/bin/python -B -m pytest -q -p no:cacheprovider \
  tests/unit/subing_original/test_holding31.py tests/unit/subing_original/test_holding30.py
```
