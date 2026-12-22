import request from './request'
import type { PaperSimulation } from './subingPortfolio'
import type { SimulationWorkspace } from './simulationCenter'
import { isRetiredStrategy } from '@/utils/retiredStrategies'

export type StrategyDomain = 'newow' | 'htdy' | 'subing'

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

export interface StrategyProjection {
  accounts?: SimulationWorkspace['accounts']
  paper?: {
    equity: string | null
    day_net: string | null
    position_count: number
    pending_count: number
    last_fill: PaperSimulation['fills'][number] | null
  }
  source: string
  status: string
  source_as_of?: string | null
  diagnostic?: string | null
  domain_status?: string | null
  [key: string]: unknown
}

export interface StrategyDetail extends Partial<StrategyProjection> {
  version: string
  strategy: StrategyDefinition
  capability?: Record<string, string[] | null>
  capability_version?: string
  source: string
  input_requirements?: string[]
  research_focus?: {
    research_id: string
    name: string
    product: string
    frequency: string
    scope: string
    entry_filter: string
    qualification: string
    runs: { holdout: string[]; development: string[] }
  }
  research_notes?: string[]
  allowed_uses?: string[]
  references?: VersionReference[]
  policy?: Record<string, unknown>
}

interface Selection {
  product: string
  frequency: string
}

export async function readStrategies(signal: AbortSignal) {
  const directory = await request.get<unknown, { version: string; items: StrategyDefinition[] }>('/strategies', { signal })
  return { ...directory, items: directory.items.filter(item => !isRetiredStrategy(item.strategy_id)) }
}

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
