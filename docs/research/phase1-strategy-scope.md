# 第一阶段策略研究基线 · P1-00

本轮最终分类、八项研究成果及十二项验收见[第一阶段策略研究资产地图](phase1-strategy-research-map.md)。

截至 **2026-12-10 21:34:03 北京时间**，本轮纳入 **9 项既有策略、5 个领域、43 个现役研究品种**。另设 1 个待设计的 Donchian 对照基准。牛哇按历史登记审计 318 个组合，苏冰按现役 15 品种和三个历史模型分别取证。本文固定后续审计的对象和来源；Run 数量、已成交数量、当前权益、运行状态与盈利能力均待原件读回。

## 版本和时间

| 用途 | Git 提交 | 提交时间（北京时间） |
|---|---|---|
| 本轮策略、数据范围与证据入口 | `6d59a34691bed730cff96db3ae3125fb8ac8bd50` | 2026-12-10 19:11:43 |
| 牛哇原 53 品种图表登记 | `ca4f50ef0b68c3730a053454d8cc99d31e3e9a24` | 2026-12-09 22:43:53 |

以下仓库链接按第一行提交解释，历史登记按第二行。取证截止取本次开工时刻。第二批读回时分别记录原件生成或入账时间、实际读取时间和来源修订。只把截止前已存在且能证明当时状态的证据计入本轮快照；后来补算的历史结果标明补算时刻。可变来源若只保留最新状态，标“截止时状态待证”。候选冻结时间另按策略版本登记。

## 策略清单与样本资格

[策略目录](../../services/quant-api/app/services/strategy_center/catalog.py)给出稳定 ID 和领域。下表记录本次代码声明的版本及研究入口。对每个实际 Run，须从自身配置还原公式、参数、执行政策和物理合约，再决定能与哪些 Run 比较。

| 领域 / 策略 ID | 优先级 | 公式及参数来源 | 方向、周期与执行来源 |
|---|---|---|---|
| newow · `newow_trend` | P0 | `newow_trend_band_page_v3`，`newow_trend_d1_page_v4` | 牛哇原生持多、平多、空仓；六个信号周期 |
| newow · `newow_oscillation` | P0 | `newow_oscillation_trueup_kernel111_v1`，`newow_oscillation_completed_long_v1` | 同上；历史三周期登记独立审计 |
| newow · `newow_dual_fusion` | P0 | `newow_dual_fusion_completed_long_target_v1`，`newow_dual_fusion_completed_long_v1` | 同上；同时绑定趋势与震荡输入，按融合自身 Run 取证 |
| newow · `newow_main_rise` | P1 | `newow_main_rise_ma35_ma45_page_v1`，`newow_main_rise_completed_long_v1` | 同上；保留提示和可执行动作各自身份 |
| subing · `subing_portfolio_16` | P0 | [单手组合政策与决策依赖](../../packages/quant-core/guiyi_quant/subing_one_lot/__init__.py)，逐 Run 绑定公式源码哈希 | 共享资金、多空；消费完成 1m、30m、60m，使用日线等预热。版本见下表 |
| bd · `bd_dual_tranche` | P1 | [BD 公式与参数](https://github.com/firehell/guiyi-quant-workstation/blob/4d342f6072f646a0bd64a07b5a7ea3545ddcfe61/packages/quant-core/guiyi_quant/bd_strategy.py)中 `bd_dual_tranche_30m_v1`、`bd_lecture_research_v1` | 多空，30m，底仓和机动仓；`bd_next_same_session_1m_v1` |
| htdy · `htdy_60m` | P1 | `huotian_dayou_original_v0`，原始 32 根完成 60m 窗口 | 多空；[执行合同](../HTDY_SIMNOW_V1.md)分别定义一手反向 v1 和账户执行 v2。柜台归属按部署绑定和首次观察取证 |
| luyao · `luyao_price_action` | P1 | [形态研究](https://github.com/firehell/guiyi-quant-workstation/blob/4d342f6072f646a0bd64a07b5a7ea3545ddcfe61/packages/quant-core/guiyi_quant/luyao_strategy.py)中 `luyao_confirmed_structure_v1`、`luyao_30m_course_right_side_v1` | 30m 双向形态观察，保留确认时点与入场空间。此研究层无账户执行政策 |
| luyao · `luyao_mechanical` | P1 | [机械规则](https://github.com/firehell/guiyi-quant-workstation/blob/4d342f6072f646a0bd64a07b5a7ea3545ddcfe61/packages/quant-core/guiyi_quant/luyao_mechanical.py)中 `luyao_confirmed_anchor_fixed_rr_v1`、`luyao_anchor_pivot_fixed_1r_2r_v1` | JM 30m 多空，固定 1R/2R；[原生执行](https://github.com/firehell/guiyi-quant-workstation/blob/4d342f6072f646a0bd64a07b5a7ea3545ddcfe61/services/quant-api/app/backtest_center/luyao_native.py)按实际物理腿核验 |

牛哇六周期为 5m、15m、30m、60m、1d、1w。四项各自的公式、profile 和决策政策可从[原生策略映射](../../services/quant-api/app/backtest_center/native_strategy.py)复取；共享执行政策为 `single_physical_long_next_same_session_1m_v1`。周期声明只用于发现记录，具体窗口成交资格仍看原件。[回测合同](../../services/quant-api/app/backtest_center/contracts.py)

**独立对照**：Donchian，P0，拟研究 60m、1d，双向和仅多头对照。身份、参数和执行规则由 P1-05 设计，候选尚未冻结；目录分母维持九项。

### 已见窗口与候选冻结时间

| 候选或版本 | 已知研究范围及原始线索 | 冻结时间 / 样本资格 |
|---|---|---|
| 牛哇趋势、震荡、融合、主升浪（分别登记） | [历史回填脚本](../../scripts/newow_history_backfill.py)的目标窗为 2023-01-01 至 2026-12-02，覆盖四策略、六周期；[复刻手册](newow-v3.2.82/REPLICATION_MANUAL.md)另有页面来源快照。目标窗只用于找 Run | 四项各自的设计、选参与实际读取窗口、候选冻结时间均待证。页面来源日期仅用于页面版本 |
| 苏冰现役 15、旧 16、旧 14 | 按各自政策与回放登记逐项重建设计和选参窗口 | 三个组合各自冻结时间待证 |
| 独立 JM 与相关开发回放 | [账户回放研究](subing-account-replay.md)已列 2026-07-13 至 09-11 开发窗，及 2024-10-14 至 2026-10-19 多版本复验；按模型和物理段追溯 | 各版本冻结时间待证；已见窗口进入开发样本清单 |
| BD 双仓 | [首轮规则验证](bd-dual-tranche.md)使用 RB2605、I2605，2026-01-05 起预热，01-12 至 01-30 评价 | 已见开发窗口；候选冻结时间、其余选参窗待证 |
| 火天大有 | [原始观察读取](../../services/quant-api/app/market_data/htdy_observation.py)；以每条信号的首次观察原件确定可知时间 | 设计、选参窗与候选冻结时间待证；缺首次观察的重绘区间仅供回看 |
| 路遥形态 | [逐例研究](luyao-price-action.md)含 AP2605、FU2601 的 2025-12 课程案例及 AP2701 的 2026-11 观察 | 已披露窗口保留原研究用途；其余选参窗及候选冻结时间待证 |
| 路遥机械 | 同一研究记录给出 JM 2025 全年 Run `a2e275a9fa9e4e9395aef5c5e4aa818b`，P1-01 按 ID 回查 | 本轮标为已见；选参范围及候选冻结时间待证 |

[原验证协议](../../data/research_protocols/candidate_validation_v1.json)的回顾窗为 2023-01-01 至 2026-08-18，滚动参考 12 个月、测试 3 个月、步长 3 个月。其 2026-08-19 20:57 冻结及 08-20 起前向定义，可在提交 `3d3257d26f` 的 `data/research_candidates/subing_lifecycle_v2_candidate_v1.json` 和同期校验代码追到特定候选。P1-04 复用滚动方法，逐版本核实候选身份、冻结原件、已见窗口及夜盘跨日边界；未证明独立性的样本保留“待证”。

## 品种集合与牛哇登记

研究母集取 [active 清单](../../data/universe/active_products.txt)，运行范围另取 [operational 清单](../../data/universe/operational_products.txt)。两份各 43 项，本次成员相同。历史数据审计按 1m、5m、15m、30m、60m、1d、1w 分周期登记。数据版本、实际起止日、预热、交易时段与可执行 1m 覆盖由 P1-02 核对。

以[旧提交的图表登记源码](https://github.com/firehell/guiyi-quant-workstation/blob/ca4f50ef0b68c3730a053454d8cc99d31e3e9a24/apps/quant-web/src/utils/newowBacktestFills.ts)的原始成员（应用退役过滤之前）生成 `品种 × {newow_trend, newow_oscillation} × {15m,30m,60m}`。下表按研究提交的现役状态切分，每行成员去重。

| 集合 | 品种 | 历史登记组合 | 交接 |
|---|---:|---:|---|
| 原登记且现役 | 39 | 234 | 当前研究品种除 A、EB、EG、JD |
| 原登记且已退役 | 14 | 84 | BU、HC、L、PB、PF、PG、PL、PR、PX、RM、SF、SN、SS、Y |
| 现役且无原登记 | 4 | 0 | A、EB、EG、JD；逐项查原因 |
| 原历史登记合计 | 53 | 318 | 保留每个组合的审计去向 |

[研究提交的图表登记数组](../../apps/quant-web/src/utils/newowBacktestFills.ts)缩为 46 项，再排除 PB、PF、PL、PR、PX、SN、SS 后可命中 39 项。融合、主升浪及其他周期的历史记录从实际 Run 库另行发现。一个组合可对应零个、一个或多个 Run；按来源与 Run ID 核对，跨来源同 ID 须校验身份及摘要，冲突单列。

下列命令在仓库根目录使用 Python 标准库直接读取两个 Git 对象，打印成员与分母，同时校验退役关系、策略过滤和三周期登记。

```sh
python3 - <<'PY'
import re
import subprocess
from itertools import product

base = '6d59a34691bed730cff96db3ae3125fb8ac8bd50'
old = 'ca4f50ef0b68c3730a053454d8cc99d31e3e9a24'

def read(rev, path):
    return subprocess.check_output(['git', 'show', f'{rev}:{path}'], text=True)

def members(items):
    assert items and len(items) == len(set(items)), items
    return set(items)

def universe(name):
    return members(read(base, f'data/universe/{name}_products.txt').split())

def registered(rev):
    source = read(rev, 'apps/quant-web/src/utils/newowBacktestFills.ts')
    def values(name):
        block = re.search(rf'const {name}:.*?new Set\(\[(.*?)\]\)', source, re.S)[1]
        return members(re.findall(r"'([a-z0-9]+)'", block))
    assert values('registeredPeriods') == {'15m', '30m', '60m'}
    assert "strategy !== 'trend' && strategy !== 'oscillation'" in source
    return values('registeredProducts')

active, operational, retired = map(universe, ('active', 'operational', 'retired'))
history, current = registered(old), registered(base)
common, past, gaps = history & active, history - active, active - history
assert len(active) == 43 and active == operational and active.isdisjoint(retired)
assert len(history) == 53 and len(current) == 46 and current - retired == common
assert past == set('bu hc l pb pf pg pl pr px rm sf sn ss y'.split()) and past <= retired
assert gaps == {'a', 'eb', 'eg', 'jd'}
for name, group in [('现役已登记', common), ('历史已退役', past), ('现役缺登记', gaps)]:
    print(name, len(group), ' '.join(sorted(group)))
matrix = set(product(history, ('newow_trend', 'newow_oscillation'), ('15m', '30m', '60m')))
counts = (len(matrix), sum(p in active for p, _, _ in matrix), sum(p in retired for p, _, _ in matrix))
assert counts == (318, 234, 84)
print('历史登记 / 现役 / 退役', *counts)
PY
```

## 苏冰四种模型归属

| 模型 | 身份与品种范围 | 后续应读取的原件 |
|---|---|---|
| 现役 15 品种 | `shared_fifteen_products_v2`，`subing_portfolio_one_lot_v3`。固定顺序为 JM、LC、RB、SA、FG、MA、EC、V、TA、UR、SH、SC、CJ、OI、I | 原 Run 身份、源码哈希、逐品种输入、模拟成交、逐日估值和账本序号 |
| 历史 16 品种 | `shared_sixteen_products_v1`，`subing_portfolio_one_lot_v2`。在上述顺序的 V 后插入 PR | 旧 Run、未决意图、账户和回放登记，按旧成员取证 |
| 历史 14 品种 | `subing_portfolio_one_lot_v1`，取旧 16 顺序的前 14 项（末项 CJ） | 原政策绑定、账户、物理分段和结果索引 |
| 独立 JM | 单合约模型；保留旧运行账户的 `subing_development_completed_close_v1` 身份。隔离研究政策或开发回放按各自原版本另列 | [旧账户实现](../../services/quant-api/app/subing_model/account.py)、原 Run、不可变事件及历史研究结果 |

当前合同的 100 万元初始共享资金、每品种最多 1 手、单笔 5,000 元、组合日亏 20,000 元、保证金上限 70% 均属配置。同刻先处理退出，再按品种顺序分配新增风险。P1-01 查各 Run 的历史资金、账本及成交，P1-03 查实际接管版本、水位和估值时间。四种模型各自结算，目录键中的 16 不参与判断。[品种顺序](../../packages/quant-core/guiyi_quant/trading_universe.py) · [现役与退役模型合同](../SUBING_DEVELOPMENT_MODEL.md)

## 第二批取证入口与待答问题

| 证据类型 | 只读入口和定位键 | 应取得的原件与可回答的问题 |
|---|---|---|
| ReferenceTrade | [参考交易读取](../../services/quant-api/app/api/reference_trading.py)，按品种、策略、周期、模式定位 stream，再取 trades、signals 及快照 | 参考动作、开平标记、物理段、价格、状态及版本。若入口已退役，查保留的历史原件并记缺口 |
| 原生历史回测 | [回测中心](../../services/quant-api/app/api/backtest_center.py)的 runs 列表按策略分页，含全部状态；按 Run ID 取事件、报告、成交与逐日结算。[牛哇已发布结果](../../services/quant-api/app/api/newow_backtests.py)另核来源 | 核对配置、版本、窗口、物理合约、开平腿、成本和结果摘要；成功、失败、取消、中断、在途和无记录分列。部分发布资料缺原生成交或日结时标明缺项 |
| Paper | [苏冰组合](../../services/quant-api/app/api/subing_portfolio.py)的 history、status 和按 Run ID、sequence 取 commit；[原账本](../../services/quant-api/app/subing_portfolio_journal.py)关联不可变事件 | 同一 Run 的决策、成交、持仓、逐日估值及恢复记录；核对账本与权益后方可评价共享资金表现 |
| Shadow | [研究登记](../../services/quant-api/app/services/strategy_center/research_records.py)，由策略的 research-records 定位 evidence ID、Run ID、版本、期间及来源哈希 | 读取所指原件，对照实时决策与同输入历史回放。仅有登记或缺原件时记为待证 |
| SimNow | [仿真中心只读样本](../../services/quant-api/app/api/simulation_center.py)，按账户别名、采集时刻与成交游标；关联[部署策略绑定](../../services/quant-api/app/services/strategy_center/htdy.py) | 核对部署、原生委托、成交、持仓及账户快照。缺归属或对账记录时保留缺口 |

**交接与结论边界**

| 任务 | 接手对象及待取原件 | 影响的结论 |
|---|---|---|
| P1-01 资产审计 | 九个 ID、苏冰四种模型、牛哇 318 个登记组合及清单外 Run；追原件并说明缺档、失败、重复 | 哪些策略能做交易研究，哪些只能做信号研究 |
| P1-02 数据与成交 | 43 品种 × 七周期的覆盖，实际研究窗的 Catalog 修订、rank1、预热、Session、执行分钟、费用、滑点、换月和日结 | 哪些窗口能进入净收益研究 |
| P1-03 Runtime | 实际部署身份、原 Run、苏冰 15 品种水位、火天大有首次观察、归档、重启和对账原件 | 哪些时段具有连续、可恢复的前向证据 |
| P1-04 评价协议 | 各版本的冻结原件、已见窗口、试验次数和时间边界；确定完整交易单位与统一成本、资金口径 | 哪些结果可比较，哪些样本有独立验证资格 |
| P1-05 基准设计 | Donchian 60m/1d、双向与仅多头；核查路遥等已有多空执行、物理腿及日结合同 | 哪些能力可复用，哪些需先做隔离验证 |
