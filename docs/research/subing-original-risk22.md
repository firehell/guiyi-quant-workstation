# 苏冰 Original 第 22 批风险与定仓

本人 P6、P7 和两次补答明确了初始保护、定仓、日损和连亏恢复。初始保护使用开仓周期的 EMA21，多单减 15 点，空单加 15 点。按实月最小委托手数乘 4，计入费用和滑点。未平仓浮亏达到日初权益的 5% 时全清。按品种记录已平整笔扣费后损益，三笔连亏暂停，跨交易日后出现有效机会才恢复。 [固定验收表](subing-original-acceptance.md) · [第一次补答](../../output/subing-original-owner-review/067e76eb4f9fa9d51b848cc24d6b184e7a7cdff269ae8bb2255fe1f7a07b6a1e.txt) · [第二次补答](../../output/subing-original-owner-review/44cff6dea2d889ab52dcfddb57a8bd2aa1e0bf4c2fd5899ca5e3eabcd4431705.txt)

## P6 保护与整手

使用当时最新的同实月、同周期完成线。保护触发价保留 EMA21 算出的原值，可以落在两个 tick 之间。风险测算将长仓估计退出报价向下取合法 tick，短仓向上取，再计入双侧不利滑点、开仓费及平仓与平今费中较高者。报价超出当日涨跌停时，程序保留触发位并等待合法执行证据。估算仅覆盖指定价格和费用。

目标手数从当时可知的同实月最小委托手数计算。缺最小手数时等待原件。P6 未另设固定单笔金额，P1 在调用方另有明确可承受亏损约束时适用。资金需与同一账户、账本及时点相符。目标超出明确执行或资金约束时保持原目标并拒绝该数量。 [P1](subing-original-owner-calibration.md) · [已有定仓计算](subing-original-capital16.md) · [新入口](../../packages/quant-core/guiyi_quant/subing_original_risk22.py)

## P7 日损、连亏与恢复

日初权益取该交易日首根更新前的账本。按各未平仓头寸计价，开平费用和当日已实现损益不进入浮亏分子。到线保留全账户清仓义务和待撤开仓，逐时点依据实际账户读回。缺持仓、待单或结清证明时保留锁，触线当日禁止新开。

连亏按品种及整轮扣费后净损益累计。部分减仓、被拒开仓和浮亏不作为整轮。暂停品种只在权威的后续交易日、有效会话内出现当前最新完成端点的独立机会，且旧仓与该品种待单已结清时，允许重新审查。其他品种持仓与普通待单不妨碍这项复核，全账户日损仍优先。

## 已开放账本复算

重放 JM2605 的 14,715 根分钟、11 次旧请求、22 笔旧模拟成交和 9 个完整轮次。11 次请求开多，同期最小委托量均为 1 手，P6 目标均为 4 手。按当根 15m EMA21 减 15 的触发位、实月合法报价、双侧各 1 跳及当日费率，估算每笔合计损失 4,017.564 至 9,298.716 元。原账本 9 笔开仓成交、2 笔因报价越界拒绝，按旧策略身份重建。第三轮扣费净亏于北京时间 2026-01-09 11:17 的最后一次退出成交后可知。未核出可作为 P7 独立恢复的事前机会。

43 个交易日的 5% 清仓线介于 48,678.8324 与 50,000 元。最深未平仓浮亏为 2026-01-13 交易日的 6,360 元，当日阈值为 49,573.4153 元，全窗没有触发。旧专项一手的 5,000 元对照仍保存在档案的研究比较字段，原账本无新增动作。最小量、保护方向、费用和风险限额的规则已具备 R6 定仓复算条件。R5 的日损、连亏和恢复已落实，开盘追价和收市前继续持仓的未决场景仍按原验收记录。 [最新版逐笔复算](../../output/subing-original-evidence-22/risk/report-v3.json) · [首次封存](../../output/subing-original-evidence-22/risk/report.json) · [开盘与尾盘口径](subing-original-verification-19.md)

```sh
PYTHONPATH=.:services/quant-api:packages/quant-core services/quant-api/.venv/bin/python -B -m scripts.research.subing_original_risk22
PYTHONPATH=.:services/quant-api:packages/quant-core services/quant-api/.venv/bin/python -B -m pytest -q -p no:cacheprovider tests/unit/subing_original/test_original_risk22.py
```
