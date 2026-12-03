// Display-only projections of accepted completed OHLC and BUILD reference prices.
// These values never feed a strategy, trade pairing, or performance calculation.
export interface VisualOverlayPreferences { donchian: boolean; window: number; stop: boolean }
export const defaultVisualOverlays: VisualOverlayPreferences = { donchian: false, window: 20, stop: false }
const key = 'guiyi:newow:visual-overlays:v1'
export const validDonchianWindow = (value: number): boolean => Number.isInteger(value) && value >= 5 && value <= 120
export interface ChartAnnotationPreferences { pure: boolean; extrema: boolean; nineTurn: boolean; macdStructure: boolean; starMarks: boolean }
export const defaultChartAnnotations: ChartAnnotationPreferences = { pure: false, extrema: true, nineTurn: false, macdStructure: true, starMarks: true }
export const defaultNewowLayers = {
  structure: true, actions: true, hints: true, breakouts: true, wicks: true,
  trendTrack: true, oscillationTrack: true, comparisonBackground: true, detail: false,
  priceLevels: true, channel: true,
}
export type NewowChartLayers = Record<keyof typeof defaultNewowLayers, boolean>
function readPreferences(): Partial<VisualOverlayPreferences & ChartAnnotationPreferences & { layers: NewowChartLayers }> {
  try {
    const value = JSON.parse(globalThis.localStorage?.getItem(key) ?? 'null')
    return value && typeof value === 'object' && !Array.isArray(value) ? value : {}
  } catch { return {} }
}
export function readVisualOverlayPreferences(): VisualOverlayPreferences {
  const value = readPreferences()
  return { donchian: value.donchian === true, stop: value.stop === true,
    window: typeof value.window === 'number' && validDonchianWindow(value.window) ? value.window : 20 }
}
export function readChartAnnotationPreferences(): ChartAnnotationPreferences {
  const value = readPreferences()
  return { pure: value.pure === true, extrema: value.extrema !== false, nineTurn: value.nineTurn === true,
    macdStructure: value.macdStructure !== false, starMarks: value.starMarks !== false }
}
export function readNewowLayers(): NewowChartLayers {
  const stored = readPreferences().layers
  const result = { ...defaultNewowLayers }
  for (const key of Object.keys(result) as Array<keyof NewowChartLayers>) {
    if (typeof stored?.[key] === 'boolean') result[key] = stored[key]
  }
  return result
}
export function saveVisualOverlayPreferences(value: Partial<VisualOverlayPreferences & ChartAnnotationPreferences & { layers: NewowChartLayers }>): void {
  try { globalThis.localStorage?.setItem(key, JSON.stringify({ ...readPreferences(), ...value })) }
  catch { /* storage can be disabled */ }
}
export interface VisualOverlayBar { time: string; high: number; low: number; owner: string }
export function visualDonchian(bars: readonly VisualOverlayBar[], window: number): Array<{ time: string; upper: number | null; lower: number | null }> {
  if (!validDonchianWindow(window)) return []
  let segment: VisualOverlayBar[] = []
  return bars.map(bar => {
    if (segment.at(-1)?.owner !== bar.owner) segment = []
    if (!Number.isFinite(bar.high) || !Number.isFinite(bar.low) || bar.high < bar.low) { segment = []; return { time: bar.time, upper: null, lower: null } }
    segment.push(bar)
    if (segment.length > window) segment.shift()
    return { time: bar.time, upper: segment.length < window ? null : Math.max(...segment.map(x => x.high)), lower: segment.length < window ? null : Math.min(...segment.map(x => x.low)) }
  })
}
export interface VisualBuildAnchor { time: string; owner: string; price: string; action: string }
export function visibleBuildStop(anchors: readonly VisualBuildAnchor[], visible: readonly { time: string; owner: string }[], pct: number): number | null {
  const owner = visible.at(-1)?.owner
  if (!owner) return null
  const accepted = new Set(visible.filter(bar => bar.owner === owner).map(bar => bar.time))
  const anchor = anchors.filter(a => a.action === 'BUILD' && a.owner === owner && accepted.has(a.time)).sort((a,b) => Date.parse(a.time)-Date.parse(b.time)).at(-1)
  if (!anchor || !/^\d+(\.\d+)?$/.test(anchor.price)) return null
  const price = Number(anchor.price)
  return Number.isFinite(price) && price > 0 ? price * (1 - pct) : null
}

// Retain only an observed BUILD from the same view identity and calculation owner.
export interface RetainedBuildStop { scope: string; anchor: VisualBuildAnchor }
export function retainBuildStop(previous: RetainedBuildStop | null, scope: string, anchors: readonly VisualBuildAnchor[], visible: readonly { time: string; owner: string }[]): RetainedBuildStop | null {
  const owner = visible.at(-1)?.owner
  if (!owner) return null
  const times = new Set(visible.filter(b => b.owner === owner).map(b => b.time))
  const candidate = anchors.filter(a => a.action === 'BUILD' && a.owner === owner && times.has(a.time)).sort((a,b) => Date.parse(a.time)-Date.parse(b.time)).at(-1)
  if (candidate) return visibleBuildStop([candidate], visible, 0.07) === null ? null : { scope, anchor: { ...candidate } }
  if (previous?.scope !== scope || previous.anchor.owner !== owner) return null
  return anchors.some(a => a.action === 'BUILD' && a.owner === owner && a.time === previous.anchor.time && a.price === previous.anchor.price) ? previous : null
}
export function retainedStopPrice(value: RetainedBuildStop | null, pct: number): number | null {
  return value ? visibleBuildStop([value.anchor], [{ time: value.anchor.time, owner: value.anchor.owner }], pct) : null
}
