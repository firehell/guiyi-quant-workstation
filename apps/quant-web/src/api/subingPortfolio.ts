import type { DailyEquity, SimulationDays } from './simulationCenter'

export interface PaperSimulation {
  positions: { contract: string; direction: string | null; quantity: number; average: string | null;
    today: number | null; yesterday: number | null; mark: string | null;
    floating: string | null; valuation_at: string | null }[]
  intents: { contract: string; kind: string | null; side: string | null; at: string | null; cancel_requested: boolean | null }[]
  fills: { contract: string; fill_id: string; decision_id: string | null; trading_day: string | null; fill_at: string; action: string;
    decision_at?: string | null; reasons?: string[] | null
    side: string; order_side: string; price: string; quantity: number; fee: string | null }[]
  daily_equity: DailyEquity[]
  risk_records: { at: string | null; contract: string | null; reason: string }[]
  floating: string | null
  realized: string | null
}

export interface SubingPortfolioContract {
  contract: string
  valuation_at: string | null
  summary: { open_quantity: number }
  open_layers: { side: string }[]
  latest_decision?: { at: string } | null
  decisions_with_actions?: { at: string; actions: unknown[] }[]
  pending: { kind: string; at: string } | null
  fills: { fill_at: string; price: string; action: string; quantity?: number }[]
}

export interface SubingPortfolioStatus {
  run_id: string | null
  status: string
  sequence?: number | null
  worker_at?: string | null
  missing_observations?: { product: string; contract?: string; frequency: string; first_missing_at: string; count: number }[]
  worker_code?: string | null
  observed_at?: string | null
  trading_day?: string | null
  day_net?: string | null
  observation_gaps?: Array<NonNullable<SubingPortfolioStatus['observation_gap']>>
  observation_gap?: { reason?: string; day: string; start: string; through: string; count: number; contract: string; carried: string[] } | null
  predecessor?: { run_id: string; sequence: number; initial_cash: string; equity: string; net: string; observed_at: string } | null
  products: { product: string; enabled: boolean; accounts: SubingPortfolioContract[] }[]
  account: {
    equity?: string | null
    cash?: string
    margin?: string | null
    daily?: Record<string, { day_start?: string; equity?: string; margin?: string; halted?: boolean }>
    policy?: { version?: string; products?: string[]; initial_cash?: string; daily_loss_budget?: string;
      trade_loss_budget?: string; margin_fraction?: string }
    pending_exit_contracts?: string[]
    valuation_unproven?: string[]
  }
  simulation?: PaperSimulation
  auto_order: false
}

export async function readSubingPortfolioStatus(signal: AbortSignal, days?: SimulationDays): Promise<SubingPortfolioStatus> {
  const endpoint = '/api/v1/subing-portfolio/status' + (days ? '?simulation_days=' + days : '')
  const response = await fetch(endpoint, { signal })
  if (!response.ok) throw Error('PORTFOLIO_STATUS_UNAVAILABLE')
  const value: SubingPortfolioStatus = await response.json()
  if (!value || value.auto_order !== false || typeof value.status !== 'string' || value.status === 'HISTORICAL_RESULT'
    || (value.run_id !== null && (typeof value.run_id !== 'string' || !value.run_id.trim())) || !value.account
    || (value.simulation && (!value.run_id || !Array.isArray(value.simulation.positions)
      || !Array.isArray(value.simulation.intents) || !Array.isArray(value.simulation.fills)
      || !Array.isArray(value.simulation.risk_records) || !Array.isArray(value.simulation.daily_equity)))
    || !Array.isArray(value.products) || value.products.some(product => !product || typeof product.product !== 'string'
      || typeof product.enabled !== 'boolean' || !Array.isArray(product.accounts)
      || product.accounts.some(account => !account || typeof account.contract !== 'string' || !Array.isArray(account.open_layers)
        || !Number.isSafeInteger(account.summary?.open_quantity) || account.summary.open_quantity < 0))) {
    throw Error('PORTFOLIO_STATUS_INVALID')
  }
  return value
}
