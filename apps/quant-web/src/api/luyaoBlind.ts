import request from './request'

export type Reviewer = 'A' | 'B'
export type EntryRoute = 'ANCHOR' | 'ABSOLUTE_REVERSAL' | 'UNRESOLVED'
export type ManagementAction = 'HOLD' | 'PROTECT' | 'EXIT'
export interface ManagementProgress {
  direction: Direction
  reference_price: string
  step: number
  active: Reviewer[]
  locked: Reviewer[]
  complete: boolean
  visible_bars: BlindBar[]
  decisions: { reviewer: Reviewer; step: number; action: ManagementAction; reason: string; locked_at: string }[] | null
}
export type Direction = 'LONG' | 'SHORT' | 'NEUTRAL'
export interface BlindWindow {
  product: string
  sampling_arm?: 'natural' | 'opportunity'
  since: string
  cutoff: string
  through: string
  cohort: 'discovery' | 'replication'
}
export interface BlindLabel {
  case_id: string
  direction: Direction
  route?: EntryRoute
  trigger_i?: number | null
  invalidation?: string | null
  anchor: string | null
  pressure: string | null
  take: boolean
  reason: string
}
export interface BlindSummary {
  study_id: string
  status: 'OPEN' | 'READY_TO_REVEAL' | 'MANAGING' | 'REVEALED'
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
  minute_bars?: BlindBar[]
  flow_observations?: Array<{ i: number; side: string; close: string; volume: string; oi_change: string }>
  daily_range_location?: { low: string; high: string; lookback: number }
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
  sampling_arm?: BlindWindow['sampling_arm']
  risk_reference_path?: {
    status: string; frequency?: string; reference_price?: string; diagnostic?: string
    levels?: Record<string,string>; first_crossing_bar_end?: Record<string,string>
    initial_stop_vs_threshold?: Record<string,string>
  }
  first_trigger_at?: Partial<Record<Reviewer, string | null>>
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
  entry_groups?: Record<string, { cases: number; both_take: number; one_take: number; both_skip: number; same_side_route: number; same_first_trigger: number }>
  conclusions: string[]
}
export interface SamplingAudit {
  provenance: 'RECOVERED_PRELOCK_OUTPUT' | 'AT_ENROLLMENT'
  calendar_day_budget_per_screen: number
  attempts: number
  screens: { cohort: string; arm: string; route: EntryRoute | null; start: string; products: string[];
    requested: number; selected: number; excluded: Record<string,number>; attempts: number; selected_case_ids: string[] }[]
}
export interface BlindStudy extends BlindSummary {
  sampling_audit?: SamplingAudit
  management?: Record<string, ManagementProgress>
  protocol: { review_mode?: 'ENTRY_MANAGEMENT'; version: string; archive_scope?: string; judgment: string; score: string; risk: string; criteria?: string }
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
  request.post<unknown, BlindStudy>(root, { request_key, windows, review_mode: 'ENTRY_MANAGEMENT' }, { timeout: 120_000 })
export const submitBlindLabels = (id: string, reviewer: Reviewer, prefix_digest: string, labels: BlindLabel[]) =>
  request.post<unknown, BlindStudy>(`${studyPath(id)}/labels/${reviewer}`, { prefix_digest, labels })
export const revealBlindStudy = (id: string) =>
  request.post<unknown, BlindStudy>(`${studyPath(id)}/reveal`, undefined, { timeout: 120_000 })

export const submitManagement = (id: string, caseId: string, reviewer: Reviewer, step: number, action: ManagementAction, reason: string) =>
  request.post<unknown, BlindStudy>(`${studyPath(id)}/management/${encodeURIComponent(caseId)}/${reviewer}`, { step, action, reason })

export const sampleBlindStudy = () =>
  request.post<unknown, BlindStudy>(`${root}/sampling/entry-v1`, undefined, { timeout: 600_000 })

export interface ReviewerHistory { reviewer: Reviewer; decisions: NonNullable<ManagementProgress['decisions']>; protected: boolean }
export const readManagementHistory = (id: string, caseId: string, reviewer: Reviewer, signal: AbortSignal) =>
  request.get<unknown, ReviewerHistory>(`${studyPath(id)}/management/${encodeURIComponent(caseId)}/${reviewer}`, { signal })
