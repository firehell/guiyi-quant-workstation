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
