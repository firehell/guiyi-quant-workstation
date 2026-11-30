import request from './request'
import type { RuntimeAlertProjection } from '../utils/runtimeHealthTypes'

export { normalizeRuntimeAlertProjection } from '../utils/runtimeHealthTypes'
export type { RuntimeAlertProjection, RuntimeAlertRuleErrorType, RuntimeAlertRuleStatus } from '../utils/runtimeHealthTypes'

export interface RuntimeComponentHealth {
  status: string
  latency_ms: number | null
  error_type: string | null
  error_message: string | null
}

export interface RuntimeLiveMarketHealth {
  status: string
  configured_enabled: boolean
  operational_count: number
  subscribed_count: number
  last_heartbeat_at: string | null
  last_bar_at: string | null
  phase_counts: Record<string, number>
  coverage_state?: string
  coverage?: Record<string, { state: string; first_missing_bar_end?: string | null; expected_bar_end?: string | null }>
  error_type: string | null
  error_message: string | null
}

export interface RuntimeAfterMarketFailureNotification {
  attempted_at: string
  state: 'provider_accepted' | 'failed'
  error_type: string | null
}

export interface RuntimeAfterMarketRun {
  trading_day: string
  status: string
  attempts: number | null
  started_at: string
  finished_at: string
  products: string[]
  error_code: string | null
  failure_notification: RuntimeAfterMarketFailureNotification | null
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

export interface RuntimeAlertNotificationHealth {
  transport: string
  configured: boolean
  audience_count: number
  would_send: boolean
}

export interface RuntimeAlertHealth {
  status: string
  configured_enabled: boolean
  notification: RuntimeAlertNotificationHealth
  last_heartbeat_at: string | null
  enabled_rule_count: number
  scope_product_count: number
  processing_state: string
  notification_state: string
  last_processed_bar_at: string | null
  last_processing_success_at: string | null
  last_processing_failure_at: string | null
  processing_error_type: string | null
  last_event_at: string | null
  last_transport_attempt_at: string | null
  last_provider_accepted_at: string | null
  last_notification_failure_at: string | null
  notification_acknowledged_at: string | null
  notification_error_type: string | null
  consecutive_notification_failures: number
  error_type: string | null
  rule_status?: RuntimeAlertProjection['rule_status']
  coverage_state?: string
  coverage?: Record<string, { state: string; symbol?: string; frequency?: string; error_type?: string | null; input_error_code?: string | null }>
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
  would_send_notifications: boolean
  components: {
    reference_worker?: RuntimeServiceHealthSummary & { receipt_stage?: 'waiting_archive' | 'calculating' | 'current' | 'pending' | 'unavailable' | null } | null
    late_provider_recovery?: RuntimeServiceHealthSummary | null
    market_feed?: RuntimeServiceHealthSummary | null
    db: RuntimeComponentHealth
    redis: RuntimeComponentHealth
    live_market: RuntimeLiveMarketHealth
    after_market: RuntimeAfterMarketHealth
    weekly_audit?: RuntimeWeeklyAuditHealth | null
    alert: RuntimeAlertHealth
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
