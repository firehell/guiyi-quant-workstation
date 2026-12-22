import type { StrategyDefinition } from '@/api/strategyCenter'

// Editorial copy and rule diagrams only. Availability and results come from their owners.
export interface StrategyGuide {
  name: string
  stage: string
  style: string
  scope: string
  time: string
  idea: string
  focus: string
  explain: string
  steps: string[][]
  paths: string[]
  color: string
  icon?: string
  dashed?: boolean
}

const observation = {
  stage: '图表观察', color: '#eac178', time: '按数据覆盖选择', scope: '按品种和周期选择',
  focus: '在主图上看什么？', explain: '按品种和周期复算历史标记。回测资格与模拟成交单独核验。',
}
const guides: Record<string, StrategyGuide> = {
  htdy_60m: {
    name: '火天大有', stage: '前向模拟', color: '#73d9c0', icon: 'flame', dashed: true,
    style: '多空双向', time: '全部 60 分钟', scope: '4 个品种 · 1 个 Paper 账户',
    idea: '等 K 线收完再确认买卖方向。遇到反向信号，先平仓，再判断能否反开。',
    focus: '四品种如何分配仓位？',
    explain: '菜油、花生、尿素动态上限分别为 6、4、4 手，苯乙烯按当期合约最低量。四个品种共用 20 万元初始资金。',
    steps: [
      ['确认方向', '只看最近 32 根已完成 K 线的末端信号，保留当时看到的结果。'],
      ['等待成交', '先生成交易意图，再等实际合约的后续 1 分钟行情撮合。每边滑点 1 跳。'],
      ['处理反向', '先退出旧方向。新的开仓要单独核验可用资金和最低申报手数。'],
    ],
    paths: [
      'M0 46 L14 43 21 46 38 34 45 38 57 29 70 32 79 24 95 29 104 23 111 26 126 11 136 14 143 9 156 17 168 14 184 27 193 25 214 40 222 36 240 48',
      'M0 49 L240 19',
    ],
  },
  subing_portfolio: {
    name: '苏冰', stage: '前向模拟', color: '#9dbfff', icon: 'layers-3',
    style: '多周期确认', time: '30 / 60 分钟背景 · 1 分钟执行', scope: '15 个品种 · 1 个 Paper 账户',
    idea: '按已完成的行情判断方向。15 个品种共享资金，每个品种最多一手。',
    focus: '多个品种同时出现机会时怎么分配？',
    explain: '15 个品种共用 100 万元初始资金。同一时刻先处理退出，再按固定品种顺序检查开仓预算。',
    steps: [
      ['确认行情', '先更新已完成的 60 分钟和 30 分钟背景，再处理实月合约的分钟行情。'],
      ['核对风险', '单笔预算 5000 元，组合日亏预算 2 万元，保证金上限 70%。'],
      ['等待成交', '意图和执行条件都确认后，等待下一根合规分钟线，按收盘价加不利 1 跳模拟成交。'],
    ],
    paths: [
      'M0 50 Q35 52 57 42 T102 35 T146 25 T194 22 T240 7',
      'M0 46 Q33 53 65 37 T114 34 T154 20 T190 23 T240 12',
      'M0 39 L10 49 21 42 32 45 43 37 51 41 67 29 79 27 92 35 107 31 118 39 128 28 139 31 158 9 175 18 190 13 202 23 214 12 224 18 240 6',
    ],
  },
  newow_trend: {
    ...observation,
    name: '趋势',
    style: '黄蓝趋势带',
    idea: '看黄蓝趋势带，跟踪建仓、持有和清仓。',
    steps: [
      ['观察趋势带', '看趋势带方向和颜色变化。'],
      ['识别状态', '区分建仓标记和持续持有。'],
      ['查看退出', '结合清仓标记回看一段行情。'],
    ],
    paths: [
      'M0 50 L30 42 54 46 80 32 106 35 130 15 158 18 179 8 203 18 240 10',
      'M0 54 Q60 48 116 33 T240 18',
    ],
  },
  newow_oscillation: {
    ...observation,
    name: '震荡', dashed: true,
    style: '区间高低点',
    idea: '找出区间上下沿，观察价格在区间内的转折。',
    steps: [
      ['确定区间', '读取一段时间的最高价和最低价。'],
      ['观察转折', '对照区间高低点检查策略标记。'],
      ['核对变化', '检查同一根 K 线的状态切换。'],
    ],
    paths: [
      'M0 38 Q13 56 28 32 T61 30 T97 29 T130 31 T165 33 T198 30 T240 26',
      'M0 12 H240 M0 50 H240',
    ],
  },
  newow_main_rise: {
    ...observation,
    name: '主升浪',
    style: 'MA35 / MA45',
    idea: '用两条均线观察上行阶段，区分持有和减仓。',
    steps: [
      ['观察均线', '对照 MA35 与 MA45 的位置关系。'],
      ['识别阶段', '结合主升浪状态和 J 风险判断。'],
      ['查看动作', '区分持有、减仓和清仓标记。'],
    ],
    paths: [
      'M0 50 L30 45 50 48 70 41 94 45 115 31 134 34 161 12 181 18 200 13 215 16 240 6',
      'M0 52 C140 52 120 29 240 20',
      'M0 53 Q140 55 240 30',
    ],
  },
  newow_dual_fusion: {
    ...observation,
    name: '双策略融合',
    style: '趋势 + 震荡',
    idea: '把趋势和震荡放在一起看，找出一致和分歧。',
    steps: [
      ['读取趋势', '查看趋势策略在同一根 K 线的状态。'],
      ['读取震荡', '匹配相同合约、周期和时间的震荡状态。'],
      ['对照两者', '主图并列展示，融合规则在独立回测中检验。'],
    ],
    paths: [
      'M0 50 Q80 47 135 23 T240 13',
      'M0 32 Q15 60 39 30 T78 34 T120 30 T160 25 T200 25 T240 27',
    ],
  },
}

export function guideFor(item: StrategyDefinition): StrategyGuide {
  return guides[item.strategy_id] ?? {
    name: item.name, stage: item.lifecycle === 'RESEARCH' ? '历史研究' : '已收录',
    style: item.description, scope: '见策略详情', time: '见支持范围', idea: item.description,
    focus: '策略说明', explain: item.description, color: 'var(--gy-link)', paths: [], steps: [],
  }
}
