import type { NewowProductBar } from '../types/newowProduct'
import { previewInstant } from './candidatePreviewInstant.ts'
import { comparePositiveDecimalText } from './marketDisplay.ts'

interface Pivot {
  index: number
  kind: 'high' | 'low'
  price: string
  bar_end: string
  confirmed_at: string | null
}
type Missing = { reason: 'INSUFFICIENT_BARS' | 'INVALID_PRICE' | 'FLAT_RANGE' }
export interface AuxiliaryReference {
  version: 'newow_aux_3544_v1'
  frequency: string
  physical_contract: string
  segment_id: string
  calculation_segment_id: string
  bar_end: string
  count: number
  price_source: 'completed_close'
  page_kernel_parity: true
  page_parity: false
  executable: false
  fibonacci: Missing | {
    reason: null; range_source: 'high_low_10'; low: string; high: string; current: string; levels: string[]
    position: string; zone: number; near: number | null
  }
  waves: Missing | {
    reason: null; leg_count: number; tentative: Pivot
    legs: { label: string; start: Pivot; end: Pivot; direction: 'up' | 'down'; change_pct: string }[]
  }
}
const numeric = (s: unknown): s is string => typeof s === 'string' && s.trim() !== '' && Number.isFinite(Number(s))
const positive = (s: unknown) => numeric(s) && Number(s) > 0
const same = (x: string, y: string) => typeof x === 'string' && typeof y === 'string' && previewInstant(x) !== null && previewInstant(x) === previewInstant(y)
const equal = (x: string, y: string) => positive(x) && comparePositiveDecimalText(x, y) === 0

/** Reject a stale auxiliary without hiding an independently verified price chart. */
export function checkedAuxiliary(value: AuxiliaryReference | undefined, rows: readonly NewowProductBar[], frequency: string) {
  const last = rows.at(-1)
  if (!last || !value || value.version !== 'newow_aux_3544_v1' || value.executable !== false ||
      value.page_kernel_parity !== true || value.page_parity !== false || value.price_source !== 'completed_close' || value.frequency !== frequency ||
      value.physical_contract !== last.physical_contract || value.segment_id !== last.segment_id ||
      value.calculation_segment_id !== last.calculation_segment_id || !same(value.bar_end, last.bar_end)) return null
  const bars: NewowProductBar[] = []
  for (const bar of rows.slice(-60).reverse()) {
    if (!bar.completed || !bar.observation_eligible || bar.physical_contract !== last.physical_contract ||
        bar.segment_id !== last.segment_id || bar.calculation_segment_id !== last.calculation_segment_id) break
    bars.unshift(bar)
  }
  if (!bars.length || bars.length !== value.count) return null
  const { fibonacci: f, waves: w } = value
  const known = (s: string | null) => [null, 'INSUFFICIENT_BARS', 'INVALID_PRICE', 'FLAT_RANGE'].includes(s)
  if (!f || !w || !known(f.reason) || !known(w.reason)) return null
  if (f.reason === null && (f.range_source !== 'high_low_10' || bars.length < 10 || !equal(f.current, last.close) || !positive(f.low) ||
      !positive(f.high) || !numeric(f.position) || Number(f.position) < 0 || Number(f.position) > 100 ||
      ![0,1,2,3].includes(f.zone) || ![null,0,1,2].includes(f.near) || !Array.isArray(f.levels) ||
      f.levels.length !== 3 || ![f.low, ...f.levels, f.high].every((p,i,a) =>
        positive(p) && (!i || Number(p) > Number(a[i-1]))))) return null
  if (w.reason === null) {
    const valid = (p: Pivot) => {
      const b = p && bars[p.index]
      return b && Number.isInteger(p.index) && same(p.bar_end, b.bar_end) && equal(p.price, b.close) &&
        ['low','high'].includes(p.kind) && (p.confirmed_at === null ||
          bars.slice(p.index + 1).some(row => same(row.bar_end, p.confirmed_at!)))
    }
    if (bars.length < 20 || !valid(w.tentative) || w.tentative.confirmed_at !== null ||
        !Number.isInteger(w.leg_count) || w.leg_count < 1 || w.leg_count > bars.length ||
        !Array.isArray(w.legs) || w.legs.length !== Math.min(8, w.leg_count) ||
        w.legs.some((leg,i) => !leg || leg.label !== '12345ABC'[i] || !numeric(leg.change_pct) ||
          !valid(leg.start) || !valid(leg.end) || leg.start.index !== (i ? w.legs[i-1]!.end.index : 0) ||
          leg.end.index < leg.start.index || leg.start.kind !== (i%2 ? 'high' : 'low') ||
          leg.start.kind === leg.end.kind || leg.direction !== (Number(leg.end.price) > Number(leg.start.price) ? 'up' : 'down') ||
          (i+1 === w.leg_count ? leg.end.confirmed_at !== null || leg.end.index !== w.tentative.index :
            leg.end.confirmed_at === null))) return null
  }
  return value
}
