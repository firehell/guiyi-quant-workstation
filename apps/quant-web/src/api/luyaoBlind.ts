import request from './request'

export type Reviewer = 'A' | 'B'
export type Direction = 'LONG' | 'SHORT' | 'NEUTRAL'
export interface BlindWindow {
  product: string
  since: string
  cutoff: string
  through: string
  cohort: 'discovery' | 'replication'
}
export interface BlindLabel {
  case_id: string
  direction: Direction
  anchor: string | null
  pressure: string | null
  take: boolean
  reason: string
}
export interface BlindSummary {
  study_id: string
  status: 'OPEN' | 'READY_TO_REVEAL' | 'REVEALED'
  case_count: number
  locked_reviewers: Reviewer[]
  created_at: string
}
export interface BlindBar {
  i: number; o: string; h: string; l: string; c: string; v: string; oi: string | null
}
export interface BlindPrefix {
  case_id: string
  bars: BlindBar[]
  daily: BlindBar[]
  tick: string
  atr: string
  current: string
  risk_distance: { LONG: string | null; SHORT: string | null }
  reward_distance: { LONG: string | null; SHORT: string | null }
  pivots: Array<{ i: number; confirmed_i: number; side: 'high' | 'low'; price: string }>
  observations: Array<{ i: number; kind: string; trigger: string; side: string; level: string }>
}
export interface BlindCaseResult {
  case_id: string
  product: string
  contract: string
  cutoff: string
  through: string
  cohort: 'discovery' | 'replication'
  status: 'SCORED' | 'INSUFFICIENT' | 'ROLLOVER_INTERRUPTED'
  future_bars: (BlindBar & { at: string })[]
  first_close?: string
  last_close?: string
  high?: string
  low?: string
  delta?: string
  outcome_direction?: Direction
  by_reviewer: Partial<Record<Reviewer, {
    direction_correct: boolean | null; anchor_touched: boolean | null; pressure_touched: boolean | null
  }>>
}
export interface GroupStats {
  cases: number
  scored: number
  agreement: Record<'direction' | 'take' | 'anchor' | 'pressure', Rate>
  candidates: Record<'nearest_anchor' | 'nearest_obstacle' | 'veto_2r', Rate>
  direction_accuracy: Record<Reviewer, Rate>
  take_count: Record<Reviewer, number>
}
export interface Rate { matched: number; eligible: number }
export interface BlindResult {
  cases: BlindCaseResult[]
  groups: Record<'discovery' | 'replication', GroupStats>
  conclusions: string[]
}
export interface BlindStudy extends BlindSummary {
  protocol: { version: string; archive_scope?: string; judgment: string; score: string; risk: string; criteria?: string }
  prefix_digest: string
  prefixes: BlindPrefix[]
  labels: Record<Reviewer, BlindLabel[]> | null
  result: BlindResult | null
}

const root = '/backtests/luyao-blind'
const studyPath = (id: string) => `${root}/${encodeURIComponent(id)}`
export const readBlindStudies = (offset: number, limit: number, signal: AbortSignal) =>
  request.get<unknown, { items: BlindSummary[]; total: number }>(root, { params: { offset, limit }, signal })
export const readBlindStudy = (id: string, signal: AbortSignal) =>
  request.get<unknown, BlindStudy>(studyPath(id), { signal })
export const prepareBlindStudy = (request_key: string, windows: BlindWindow[]) =>
  request.post<unknown, BlindStudy>(root, { request_key, windows }, { timeout: 120_000 })
export const submitBlindLabels = (id: string, reviewer: Reviewer, prefix_digest: string, labels: BlindLabel[]) =>
  request.post<unknown, BlindStudy>(`${studyPath(id)}/labels/${reviewer}`, { prefix_digest, labels })
export const revealBlindStudy = (id: string) =>
  request.post<unknown, BlindStudy>(`${studyPath(id)}/reveal`, undefined, { timeout: 120_000 })
