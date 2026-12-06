import type { BarData, KlineBarWindow, KlineMarker } from '../types/market.ts'

export type NewowFillStrategy = 'trend' | 'oscillation'
type NewowFillFrequency = '15m' | '30m' | '60m'

export interface NewowFillRun {
  product: string
  strategy: NewowFillStrategy
  frequency: NewowFillFrequency
  formulaVersion: string
  runId: string
  resultDigest: string
  since: string
  through: string
  contracts: readonly string[]
}

const jm = {
  product: 'jm', since: '2023-01-01', through: '2026-12-02',
  contracts: ['JM2305', 'JM2309', 'JM2401', 'JM2405', 'JM2409', 'JM2501',
    'JM2505', 'JM2509', 'JM2601', 'JM2605', 'JM2609', 'JM2701'],
}
const trend = { ...jm, strategy: 'trend', formulaVersion: 'newow_trend_band_page_v3' } as const
const oscillation = { ...jm, strategy: 'oscillation', formulaVersion: 'newow_oscillation_trueup_kernel111_v1' } as const

// Admission to this list follows verification of a complete native Run.
const registry: readonly NewowFillRun[] = [
  { ...trend, frequency: '15m', runId: 'd7f02e7774e6420cb7b5e34cd91c7ae3',
    resultDigest: 'a4a2005d53b9c868a034687edcd86752fc4608323bacf34fc9eca468d5c51eb5' },
  { ...oscillation, frequency: '15m', runId: 'fe5223fa43d247698e59f0d14f66199e',
    resultDigest: 'd79c8a20d7e358adc0242217487f7393acf0b2c051fa8bb55ea31f4f576102ba' },
  { ...trend, frequency: '30m', runId: 'b81d97fa07a2414494487803aa3aeffe',
    resultDigest: '6c76bf3c92c0eb47cd432131dbb20c3dfced5d81ca62b313aa74bc3be0ad8b46' },
  { ...oscillation, frequency: '30m', runId: '9044f40544f4463195b1cfebe4832717',
    resultDigest: '8fc258b8062d48bf89f8999482c69d51591cc1d7e6e2fd1a063e1dd18ec22c49' },
  { ...trend, frequency: '60m', runId: 'f27f1de13f3b4ad29567ca9faecf7ff1',
    resultDigest: 'b7d26d5ae4c8dbb389828e7a91b3f0d762a766237eb8e3498fc9987cc0e9b75d' },
  { ...oscillation, frequency: '60m', runId: '8a91c65030d145fcb3c53dcbfcb02691',
    resultDigest: '5ea3b6a9ff0af58495c3befc638d209b1444d4c7055b55481518a0cfdbc7d066' },
]

export const newowFillStrategyLabel = { trend: '趋势', oscillation: '震荡' } as const

export function matchingNewowFillRuns(product: string, frequency: string) {
  return registry.filter(run => run.product === product && run.frequency === frequency)
}

export interface NewowFillWindow { contract: string; after: string; through: string }

const windowMs = 14 * 86_400_000
const minuteMs = 60_000

function admittedBar(run: NewowFillRun, bar: BarData) {
  return bar.marketSource === 'canonical' && bar.confirmed !== false && !!bar.trading_day
    && bar.trading_day >= run.since && bar.trading_day <= run.through
    && !!bar.physicalContract && run.contracts.includes(bar.physicalContract)
}

export function newowFillWindows(run: NewowFillRun, bars: readonly BarData[], viewport: KlineBarWindow) {
  const from = Date.parse(viewport.from), through = Date.parse(viewport.through)
  if (!Number.isFinite(from) || !Number.isFinite(through) || through < from) return []
  const lookback = Number.parseInt(run.frequency, 10) * minuteMs + minuteMs
  const windows = new Map<string, NewowFillWindow>()
  for (const bar of bars) {
    const end = Date.parse(bar.time)
    if (!(end >= from && end <= through && admittedBar(run, bar))) continue
    const contract = bar.physicalContract!
    for (let start = Math.floor((end - lookback) / windowMs) * windowMs; start < end; start += windowMs) {
      windows.set(contract + ':' + start, {
        contract, after: new Date(start).toISOString(), through: new Date(start + windowMs).toISOString(),
      })
    }
  }
  return [...windows.values()]
}

export interface NewowChartFill {
  native_trade_id: string
  contract: string
  trading_day: string
  chart_bar_end: string
  native_fill_at: string
  modeled_fill_at: string
  position_effect: string
  side: string
  price: string
  quantity: number
}

const beijingTime = new Intl.DateTimeFormat('zh-CN', {
  timeZone: 'Asia/Shanghai', year: 'numeric', month: '2-digit', day: '2-digit',
  hour: '2-digit', minute: '2-digit', second: '2-digit', hourCycle: 'h23',
})

export function newowFillMarkers(run: NewowFillRun, bars: readonly BarData[], fills: readonly NewowChartFill[]): KlineMarker[] {
  const anchors = new Map(bars.filter(bar => admittedBar(run, bar)).map(bar => [Date.parse(bar.time), bar]))
  const markers = new Map<string, KlineMarker>()
  for (const fill of fills) {
    const end = Date.parse(fill.chart_bar_end)
    const at = Date.parse(fill.native_fill_at)
    const bar = anchors.get(end)
    if (!Number.isFinite(at) || at > end || !bar || fill.contract !== bar.physicalContract
      || fill.trading_day !== bar.trading_day) continue
    const opening = fill.side === 'BUY' && fill.position_effect === 'OPEN'
    const closing = fill.side === 'SELL' && (fill.position_effect === 'CLOSE' || fill.position_effect === 'CLOSE_TODAY')
    if ((!opening && !closing) || !fill.native_trade_id || !Number.isFinite(Number(fill.price))
      || Number(fill.price) <= 0 || !Number.isSafeInteger(fill.quantity) || fill.quantity <= 0) continue
    const id = run.runId + ':' + fill.contract + ':' + fill.native_trade_id
    const label = opening ? '回测开仓' : '回测平仓'
    markers.set(id, {
      id, time: bar.time, label,
      tooltip: [newowFillStrategyLabel[run.strategy] + ' · ' + label, beijingTime.format(at),
        fill.contract, fill.price, fill.quantity + ' 手'].join(' · '),
      tone: opening ? 'up' : 'down', position: opening ? 'belowBar' : 'aboveBar', shape: opening ? 'arrowUp' : 'arrowDown',
      fact: {
        layer: 'backtest_fills', frequency: run.frequency, physicalContract: fill.contract,
        sourceIdentity: run.resultDigest, formulaVersion: run.formulaVersion,
      },
    })
  }
  return [...markers.values()]
}
