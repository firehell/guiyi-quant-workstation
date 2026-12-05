import type { ClassicPatternEvent } from '../utils/classicPatterns'
import request from './request'

export type SpaceOutcome = 'TARGET_FIRST' | 'STOP_FIRST' | 'SAME_MINUTE_AMBIGUOUS' | 'UNRESOLVED'
export type PivotPath = 'CLOSE_BEYOND' | 'TOUCH_ONLY' | 'UNTOUCHED'
export type PivotOrder = 'CROSSED_BEFORE_STOP' | 'STOP_BEFORE_CROSS' | 'UNRESOLVED'
export type IntactVerdict = 'INSUFFICIENT' | 'SUFFICIENT' | 'MISSING'

interface CasePath {
  outcome_1r: SpaceOutcome
  outcome_2r: SpaceOutcome
  path_start: string
  path_end: string
  path_minutes: number
  first_touch: Record<'stop' | 'protect' | 'target' | 'pivot', string | null>
  pivot: string
  pivot_source_end: string
  pivot_confirmed_end: string
  pivot_age_bars: number
  pivot_prebroken: boolean
  pivot_first_prior_close_beyond: string | null
  intact_pivot: string | null
  intact_space: string | null
  intact_verdict: IntactVerdict
  intact_open_verdict: IntactVerdict
  intact_open_pivot: string | null
  intact_open_space: string | null
  pivot_path: PivotPath
  pivot_first_close_beyond: string | null
  pivot_vs_stop: PivotOrder
}

interface SpaceCase {
  signal_id: string
  overlap_group: string
  overlap_group_size: number
  contract: string
  direction: 'LONG' | 'SHORT'
  kind: ClassicPatternEvent['kind']
  trigger: string
  pattern_id: string
  signal_bar_end: string
  signal_available_at: string
  reference_price: string
  reference_obstacle: string
  reference_room: string
  reference_target_distance: string
  reference_lots: number
  candidate_open_at: string | null
  candidate_open_price: string | null
  entry: string | null
  actual_obstacle: string
  actual_room: string | null
  actual_target_distance: string | null
  actual_lots: number | null
  stop: string | null
  protect: string | null
  target: string | null
  intact_open_eligible: boolean
  non_space_blocks: string[]
  path: CasePath
}

export interface SpaceReview {
  review_digest: string
  source_run_id: string
  source_result_digest: string
  cases: SpaceCase[]
  summary: {
    count: number
    intact_gate_counts: { signal_sufficient: number; open_sufficient: number; non_space_passed: number }
    outcome_1r: Record<SpaceOutcome, number>
    outcome_2r: Record<SpaceOutcome, number>
    stale_vs_outcome_2r: Record<'PREBROKEN' | 'INTACT', Record<SpaceOutcome, number>>
    intact_vs_outcome_2r: Record<IntactVerdict, Record<SpaceOutcome, number>>
    pivot_path: Record<PivotPath, number>
    pivot_vs_stop: Record<PivotOrder, number>
  }
}

const path = (runId: string) => `/backtests/runs/${encodeURIComponent(runId)}/luyao-space-review`

export const readSpaceReview = (runId: string, signal: AbortSignal) =>
  request.get<unknown, SpaceReview>(path(runId), { signal })

export const createSpaceReview = (runId: string, signal: AbortSignal) =>
  request.post<unknown, SpaceReview>(path(runId), undefined, { signal, timeout: 320_000 })
