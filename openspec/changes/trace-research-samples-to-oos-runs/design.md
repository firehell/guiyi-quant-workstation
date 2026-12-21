# 统计与研究中心设计

## 功能归属

负责问题定义、样本资格、分组统计、方法与结论、样本外方案和引用。正式实验交回测中心执行，原账户估值和交易证据依来源读取。

现行依据：[statistics-research-center](../../../openspec/specs/statistics-research-center/spec.md) · [backtest-center](../../../openspec/specs/backtest-center/spec.md) · [inputs.py](../../../services/quant-api/app/research_center/inputs.py)。

## 上下游依赖

读取 MDS/Quant Core 可用特征、已发布 Run、策略领域参考、账户原生证据、复盘案例。不同来源分列；人工确认后的实验返回原实验/成员 Run 身份。AI 草稿可引用以上结果。

## 版本覆盖范围

`statistics-research-center/vX.Y.Z`。沿用统计与研究中心版本。研究方法、样本快照、切分和结果各有身份；更改分组或样本资格创建新分析，新组件不能重释旧报告。 整站采用与运行身份按[组件归属和发布规则](../../center-designs.md)核对。

## 第一批交付

用已有牛哇趋势合格 Run 检验一个问题：BUILD 当时日周方向同向的一组与其余可分类组，在相同成本政策下表现有何差异。缺当时周线、跨合约标签和缺成本分别列为排除；先给描述结果，再由用户确认样本外实验。

## 盘中与休市交接

已发布研究展示与兼容查询可盘中交接。Worker、依赖锁及迁移先核验在途研究与原子发布；纯离线计算沿隔离环境。若和须休市的共享运行变更同批，服从整组窗口。 以[现行部署合同](../../../deploy/README.md)的受影响服务、兼容性和现场预检为准。

## 真实业务验收

取一个已发布 Plus Run，核对可分类、排除和实际使用的样本；从一个反例追到原交易与当时可知特征。按事前切分确认一个样本外实验，再从结果查回实际成员 Run。样本或资格不足时保留缺项，不能据此宣布实验通过。 验收时保留所选原记录身份、实测结果及缺项。以下[验收场景](specs/statistics-research-center/spec.md)为待实现要求。
