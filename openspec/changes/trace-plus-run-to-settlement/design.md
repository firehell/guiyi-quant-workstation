# 回测中心设计

## 功能归属

负责策略组合资格、Plus 原生数据就绪、Run 固定输入、历史委托成交、日结算与实验执行。历史成交只在所属 Run 内解释。

现行依据：[backtest-center](../../../openspec/specs/backtest-center/spec.md) · [plus_inputs.py](../../../services/quant-api/app/backtest_center/plus_inputs.py) · [plus_reconcile.py](../../../services/quant-api/app/backtest_center/plus_reconcile.py)。

## 上下游依赖

使用策略所属领域的固定公式及配置。盘后数据包更新可依赖 Market 归档与 rank1 证明；正式 Run 只用核验过的 Plus 本地数据和执行接口。向复盘提供研究对照，向研究中心提供已发布 Run、实验成员及原生结算。

## 版本覆盖范围

`backtest-center/vX.Y.Z`。沿用回测中心版本，覆盖准入说明、Run 查询和回放。引擎、数据包、策略、风险及成交成本政策分别锁在 Run 上。改进页面后旧 Run 继续展示原输入；旧 P3/P4 仍保留原资格。 整站采用与运行身份按[组件归属和发布规则](../../center-designs.md)核对。

## 第一批交付

先用已有资格的一组牛哇趋势策略、物理合约和窗口，贯通收益回撤日到原生结算、费用、当日逐笔或未平仓估值，再到该 Run 自身的图窗。对数据包缺分钟和旧修订不可取回分别给出原因。

## 盘中与休市交接

详情与兼容性改进可盘中交接，涉及 Worker 或数据包切换先检查在途任务、队列与原子发布条件。孤立回测任务占用等任务边界；若与须休市的共享服务同批，再走休市整组流程。 以[现行部署合同](../../../deploy/README.md)的受影响服务、兼容性和现场预检为准。

## 真实业务验收

选择一个已发布且有回撤的真实 Plus Run，原日结算、逐笔与估值能解释当日变动；按相同输入显式重跑时生成关联 Run，并核对原生数值。原包缺失则验证不可复算分支，正向重跑仍待有完整包的样本。 验收时保留所选原记录身份、实测结果及缺项。以下[验收场景](specs/backtest-center/spec.md)为待实现要求。
