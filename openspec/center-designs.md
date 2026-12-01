# 八个功能中心的首批设计

本次在 `develop` 的 `2dc607a7f` 上核对既有合同、路由、版本声明与本地组件 tag。下表八项分别存放在独立 OpenSpec change 中，可分别验证、实施和归档。这里记录本轮的设计取舍；当前部署仍查 [STATUS](../STATUS.md) 与现场读回。

| 开发顺序 | 设计 | 首批交验对象 | 独立版本线 |
|---|---|---|---|
| 1 | [数据中心](changes/expose-contract-data-coverage/design.md) | 物理合约 60m 缺口与同段完整窗口 | `market-foundation`（沿用） |
| 2 | [系统运行中心](changes/trace-operational-business-progress/design.md) | 一次业务中断或归档进度记录 | `system-operations-center`（拟新增） |
| 3 | [行情中心](changes/locate-market-chart-evidence/design.md) | 一张可定位原端点的行情图 | `market-center`（拟新增） |
| 4 | [策略中心](changes/link-strategy-results-to-source/design.md) | 一笔归档牛哇参考交易 | `strategy-center`（沿用） |
| 5 | [回测中心](changes/trace-plus-run-to-settlement/design.md) | 一个已发布 Plus Run 的回撤日 | `backtest-center`（沿用） |
| 6 | [模拟交易中心](changes/inspect-simulation-account-evidence/design.md) | 一份 SimNow 完整样本与一个 Paper 序号 | `simulation-center`（沿用） |
| 7 | [交易复盘中心](changes/connect-journal-observations-and-decisions/design.md) | 一次主动放弃与一笔有成交的案例 | `trade-journal-center`（沿用） |
| 8 | [统计与研究中心](changes/trace-research-samples-to-oos-runs/design.md) | 一次带样本和反例的分组研究 | `statistics-research-center`（沿用） |

## 三处归属复核

| 用同一条业务路径检查 | 唯一事实与交接方式 | 版本归属举例 |
|---|---|---|
| **数据 ↔ 行情**：在 60m 图上发现缺口 | 行情传递原合约、交易日、周期和端点；数据用 MDS、映射及 Session 解释输入质量。图层因预热不足不可用时，由计算领域提供原因并由行情展示。系统总览只链接该诊断。 | 改质量判定或查询升 Market Foundation；仅改图上入口升行情中心。更改双方的查询合同则分别核对消费者。 |
| **行情 ↔ 个人工作台**：从一笔参考交易定位开平两端，再保存原图 | 行情拥有市场内容、来源标签和端点解析。工作台继续拥有全站导航、自选、布局、图层偏好、跨页上下文与观察捕获。复盘中心经原有接口原子保存文字、原图和来源。共享页面可以承载不同职责。 | 改端点定位升行情中心，改四图布局或保存交互升 workstation-ui，改渲染或指标算法分别升 Quant Chart/Core，改观察存储升复盘中心。 |
| **策略结果 ↔ 账户事实**：从动作查证是否有成交 | ReferenceTrading 保存牛哇参考交易，策略中心展示和传递准确引用。苏冰 Paper 按共享组合、run、账本序号查询；SimNow 按账户和原生采样、委托成交查询。复盘按来源人工归案，研究将参考、历史 Run 与各账户分组。 | 目录或结果链接升策略中心；仿真证据展示升模拟交易中心。改变公式、执行政策或账本语义时单独演进其版本，原身份保留。 |

## 依赖与交付顺序

数据查询与系统运行诊断先界定互相传递的身份，各自可独立读源；行情和策略复用同一笔归档记录验收。回测使用领域公式与已核验的本地 Plus 输入，实际执行无需 Market 在线。模拟交易读取已有账户源，与回测可并行。复盘可从纯观察起步，研究可从已发布 Run 起步。研究确认后的新实验回到回测中心，保持原研究与新 Run 的关联。

## 独立版本与发布窗口

- 六条版本线沿用现有组件，拟新增的两条在各自首个实现建立单一版本声明及可读的构建/接口身份。发布核对组件 annotated tag、受测提交、应用采用版本与实际服务绑定。在版本来源不一致时显示各自来源并核对。工作台、Quant Core、Quant Chart 继续独立版本管理。只给本次确有独立变更的组件发新 tag。
- 每批按整站应用锁定采用版本。编码、构建和离线验证可在盘中进行；兼容的只读页面或查询经预检只交接受影响服务。Worker 换版需核对在途任务，账户接管需核对原生读回及未决状态。含必须休市的变更时整批等原生休市预检，以全运行范围 Calendar/Session、宽限期和下一时段余量为准。
- 实施验收以已保存的原生记录或实际新发生的业务为据。没有自然成交的账户可以完成空状态核查；成交归因仍待样本。OpenSpec 校验只证明设计格式合规。发布与运行细节沿用[开发规则](../docs/DEVELOPMENT.md)、[部署合同](../deploy/README.md)和[组件、公式与包版本合同](specs/independent-package-release/spec.md)。
