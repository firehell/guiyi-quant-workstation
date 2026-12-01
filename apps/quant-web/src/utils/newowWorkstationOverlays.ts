import { chartCautionMarks, productChartCautions, type ChartCautionMark } from './newowChartCaution.ts'
import { newowSharedMarks, type SharedPriceMark } from './newowSharedMarks.ts'
import type { BarData, KlineMarker } from '../types/market.ts'
import type { NewowChartValue } from '../types/newowProduct.ts'
import type { MarketAfterCloseFrame } from '../types/referenceTrading.ts'
import type { KlineReferenceCallout } from '../types/referenceCallout.ts'
import type { ChartReferenceLevel, SavedReferenceLine } from './newowMarketReference.ts'
import type { NewowBreakoutEvent } from './newowBreakoutEvents.ts'
import type { NewowDisplayEvent } from './newowDisplayEvents.ts'
import { newowExtrema, newowNineTurn } from './newowChartAnnotations.ts'
import { formatDisplayNumber } from './marketDisplay.ts'
import { matchNewowClosedReturn, type NewowChartClosedTrade } from './newowActionReturnDisplay.ts'
import { volumeScores, type VolumeScore } from './volumeDisplay.ts'
import { visibleBuildStop, visualDonchian, type NewowChartLayers, type ChartAnnotationPreferences, type VisualOverlayPreferences } from './newowVisualOverlays.ts'

const positive = (text: string | null | undefined) => {
  const value = Number(text)
  return Number.isFinite(value) && value > 0 ? value : null
}
const owner = (frame: MarketAfterCloseFrame) => JSON.stringify([frame.physical_contract, frame.calculation_segment_id, frame.formula_versions])
const isBuild = (kind: string) => kind === 'BUILD' || kind === 'OPEN_LONG'
export type WorkstationNewowMode = 'trend' | 'oscillation' | 'dual_fusion' | 'main_rise'
export interface WorkstationNewowMain {
  mode: WorkstationNewowMode
  bands: { time: string; a: number; b: number; color: string }[]
  channel: { time: string; upper: number; lower: number }[]
  background: string[]
  switches: { time: string; from: 'trend' | 'oscillation'; to: 'trend' | 'oscillation' }[]
  breakouts: NewowBreakoutEvent[]
  breakoutBars: Pick<NewowBreakoutEvent, 'bar_end' | 'physical_contract' | 'segment_id' | 'calculation_segment_id'>[]
  cautions: ChartCautionMark[]
  events: NewowDisplayEvent[]
  hints: { id: string; time: string; contract: string; price: number; text: string; color: string; below: boolean }[]
  annotations: { time: string; price: number; side: 'high' | 'low'; text: string; kind: 'extremum' | 'nine' | SharedPriceMark['kind']; count?: number; color?: string }[]
  volumes: Map<number, WorkstationNewowVolume>
}
export interface WorkstationNewowVolume {
  time: string
  contract: string
  scores: readonly (VolumeScore & { kind: 'BUILD' | 'CLEAR' })[]
}
export function emptyWorkstationNewowMain(mode: WorkstationNewowMode): WorkstationNewowMain {
  return { mode, bands: [], channel: [], background: [], switches: [], breakouts: [], breakoutBars: [], cautions: [], events: [], hints: [], annotations: [], volumes: new Map() }
}

export function mergeWorkstationNewowVolume(primary: WorkstationNewowMain['volumes'], secondary: WorkstationNewowMain['volumes']) {
  const merged = new Map(primary)
  for (const [time, volume] of secondary) {
    const existing = merged.get(time)
    if (!existing) merged.set(time, volume)
    else if (existing.contract === volume.contract) {
      merged.set(time, { ...existing, scores: [...existing.scores, ...volume.scores.filter(score => !existing.scores.some(row => row.kind === score.kind))] })
    }
  }
  return merged
}

export function workstationTradeCallouts(
  frames: readonly MarketAfterCloseFrame[], markers: readonly KlineMarker[], sourceLabel: string, detailed: boolean, trackLabel = '',
  closedTrades: readonly NewowChartClosedTrade[] = [],
) {
  const byId = new Map(markers.map(marker => [marker.id, marker]))
  const callouts: KlineReferenceCallout[] = []
  const displayMarkers: KlineMarker[] = []
  for (const frame of frames) for (const action of frame.actions) {
    const id = action.signal_id ?? action.source_signal_id ?? ''
    const marker = byId.get(id)
    const referencePrice = positive(action.reference_price)
    if (!marker || Date.parse(marker.time) !== Date.parse(frame.bar_end)
      || marker.fact?.physicalContract !== frame.physical_contract
      || (action.calculation_segment_id && action.calculation_segment_id !== frame.calculation_segment_id)) continue
    const build = isBuild(action.kind)
    const track = trackLabel === '趋势' ? 'trend' : trackLabel === '震荡' ? 'oscillation' : undefined
    const above = track ? track === 'trend' : !build
    const actionLabel = build ? '建仓' : action.trade_eligibility === 'INITIAL_CLEAR_NO_ENTRY' ? '清仓（无入场）' : '清仓'
    const title = `参考${actionLabel}`
    if (!detailed || referencePrice === null) {
      displayMarkers.push({ ...marker, position: above ? 'aboveBar' : 'belowBar',
        label: trackLabel ? `${trackLabel}${actionLabel}` : title, tooltip: `${sourceLabel} · ${title}` })
      continue
    }
    const anchor = { id, time: marker.time, physicalContract: frame.physical_contract, price: action.reference_price! }
    const result = !build && action.trade_eligibility !== 'INITIAL_CLEAR_NO_ENTRY'
      ? matchNewowClosedReturn(anchor, frame.strategy, closedTrades, frame.calculation_segment_id) : null
    callouts.push({ ...anchor,
      title: trackLabel ? `${trackLabel} · ${title}` : title,
      detail: (build ? '建仓价 ' : '') + formatDisplayNumber(referencePrice) + (result ? `(${result.text})` : ''),
      tone: result?.direction === 'up' ? 'gain' : result?.direction === 'down' ? 'loss' : 'neutral',
      referenceReturn: result?.text, above, sourceLabel, track })
  }
  return { callouts, markers: displayMarkers }
}

export function workstationReferenceDecorations(
  frames: readonly MarketAfterCloseFrame[], bars: readonly BarData[], chart: NewowChartValue | null,
  layers: NewowChartLayers, annotations: ChartAnnotationPreferences, overlays: VisualOverlayPreferences,
  revision: string | null, mode: WorkstationNewowMode,
) {
  const main = emptyWorkstationNewowMain(mode)
  const lines: SavedReferenceLine[] = []
  const levels: ChartReferenceLevel[] = []
  const framesByTime = new Map(frames.map(frame => [Date.parse(frame.bar_end), frame]))
  const accepted = bars.flatMap((bar, index) => {
    const frame = framesByTime.get(Date.parse(bar.time))
    return frame && bar.confirmed !== false && frame.physical_contract === bar.physicalContract
      && bar.sourceBarSha256 === frame.source_bar_sha256 && bar.trading_day === frame.trading_day
      ? [{ ...bar, frame, index, owner: owner(frame) }] : []
  })
  const byTime = new Map(accepted.map(bar => [Date.parse(bar.time), bar]))
  const last = accepted.at(-1)
  if (!last) return { lines, levels, main }

  function addLine(id: string, label: string, color: string, values: ReadonlyMap<number, number | null>, dashed: boolean, version: string) {
    let line: SavedReferenceLine | undefined
    let previous: typeof last
    for (const bar of accepted) {
      if (!previous || previous.owner !== bar.owner || previous.index + 1 !== bar.index) line = undefined
      previous = bar
      const value = values.get(Date.parse(bar.time))
      if (value == null) { line = undefined; continue }
      if (!line) {
        line = { id: `${id}:${bar.time}`, label, color, sourceRevision: revision, formulaVersion: version, points: [], dotted: dashed }
        lines.push(line)
      }
      line.points.push({ time: bar.time, value })
    }
  }

  const price = chart?.price_reference
  if (layers.priceLevels && last.time === bars.filter(bar => bar.confirmed !== false).at(-1)?.time) {
    if (price && Date.parse(price.anchor_bar_end) === Date.parse(last.time)
      && price.physical_contract === last.frame.physical_contract
      && price.calculation_segment_id === last.frame.calculation_segment_id) {
      const target = positive(price.target.display), absorb = positive(price.absorb.display)
      if (price.target.status.status === 'ready' && target !== null) levels.push({ id: 'target-price', label: '目标价', color: '#ff4d9d', price: target })
      if (price.absorb.status.status === 'ready' && absorb !== null) levels.push({ id: 'absorb-price', label: '吸筹价', color: '#ff3b30', price: absorb })
    }
    const builds = accepted.flatMap(bar => bar.frame.actions
      .filter(action => isBuild(action.kind) && action.trade_eligibility === 'ELIGIBLE' && positive(action.reference_price) !== null)
      .map(action => ({ time: bar.time, owner: bar.owner, price: action.reference_price!, action: 'BUILD' })))
    const stop = visibleBuildStop(builds, accepted, 0.07)
    if (stop !== null) levels.push({ id: 'stop-price', label: '止损参考（−7%）', color: '#3b82f6', price: stop })
  }

  if (layers.structure && ['trend', 'dual_fusion', 'main_rise'].includes(mode)) {
    for (const bar of accepted) {
      const { main_values: values, main_state: state, strategy } = bar.frame
      if (mode === 'dual_fusion' && strategy !== 'trend') continue
      if (!['BUILD', 'HOLD', 'CLEAR', 'FLAT'].includes(state)) continue
      const a = positive(mode === 'main_rise' ? values.ma35 : values.a)
      const b = positive(mode === 'main_rise' ? values.ma45 : values.b)
      if (a === null || b === null) continue
      const holding = state === 'BUILD' || state === 'HOLD'
      if (mode === 'dual_fusion') {
        if (layers.comparisonBackground && !holding) main.background.push(bar.time)
      } else {
        main.bands.push({ time: bar.time, a, b, color: holding ? 'rgba(227, 176, 61, .42)' : 'rgba(75, 130, 221, .42)' })
      }
    }
  }
  if (layers.channel) {
    const channelPoints = chart?.trend_channel?.points ?? []
    if (mode !== 'oscillation') for (const point of channelPoints) {
      const bar = byTime.get(Date.parse(point.bar_end))
      const upper = positive(point.upper), lower = positive(point.lower)
      if (point.status.status === 'ready' && bar?.frame.physical_contract === point.physical_contract
        && bar.frame.calculation_segment_id === point.calculation_segment_id && upper !== null && lower !== null) {
        main.channel.push({ time: bar.time, upper, lower })
      }
    }
    if (mode === 'oscillation') for (const bar of accepted) {
      const upper = positive(bar.frame.main_values.upper), lower = positive(bar.frame.main_values.lower)
      if (upper !== null && lower !== null) main.channel.push({ time: bar.time, upper, lower })
    }
  }

  // Reset display-only lookbacks across unmatched bars as well as across calculation owners.
  let run = 0
  const inputs = accepted.map((bar, i) => {
    if (bar.index !== (accepted[i - 1]?.index ?? -2) + 1) run++
    const calculationSegmentId = `${bar.owner}:${run}`
    return { ...bar, owner: calculationSegmentId, calculationSegmentId }
  })
  if (layers.actions) for (const [index, bar] of inputs.entries()) {
    const actions = bar.frame.actions.filter(action => action.trade_eligibility === 'ELIGIBLE'
      && (!action.calculation_segment_id || action.calculation_segment_id === bar.frame.calculation_segment_id))
    if (!actions.length) continue
    const scores = volumeScores(inputs, index).flatMap(score => {
      const kind: 'BUILD' | 'CLEAR' = score.side === 'lower' ? 'BUILD' : 'CLEAR'
      const matches = actions.some(action => kind === 'BUILD' ? isBuild(action.kind) : action.kind === 'CLEAR' || action.kind === 'CLOSE')
      return matches && score.total >= 4 ? [{ ...score, kind }] : []
    })
    if (scores.length) main.volumes.set(Date.parse(bar.time), { time: bar.time, contract: bar.frame.physical_contract, scores })
  }
  if (overlays.donchian) {
    const points = visualDonchian(inputs, overlays.window)
    for (const [side, label, color] of [
      ['upper', '唐奇安上沿', '#34a26a'], ['lower', '唐奇安下沿', '#d35658'],
    ] as const) addLine(`donchian-${side}`, label, color, new Map(points.map(point => [Date.parse(point.time), point[side]])), true, 'newow_donchian_display_v1')
  }

  function owned(at: string, event: { physical_contract: string; calculation_segment_id: string }) {
    const bar = byTime.get(Date.parse(at))
    return bar?.frame.physical_contract === event.physical_contract && bar.frame.calculation_segment_id === event.calculation_segment_id
  }
  // Market windows name their contract span separately from strategy quality
  // segments. Reset at a change in either identity, or at an unmatched row.
  const verified = inputs.map(bar => ({
    ...bar, owner: bar.frame.calculation_segment_id && bar.sourceBarSha256 && bar.physicalContract
      && bar.marketSource === 'canonical' ? JSON.stringify([bar.owner, bars[bar.index]!.calculationSegmentId]) : '',
  }))
  for (const mark of newowSharedMarks(verified, annotations)) {
    main.annotations.push({ ...mark, time: inputs[mark.index]!.time })
  }
  if (annotations.extrema) for (const point of newowExtrema(inputs)) {
    const bar = inputs[point.index]!
    main.annotations.push({ time: bar.time, price: bar[point.side], side: point.side, text: formatDisplayNumber(bar[point.side]), kind: 'extremum' })
  }
  if (annotations.nineTurn) for (const point of newowNineTurn(inputs)) {
    const bar = inputs[point.index]!
    main.annotations.push({ time: bar.time, price: bar[point.side], side: point.side, text: String(point.count), count: point.count, kind: 'nine' })
  }
  for (const event of chart?.breakout_events ?? []) {
    if ((event.kind.startsWith('wick_') ? layers.wicks : layers.breakouts) && owned(event.bar_end, event)) main.breakouts.push(event)
  }
  if (main.breakouts.length) main.breakoutBars = (chart?.bars ?? []).filter(bar => owned(bar.bar_end, bar))
  if (layers.hints) {
    const geometry = chart ? productChartCautions(chart, last.frame.frequency) : chartCautionMarks(verified.map(bar => ({
      index: bar.index, time: bar.time, day: bar.frame.trading_day, contract: bar.frame.physical_contract,
      segment: bar.owner, close: bar.close,
    })), last.frame.frequency)
    main.cautions = geometry.filter(mark => byTime.get(Date.parse(mark.bar_end))?.frame.physical_contract === mark.physical_contract)
    for (const event of chart?.display_events ?? []) {
      if (event.kind !== 'TREND_REVERSAL' && owned(event.bar_end, event)) main.events.push(event)
    }
  }
  return { lines: lines.filter(line => line.points.length > 1), levels, main }
}
