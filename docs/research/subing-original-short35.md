# 苏冰 Original 第 35 批空头独立对照

本批六张新题已出。焦煤 30 分钟、焦煤 60 分钟、纯碱 30 分钟各两张。逐张按空仓作答，选择交点位置、实量动作和假设等量动作。以前见过图、后续走势或模型判断，可标记已见。也可跳过或选不确定。全部处理后，点击「复制汇总」并粘贴回对话。 [六题答题页](../../output/subing-original-evidence-35/short/public/review-35.html)

取样规则于北京时间 19:14:40 登记，19:14:45 封存六题预测，19:14:49 核验并出图。题目完成于 2023 年 1 月 3 日至 2 月 24 日，最早一张使用同一原件中 2022 年 12 月 28 日起的既有前序行情。排除了 C3–C5、K、U 组的已知显示上下文、公开 08/09 图和 A33 的覆盖日期。六题互不共享上下文交易日。因更早的历史展示记录可能不完整，答题页保留了「已见」标记。 [取样约定](subing-original-short35-protocol.md) · [公开回执](../../output/subing-original-evidence-35/short/public/receipt.json)

独立进程读回并复算，题页不含预测字段。使用隔离 Chromium 会话验证首图加载、未填禁用确认、跳过、刷新恢复、标为已见、六题汇总及复制内容。测试答案只留在临时浏览器，人工答复尚待收集，D8 继续待验。该组使用已开放的历史首折，检验人工作答相对封存预测的独立性，不能作为样本外或前向结果。 [复算入口](../../scripts/research/subing_original_short35.py)

```sh
export PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=.:services/quant-api:packages/quant-core
services/quant-api/.venv/bin/python -B -c "import site; site.addsitedir('/opt/anaconda3/lib/python3.13/site-packages'); import sys, runpy; sys.argv = ['subing_original_short35', 'verify']; runpy.run_module('scripts.research.subing_original_short35', run_name='__main__')"
```
