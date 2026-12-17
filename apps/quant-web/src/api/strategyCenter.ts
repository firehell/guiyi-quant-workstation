import request from './request'
import type { ClassicPatternEvent } from '@/utils/classicPatterns'

export type StrategyDomain = 'newow' | 'htdy' | 'subing' | 'bd_luyao'

export interface StrategyDefinition {
  strategy_id: string
  domain: StrategyDomain
  name: string
  kind: string
  owner_key: string
  description: string
  dependencies: string[]
  lifecycle: string
}

export interface VersionReference {
  kind: string
  value: string
  source: string
}

export interface LuyaoSample {
  physical_contract: string
  segment_id: string
  source_revision: string
  since: string
  through: string
  bars: number
  warmup_bars: number
  setups: {
    kind: ClassicPatternEvent['kind']
    trigger: 'BREAKOUT' | 'RETEST' | 'TOUCH'
    side: 'LONG' | 'SHORT'
    pattern_id: string
    available_at: string
    reference_price: string
  }[]
}

export interface LuyaoFlowSample {
  profile_id: string
  source: string
  source_revision: string
  physical_contract: string
  frequency: '1m'
  since: string
  through: string
  bars: number
  observed_sessions: number
  count: number
  counts_by_side: Partial<Record<'LONG' | 'SHORT', number>>
  examples: {
    bar_end: string
    side: 'LONG' | 'SHORT'
    close: string
    volume: string
    open_interest_change: string
  }[]
}

export interface LuyaoBlindArchive {
  status: string
  studies: Array<{ study_id: string; revealed_at: string; protocol: string; groups: Array<{
    sampling_arm: string; cohort: string; cases: number; scored: number; joint_take: number; one_take: number
    opposite_take: number; both_skip: number; same_trigger: number; anchor: number; reversal: number
    vetoed: number; space_clear: number; space_unknown: number
  }> }>
}

export interface SubingV5Account {
  run_id: string
  slippage_ticks: number
  net_pnl: string
  max_drawdown_pct: string
  closed: number
  open: number
}

export interface SubingV5Item {
  product: string
  label: string
  start: string
  end: string
  status: string
  primary?: SubingV5Account
  stress?: SubingV5Account
}

export interface FusionStudy {
  study: 'bd_luyao_v1'
  start: string
  end: string
  items: Array<{
    product: string
    stage: 'A' | 'B' | 'C' | 'D' | 'E' | 'F'
    direction: 'BOTH' | 'LONG' | 'SHORT'
    slippage_ticks: number
    status: 'COMPLETE' | 'BLOCKED'
    reason?: string
    contract?: string
    trading_day?: string
    linked?: boolean
    run_id?: string
    net_pnl?: string
    return_pct?: string
    max_drawdown_pct?: string
    win_rate_pct?: string | null
    trade_count?: number
    fees?: string
    core_net?: string
    tactical_net?: string
  }>
}

export const readArchivedLuyao = (signal: AbortSignal) =>
  request.get<unknown, StrategyProjection>('/strategies/bd_luyao/archive/luyao', { signal })

export interface StrategyProjection {
  study?: FusionStudy | null
  items?: SubingV5Item[]
  blind_archive?: LuyaoBlindArchive
  source: string
  status: string
  source_as_of?: string | null
  diagnostic?: string | null
  domain_status?: string | null
  samples?: LuyaoSample[]
  intraday_research?: { status: string; sample?: LuyaoFlowSample }
  [key: string]: unknown
}

export interface StrategyDetail extends Partial<StrategyProjection> {
  version: string
  strategy: StrategyDefinition
  capability?: Record<string, string[] | null>
  capability_version?: string
  source: string
  input_requirements?: string[]
  research_notes?: string[]
  allowed_uses?: string[]
  references?: VersionReference[]
  policy?: Record<string, unknown>
}

interface Selection {
  product: string
  frequency: string
}

export const readStrategies = (signal: AbortSignal) =>
  request.get<unknown, { version: string; items: StrategyDefinition[] }>('/strategies', { signal })

export const readStrategyRuntime = (signal: AbortSignal) =>
  request.get<unknown, { domains: Record<StrategyDomain, StrategyProjection> }>('/strategies/runtime', { signal })

export const readStrategyDetail = (id: string, signal: AbortSignal) =>
  request.get<unknown, StrategyDetail>(`/strategies/${encodeURIComponent(id)}`, { signal })

export const readStrategyProjection = (id: string, resource: 'bindings' | 'evidence', signal: AbortSignal, params?: Selection) =>
  request.get<unknown, StrategyProjection>(`/strategies/${encodeURIComponent(id)}/${resource}`, { signal, params })

export interface StrategyCandidateReview {
  review_id: string
  strategy_id: string
  experiment_id: string
  member_id: string
  reviewed_at: string
  reviewer: string
  decision: 'CONTINUE_RESEARCH' | 'REJECTED' | 'APPROVAL_RECORDED'
  reason: string
}

export interface StrategyShadowEvidence {
  strategy_id: string
  evidence_id: string
  run_id: string
  formula_version: string
  profile_id: string
  source: string
  source_sha256: string
  since: string
  through: string
  recorded_at: string
  outcome: 'OBSERVED' | 'INSUFFICIENT' | 'INTERRUPTED'
  note: string
}

export const readStrategyResearchRecords = (id: string, signal: AbortSignal) =>
  request.get<unknown, { source: string; reviews: StrategyCandidateReview[]; shadow: StrategyShadowEvidence[] }>(
    `/strategies/${encodeURIComponent(id)}/research-records`, { signal },
  )

interface HtdyStudyAccount {
  net_pnl: string
  max_drawdown_pct: string
  closed: number
  run_id: string
}
export interface HtdyStudy {
  status: string
  study: string
  first_settlement: string
  start: string
  end: string
  items: Array<{ product: string; label: string; status: string; primary?: HtdyStudyAccount; stress?: HtdyStudyAccount }>
}
export const readHtdyStudy = (signal: AbortSignal) =>
  request.get<unknown, HtdyStudy>('/strategies/htdy_60m/archive/prefix32', { signal })
