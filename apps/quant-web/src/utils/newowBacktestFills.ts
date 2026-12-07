import type { BarData, KlineBarWindow, KlineMarker, MarketFrequency } from '../types/market.ts'

export const newowFillStrategyLabel = { trend: '趋势', oscillation: '震荡', dual_fusion: '双策略', main_rise: '主升浪' } as const
export type NewowFillStrategy = keyof typeof newowFillStrategyLabel
type NewowFillFrequency = Exclude<MarketFrequency, '1m'>

export interface NewowFillSelection {
  product: string
  strategy: NewowFillStrategy
  frequency: MarketFrequency
}

export interface NewowChartRun extends NewowFillSelection {
  frequency: NewowFillFrequency
  runId: string
  resultDigest: string
  since: string
  through: string
  contracts: readonly string[]
  source: 'local' | 'published'
  completedAt: string
}

export const newowBacktestStrategyId = (strategy: NewowFillStrategy) => `newow_${strategy}` as const

const instantPattern = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})$/
const tradingDayPattern = /^\d{4}-\d{2}-\d{2}$/
const decimalPattern = /^-?\d+(?:\.\d+)?$/
// These products have verified trend and oscillation Runs for all three periods.
const registeredProducts: ReadonlySet<string> = new Set([
  'ag', 'al', 'ao', 'ap', 'au', 'bu', 'c', 'cf', 'cj', 'cu', 'ec', 'fg', 'fu', 'hc', 'i', 'j',
  'jm', 'l', 'lc', 'lh', 'm', 'ma', 'ni', 'oi', 'p', 'pb', 'pf', 'pg', 'pk', 'pl', 'pp', 'pr',
  'ps', 'px', 'rb', 'rm', 'ru', 'sa', 'sc', 'sf', 'sh', 'si', 'sm', 'sn', 'sr', 'ss', 'ta', 'ur',
  'v', 'y', 'zn',
])
const registeredPeriods: ReadonlySet<MarketFrequency> = new Set(['15m', '30m', '60m'])
const registeredIndexProducts = new Set(['ic', 'im'])

export function isRegisteredNewowBacktest({ product, frequency, strategy }: NewowFillSelection): boolean {
  if (!registeredPeriods.has(frequency) || (strategy !== 'trend' && strategy !== 'oscillation')) return false
  if (registeredIndexProducts.has(product)) return strategy === 'oscillation' || frequency !== '60m'
  return registeredProducts.has(product)
}

const fillFrequencies: ReadonlySet<string> = new Set(['5m', '15m', '30m', '60m', '1d', '1w'])

export function supportsNewowFillFrequency(frequency: MarketFrequency): frequency is NewowFillFrequency {
  return fillFrequencies.has(frequency)
}

function validTradingDay(value: unknown): value is string {
  if (typeof value !== 'string' || !tradingDayPattern.test(value)) return false
  const day = new Date(value + 'T00:00:00Z')
  return Number.isFinite(day.getTime()) && day.toISOString().slice(0, 10) === value
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return !!value && typeof value === 'object' && !Array.isArray(value)
}

export function readNewowChartRun(selection: NewowFillSelection, response: unknown): NewowChartRun | null {
  const mismatch = () => new Error('BACKTEST_CHART_RUN_MISMATCH')
  if (!isRecord(response)) throw mismatch()
  const run = response.result
  if (run === null) return null
  if (!isRecord(run) || !/^[a-z]{1,8}$/.test(selection.product) || run.product !== selection.product
    || run.strategy_id !== newowBacktestStrategyId(selection.strategy) || run.signal_frequency !== selection.frequency
    || !supportsNewowFillFrequency(selection.frequency)
    || typeof run.run_id !== 'string' || !/^[A-Za-z0-9_-]{1,100}$/.test(run.run_id)
    || typeof run.result_digest !== 'string' || !/^[a-f0-9]{64}$/.test(run.result_digest)
    || (run.source !== 'local' && run.source !== 'published')
    || typeof run.completed_at !== 'string' || !instantPattern.test(run.completed_at) || !Number.isFinite(Date.parse(run.completed_at))
    || !validTradingDay(run.since) || !validTradingDay(run.through) || run.since > run.through
    || !Array.isArray(run.contracts) || !run.contracts.length) throw mismatch()
  const scope = new RegExp(`^${selection.product.toUpperCase()}[0-9]{3,4}$`)
  const contracts: unknown[] = run.contracts
  if (!contracts.every((item): item is string => typeof item === 'string' && scope.test(item))
    || new Set(contracts).size !== contracts.length) throw mismatch()
  return {
    ...selection, frequency: selection.frequency,
    runId: run.run_id, resultDigest: run.result_digest, source: run.source, completedAt: run.completed_at,
    since: run.since, through: run.through, contracts,
  }
}

export interface NewowFillWindow { contract: string; after: string; through: string }

const dayMs = 86_400_000
const windowMs = 14 * dayMs
const minuteMs = 60_000
const earliestExecutionByFrequency = {
  '5m': 6 * minuteMs, '15m': 16 * minuteMs, '30m': 31 * minuteMs, '60m': 61 * minuteMs,
  '1d': 3 * dayMs, '1w': 7 * dayMs,
} satisfies Record<NewowFillFrequency, number>

function tradingWeek(day: string): number {
  const date = new Date(day + 'T00:00:00Z')
  return date.getTime() - ((date.getUTCDay() + 6) % 7) * dayMs
}

function admittedBar(run: NewowChartRun, bar: BarData) {
  if (bar.marketSource !== 'canonical' || bar.confirmed === false || !bar.trading_day
    || !bar.physicalContract || !run.contracts.includes(bar.physicalContract)) return false
  return run.frequency === '1w'
    ? tradingWeek(bar.trading_day) >= tradingWeek(run.since) && tradingWeek(bar.trading_day) <= tradingWeek(run.through)
    : bar.trading_day >= run.since && bar.trading_day <= run.through
}

export function newowFillWindows(run: NewowChartRun, bars: readonly BarData[], viewport: KlineBarWindow) {
  const from = Date.parse(viewport.from), through = Date.parse(viewport.through)
  if (!Number.isFinite(from) || !Number.isFinite(through) || through < from) return []
  const lookback = earliestExecutionByFrequency[run.frequency]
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
  chart_bar_end?: string
  native_fill_at: string
  modeled_fill_at: string
  position_effect: string
  side: string
  price: string
  quantity: number
  closed_trade_net_pnl?: string
}

const beijingTime = new Intl.DateTimeFormat('zh-CN', {
  timeZone: 'Asia/Shanghai', year: 'numeric', month: '2-digit', day: '2-digit',
  hour: '2-digit', minute: '2-digit', second: '2-digit', hourCycle: 'h23',
})

export function newowFillMarkers(run: NewowChartRun, bars: readonly BarData[], fills: readonly NewowChartFill[]): KlineMarker[] {
  const anchors = new Map(bars.filter(bar => admittedBar(run, bar)).map(bar => [Date.parse(bar.time), bar]))
  const markers = new Map<string, KlineMarker>()
  for (const fill of fills) {
    const end = Date.parse(fill.chart_bar_end ?? '')
    const at = Date.parse(fill.native_fill_at)
    const bar = anchors.get(end)
    if (!Number.isFinite(at) || at > end || !bar || fill.contract !== bar.physicalContract
      || !validTradingDay(fill.trading_day) || fill.trading_day < run.since || fill.trading_day > run.through) continue
    const tradingDay = bar.trading_day!
    if (run.frequency === '1w' ? tradingWeek(fill.trading_day) !== tradingWeek(tradingDay) : fill.trading_day !== tradingDay) continue
    const opening = fill.position_effect === 'OPEN'
    const closing = fill.position_effect === 'CLOSE' || fill.position_effect === 'CLOSE_TODAY'
    const buying = fill.side === 'BUY'
    if ((!opening && !closing) || (!buying && fill.side !== 'SELL') || !fill.native_trade_id || !Number.isFinite(Number(fill.price))
      || Number(fill.price) <= 0 || !Number.isSafeInteger(fill.quantity) || fill.quantity <= 0) continue
    const id = run.runId + ':' + fill.contract + ':' + fill.native_trade_id
    const label = opening ? '回测开仓' : '回测平仓'
    const details = [newowFillStrategyLabel[run.strategy] + ' · ' + label, beijingTime.format(at),
      fill.contract, fill.price, fill.quantity + ' 手']
    if (closing && typeof fill.closed_trade_net_pnl === 'string' && decimalPattern.test(fill.closed_trade_net_pnl)) {
      details.push(`净收益 ${fill.closed_trade_net_pnl}`)
    }
    markers.set(id, {
      id, time: bar.time, label,
      tooltip: details.join(' · '),
      tone: buying ? 'up' : 'down', position: buying ? 'belowBar' : 'aboveBar', shape: buying ? 'arrowUp' : 'arrowDown',
      fact: {
        layer: 'backtest_fills', frequency: run.frequency, physicalContract: fill.contract,
        sourceIdentity: run.resultDigest, formulaVersion: null,
      },
    })
  }
  return [...markers.values()]
}
