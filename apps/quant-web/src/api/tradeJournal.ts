import request from './request'

export type Direction = 'LONG' | 'SHORT'
export type Period = 'day' | 'week' | 'month'
export type PendingSource = 'SUBING_PAPER' | 'HTDY_LOCAL_PAPER'
export type CalendarSource = PendingSource | 'SIMNOW'
export type Source = CalendarSource | 'TQKQ_HISTORY' | 'NEWOW_REFERENCE' | 'RQALPHA_BACKTEST'
export type FilterSource = Source | 'MANUAL'
export type AssessmentKey = 'market' | 'entry' | 'management' | 'exit' | 'execution'
export type Rating = 'MET' | 'PARTLY_MET' | 'MISSED' | 'UNASSESSED' | 'NOT_APPLICABLE'
export type PlanFields = {
  title: string
  direction: Direction | 'WATCH'
  frequencies: string[]
  market: string
  entry: string
  stop: string
  target: string
  sizing: string
  scenarios: string
}
export type Plan = {
  id: string
  trading_day: string
  product: string | null
  version: number
  recorded_at?: string
  content: PlanFields
}
export type CaseListItem = {
  id: string
  title: string
  trading_day: string
  product: string
  contract: string
  direction: Direction
  closed: boolean
  reviewed: boolean
  tags: string[]
  strategy?: string | null
  net?: string | null
}
export type Review = {
  dimensions: Partial<Record<AssessmentKey, { rating: Rating; tags: string[]; note: string }>>
  takeaway: string
  next_action: string
}
export type SummaryFields = {
  environment: string
  observations: string
  missed: string
  execution: string
  next_action: string
  case_ids: string[]
}
export type Evidence = {
  attribution?: import('./simulationCenter').Attribution
  native_id: string
  occurred_at: string
  contract: string
  direction: Direction
  action: string
  price: string | null
  fee: string | null
  quantity: number | null
  exit_price?: string | null
  net_pnl?: string | null
  reference_return?: string | null
  gross_realized?: string | null
  decision_id?: string | null
  signal?: string | null
  role?: string | null
  commission?: string | null
  execution_cost?: string | null
}
export type TimelineRow = {
  id: string
  kind: string
  occurred_at: string
  trading_day: string
  recorded_at: string
  removed_at: string | null
  removal_reason: string | null
  replaces_manual: string | null
  manual: { note: string; price: string | null; quantity: number | null; fee?: string | null } | null
  source: Source | null
  scope: string | null
  native_id: string | null
  evidence?: Evidence
  evidence_status?: string
}
type Version = { component_version: string }
export type Workspace = Version & {
  plans: Plan[]
  cases: CaseListItem[]
  summary: { version: number; content: SummaryFields } | null
  next_offset: number | null
}
export type Detail = Version & {
  case: Omit<CaseListItem, 'reviewed'> & { version: number; review: Review | null }
  plan: Plan | null
  timeline: TimelineRow[]
  linked_net?: string | null
}
export type EvidenceList = Version & {
  scope: string | null
  scopes: string[]
  scope_labels: Record<string, string>
  status: string
  items: Evidence[]
  has_more: boolean
}

const root = '/trade-journal'
export const readJournal = (params: Record<string, string | number | undefined>, signal: AbortSignal) =>
  request.get<unknown, Workspace>(root, { params, signal })
export const readComparisons = (params: { run_id: string; trade_id: string; contract: string; trading_day: string }, signal: AbortSignal) =>
  request.get<unknown, { items: Array<{ id: string; title: string; trading_day: string }> }>(root + '/comparisons', { params, signal })
export const readCase = (id: string, signal: AbortSignal) =>
  request.get<unknown, Detail>(root + '/cases/' + encodeURIComponent(id), { signal })
export const readEvidence = (params: Record<string, string | undefined>, signal: AbortSignal) =>
  request.get<unknown, EvidenceList>(root + '/evidence', { params, signal })
export const writeJournal = (path: string, body: object, idempotencyKey: string) =>
  request.put<unknown, Version & { id?: string; version?: number }>(root + path, body, {
    headers: { 'Idempotency-Key': idempotencyKey },
  })

export type CalendarDay = { status: string; fills: number; net: string | null }
export type JournalCalendar = {
  scope: string | null
  scopes: string[]
  status: string
  latest_day: string | null
  days: Record<string, CalendarDay>
  cases: { day: string; id: string; closed: boolean; reviewed: boolean }[]
}
export type LibraryKind = 'GOOD_CASE' | 'MISTAKE' | 'PATTERN' | 'RULE'
export type LibraryEntry = {
  id: string
  version: number
  case_id: string | null
  observation_id: string | null
  content: { kind: LibraryKind; title: string; note: string }
}
export type JournalLibrary = {
  entries: LibraryEntry[]
  tags: { tag: string; label: string; disabled: boolean }[]
}
export const readCalendar = (month: string, source: CalendarSource, scope: string, signal: AbortSignal) =>
  request.get<unknown, JournalCalendar>(root + '/calendar', { params: { month, source, scope: scope || undefined }, signal })
export const readLibrary = (signal: AbortSignal) =>
  request.get<unknown, JournalLibrary>(root + '/library', { signal })

export type JournalFill = Evidence & { case_id: string | null; trading_day: string }
export type ArchiveTarget = { source: CalendarSource; scope: string; fill: JournalFill }
export type FillInbox = Version & {
  status: string; scope: string | null; scopes: string[]
  items: JournalFill[]
  matching_cases?: Pick<CaseListItem, 'id' | 'title' | 'trading_day' | 'closed'>[]
}
export const readFillInbox = (day: string, source: CalendarSource, scope: string, signal: AbortSignal, native_id?: string) =>
  request.get<unknown, FillInbox>(root + '/fills', { params: { day, source, scope: scope || undefined, native_id }, signal })

export type PendingFills = Version & {
  source: PendingSource
  scope: string | null
  status: string
  items: JournalFill[]
  total: number | null
  matched_total: number | null
  next_offset: number | null
}
export type UnreviewedCases = Version & { items: CaseListItem[]; total: number; next_offset: number | null }
type PendingQuery = { source?: PendingSource; day?: string; product?: string; offset: number; limit: number }
export const readPendingFills = (params: PendingQuery & { source: PendingSource }, signal: AbortSignal) =>
  request.get<unknown, PendingFills>(root + '/pending', { params, signal })
export const readUnreviewed = (params: PendingQuery, signal: AbortSignal) =>
  request.get<unknown, UnreviewedCases>(root + '/unreviewed', { params, signal })

export const readPlanRevisions = (id: string, signal: AbortSignal) =>
  request.get<unknown, { items: Plan[] }>(root + '/plans/' + encodeURIComponent(id) + '/revisions', { signal })
