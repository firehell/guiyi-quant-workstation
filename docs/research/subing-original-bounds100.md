# 第100批逐日委托数量证据

固定复查第99批十五品种2023年及2024年一季度的缺项。只接受受审条款直接给出的同一实月、交易日和订单类型。一日累计开仓手数、单笔市价手数与未指定订单类型的通用上限分别保存。旧腿仍需自己的盘段和分钟证明。本批读取封存清单与条款，范围内不需要读取分钟价格。

## 结果

| 窗口 | 通用逐单上限缺证 | 新核实市价专用上限 | 仅有限价证据 | 仍缺市价上限证据 | 另缺旧腿分钟 |
| --- | ---: | ---: | ---: | ---: | ---: |
| 2023 | 2,274 | 86 | 43 | 2,145 | 40 |
| 2024年一季度 | 58 | 0 | 0 | 58 | 6 |
| 合计 | 2,332 | 86 | 43 | 2,203 | 46 |

- **LC2401** 的广期所受审市价条款覆盖94个实月主力交易日，2023-07-21至12-07。每笔市价最多1,000手，开仓每笔至少1手。其中7-21至11-27的86个交易日缺通用列，市价条款可独立使用，日累计开仓上限仍缺证。11-28至12-05的6日累计开仓上限是10,000手，12-06至12-07的2日是2,000手。这8天已有通用上限，未重复计入新增覆盖。[第44批原件复核](subing-adaptive-portfolio44.md) · [受审广期所条款](../../services/quant-api/app/backtest_center/inputs/gfex-lc2401-listing-through-20261202.json)
- **EC2404** 的43个缺口是2023-08-18至10-25。既有合约及日期专用 Plus 路径采用限价委托，1,000手是日累计开仓额度。这43日无可用的市价凭证，在市价执行中继续锁住。[受审上期能源条款](../../services/quant-api/app/backtest_center/inputs/ine-ec2404-official-order-terms.json) · [限价限定](../../services/quant-api/app/backtest_center/ec_transition.py)
- 这2,332个缺口涉及45个实月。Plus 的两类受审登记只精确命中LC2401和EC2404。2024年一季度剩余58日均是SC，两笔有分钟却缺逐单上限的旧腿是2023-04-11的TA2305和2023-08-15的TA2309。全窗共有2,246个日期在市价路径仍不可执行或缺证，另有46个旧腿分钟缺项。第99批完整共享账户仍阻断。[第99批固定全窗证据](subing-original-shared99.md)

`market_bounds()`读取受审映射。`resolve(contract, trading_day, 'MarketOrder', bounds)`只接受交易会话已经确定的交易日期，提供逐单上限与独立累计开仓上限。它不作夜盘自然日转换，调用方须使用已核验的交易日。通用上限列和第99批封存保持原值。

使用同一环境复算，`--details`可查看逐日证据。报告摘要为 `98b7d0921cfe6bd6267f80dea9af4f2191cfe3a70d9483d51e5c175e813b6368`。

```bash
PYTHONPATH=services/quant-api:packages/quant-core services/quant-api/.venv/bin/python -m scripts.research.subing_original_bounds100
PYTHONPATH=services/quant-api:packages/quant-core services/quant-api/.venv/bin/python -m pytest -q tests/unit/subing_original/test_original_bounds100.py tests/unit/subing_original/test_original_shared99.py
```
