export const workstationUiVersion = 'workstation-ui/v0.2.8'

export const workstationPages = [
  { name: 'market-chart', title: '我的看盘', group: '日常使用', icon: 'chart' },
  { name: 'simulations', title: '模拟交易', group: '日常使用', icon: 'wallet' },
  { name: 'trade-journal', title: '交易复盘', group: '日常使用', icon: 'book' },
  { name: 'strategies', title: '策略中心', group: '策略研究', icon: 'layers' },
  { name: 'backtests', title: '回测中心', group: '策略研究', icon: 'history' },
  { name: 'research', title: '研究中心', group: '策略研究', icon: 'flask' },
  { name: 'operations', title: '运行总览', group: '运行维护', icon: 'pulse' },
  { name: 'system', title: '数据与系统', group: '运行维护', icon: 'server' },
] as const

export function htdyPaperLink(view?: string) {
  return { name: 'simulations', query: { source: 'htdy-paper', account: 'FOUR644', view } }
}

export function workstationSection(name: unknown, mode?: unknown) {
  if (name === 'market') return 'market-chart'
  if (name === 'statistics-research') return 'research'
  if (name === 'subing-decision') return mode === 'history' ? 'research' : 'simulations'
  if (name === 'simulation-evidence') return 'simulations'
  return name
}
