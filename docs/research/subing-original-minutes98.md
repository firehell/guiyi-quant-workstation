# 第98批 · 15品种实月分钟离线原件

第97批确认的2023全年和2024年一季度，按第44批产品注册、S05主力分钟指纹、第47批82个实月周期段和52个旧腿日冻结目标。通过本机回环 MDS 的只读事务读取已存在的 Canonical 1m。每段先核交易日日历和rank1。只在该段固定交易日查询实月分钟，逐根对照实际小节、交易日和端点。旧腿另核上一交易日主力和当日新主力，并复验第47批记录的当日权威分钟时钟摘要。缓存只保留当前段，完整段按内容寻址独立压缩保存。资料仍不涉及自主信号、委托或账户程式变更。

## 实际复取与离线验证

| 核验项 | 2023 | 2024年一季度 |
| --- | ---: | ---: |
| 主力实月段 | 61/61 | 21/21 |
| 主力合约日 | 3,174 | 870 |
| 主力原生1m | 1,055,070 | 281,430 |
| 完整正式旧腿日 | 6/46 | 0/6 |
| 完整正式旧腿原生1m | 2,070 | 0 |
| 主力通用逐单上限缺证日 | 2,272 | 58 |

82个主力段和6个已有正式旧腿日的价格、量、成交额、持仓量及包含这些字段的原始记录指纹全部与固定原件一致，88项 Canonical 来源指纹也一致。正式旧腿为JM、TA各3日。其余46日按实月、日期和新主力逐笔记录为 `DATASET_OR_PARTITION_MISSING`，这两窗各缺40、6日，Plus时段与结构旁证未进入原件。已恢复分钟的TA2305（2023-04-11）和TA2309（2023-08-15）旧腿仍缺通用逐单上限证据。

主力分钟、时段和按日条款可以按品种交易日离线恢复。费率、涨跌停、逐日结算与日内市场报价分属独立事实。带日期的结算与交易条款沿用第97批归档，历史首次可知时间仍无逐日原证。成交额原样保留，不能据此把缺据或异常的成交额纳入自主VWAP判断。本批证实的是输入覆盖，E8仍缺全范围旧腿、部分下单限额和自主Original共享执行。

- [2023内容寻址清单](../../output/subing-original-98/minutes/2cb208ad7f090fabec895c5c9c59cdf7b68fa7301393f6f750c18350cb6c1727.json)
- [2024年一季度内容寻址清单](../../output/subing-original-98/minutes/51cbdd5bc0587b5b61d9f4a2ef83c764cb07a72bac5ecc5b91ddbe5ddb7033f8.json)
- [第97批覆盖口径](subing-original-universe97.md) · [第47批旧腿对照](subing-adaptive-roll47.md)

## 复用

`read_day(PINS[window], product, trading_day, role='rank1')` 读一个品种日的原始记录、会话窗口和带日期的条款。`restore_day(...)` 将记录恢复为现有 `CanonicalBar` 与 `SessionWindow` 类型。批量使用时先加载并核验一个段，再对段内日记录调用 `typed_day(record)`，一次解压即可。旧腿读取显式指定 `role='outgoing'`，对应归属维持旧实月。遇未验证日时拒绝并保留配套清单中的原始诊断。数据包位于清单同目录的 `segments/`，离线核验使用内容SHA、段范围、全部端点、逐日条款及旧来源指纹。

```sh
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=.:services/quant-api:packages/quant-core \
  services/quant-api/.venv/bin/python -B -m scripts.research.subing_original_minutes98 \
  --verify 2cb208ad7f090fabec895c5c9c59cdf7b68fa7301393f6f750c18350cb6c1727 \
  --verify 51cbdd5bc0587b5b61d9f4a2ef83c764cb07a72bac5ecc5b91ddbe5ddb7033f8
```

### 从分钟回到决策

[逐段复算](../../output/subing-original-98/origin/88e837cb14dab0877050ee225e06934ae9f05209c728c437f320baa2194b93af.json)把82个主力实月段全部接回[第97批时钟](subing-original-clock97.md)。按各实月权威盘段将 1,336,500 根原始分钟重聚为 89,100 根 15m、46,572 根 30m 和 27,476 根 60m。163,148 根派生线的时点、交易日、开高低收量及含成交额和持仓量的行情指纹逐根相同。4,044 根日线继续直接用已封存的正式日线。

预热沿用第47批同实月上市前缀。每段从头按原公式逐根核对 EMA21、DIF、DEA、柱值、斜率、量比和因子就绪状态，质量中断即重置。四周期 12,734 个交叉的实月、方向、交点、来源、交易日和确认时钟全部匹配。此验证覆盖行情到信号，成交所需的旧合约、逐单限制与其他条款另验。可执行 `python -B -m scripts.research.subing_original_origin98` 离线重建，环境与上文相同。
