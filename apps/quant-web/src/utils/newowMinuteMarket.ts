import type { BarData, MarketBarsPageRequest, MarketBarsPageResponse } from '../types/market.ts'
import { previewInstant } from './candidatePreviewInstant.ts'
import { resolveHistoricalPhysicalContract } from './marketBarDisplay.ts'

export interface MinuteSession {
  symbol: string
  trading_day: string
  previous_trading_day: string
  windows: { start: string; end: string }[]
}

const minute = 60_000
const dayPattern = /^\d{4}-\d{2}-\d{2}$/

function instant(value: string) {
  if (typeof value !== 'string' || previewInstant(value) === null) throw new Error('MINUTE_TIME_INVALID')
  return Date.parse(value)
}

export function physicalMinuteOwner(symbol: string, contract?: string | null) {
  return !!contract && /^[A-Z]+\d{3,4}$/.test(contract)
    && contract.replace(/\d+$/, '').toLowerCase() === symbol
    && Number(contract.slice(-2)) >= 1 && Number(contract.slice(-2)) <= 12
}

export function minuteSessionGrid(session: MinuteSession, symbol: string, day: string) {
  if (session.symbol !== symbol || session.trading_day !== day || !dayPattern.test(day)
    || !dayPattern.test(session.previous_trading_day) || session.previous_trading_day >= day
    || !Array.isArray(session.windows) || !session.windows.length) throw new Error('MINUTE_SESSION_INVALID')
  const times: string[] = []
  const slots = new Map<number, number>()
  let previousEnd = -Infinity
  for (const window of session.windows) {
    const start = instant(window.start), end = instant(window.end)
    if (start % minute || end % minute || end <= start || start < previousEnd
      || times.length + (end - start) / minute > 1440) throw new Error('MINUTE_SESSION_INVALID')
    for (let time = start + minute; time <= end; time += minute) {
      slots.set(time, times.length)
      times.push(new Date(time).toISOString())
    }
    previousEnd = end
  }
  return { times, slots }
}

export function checkMinutePage(page: MarketBarsPageResponse, request: MarketBarsPageRequest) {
  const echo = page.request
  const before = echo.before ? previewInstant(echo.before) : null
  const requestedBefore = request.before ? previewInstant(request.before) : null
  if (echo.symbol !== request.symbol || echo.frequency !== request.frequency ||
    echo.series_kind !== request.series_kind || echo.contract !== (request.contract ?? null) || echo.limit !== request.limit ||
    (echo.before && before === null) || (request.before && requestedBefore === null) ||
    before !== requestedBefore ||
    page.bars.length > echo.limit) throw new Error('MINUTE_PAGE_IDENTITY_INVALID')
  let lastTime = -Infinity, lastDay = ''
  for (const bar of page.bars) {
    const time = instant(bar.bar_end)
    const contract = resolveHistoricalPhysicalContract(page, bar)
    if (!physicalMinuteOwner(request.symbol, contract) || !dayPattern.test(bar.trading_day)
      || time <= lastTime || bar.trading_day < lastDay || (before !== null && previewInstant(bar.bar_end)! >= before) ||
      !Number.isFinite(bar.close) || bar.close < 0 || !Number.isFinite(bar.volume) || bar.volume < 0) {
      throw new Error('MINUTE_PAGE_BAR_INVALID')
    }
    lastTime = time
    lastDay = bar.trading_day
  }
  const first = page.bars[0], last = page.bars.at(-1)
  if (first && last && (!page.canonical_coverage || instant(page.canonical_coverage.start) > instant(first.bar_end)
    || instant(page.canonical_coverage.end) < instant(last.bar_end))) throw new Error('MINUTE_COVERAGE_INVALID')
  if (page.page.has_more_before && (!first || !page.page.next_before || instant(page.page.next_before) !== instant(first.bar_end))) {
    throw new Error('MINUTE_CURSOR_INVALID')
  }
  return page
}

export function minutePoints(bars: readonly BarData[], session: MinuteSession, contract: string,
  slots: ReadonlyMap<number, number>, cutoff: number) {
  const points: {time: string; price: number; volume: number; slot: number}[] = []
  let lastSlot = -1, known = 0, noTrade = 0
  for (const bar of bars) {
    if (bar.trading_day !== session.trading_day || !['canonical', 'completed_live'].includes(bar.marketSource ?? '')) continue
    const time = instant(bar.time)
    if (time > cutoff) continue
    const slot = slots.get(time)
    if (bar.physicalContract !== contract || slot === undefined || slot <= lastSlot ||
      !Number.isFinite(bar.close) || bar.close < 0 || !Number.isFinite(bar.volume) || bar.volume < 0) {
      throw new Error('MINUTE_WINDOW_CONFLICT')
    }
    lastSlot = slot
    known++
    if ([bar.open, bar.high, bar.low, bar.close, bar.volume].every(v => v === 0)) {
      noTrade++
      continue
    }
    if (bar.close === 0) throw new Error('MINUTE_PRICE_INVALID')
    points.push({time: bar.time, price: bar.close, volume: bar.volume, slot})
  }
  // A frozen cutoff promises its entire elapsed window. A moving feed only
  // promises the prefix through its latest completed observation.
  const promised = Number.isFinite(cutoff) ? [...slots.keys()].filter(time => time <= cutoff).length : lastSlot + 1
  return { points, missing: promised - known, noTrade, observedEnd: lastSlot >= 0 ? lastSlot : null }
}
