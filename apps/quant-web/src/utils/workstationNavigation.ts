export const workstationUiVersion = 'workstation-ui/v0.2.10'

export const workstationPages = [
  { name: 'market-chart', title: '看盘', icon: 'chart' },
  { name: 'simulations', title: '交易', icon: 'wallet' },
  { name: 'trade-journal', title: '复盘', icon: 'book' },
  { name: 'research', title: '研究', icon: 'flask' },
] as const

export function htdyPaperLink(view?: string) {
  return { name: 'simulations', query: { source: 'htdy-paper', account: 'FOUR644', view } }
}

export function workstationSection(name: unknown, mode?: unknown, source?: unknown) {
  if (name === 'market') return 'market-chart'
  if (name === 'statistics-research' || name === 'strategies' || name === 'backtests') return 'research'
  if (name === 'simulations' && source === 'option-paper') return 'research'
  if (name === 'subing-decision') return mode === 'history' ? 'research' : 'simulations'
  if (name === 'simulation-evidence') return 'simulations'
  return name
}

export function researchSection(name: unknown, view?: unknown) {
  if (name === 'strategies') return 'library'
  if (name === 'simulations' || view === 'oos') return 'validation'
  if (name !== 'backtests' || view === 'archive') return 'archives'
  return view === 'experiments' || view === 'validation' || view === 'rollover' ? 'validation' : 'backtests'
}
