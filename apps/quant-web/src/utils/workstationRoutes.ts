import type { MarketDetailIdentity } from '../types/marketDetail.ts'
import { activeMarketDetailRoute, serializeActiveMarketDetailIdentity } from './marketDetailRoute.ts'
import type { WorkstationContractActivity } from './workstationAccounts.ts'

export const marketCenterVersion = 'market-center/v0.1.7'

const chartKey = 'guiyi.workstation.chart.v1'

export function workstationChartLink(identity: MarketDetailIdentity) {
  return { name: 'market-chart', query: serializeActiveMarketDetailIdentity(identity) }
}

export function activityChartLink(row: Pick<WorkstationContractActivity, 'source' | 'product' | 'contract'>) {
  return {
    ...workstationChartLink({
      view: 'free', symbol: row.product, contract: row.contract,
      seriesKind: 'contract', frequency: row.source === 'htdy' ? '60m' : '30m',
    }),
    state: { showWorkstationExecutions: true },
  }
}

export function lastWorkstationChartIdentity(): MarketDetailIdentity | null {
  try {
    const stored = localStorage.getItem(chartKey)
    const route = stored && activeMarketDetailRoute(JSON.parse(stored))
    if (route && route.kind === 'valid') return route.identity
  } catch { /* Storage can be unavailable in private browsing. */ }
  return null
}

export function lastWorkstationChart() {
  return workstationChartLink(lastWorkstationChartIdentity() ?? { view: 'free', symbol: 'jm', seriesKind: 'actual_dominant', frequency: '60m' })
}

export function rememberWorkstationChart(identity: MarketDetailIdentity) {
  const { focusBarEnd: _focus, homeContext: _context, ...chart } = identity
  try { localStorage.setItem(chartKey, JSON.stringify(serializeActiveMarketDetailIdentity(chart))) } catch { /* Optional preference. */ }
}

const newowModeKey = 'guiyi.workstation.after-market-mode.v1'

export function workstationNewowMode(): 'trend' | 'oscillation' | 'dual' | 'main_rise' {
  try {
    const mode = localStorage.getItem(newowModeKey)
    if (mode === 'oscillation' || mode === 'dual' || mode === 'main_rise') return mode
  } catch { /* Optional preference. */ }
  return 'trend'
}

export function rememberWorkstationNewowMode(identity: MarketDetailIdentity) {
  const mode = identity.newowMode === 'dual' ? 'dual' : identity.strategy ?? 'trend'
  try { localStorage.setItem(newowModeKey, mode) } catch { /* Optional preference. */ }
}
