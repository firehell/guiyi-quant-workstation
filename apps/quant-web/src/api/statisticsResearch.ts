import request from './request'

export interface ResearchTaskSummary {
  id: string
  status: string
  reason?: string
  started_at?: string
  finished_at?: string
  updated_at?: string
  request: {
    source: { kind: string; run_id?: string; product?: string; contract?: string; feature?: string;
      event?: string; case_id?: string; book?: string; question?: string; quantiles?: 4 | 5; holdout_of?: string }
    rerun_of?: string | null
  }
}

export interface ResearchDefinition {
  id: string
  label: string
  category?: string
  version?: string
  formula_version?: string
  formula?: string
  lookback?: number
  description?: string
  confirmation?: string
  frequencies?: string[]
  parameters?: Record<string, unknown>
}

export interface ResearchDefinitions {
  factors: ResearchDefinition[]
  events: ResearchDefinition[]
  label_policies: ResearchDefinition[]
}

export interface ResearchSourceStatus { kind: string; status: string }
export interface FactorDistribution { p10: number; median: number; p90: number }

export const readResearchTasks = <T extends ResearchTaskSummary = ResearchTaskSummary>(signal?: AbortSignal, offset = 0) =>
  request.get<unknown, { items: T[]; next_offset?: number | null }>('/statistics-research/tasks', { signal, params: { offset } })

export const readResearchDefinitions = (signal?: AbortSignal) =>
  request.get<unknown, ResearchDefinitions>('/statistics-research/definitions', { signal })

export const readResearchSources = (signal?: AbortSignal) =>
  request.get<unknown, { sources: ResearchSourceStatus[]; version: string; worker: boolean }>('/statistics-research/sources', { signal })

export type PairedSide = 'strategy' | 'baseline'
export type PairedEvidenceKind = 'fills' | 'settlements'

interface PairedWindow {
  id: string
  product: string
  interval: string
  start: string
  end: string
  cohort: 'year' | 'scope'
  tier: 0 | 1 | 2
}

interface PairedRun {
  id: string
  sha256: string
  result_sha256: string
  strategy_id: string
  formula_version: string
  profile_id: string
  decision_policy: string
  fills_count: number
  settlements_count: number
}

interface PairedRunMetrics {
  net_cny: string
  net_return: string
  max_drawdown: string
  fees_cny: string
  fills: number
  closed_trades: number
}

export interface PairedComparison extends PairedWindow {
  status: 'COMPLETE'
  physical_contracts: string[]
  conditions: {
    initial_capital: string
    risk_fraction: string
    atr_multiple: string
    atr_bars: number
    warmup_bars: number
    commission_multiplier: string
    slippage_ticks: number
    input_manifest_sha256: string
  }
  metrics: {
    days: number
    sample_size_status: 'SMALL_SAMPLE' | 'DESCRIPTIVE_HISTORICAL'
    mean_daily_return_difference: string
    cumulative_return_difference: string
    max_drawdown_difference: string
    strategy: PairedRunMetrics
    baseline: PairedRunMetrics
  }
  runs: Record<PairedSide, PairedRun>
}

export interface PairedComparisons {
  status: 'AVAILABLE' | 'UNAVAILABLE'
  registration_id: string | null
  comparisons: PairedComparison[]
  excluded: (PairedWindow & { status: 'EVIDENCE_INSUFFICIENT'; reason: string; day?: string; contract?: string;
    commission_multiplier: string; slippage_ticks: number })[]
}

export interface PairedRawEvidence {
  pair_id: string
  side: PairedSide
  kind: PairedEvidenceKind
  run: PairedRun
  items: (Record<string, unknown> & { trading_day: string; contract: string })[]
  total: number
  offset: number
  next_offset: number | null
}

const pairedRoot = '/statistics-research/paired-comparisons'

export const readPairedComparisons = (signal: AbortSignal) =>
  request.get<unknown, PairedComparisons>(pairedRoot, { signal })

export const readPairedEvidence = (id: string, side: PairedSide, kind: PairedEvidenceKind, runId: string,
  day: string, offset: number, signal: AbortSignal) =>
  request.get<unknown, PairedRawEvidence>(`${pairedRoot}/${encodeURIComponent(id)}/${side}/${kind}`,
    { signal, params: { day: day || undefined, offset, run_id: runId } })
