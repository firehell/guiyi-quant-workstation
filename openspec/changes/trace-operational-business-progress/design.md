# 系统运行中心设计

## 功能归属

负责 `/workstation` 需关注事项和 `/system#runtime` 系统诊断。按源展示部署身份、进程、最近心跳、最近成功处理的业务端点和影响范围；账户与数据详情归各自中心。

现行依据：[workstation-ui](../../../openspec/specs/workstation-ui/spec.md) · [OperationsPage.vue](../../../apps/quant-web/src/pages/workstation/OperationsPage.vue) · [DataSystemPage.vue](../../../apps/quant-web/src/pages/workstation/DataSystemPage.vue)。

## 上下游依赖

读既有 Runtime health、服务绑定、任务回执和领域只读摘要。数据异常传给数据中心同一合约窗口，账户异常指向对应来源；工作台继续提供导航和页面容器。

## 版本覆盖范围

`system-operations-center/vX.Y.Z`。新增独立组件身份，首个实现应提供单一版本声明、随构建或 API 可读的版本，并纳入整站采用记录。部署控制器属于应用，数据质量算法属于 Market Foundation。 整站采用与运行身份按[组件归属和发布规则](../../center-designs.md)核对。

## 第一批交付

先接入盘后归档与苏冰共享 Paper 两类已有业务水位；区分进程存活、预期推进时间、最后成功点和来源不可用。其余任务可沿同一展示方式逐项接入。

## 盘中与休市交接

只读聚合与诊断页可盘中交接。部署器、服务绑定、接管协议或共享 health 合同如影响运行服务，依现役绑定预检；不兼容批次在休市窗口整组交接。 以[现行部署合同](../../../deploy/README.md)的受影响服务、兼容性和现场预检为准。

## 真实业务验收

用一次已有归档任务记录或 Paper 消费中断记录，从总览点到源详情，比对源交易日、最后成功端点或账本序号；再查休市等待状态，确认页面不会用当前时钟制造积压。 验收时保留所选原记录身份、实测结果及缺项。以下[验收场景](specs/system-operations-center/spec.md)为待实现要求。
