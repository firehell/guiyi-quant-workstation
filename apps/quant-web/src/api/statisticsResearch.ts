import request from './request'

export interface ResearchTaskSummary {
  id: string
  status: string
  reason?: string
  started_at?: string
  finished_at?: string
  updated_at?: string
  request: { source: { kind: string; run_id?: string } }
}

export const readResearchTasks = <T extends ResearchTaskSummary = ResearchTaskSummary>(signal?: AbortSignal) =>
  request.get<unknown, { items: T[] }>('/statistics-research/tasks', { signal })
