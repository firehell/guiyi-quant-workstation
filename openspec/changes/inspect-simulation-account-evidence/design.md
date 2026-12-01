# 模拟交易中心设计

## 功能归属

中心负责仿真账户证据的只读导航、完整性和对账展示。SimNow 沿原生四段读回；新增的 Paper 入口直接引用苏冰原有共享组合工作台及 PortfolioJournal；账本仍由原领域提交。

现行依据：[simulation-center](../../../openspec/specs/simulation-center/spec.md) · [SUBING_DEVELOPMENT_MODEL.md](../../../docs/SUBING_DEVELOPMENT_MODEL.md) · [readback.py](../../../services/quant-api/app/simulation_center/readback.py)。

## 上下游依赖

上游为已保存的 SimNow 采样及委托成交，以及苏冰已提交的 run/序号。向策略、运行总览、复盘和研究提供按来源隔离的引用。页面访问不建立柜台连接、派单或恢复订阅。

## 版本覆盖范围

`simulation-center/vX.Y.Z`。沿用模拟交易中心版本，覆盖证据导航和对账展示；Paper 账户身份、共享资金口径、账本序号与 SimNow 账户、宿主和采样代次独立。旧快期归历史证据。 整站采用与运行身份按[组件归属和发布规则](../../center-designs.md)核对。

## 第一批交付

增加按源打开账户证据的入口。SimNow 看交易日、采样代次、资金/持仓/委托/成交完成状态和最近完整记录；Paper 直接定位原组合、run 和最后提交序号。可证明变化时展示其原生关联。

## 盘中与休市交接

只读查询可在 API/Web 兼容时盘中交接。账户宿主、柜台会话、消费者或账本写入路径变化先核对接管、未决委托、排空和连续性；须休市的接管在原生预检通过后执行，提交未知先读回。 以[现行部署合同](../../../deploy/README.md)的受影响服务、兼容性和现场预检为准。

## 真实业务验收

取一次既有完整 SimNow 样本核对四段、账户及交易日；取一次苏冰已提交序号核对同一共享组合。已有持仓变化时追原生成交；尚无变化时验证已核验的空状态，成交归因单列待自然样本。 验收时保留所选原记录身份、实测结果及缺项。以下[验收场景](specs/simulation-center/spec.md)为待实现要求。
