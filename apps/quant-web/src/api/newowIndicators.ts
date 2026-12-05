import type { BarData } from '../types/market.ts'
import type { NewowProductFrequency } from '../types/newowProduct.ts'
import { normalizeMarketBarWire } from './marketWire.ts'
import { toBarData } from '../utils/marketBarDisplay.ts'
import { NEWOW_AUXILIARY_COMPONENTS } from '../utils/newowAdditionalPanes.ts'
import { readNewowIndicatorPane } from '../utils/newowProductTypes.ts'
import { isRecordingTradingDay } from '../utils/newowRecording.ts'

export type IndicatorComponent = typeof NEWOW_AUXILIARY_COMPONENTS[number]
export type IndicatorPane = ReturnType<typeof readNewowIndicatorPane>
type IndicatorQuery = { product: string; frequency: NewowProductFrequency; trading_day?: string }
export type IndicatorBar = BarData & {
  trading_day: string
  physicalContract: string
  segmentId: string
  calculationSegmentId: string
  sourceBarSha256: string
}
export type IndicatorSnapshot = ReturnType<typeof normalizeIndicatorSnapshot>

const digest = /^[a-f0-9]{64}$/
const fail = () => new Error('NEWOW_INDICATOR_INPUT_CONFLICT')

export function normalizeIndicatorSnapshot(payload: unknown, query: IndicatorQuery) {
  if (!payload || typeof payload !== 'object' || Array.isArray(payload)) throw fail()
  const { trading_day, cutoff, revision, bars, pane_data } = payload as Record<string, unknown>
  if (!isRecordingTradingDay(trading_day) || (query.trading_day && query.trading_day !== trading_day)
    || typeof cutoff !== 'string' || !Number.isFinite(Date.parse(cutoff))
    || typeof revision !== 'string' || !digest.test(revision)
    || !Array.isArray(bars) || !bars.length || !pane_data || typeof pane_data !== 'object' || Array.isArray(pane_data)) throw fail()
  let previous = -Infinity
  const sourceBars = bars.map((raw: unknown): IndicatorBar => {
    const bar = normalizeMarketBarWire(raw)
    const { physical_contract, segment_id, calculation_segment_id } = raw as Record<string, unknown>
    const time = Date.parse(bar.bar_end)
    if (!Number.isFinite(time) || time <= previous || time > Date.parse(cutoff)
      || !isRecordingTradingDay(bar.trading_day) || bar.trading_day > trading_day || !bar.source_bar_sha256
      || typeof physical_contract !== 'string' || !/^[A-Z]+\d+$/.test(physical_contract)
      || physical_contract.replace(/\d+$/, '').toLowerCase() !== query.product
      || typeof segment_id !== 'string' || !segment_id
      || typeof calculation_segment_id !== 'string' || !calculation_segment_id) throw fail()
    previous = time
    return { ...toBarData(bar, physical_contract), physicalContract: physical_contract, trading_day: bar.trading_day,
      sourceBarSha256: bar.source_bar_sha256, segmentId: segment_id, calculationSegmentId: calculation_segment_id, marketSource: 'canonical' }
  })
  if (sourceBars.at(-1)?.trading_day !== trading_day) throw fail()
  return { trading_day, cutoff, revision, frequency: query.frequency, bars: sourceBars,
    panes: parseIndicatorPanes(pane_data as Record<string, unknown>, sourceBars, cutoff) }
}

export function parseIndicatorPanes(payload: Record<string, unknown>, bars: readonly IndicatorBar[], cutoff: string) {
  const byEnd = new Map(bars.map(bar => [Date.parse(bar.time), bar]))
  const parsed = new Map<IndicatorComponent, IndicatorPane>()
  const latest = Date.parse(cutoff)
  for (const component of NEWOW_AUXILIARY_COMPONENTS) {
    try {
      const pane = readNewowIndicatorPane(payload[component], component)
      let previous = -Infinity
      for (const segment of pane.value.segments) for (const end of segment.bar_ends) {
        const time = Date.parse(end)
        const bar = byEnd.get(time)
        if (time <= previous || time > latest || (bar && (bar.physicalContract !== segment.physical_contract
          || bar.calculationSegmentId !== segment.segment_id))) throw fail()
        previous = time
      }
      parsed.set(component, pane)
    } catch { /* One invalid pane has no effect on its siblings or the authoritative K-line. */ }
  }
  return parsed
}

export function matchedIndicatorBars(indicatorBars: readonly IndicatorBar[], marketBars: readonly BarData[]) {
  const visible = new Map(marketBars.map(bar => [Date.parse(bar.time), bar]))
  return indicatorBars.filter(source => {
    const bar = visible.get(Date.parse(source.time))
    return bar?.marketSource === 'canonical' && bar.confirmed !== false
      && bar.sourceBarSha256 === source.sourceBarSha256 && bar.physicalContract === source.physicalContract
      && bar.trading_day === source.trading_day && bar.open === source.open && bar.high === source.high
      && bar.low === source.low && bar.close === source.close && bar.volume === source.volume
  })
}

export async function readNewowIndicators(query: IndicatorQuery, signal: AbortSignal) {
  const { default: request } = await import('./request.ts')
  const payload = await request.get<never, unknown>('/market/newow/indicators', { params: query, signal, timeout: 120_000 })
  return normalizeIndicatorSnapshot(payload, query)
}
