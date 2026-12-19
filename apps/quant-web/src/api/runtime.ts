import request from './request'


export interface RuntimeComponentHealth {
  status: string
  latency_ms: number | null
  error_type: string | null
  error_message: string | null
}

export interface RuntimeMarketCoverage {
  state: string
  trading_day?: string | null
  contract?: string | null
  sessions?: { start: string; end: string }[]
  first_missing_bar_end?: string | null
  archived_first_missing_bar_end?: string
  archived_gap_trading_day?: string
  expected_bar_end?: string | null
  last_observed_bar_end?: string | null
  expected_by_frequency?: Record<string, string>
}

export interface RuntimeLiveMarketHealth {
  status: string
  configured_enabled: boolean
  operational_count: number
  subscribed_count: number
  last_heartbeat_at: string | null
  last_bar_at: string | null
  phase_counts: Record<string, number>
  phase_by_product?: Record<string, string>
  contract_preparation?: { running: boolean; error?: string | null; current?: PreparationSummary }
  coverage_state?: string
  coverage?: Record<string, RuntimeMarketCoverage>
  error_type: string | null
  error_message: string | null
}

export interface RuntimeAfterMarketRun {
  trading_day: string
  status: string
  attempts: number | null
  started_at: string
  finished_at: string
  products: string[]
  error_code: string | null
}

export interface RuntimeAfterMarketCurrentRun {
  scheduled_date: string
  started_at: string
  products: string[]
  attempt?: number
  stage?: string
  updated_at?: string
  stage_started_at?: string
  elapsed_seconds?: number
  current_symbol?: string | null
  current_partition?: { dataset: string[]; year: number; month: number } | null
  counters?: Record<string, { completed: number; total?: number }>
  stage_durations?: Record<string, number>
  retry_at?: string | null
}

export interface RuntimeAfterMarketInterruption {
  trading_day: string
  started_at: string
  closed_at: string
  snapshot_checked_at: string
  snapshot_classification: 'not_verified_missing' | 'verified_match'
  reconciliation_verified: boolean
}

export interface RuntimeAfterMarketHealth {
  status: string
  configured_enabled: boolean
  run_state: string
  expected_trading_day: string | null
  current_run: RuntimeAfterMarketCurrentRun | null
  last_run: RuntimeAfterMarketRun | null
  retained_success?: RuntimeRetainedAfterMarketRun
  retained_archive?: { trading_day: string; finished_at: string; product_count: number }
  retained_failure?: RuntimeRetainedAfterMarketRun
  last_interruption?: RuntimeAfterMarketInterruption | null
  last_successful_trading_day: string | null
  last_failure: Record<string, string> | null
  error_type: string | null
  error_message: string | null
}

export interface RuntimeRetainedAfterMarketRun {
  trading_day: string
  source_commit: string
  source_status_sha256: string
  source_run_started_at: string
  source_run_finished_at: string
  source_run_status: string
  retained_at: string
  error_code?: string
}

export interface RuntimeWeeklyAuditHealth {
  predecessor?: {
    status: 'passed' | 'findings' | 'failed' | 'skipped_busy'
    finished_at: string
    through: string | null
    completed: number
    total: number
    finding_count: number | null
  } | null
  status: 'disabled' | 'not_run' | 'missed' | 'running' | 'passed' | 'findings' | 'failed' | 'skipped_busy' | 'stuck' | 'stale' | 'invalid'
  configured_enabled: boolean
  scheduled_for: string | null
  readonly: true
  scope: 'operational_full_history'
  through: string | null
  finding_count: number | null
  started_at: string | null
  updated_at: string | null
  finished_at: string | null
  completed: number | null
  total: number | null
  current_symbol: string | null
  error_type?: string | null
}

export interface RuntimeServiceIdentity {
  status: string
  process_state?: 'running' | 'idle' | 'unloaded' | null
  loaded_pid?: number | null
  runtime_tag?: string | null
  runtime_commit?: string | null
  runtime_generation?: number | null
  error_type?: string | null
}

interface RuntimeServiceHealthSummary {
  status: string
  error_type?: string | null
  last_heartbeat_at?: string | null
}

export interface RuntimeHealthResponse {
  status: string
  runtime_identity?: { status: string; services: Record<string, RuntimeServiceIdentity> } | null
  generated_at: string
  readonly: boolean
  would_start_services: boolean
  would_enqueue_jobs: boolean
  components: {
    indicator_archive?: RuntimeServiceHealthSummary & {
      stage?: 'waiting_archive' | 'calculating' | 'current' | 'partial' | 'unavailable' | null
      reference_retired?: boolean
      indicator_archive_unavailable?: number | null
    } | null
    late_provider_recovery?: RuntimeServiceHealthSummary | null
    market_feed?: RuntimeServiceHealthSummary | null
    db: RuntimeComponentHealth
    redis: RuntimeComponentHealth
    live_market: RuntimeLiveMarketHealth
    after_market: RuntimeAfterMarketHealth
    weekly_audit?: RuntimeWeeklyAuditHealth | null
  }
}

export async function readWorkstationHealth(signal: AbortSignal) {
  const data = await getRuntimeHealth(signal)
  if (!data || typeof data.status !== 'string' || typeof data.generated_at !== 'string' || !data.components) {
    throw new Error('RUNTIME_HEALTH_INVALID')
  }
  return data
}

export function getRuntimeHealth(signal?: AbortSignal) {
  return request.get<never, RuntimeHealthResponse>('/api/runtime/health', { signal })
}

export interface PreparationSummary {
  trading_day: string | null
  confirmed: number
  changed: number
  ready: number
  blocked: number
  pending: number
}

export interface PreparationUnit {
  status: string
  stage?: string
  reason?: string
  inspection_error?: string
  missing_bars?: number
  missing_months?: string[]
  validated_at?: string
  checked_at?: string
  retry_at?: string
  recovered_at?: string
  receipt_sha256?: string
  plan_sha256?: string
}

export interface PreparationRow {
  product: string
  contract: string
  previous: string | null
  trading_day: string
  through: string
  units: Record<string, PreparationUnit>
}

export interface PreparationSnapshot {
  as_of: string | null
  operational_count: number
  current: PreparationSummary | null
  rows: PreparationRow[]
  waiting: { product: string; reason: string }[]
  waiting_truncated: boolean
  error: string | null
}

export async function readContractPreparation(signal: AbortSignal) {
  const data = await request.get<never, PreparationSnapshot>('/api/runtime/contract-preparation', { signal })
  if (!Array.isArray(data?.rows) || !Array.isArray(data?.waiting)) throw new Error('PREPARATION_UNAVAILABLE')
  return data
}
