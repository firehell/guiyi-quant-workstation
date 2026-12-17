import request, { type ConditionalRequestConfig } from './request'
import { isRetiredStrategy } from '../utils/retiredStrategies'
import type { AxiosResponse } from 'axios'
import { newowBacktestStrategyId, type NewowChartFill, type NewowChartRun, type NewowFillSelection, type NewowFillWindow } from '../utils/newowBacktestFills'
import { READ_PRIORITY } from '../utils/readAdmission'

export type RunStatus = 'QUEUED' | 'RUNNING' | 'CANCELING' | 'SUCCEEDED' | 'FAILED' | 'CANCELED'
export type Amount = string | number
export type EvidenceFields = Record<string, unknown>

export interface BacktestReport extends EvidenceFields {
  first_evaluation_state?: {
    contract: string
    completed_at: string
    signal_available_at: string
    state: string
  } | null
}

export interface BacktestSelection {
  strategy_id: string
  product: string
  signal_frequency: string
  start: string
  end: string
}

export interface ContractSegment {
  contract: string
  start: string
  end: string
}

export interface BacktestDiagnostic {
  code: string
  trading_day?: string
  contract?: string
  missing_rank1?: { trading_day: string; contract: string }[]
}

interface Rank1Evidence {
  trading_day: string
  contract: string
  first_session_open: string
}

export type Rank1Publication = Rank1Evidence & (
  | { archive_sha256: string; readback_by: string }
  | { replay_policy: string; evidence_sha256: string; source_day: string; source_closed_at: string; source_available_at?: string }
)

export type BacktestPreflight =
  | { status: 'READY'; preflight_id: string; qualification: 'TRIAL'; segments: ContractSegment[]; data_revision: string; warmup_start: string; license_check: 'ON_ENGINE_ADMISSION'; initial_capital?: string; rank1_proof?: Rank1Publication[]; rollover_policy?: string }
  | { status: 'BLOCKED'; diagnostic: BacktestDiagnostic; segments: ContractSegment[] }

export interface SelectionProof {
  selection: BacktestSelection
  preflight_id: string
  segments: ContractSegment[]
  data_revision: string
  rank1_proof?: Rank1Publication[]
  holdout?: { source_run_id: string; prior_run_overlap: boolean; previously_reviewed?: boolean }
}

export interface RunConfig {
  strategy_id: string
  formula_version?: string
  profile_id?: string
  product: string
  contract: string
  signal_frequency: string
  warmup_start: string
  start: string
  end: string
  initial_capital: string
  commission_multiplier?: string
  slippage_ticks?: number
  parameters?: { execution_delay_minutes?: Amount }
  benchmark?: 'cash'
  sample_type?: 'historical' | 'experiment' | 'train' | 'oos'
}

export interface Metric {
  value: Amount | null
  definition?: string
  reason?: string | null
  unit?: string
  source?: string
}

export interface Summary extends EvidenceFields {
  metrics?: Record<string, Metric>
  source?: string
  sample_type?: string
  cost_basis?: string
  pairing_basis?: string
  rollovers?: RolloverEvent[]
}

export interface RolloverEvent {
  trading_day: string
  old_contract: string
  new_contract: string
  switch_at: string
  old_flat_at: string
  close_fill_id: string | null
  close_at: string | null
  close_price?: Amount | null
  close_fee?: Amount | null
  open_fill_id: string | null
  open_at: string | null
  open_price?: Amount | null
  open_fee?: Amount | null
  outcome: 'REOPENED' | 'FLAT'
}

export interface IncrementalRun {
  source_run_id: string
  through: string
  appended_trading_days?: string[]
  executed_minutes?: number
}

export interface RunInterruption {
  status: 'ROLLOVER_INTERRUPTED'
  contract: string
  trading_day: string
  marked_at: string
  mark_price: string
  quantity: number
  direction: 'LONG'
  entry_at: string
  entry_price: string
  unrealized_pnl: string
}

export interface Run {
  run_id: string
  result_digest?: string | null
  status: RunStatus
  config: RunConfig & EvidenceFields
  created_at: string
  updated_at: string
  phase?: string
  diagnostic?: string | null
  source_run_id?: string | null
  can_extend?: boolean
  incremental?: IncrementalRun | null
  interruption?: RunInterruption | null
  qualification?: string | null
  summary?: Summary | null
  snapshot?: (EvidenceFields & { rollover_policy?: string; physical_contracts?: string[]; contract_segments?: ContractSegment[] }) | null
  submission_identity?: { selection_proof?: SelectionProof } | null
}

export interface RunFilters {
  strategy_id: string
  product: string
  signal_frequency: string
  start: string
  end: string
  status: string
  sort?: string
  sample_type?: RunConfig['sample_type'] | 'fixed_oos'
}

export interface RunPage {
  items: Run[]
  total: number
  counts: Partial<Record<RunStatus, number>>
  latest_attempt: Run | string | null
  latest_success: Run | string | null
}

export interface Eligibility {
  strategy_id: string
  label: string
  status: string
  reason: string
  formula_version?: string | null
  profile_id?: string | null
  product?: string | null
  signal_frequency?: string | null
  execution_frequency?: string | null
  links?: Record<string, string>
  cost_windows?: Record<string, [string, string]>
  research_parameters?: { execution_delay_minutes?: { min: number; max: number; default: number } }
}

export interface Template {
  template_id: string
  name: string
  config: RunConfig
}

export interface Rows<T> {
  items: T[]
  total: number
}

export interface RunRows<T> extends Rows<T> {
  run_id: string
}

export interface RunEvent {
  at: string
  status: RunStatus
  phase: string
  diagnostic?: string | null
}

export interface Trade extends EvidenceFields {
  trade_id: string
  contract: string
  direction: string
  quantity: Amount
  entry_at?: string | null
  exit_at?: string | null
  entry_price?: Amount | null
  exit_price?: Amount | null
  fees?: Amount | null
  net_pnl?: Amount | null
  unrealized_pnl?: Amount | null
  marked_at?: string | null
  valuation_at?: string | null
  mark_price?: Amount | null
  native_entry_id?: string | null
  native_exit_id?: string | null
  native_entry_ids?: string[]
  native_exit_ids?: string[]
  entry_signal_id?: string | null
  exit_signal_id?: string | null
  status: string
}

export interface Equity {
  trading_day?: string
  at: string
  equity: Amount
  drawdown?: Amount | null
}

export interface ReplayBar {
  at: string
  open: Amount
  high: Amount
  low: Amount
  close: Amount
  in_position?: boolean
}

export interface ReplayMarker {
  at: string
  kind: string
  trade_id?: string
  signal_id?: string
  native_trade_id?: string
  quantity?: Amount | null
  price?: Amount | null
  label?: string | null
  event_at?: string
  position_end_at?: string
}

export interface NativeFill extends EvidenceFields {
  trading_day?: string
  native_trade_id: string
  native_order_id?: string | null
  signal_id?: string | null
  contract?: string | null
  position_effect?: string | null
  quantity?: Amount | null
  price?: Amount | null
  fee?: Amount | null
  role?: string
  modeled_fill_at?: string | null
}

export interface Replay {
  run_id: string
  available: boolean
  reason?: string | null
  contract?: string
  frequency?: string
  revision?: string
  input_sha256?: string | null
  bars?: ReplayBar[]
  markers?: ReplayMarker[]
  trade?: Trade
  native_fills?: NativeFill[]
  attempts?: EvidenceFields[]
}

export type ExperimentKind = 'comparison' | 'oos' | 'walk_forward'
export type ExperimentAxis = 'parameters' | 'strategy' | 'product' | 'frequency' | 'commission' | 'slippage'
export type SelectionMetric = 'net_return' | 'max_drawdown'
export interface FoldConfig {
  train_warmup_start: string
  train_start: string
  train_end: string
  test_warmup_start: string
  test_start: string
  test_end: string
}

export interface ExperimentConfig {
  request_key: string
  kind: ExperimentKind
  axes: ExperimentAxis[]
  configs: RunConfig[]
  metric: SelectionMetric
  baseline_run_id?: string
  folds?: FoldConfig[]
}

export interface ExperimentMember {
  member_id: string
  fold?: number | null
  phase: string
  research_config: RunConfig
  run_id?: string | null
  status: string
  diagnostic?: string | null
  metrics?: Record<string, Metric | Amount | null>
}

export interface ExperimentFold extends EvidenceFields {
  fold: number
  selection_cutoff?: string
  selected_member_id?: string | null
  test_member_id?: string | null
  status: string
  diagnostic?: string | null
}

export interface Experiment {
  experiment_id: string
  kind: ExperimentKind
  status: string
  created_at: string
  updated_at: string
  definition?: EvidenceFields
  members?: ExperimentMember[]
  folds?: ExperimentFold[]
  comparison?: EvidenceFields
  evidence?: EvidenceFields
}

const root = '/backtests'
const runPath = (id: string) => `${root}/runs/${encodeURIComponent(id)}`
const experimentPath = (id: string) => `${root}/experiments/${encodeURIComponent(id)}`
const activePhases = new Set(['QUEUED', 'RUNNING', 'CANCELING'])

export function runInProgress(status?: string) {
  return status !== undefined && activePhases.has(status)
}

export function backtestDiagnostic(error: unknown): BacktestDiagnostic | undefined {
  const response = (error as { response?: { status?: number; data?: { detail?: Partial<Record<keyof BacktestDiagnostic, unknown>> } } })?.response
  const { code, trading_day, contract } = response?.data?.detail ?? {}
  if (typeof code === 'string' && /^[A-Z0-9_]{1,96}$/.test(code)) {
    return {
      code,
      trading_day: typeof trading_day === 'string' && /^\d{4}-\d{2}-\d{2}$/.test(trading_day) ? trading_day : undefined,
      contract: typeof contract === 'string' && /^[A-Z]{1,8}\d{3,4}$/.test(contract) ? contract : undefined,
    }
  }
  return response?.status === 422 ? { code: 'INPUT_VALIDATION_FAILED' } : undefined
}

export const diagnosticCode = (error: unknown) => backtestDiagnostic(error)?.code

export interface GuidedBacktestChoice {
  product: string
  product_label: string
  strategy_id: string
  strategy_label: string
  frequencies: string[]
}

export async function readEligibility(signal: AbortSignal) {
  const result = await request.get<unknown, { items: Eligibility[]; guided?: GuidedBacktestChoice[] }>(`${root}/eligibility`, { signal })
  return {
    items: result.items.filter(row => !isRetiredStrategy(row.strategy_id)),
    guided: result.guided?.filter(row => !isRetiredStrategy(row.strategy_id)),
  }
}

export async function readTemplates(signal: AbortSignal) {
  const result = await request.get<unknown, { items: Template[] }>(`${root}/templates`, { signal })
  return { items: result.items.filter(item => !isRetiredStrategy(item.config.strategy_id)) }
}

export const saveTemplate = (id: string, name: string, config: RunConfig) =>
  request.put<unknown, Template>(`${root}/templates/${encodeURIComponent(id)}`, { name, config })

export async function readRuns(filters: RunFilters, offset: number, limit: number, signal: AbortSignal) {
  const page = await request.get<unknown, RunPage>(`${root}/runs`, {
    params: { ...Object.fromEntries(Object.entries(filters).filter(([, value]) => value)), offset, limit }, signal,
  })
  // Counts, pagination and latest links must come from one consistent server-side scope.
  if ([...page.items, page.latest_attempt, page.latest_success].some(run =>
    run && typeof run !== 'string' && isRetiredStrategy(run.config?.strategy_id))) throw Error('BACKTEST_SCOPE_MISMATCH')
  return page
}

export const readBacktestPreflight = (selection: BacktestSelection, signal: AbortSignal) =>
  request.post<unknown, BacktestPreflight>(`${root}/preflight`, selection, { signal, timeout: 55_000 })

async function acceptRun(path: string, body: { request_key: string; config?: RunConfig; end?: string; selection?: BacktestSelection; preflight_id?: string; start?: string; previously_reviewed?: boolean }) {
  const response = await request.post<unknown, AxiosResponse<Run>>(path, body, { preserveResponse: true, timeout: 55_000 } as ConditionalRequestConfig)
  const id = response.data?.run_id
  if (response.status !== 202 || typeof id !== 'string' || !/^[A-Za-z0-9_-]{1,100}$/.test(id)) {
    throw new Error('BACKTEST_SUBMISSION_UNCONFIRMED')
  }
  return response.data
}

export const submitRun = (request_key: string, config: RunConfig) =>
  acceptRun(`${root}/runs`, { request_key, config })

export const submitSelection = (request_key: string, selection: BacktestSelection, preflight_id: string) =>
  acceptRun(`${root}/runs`, { request_key, selection, preflight_id })

export async function readRun(id: string, signal: AbortSignal) {
  const run = await request.get<unknown, Run>(runPath(id), { signal })
  if (isRetiredStrategy(run.config.strategy_id)) throw Error('BACKTEST_RUN_NOT_FOUND')
  return run
}

interface ChartFillPage extends NewowFillWindow {
  run_id: string
  product: string
  strategy_id: string
  signal_frequency: string
  result_digest: string
  items: NewowChartFill[]
  total: number
}

export const readLatestNewowBacktest = (selection: NewowFillSelection, signal: AbortSignal) =>
  request.get<unknown, unknown>(`${root}/chart-runs/latest`, {
    signal, readChannel: 'backtestChart', readPriority: READ_PRIORITY.foreground,
    params: { product: selection.product, strategy_id: newowBacktestStrategyId(selection.strategy), signal_frequency: selection.frequency },
  })

export const readBacktestChartFills = (id: string, window: NewowFillWindow, offset: number, limit: number,
  signal: AbortSignal, identity: Pick<NewowChartRun, 'source' | 'resultDigest'>) =>
  request.get<unknown, ChartFillPage>(runPath(id) + '/fills', {
    signal, readChannel: 'backtestChart',
    params: { ...window, offset, limit, chart_anchors: true,
      chart_source: identity.source, expected_result_digest: identity.resultDigest },
  })

export const cancelRun = (id: string) => request.post<unknown, Run>(`${runPath(id)}/cancel`)

export const rerun = (id: string, request_key: string) =>
  acceptRun(`${runPath(id)}/rerun`, { request_key })

export const extendRun = (id: string, end: string, request_key: string) =>
  acceptRun(`${runPath(id)}/extend`, { end, request_key })

export const readHoldoutPreflight = (id: string, start: string, end: string, signal: AbortSignal) =>
  request.post<unknown, BacktestPreflight>(`${runPath(id)}/holdout/preflight`, { start, end }, { signal, timeout: 55_000 })

export const submitHoldout = (id: string, start: string, end: string, request_key: string, previously_reviewed: boolean, preflight_id: string) =>
  acceptRun(`${runPath(id)}/holdout`, { start, end, request_key, preflight_id, ...(previously_reviewed ? { previously_reviewed } : {}) })

export const readRunEvents = (id: string, signal: AbortSignal) =>
  request.get<unknown, { run_id: string; items: RunEvent[] }>(`${runPath(id)}/events`, { signal })

export const readTrades = (id: string, offset: number, limit: number, signal: AbortSignal) =>
  request.get<unknown, RunRows<Trade>>(`${runPath(id)}/trades`, { signal, params: { offset, limit } })

export const readEquity = (id: string, offset: number, limit: number, signal: AbortSignal) =>
  request.get<unknown, RunRows<Equity>>(`${runPath(id)}/equity`, { signal, params: { offset, limit } })

export interface SettlementDay {
  result_digest?: string
  run_id: string
  contract: string
  trading_day: string
  data_revision: string
  equity: string
  trade_links: Record<string, Trade | null>
  previous_equity: string
  change: string
  fees: string
  settlement: {
    settlement_price: string
    after: { native_equity: { repr: string }; native_position: unknown }
    marks?: Array<{
      contract: string
      settlement: string
      previous_settlement: string
      previous_quantity: number
      quantity: number
      gross: string
      fees: string
      net: string
    }>
  }
  fills: NativeFill[]
  bars: ReplayBar[]
  bars_by_contract?: Record<string, ReplayBar[]>
}

export const readSettlementDay = (id: string, day: string, signal: AbortSignal) =>
  request.get<unknown, SettlementDay>(`${runPath(id)}/settlements/${encodeURIComponent(day)}`, { signal })

export const readReplay = (id: string, trade: string, signal: AbortSignal) =>
  request.get<unknown, Replay>(`${runPath(id)}/replay/${encodeURIComponent(trade)}`, { signal })

export const readReport = (id: string, signal: AbortSignal) =>
  request.get<unknown, BacktestReport>(`${runPath(id)}/report`, { signal })

export const readExperiments = (signal: AbortSignal, page?: { limit: number; offset: number }) =>
  request.get<unknown, Rows<Experiment> & { total?: number }>(`${root}/experiments`, { signal, params: page })

export async function submitExperiment(definition: ExperimentConfig) {
  const response = await request.post<unknown, AxiosResponse<Experiment>>(
    `${root}/experiments`, definition, { preserveResponse: true } as ConditionalRequestConfig,
  )
  const id = response.data?.experiment_id
  if (response.status !== 202 || typeof id !== 'string' || !/^[a-f0-9]{32}$/.test(id)) {
    throw new Error('BACKTEST_SUBMISSION_UNCONFIRMED')
  }
  return response.data
}

export const readExperiment = (id: string, signal: AbortSignal) =>
  request.get<unknown, Experiment>(experimentPath(id), { signal })

export const readExperimentEvidence = (id: string, signal: AbortSignal) =>
  request.get<unknown, EvidenceFields>(`${experimentPath(id)}/evidence`, { signal })
