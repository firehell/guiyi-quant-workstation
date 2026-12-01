# 策略中心设计

## 功能归属

负责策略目录、能力、绑定、授权、运行证据及结果引用的只读解释。牛哇参考交易由 ReferenceTrading 配对；苏冰与火天账户变动由各自原账本或柜台证明。

现行依据：[strategy-center](../../../openspec/specs/strategy-center/spec.md) · [reference-trading](../../../openspec/specs/reference-trading/spec.md) · [StrategyCenterPage.vue](../../../apps/quant-web/src/pages/workstation/StrategyCenterPage.vue)。

## 上下游依赖

从已登记策略的所属领域适配器读取并引用已保存的参考交易修订、Paper run 和 SimNow 采样。行情页接受参考动作定位；模拟交易页接受有身份的账户证据；回测中心自行核验策略组合资格。

## 版本覆盖范围

`strategy-center/vX.Y.Z`。沿用策略中心组件版本，覆盖目录和适配器输出、跨中心定位语义及页面。公式、profile、参考模型和账户策略沿用其独立版本；目录升级不能给既有结果重贴标签。 整站采用与运行身份按[组件归属和发布规则](../../center-designs.md)核对。

## 第一批交付

在策略详情为牛哇 CLOSED 记录提供入场、出场两个入口，OPEN 只提供已有端点；为火天与苏冰的运行摘要提供按原来源打开的入口。按目录实际登记的身份显示可用范围和缺项；研究型策略如已有归档 Run，仅链接对应回测证据。

## 盘中与休市交接

只读目录、结果适配和页面可盘中交接。涉及公式或计算状态变更须先验证独立语义版本；影响现役消费者且共享合同不兼容时，整组休市交接。 以[现行部署合同](../../../deploy/README.md)的受影响服务、兼容性和现场预检为准。

## 真实业务验收

选同一笔牛哇归档参考交易，对照两次跳转的标记 ID、时间和参考价；再打开一条苏冰或火天已有运行摘要，核对原 run 或柜台采样身份。无账户证明的策略状态仍可单独查看。 验收时保留所选原记录身份、实测结果及缺项。以下[验收场景](specs/strategy-center/spec.md)为待实现要求。
