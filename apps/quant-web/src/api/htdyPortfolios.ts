import request from './request'

export const products = { zn: '沪锌', ta: 'PTA', ur: '尿素', pk: '花生', al: '沪铝', oi: '菜籽油' }
export const directions = { both: '双向', long_only: '仅多', short_only: '仅空' }
export const frequencies = ['5m', '15m', '30m', '60m'] as const

export type Product = keyof typeof products
export const policies = {
  none: '无额外限制',
  atr_fixed: 'ATR 固定预算',
  atr_equity: 'ATR 权益预算',
  sector: '同板块限一个品种',
  pause: '回撤或连亏暂停开仓',
}
export interface PortfolioLimits {
  commission: string
  max_margin: string
  max_positions: number
  max_lots: number
  delay: number
  risk_policy: keyof typeof policies
}

export interface PortfolioConfig extends PortfolioLimits {
  capital: number
  slip: number
  frequencies: Record<Product, typeof frequencies[number]>
  modes: Record<Product, keyof typeof directions>
}

export interface PortfolioSummary {
  execution_policy?: 'htdy_range_v1' | 'htdy_independent_cost_v2'
  run_id: string
  label: string
  config: PortfolioConfig
  conditions?: PortfolioLimits
  net: string
  return_rate: string
  drawdown: string
  minute_drawdown: string
  avg_margin: string
  peak_margin: string
  peak_usage: string
  avg_usage: string
  min_cash: string
  max_held: number
  fees: string
  commission?: string
  execution_cost?: string
  closed: number
  win_rate: string | null
  contribution: Record<Product, string>
}

export interface PortfolioDay {
  day: string
  equity: string
  pnl: string
  drawdown: string
  margin: string
  peak_usage: string
  held: number
  changes: Record<Product, string>
}

interface PortfolioTrade {
  contract: string
  product: Product
  direction: 'LONG' | 'SHORT'
  quantity: number
  entry_at: string
  exit_at: string | null
  entry_id: string
  exit_id: string | null
  modeled_entry_at: string
  modeled_exit_at: string | null
  entry_price: string
  exit_price: string
  fees: string
  commission?: string
  execution_cost?: string
  net: string
  role: string
}

interface Period {
  start: string
  end: string
  net: string
  drawdown: string
}

interface PortfolioDiagnostics {
  rolling_days: number
  net: string
  previous_net: string
  drawdown: string
  loss_days: number
  underwater_days: number
  worst_day: string
  worst_pnl: string
  flags: string[]
  paper: {
    mode: 'HISTORICAL_LEDGER_REPLAY'
    days: number
    fills: number
    equity: string
    restart_verified: boolean
    natural_days: number
  } | null
}

export interface PortfolioReport extends PortfolioSummary {
  days: PortfolioDay[]
  trades: PortfolioTrade[]
  overlap: { a: Product; b: Product; days: number }[]
  years: Period[]
  months?: Period[]
  weeks?: Period[]
  diagnostics?: PortfolioDiagnostics
}

interface PortfolioJob {
  job_id: string
  status: 'running' | 'failed' | 'completed'
  config: PortfolioConfig
  run_id: string | null
  error: string | null
}

export interface PortfolioIndex {
  items: PortfolioSummary[]
  jobs: PortfolioJob[]
  can_create: boolean
  unavailable: string[]
}

const root = '/statistics-research/htdy-portfolios'

export function listPortfolios(signal: AbortSignal) {
  return request.get<unknown, PortfolioIndex>(root, { signal })
}

export async function readPortfolio(runId: string, signal: AbortSignal) {
  const report = await request.get<unknown, PortfolioReport>(root + '/' + encodeURIComponent(runId), { signal })
  if (report.run_id !== runId || !report.days.length) throw new Error('PORTFOLIO_ID_OR_DAYS_MISMATCH')
  return report
}

export function createPortfolio(config: PortfolioConfig) {
  // The native runner records normalized decimal strings in its input identity.
  const decimal = (text: string) => text.includes('.') ? text.replace(/0+$/, '').replace(/[.]$/, '') : text
  return request.post<unknown, PortfolioJob>(root, {
    ...config, commission: decimal(config.commission), max_margin: decimal(config.max_margin),
  })
}
