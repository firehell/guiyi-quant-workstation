import request from './request'

interface Deployment {
  strategy_id: string
  formula_version: string
  profile_id: string
  risk_policy_version: string
  instruments: string[]
}

interface CabinetInstrument {
  id: string
  exchange: string
  contract: string
  direction: string
  quantity: number
}

interface Balance {
  equity: string
  available: string
  margin: string
  currency: string
}

interface Position extends CabinetInstrument {
  today: number
  yesterday: number
  frozen: number
  pnl: string
}

interface Order extends CabinetInstrument {
  offset: string
  filled: number
  price: string
  status: string
}

export interface Fill extends CabinetInstrument {
  order_id: string
  offset: string
  price: string
  occurred_at: string
  fee: string | null
}

export interface SimulationWorkspace {
  version: string
  source: 'SIMNOW_CTP'
  status: 'AVAILABLE' | 'NOT_CONFIGURED'
  selected: string | null
  accounts: Array<{ alias: string; deployment: Deployment | null; status: string; status_at: string
    last_readback_failure?: { generation: number; failed_at: string; missing_sections: string[]; reason: string } | null }>
  readback: {
    observed_at: string
    trading_day: string
    account: Balance
    positions: Position[]
    orders: Order[]
  } | null
  equity: Array<{ observed_at: string; equity: string }>
  fills: Fill[]
  next_fill: string | null
}

export function readSimulationWorkspace(signal: AbortSignal, account?: string, before?: string) {
  return request.get<unknown, SimulationWorkspace>('/simulations', { signal, params: { account, before } })
}

const accountStatuses: Record<string, string> = {
  REGISTERED: '已登记，等待读回',
  CONNECTING: '正在连接',
  OBSERVING: '已读回',
  STALE: '读回已过期',
  UNAVAILABLE: '读回不可用',
  STOPPED: '观察已停止',
}

export function simulationAccountLabel(status: string) {
  return accountStatuses[status] ?? status
}

export interface NativeSample {
  source: 'SIMNOW_CTP'
  alias: string
  sample: NonNullable<SimulationWorkspace['readback']> & { generation: number; fills: Fill[] }
}

export interface PortfolioCommit {
  source: 'SUBING_PORTFOLIO_JOURNAL'
  run_id: string
  sequence: number
  trading_day: string
  observed_at: string
  event_id: string
  event_hash: string
  account: { equity: string; margin: string; valuation_unproven?: string[] } | null
}

export const readNativeSample = (account: string, observed_at: string, signal: AbortSignal) =>
  request.get<unknown, NativeSample>(`/simulations/samples/${encodeURIComponent(account)}`, { signal, params: { observed_at } })

export const readPortfolioCommit = (run: string, sequence: number, signal: AbortSignal) =>
  request.get<unknown, PortfolioCommit>(`/subing-portfolio/runs/${encodeURIComponent(run)}/commits/${sequence}`, { signal })
