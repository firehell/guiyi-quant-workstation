import request from './request'

export type SimulationDays = 5 | 20
export type DailyEquity = { trading_day: string; observed_at?: string; equity: string | null; deposits?: string | null; withdrawals?: string | null }

interface Deployment {
  strategy_id: string
  formula_version: string
  profile_id: string
  risk_policy_version: string
  instruments: string[]
}

export interface Attribution {
  strategy: string
  strategy_version: string
  profile: string
  run_id: string
  risk_policy_version: string
  trigger: 'STRATEGY' | 'RISK'
  reasons: string[]
  order_id: string
  opening_order: string | null
  decision_id: string
  signal_id: string
  signal_known_at: string
  input_hash?: string
  risk_observed_at?: string
  claimed_at: string
}

type Evaluations = Record<string, { at: string; actions: string[]; reconciled: boolean }>

interface ReadbackFailure {
  generation: number
  failed_at: string
  missing_sections: string[]
  reason: string
  section?: string
  request_id?: number
  elapsed_ms?: number
  native_code?: number
  retries?: number
  reconnects?: number
  retry_at?: string
  recovered_at?: string
  unresolved_order?: boolean
  evaluations?: Evaluations
}

interface PilotState {
  evaluations?: Evaluations
  strategies: string[]
  status: string
  observed_at: string
  contract: string
  risk_policy_version: string
  current: boolean
  owner?: string
  opening_order?: string
  side?: string
  quantity: number
  day_locked: boolean
  rejection?: { strategy: string; reasons: string[]; observed_at: string }
}

interface CabinetInstrument {
  attribution?: Attribution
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
  deposits?: string | null
  withdrawals?: string | null
}

export interface Position extends CabinetInstrument {
  today: number
  yesterday: number
  frozen: number
  pnl: string
  average?: string | null
  available_to_close?: number | null
}

export interface Order extends CabinetInstrument {
  offset: string
  filled: number
  price: string
  status: string
  occurred_at?: string | null
  rejection_reason?: string | null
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
  accounts: Array<{ alias: string; pilot?: PilotState; deployment: Deployment | null; status: string; status_at: string; observed_at?: string | null
    last_readback_failure?: ReadbackFailure | null }>
  readback: {
    observed_at: string
    trading_day: string
    generation?: number
    account: Balance
    positions: Position[]
    orders: Order[]
  } | null
  equity: Array<{ observed_at: string; equity: string }>
  daily_equity?: DailyEquity[]
  floating?: string | null
  fills: Fill[]
  next_fill: string | null
}

export function readSimulationWorkspace(signal: AbortSignal, account?: string, before?: string, days?: SimulationDays) {
  return request.get<unknown, SimulationWorkspace>('/simulations', { signal, params: { account, before, days } })
}

const accountStatuses: Record<string, string> = {
  ARCHIVED: '已归档', QUERY_RETRY: '查询重试', RECONNECTING: '重新连接', MANUAL_REQUIRED: '等待人工处理',
  WAITING_SESSION: '休市等待', RECONCILING: '重新对账',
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

const readbackFailureLabels: Record<string, string> = {
  SUBING_SIMNOW_NATIVE_QUERY_TIMEOUT: '柜台查询超时',
  SUBING_SIMNOW_CABINET_DISCONNECTED: '柜台连接断开',
  SUBING_SIMNOW_UNKNOWN_ORDER: '委托结果未知，禁止报单',
  SUBING_SIMNOW_LOGIN_TIMEOUT: '柜台登录超时',
  SIMNOW_SHARED_CONTRACT_CHANGED: '焦煤主力已变更，等待确认',
  SIMNOW_SHARED_DELAYED_AFTER_ACTIVATION: '共享策略运行期间行情确认迟到',
  NATIVE_QUERY_BACKLOG: '未完成的柜台查询已达上限',
  NATIVE_QUERY_RATE_LIMIT: '柜台每秒查询次数已达上限',
  NATIVE_QUERY_REJECTED: '柜台查询提交被拒',
  NATIVE_QUERY_FAILED: '柜台查询失败',
  NATIVE_AUTH_NOT_READY: '柜台尚未初始化（CTP 7）',
  NATIVE_AUTH_REJECTED: '柜台认证被拒绝',
  NATIVE_LOGIN_REJECTED: '柜台登录被拒绝',
  SIMULATION_FILL_LINK_UNVERIFIED: '委托与成交关联未通过核对',
}

export function simulationFailureLabel(reason: string) {
  return readbackFailureLabels[reason] ?? reason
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

export const readNativeFillSample = (account: string, fill: string, signal: AbortSignal) =>
  request.get<unknown, NativeSample>(`/simulations/fills/${encodeURIComponent(account)}/sample`, { signal, params: { fill } })

export const readPortfolioCommit = (run: string, sequence: number, signal: AbortSignal) =>
  request.get<unknown, PortfolioCommit>(`/subing-portfolio/runs/${encodeURIComponent(run)}/commits/${sequence}`, { signal })

export const forwardGroups = ['FOUR644'] as const
export type PaperGroup = typeof forwardGroups[number]
interface PaperReturn { equity: string; net: string; return_pct: string }
interface PaperCosts {
  execution_policy?: 'htdy_range_v1' | 'htdy_independent_cost_v2'
  commission?: string
  execution_cost?: string
}
export interface HtdyPaperAccount extends PaperCosts {
  source: 'HTDY_LOCAL_PAPER' | 'SHARED_LOCAL_PAPER'
  margin_cap?: string | null
  margin_rejections?: number
  rejected?: number
  runtime?: { status: string; heartbeat_at: string | null; ready: number | null }
  paired_days?: number
  pending?: number
  frozen?: string
  account: PaperGroup
  run_id: string
  activated: string
  trading_day: string | null
  observed_at: string
  last_command_at: string | null
  capital: string
  day_net?: string | null
  partial_day: boolean
  execution_transition_day: boolean
  valuation: 'INITIAL' | 'MINUTE' | 'SETTLEMENT' | 'LEDGER' | 'MISSING'
  metrics: (PaperReturn & { floating: string; margin: string }) | null
  positions: Array<{
    contract: string; entered: string; signed_quantity: number; basis: string
    mark: string | null; mark_at: string | null; floating: string | null
  }>
  fees: string
  fill_count: number
  closed: number
  fills: Array<PaperCosts & {
    sequence: number; trading_day: string; contract: string; signed_quantity: number
    signal?: string | null; role?: string | null
    effect: 'open' | 'close_today' | 'close'; price: string; fee: string; fill_at: string; known_at: string
  }>
  next_before: number | null
  settlements: Array<PaperReturn & { day: string; qualified: boolean }>
  frequencies: Record<string, string>
}

export interface PaperExample {
  entry: HtdyPaperAccount['fills'][number]
  exit: HtdyPaperAccount['fills'][number]
  net: string
  points: Array<{ at: string; close: string }>
}

export function readHtdyPaper(account: PaperGroup, signal: AbortSignal, before?: number, example = false) {
  return request.get<unknown, HtdyPaperAccount & { example?: PaperExample | null }>('/simulations/htdy-paper/' + account, {
    signal, params: { before, include_example: example || undefined },
  })
}

interface DailySide {
  equity: string
  net: string
  margin: string
  pnl: string
  return_pct: string
}
interface DayDiff {
  paper: number
  native: number
  paper_only: (number | string)[][]
  native_only: (number | string)[][]
}
export interface ComparisonAnalysis {
  pending: boolean
  carry: string
  commission: string
  slippage: string
  price: string
  residual: string
  findings: { title: string; detail: string; at: string | null; contract: string | null; pending: boolean }[]
}
export interface ComparisonDay {
  analysis?: ComparisonAnalysis | null
  day: string
  status: 'UNSETTLED' | 'PENDING' | 'INVALID' | 'DIFFERENCE' | 'MATCH' | 'INCOMPLETE'
  qualified: boolean
  issues: string[]
  paper: DailySide | null
  native: DailySide | null
  delta?: Pick<DailySide, 'net' | 'margin' | 'pnl' | 'return_pct'>
  run_id?: string
  signals?: DayDiff
  fills?: DayDiff
  positions?: DayDiff
}
interface FourRisk {
  daily: string | null
  intraday: string | null
  gaps: { day: string; reason: string; at?: string | null; contract?: string | null }[]
}
interface FourReportSide {
  paired: { endpoints: number; signals: number; blocked: number; fills: number; commission: string; slippage: string } | null
  cutoff: DailySide | null
  risk: FourRisk | null
}
export interface ForwardReport {
  target: number
  through: string
  paired: number
  actual_fills: number
  actual_endpoints: number
  endpoints_by_product: Record<string, number>
  missing: string[]
  invalid: string[]
  excluded: string[]
  different: string[]
  pending: string[]
  mismatches: Record<'signals' | 'fills' | 'positions', number>
  pnl_days: number
  delta?: ComparisonDay['delta']
  paper: FourReportSide
  native: FourReportSide
  risk_delta?: { daily: string | null; intraday: string | null }
}
export interface ForwardProgress {
  days: number
  paired: number
  different: number
  excluded: number
  reports: ForwardReport[]
}
export function readFourComparison(signal: AbortSignal) {
  return request.get<unknown, {account: string; run_id: string; capital: string; days: ComparisonDay[]; progress: ForwardProgress}>(
    '/simulations/htdy-paper/FOUR644/comparison', { signal })
}
