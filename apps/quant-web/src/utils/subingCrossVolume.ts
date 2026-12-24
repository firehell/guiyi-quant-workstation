import type { BarData, MarketFrequency, SeriesKind } from '../types/market.ts'
import { previewInstant } from './candidatePreviewInstant.ts'
import { matchesStudyBar } from './marketBarDisplay.ts'

export const SUBING_CROSS_VOLUME = 'subing_cross_volume'
const PERIODS = ['15m', '30m', '60m', '1d'] as const

export interface SubingChartEvent {
  time: string
  physicalContract: string
  cross: 'GOLDEN' | 'DEATH'
  action: 'LONG' | 'SHORT' | 'REDUCE_LONG' | 'REDUCE_SHORT' | 'NEUTRAL'
  volumeRatio: number | null
  volumeTier: 0 | 1 | 2 | 3 | null
  volume: number
  previousVolume: number | null
  ema21: number | null
  dif: number
  dea: number
  sameCount: number
  periods: Array<{
    frequency: typeof PERIODS[number]
    direction: 'UP' | 'DOWN' | 'FLAT' | 'UNKNOWN'
    barEnd: string | null
  }>
}

export interface SubingCrossDisplay {
  status: 'READY' | 'WARMING' | 'UNKNOWN'
  cutoff: string | null
  events: SubingChartEvent[]
}

export function supportsSubingChart(frequency: MarketFrequency, series: SeriesKind) {
  return frequency !== '1m' && series !== 'continuous'
}

export class InvalidSubingDisplay extends Error {}

function ensure(condition: unknown): asserts condition {
  if (!condition) throw new InvalidSubingDisplay('MARKET_CHART_STUDY_SUBING_INVALID')
}

function record(value: unknown) {
  ensure(typeof value === 'object' && value !== null && !Array.isArray(value))
  return value as Record<string, unknown>
}

function finite(value: unknown): value is number {
  return typeof value === 'number' && Number.isFinite(value)
}

function instant(value: unknown) {
  ensure(typeof value === 'string')
  const result = previewInstant(value)
  ensure(result !== null)
  return result
}

function alignedPeriods(value: unknown, frequency: MarketFrequency, at: bigint): SubingChartEvent['periods'] {
  ensure(Array.isArray(value) && value.length === PERIODS.length)
  const rows = value.map(record)
  return PERIODS.map(period => {
    const row = rows.find(r => r.frequency === period)
    ensure(row)
    const { direction, bar_end: barEnd } = row
    ensure(direction === 'UP' || direction === 'DOWN' || direction === 'FLAT' || direction === 'UNKNOWN')
    if (barEnd === null) {
      ensure(direction === 'UNKNOWN' && frequency !== period)
    } else {
      ensure(typeof barEnd === 'string' && (frequency === period ? instant(barEnd) === at : instant(barEnd) < at))
    }
    return { frequency: period, direction, barEnd }
  })
}

/** Verify the entire returned prefix, including bars that generated no cross. */
function verifiedWindow(
  data: Record<string, unknown>, bars: readonly BarData[], source: 'canonical' | 'completed_live',
  precedingBar: BarData | undefined, allowPartialPrefix: boolean,
) {
  const { bar_hashes: hashes, live_bars: live } = data
  ensure(Array.isArray(hashes) && Array.isArray(live))
  const canonical = source === 'canonical'
  ensure(canonical ? live.length === 0 : hashes.length === 0)
  const count = canonical ? hashes.length : live.length
  ensure(count === bars.length || (!canonical && allowPartialPrefix && count < bars.length))
  const byTime = new Map<bigint, { index: number; hash: string }>()
  let previous = precedingBar ? instant(precedingBar.time) : null
  for (let index = 0; index < count; index++) {
    const bar = bars[index]!
    const at = instant(bar.time)
    ensure(previous === null || previous < at)
    previous = at
    ensure((bar.marketSource ?? 'canonical') === source && bar.physicalContract && bar.trading_day)
    if (canonical) {
      const hash = hashes[index]
      ensure(bar.confirmed !== false && typeof hash === 'string' && /^[0-9a-f]{64}$/.test(hash)
        && hash === bar.sourceBarSha256)
      byTime.set(at, { index, hash })
    } else {
      const row = record(live[index])
      ensure(matchesStudyBar(row, bar, source))
      byTime.set(at, { index, hash: row.source_bar_sha256 })
    }
  }
  return byTime
}

/** Bind sparse server events to the requested bars. Only chart-tail can confirm a completed Live row. */
export function projectSubingCrossVolume(
  raw: unknown, bars: readonly BarData[], frequency: MarketFrequency, series: SeriesKind,
  source: 'canonical' | 'completed_live', precedingBar?: BarData, allowPartialPrefix = false,
): SubingCrossDisplay {
  const data = record(raw)
  ensure(supportsSubingChart(frequency, series) && data.formula_version === 'subing_cross_volume_v1')
  ensure(data.status === 'READY' || data.status === 'WARMING' || data.status === 'UNKNOWN')
  const byTime = verifiedWindow(data, bars, source, precedingBar, allowPartialPrefix)
  ensure(Array.isArray(data.events) && data.events.length <= byTime.size)
  let last: bigint | undefined
  const events = data.events.map((item): SubingChartEvent => {
    const event = record(item)
    const at = instant(event.bar_end)
    const match = byTime.get(at)
    ensure(match && match.hash === event.source_bar_sha256 && (last === undefined || last < at))
    const bar = bars[match.index]!
    last = at
    ensure(!!bar.trading_day && event.trading_day === bar.trading_day
      && event.open === bar.open && event.high === bar.high && event.low === bar.low && event.close === bar.close)
    const contract = bar.physicalContract
    ensure(contract && event.physical_contract === contract && /^[A-Z]+[0-9]+$/.test(contract))
    const segment = event.segment_id
    ensure(typeof segment === 'string' && (series === 'contract' ? segment === 'contract:' + contract
      : segment.startsWith(contract + ':') && /^\d{4}-\d{2}-\d{2}$/.test(segment.slice(contract.length + 1))
        && segment.slice(contract.length + 1) <= bar.trading_day))
    const { action, cross, volume, volume_ratio: volumeRatio, previous_volume: previousVolume,
      volume_tier: volumeTier, dif, dea, ema21, same_count: sameCount } = event
    ensure(cross === 'GOLDEN' || cross === 'DEATH')
    ensure(action === 'NEUTRAL' || (cross === 'GOLDEN' && (action === 'LONG' || action === 'REDUCE_SHORT'))
      || (cross === 'DEATH' && (action === 'SHORT' || action === 'REDUCE_LONG')))
    ensure(finite(dif) && finite(dea) && (ema21 === null || finite(ema21)))
    ensure(finite(volume) && volume >= 0 && volume === bar.volume)
    ensure(previousVolume === null || (finite(previousVolume) && previousVolume >= 0))
    // Live rows do not have page-local segment IDs. Use the server's verified owner start at the seam.
    const prior = match.index > 0 ? bars[match.index - 1] : precedingBar
    if (prior && prior.physicalContract === contract &&
      (!bar.calculationSegmentId || !prior.calculationSegmentId || bar.calculationSegmentId === prior.calculationSegmentId) &&
      (series === 'contract' || (prior.trading_day && prior.trading_day >= segment.slice(contract.length + 1)))) {
      ensure(previousVolume === prior.volume)
    }
    ensure(volumeRatio === null || (finite(volumeRatio) && volumeRatio >= 0 && previousVolume !== null && previousVolume > 0))
    ensure(volumeTier === null || volumeTier === 0 || volumeTier === 1 || volumeTier === 2 || volumeTier === 3)
    ensure((volumeRatio === null) === (volumeTier === null))
    const periods = alignedPeriods(event.periods, frequency, at)
    const direction = cross === 'GOLDEN' ? 'UP' : 'DOWN'
    ensure(typeof sameCount === 'number' && sameCount === periods.filter(p => p.direction === direction).length)
    ensure(periods.every(p => p.frequency !== frequency || p.direction === direction))
    return { time: bar.time, physicalContract: contract, cross, action, volume, previousVolume,
      volumeRatio, volumeTier, dif, dea, ema21, sameCount, periods }
  })
  return { status: data.status, cutoff: bars[byTime.size - 1]?.time ?? null, events }
}
