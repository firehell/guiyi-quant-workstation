import request from './request'
import type { BlindPrefix, Direction, Reviewer } from './luyaoBlind'

export type PairRoute = 'ANCHOR' | 'ABSOLUTE_REVERSAL'
export type Stage = 'trigger' | 'close'
export type Transition = 'take_to_skip' | 'take_to_take' | 'skip_to_take' | 'skip_to_skip'
export type Condition = 'direction' | 'structure' | 'trigger_valid' | 'liquidity' | 'stop' | 'space'
export interface PairPacket extends BlindPrefix { route: PairRoute; direction: Direction }
export interface PairLabel {
  case_id: string; direction: Direction; take: boolean
  anchor: string | null; pressure: string | null; invalidation: string | null
  structure_ok: boolean | null; trigger_valid: boolean | null; reason: string
}
interface Metrics {
  reference: string; remaining_space: string | null; required_space: string | null; stop_distance: string | null
  risk_budget: string | null; open_interest: string | null; checks: Record<Condition, boolean | null>
}
interface CaseReview {
  transition: Transition; trigger: Metrics; close: Metrics; frozen_levels_at_close: Metrics
  changes: {condition: Condition; from: boolean | null; to: boolean | null}[]; trigger_reason: string; close_reason: string
}
interface PressureLine {
  pressure: string | null; distance: string | null; passes_2r: boolean | null
}
interface PressureComparison {
  reference: string; tick: string; required_space: string | null
  engine: PressureLine; candidate: PressureLine
  reviewers: Record<Reviewer, PressureLine & {price_delta_ticks: string | null; take: boolean}>
}
interface RouteStats {
  cases: number; reviewers: Record<Reviewer, Record<Transition,number>>; joint_take_to_skip: number; any_take_to_skip: number
}
export interface PairSummary {
  study_id: string; created_at: string; status: 'TRIGGER' | 'CLOSE_PENDING' | 'CLOSE' | 'REVEALED'; case_count: number
  locks: Record<Stage, Partial<Record<Reviewer,string>>>
}
export interface PairStudy extends PairSummary {
  prefix_digest: string | null; packets: PairPacket[] | null
  result: {routes: Record<PairRoute,RouteStats>; cases: {case_id: string; route: PairRoute; product: string; contract: string
    trigger_at: string; cutoff: string; pressure_comparison?: Record<Stage,PressureComparison>; reviews: Record<Reviewer,CaseReview>}[]} | null
  cases: {case_id: string; trigger: PairPacket; close: PairPacket}[] | null
  labels: Record<Stage,Record<Reviewer,PairLabel[]>> | null
}
const base = '/backtests/luyao-pair'
const link = (id: string) => base + '/' + encodeURIComponent(id)
export const listPairs = (signal?: AbortSignal) => request.get<unknown,{items: PairSummary[]; total: number}>(base, {signal})
export const readPair = (id: string, signal?: AbortSignal) => request.get<unknown,PairStudy>(link(id), {signal})
export const createPair = (design?: 'anchor_pressure') =>
  request.post<unknown,PairStudy>(base, undefined, {params: design ? {design} : undefined, timeout: 600_000})
export const openClose = (id: string) => request.post<unknown,PairStudy>(link(id) + '/close', undefined, {timeout: 180_000})
export const lockPair = (id: string, stage: Stage, r: Reviewer, prefix_digest: string, labels: PairLabel[]) =>
  request.post<unknown,PairStudy>(link(id) + '/labels/' + stage + '/' + r, {prefix_digest,labels}, {timeout: 180_000})
