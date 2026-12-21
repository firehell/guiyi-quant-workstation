import { physicalContract } from './workstationAccounts.ts'
import { alignmentFor } from './marketHomeViewModel.ts'
import { isRetiredProduct } from './retiredProducts.ts'
import type { DominantContractItem, ProductResearchResponse, MarketHomeLiveItem, MarketHomeTrend, MarketProductDirectoryItem } from '../types/market.ts'
import type { MarketHomeRow } from './marketHomeViewModel.ts'

export interface ResearchRow extends MarketHomeRow {
  hourly?: MarketHomeTrend
  hourlyBarEnd?: string | null
  history?: number[]
}

export function validateCachedResearchRow(value: unknown, includeHourly = false): ResearchRow | null {
  if (!value || typeof value !== 'object') return null
  const row = value as ResearchRow
  const day = (text: unknown) => typeof text === 'string' && /^\d{4}-\d{2}-\d{2}$/.test(text)
  const finite = (number: unknown) => typeof number === 'number' && Number.isFinite(number)
  if (typeof row.symbol !== 'string' || !/^[a-z0-9]+$/.test(row.symbol) || isRetiredProduct(row.symbol)
    || typeof row.actual_contract !== 'string' || !physicalContract(row.symbol, row.actual_contract)
    || !day(row.data_as_of) || !day(row.dominant_mapping_date) || row.data_as_of > row.dominant_mapping_date
    || ![row.product_name, row.exchange, row.sector].every(text => typeof text === 'string')
    || !finite(row.close) || row.close! <= 0
    || ![row.price_change_1d, row.volume, row.open_interest, row.volume_ratio20, row.oi_change_1d, row.ema21_slope_bps]
      .every(number => number == null || finite(number))
    || ![row.dailyState, row.weeklyState].every(state => typeof state === 'string' && Object.hasOwn(trendLabel, state))
    || !Array.isArray(row.reason_codes) || !row.reason_codes.every(reason => typeof reason === 'string')
    || (row.history !== undefined && (!Array.isArray(row.history) || row.history.length > 32 || !row.history.every(finite)))) return null
  const verifiedHour = includeHourly && row.hourly && Object.hasOwn(trendLabel, row.hourly)
    && typeof row.hourlyBarEnd === 'string' && Number.isFinite(Date.parse(row.hourlyBarEnd))
  return { ...row, hourly: verifiedHour ? row.hourly : 'unavailable', hourlyBarEnd: verifiedHour ? row.hourlyBarEnd : null }
}

export interface BoardRow {
  spot?: number | null
  basis?: number | null
  basisRate?: number | null
  symbol: string
  name: string
  sector: string
  exchange: string
  contract: string | null
  mappingDay: string | null
  quoteDay: string | null
  quoteTime: string | null
  source: 'completed_1m' | 'completed_1d' | null
  price: number | null
  change: number | null
  dailyAsOf: string | null
  volume: number | null
  interest: number | null
  ratio: number | null
  hourly: MarketHomeTrend
  hourlyBarEnd: string | null
  breakout: 'above' | 'below' | 'inside' | null
  history: number[] | null
  slope: number | null
  oiChange: number | null
  daily: MarketHomeTrend
  weekly: MarketHomeTrend
  qualityReasons?: string[]
}

export type BoardSort = 'spot' | 'basis' | 'basisRate' | 'symbol' | 'price' | 'change' | 'volume' | 'interest' | 'ratio' | 'oiChange'
export const trendLabel = { up: '偏多', down: '偏空', neutral: '中性', unavailable: '待核验' }

export function boardRows(
  directory: readonly MarketProductDirectoryItem[], daily: readonly ResearchRow[],
  live: ReadonlyMap<string, MarketHomeLiveItem>, owners?: ReadonlyMap<string, DominantContractItem>,
): BoardRow[] {
  const bySymbol = new Map(daily.map(row => [row.symbol, row]))
  const products = new Map(directory.map(row => [row.product.toLowerCase(), row]))
  for (const row of daily) {
    if (!products.has(row.symbol)) products.set(row.symbol, { product: row.symbol, product_name: row.product_name, sector: row.sector, exchange: row.exchange })
  }
  return [...products].map(([symbol, product]) => {
    const snapshot = bySymbol.get(symbol)
    const observed = live.get(symbol)
    const mapping = owners?.get(symbol)
    const obsoleteOwner = mapping && observed?.physicalContract !== mapping.actual_contract
      ? !observed?.tradingDay || observed.tradingDay <= mapping.dominant_mapping_date
      : snapshot && observed?.tradingDay && observed.physicalContract !== snapshot.actual_contract
        && observed.tradingDay < snapshot.dominant_mapping_date
    const observation = obsoleteOwner ? null : observed
    const owner = observation?.physicalContract ?? mapping?.actual_contract ?? snapshot?.actual_contract?.toUpperCase() ?? null
    const sameOwner = snapshot && snapshot.actual_contract?.toUpperCase() === owner ? snapshot : null
    // A retained historical quote cannot replace a more recent completed daily close.
    const quote = observation?.source !== 'none' && observation?.price != null
      && (!sameOwner || (observation.tradingDay ?? '') >= sameOwner.data_as_of) ? observation : null
    return {
      symbol, name: product.product_name, sector: product.sector, exchange: product.exchange, contract: owner,
      mappingDay: mapping?.actual_contract === owner ? mapping?.dominant_mapping_date ?? null : sameOwner?.dominant_mapping_date ?? null,
      quoteDay: quote?.tradingDay ?? sameOwner?.data_as_of ?? null, quoteTime: quote?.barEnd ?? null,
      source: quote?.source === 'completed_1m' ? 'completed_1m' : (quote || sameOwner ? 'completed_1d' : null),
      price: quote ? quote.price : sameOwner?.close ?? null, change: quote ? quote.priceChange : sameOwner?.price_change_1d ?? null,
      hourly: sameOwner?.hourly ?? 'unavailable', hourlyBarEnd: sameOwner?.hourlyBarEnd ?? null, history: sameOwner?.history ?? null, breakout: sameOwner?.daily_range_break ?? null,
      dailyAsOf: sameOwner?.data_as_of ?? null, volume: sameOwner?.volume ?? null, interest: sameOwner?.open_interest ?? null,
      ratio: sameOwner?.volume_ratio20 ?? null, oiChange: sameOwner?.oi_change_1d ?? null, slope: sameOwner?.ema21_slope_bps ?? null,
      qualityReasons: sameOwner?.reason_codes,
      daily: sameOwner?.dailyState ?? 'unavailable', weekly: sameOwner?.weeklyState ?? 'unavailable',
    }
  })
}

export function sortBoardRows<T extends BoardRow>(rows: readonly T[], key: BoardSort, descending: boolean, absolute = false) {
  return [...rows].sort((a, b) => {
    const order = descending ? -1 : 1
    if (key === 'symbol') return order * a.symbol.localeCompare(b.symbol)
    const left = a[key], right = b[key]
    if (left == null || right == null) return Number(left == null) - Number(right == null) || a.symbol.localeCompare(b.symbol)
    const delta = absolute ? Math.abs(left) - Math.abs(right) : left - right
    return order * delta || a.symbol.localeCompare(b.symbol)
  })
}

export interface BoardScan {
  sector: string
  period: '1d' | '1w' | '60m'
  direction: '' | 'up' | 'down' | 'neutral'
  volumeMin: number | null
  slopeMin: number | null
  oiMin: number | null
  breakout: boolean
  resonance: boolean
}
export const defaultScan: BoardScan = { sector: '', period: '1d', direction: '', volumeMin: null, oiMin: null, slopeMin: null, resonance: false, breakout: false }

export function missingScanInputs(row: BoardRow, scan: BoardScan): string[] {
  if (!row.dailyAsOf) return ['同合约日线']
  const missing: string[] = []
  if (scan.period === '60m' && (!row.hourlyBarEnd || row.hourly === 'unavailable')) missing.push('60分钟方向')
  if ((scan.resonance || scan.direction && scan.period === '1d') && row.daily === 'unavailable') missing.push('日线方向')
  if ((scan.resonance || scan.period === '1w') && row.weekly === 'unavailable') missing.push('周线方向')
  if (scan.volumeMin !== null && row.ratio === null) missing.push('量比')
  if (scan.oiMin !== null && row.oiChange === null) missing.push('增仓率')
  if (scan.slopeMin !== null && row.slope === null) missing.push('EMA21斜率')
  if (scan.breakout && row.breakout === null) missing.push('区间突破')
  return missing
}

export function scanBoardRows(rows: readonly BoardRow[], scan: BoardScan) {
  return sortBoardRows(rows.filter(row => {
    if (!row.dailyAsOf || (scan.sector && scan.sector !== row.sector)) return false
    const direction = scan.period === '60m' ? row.hourly : scan.period === '1d' ? row.daily : row.weekly
    if (missingScanInputs(row, scan).length) return false
    return (!scan.direction || direction === scan.direction)
      && (scan.volumeMin === null || row.ratio !== null && row.ratio >= scan.volumeMin)
      && (scan.oiMin === null || row.oiChange !== null && row.oiChange * 100 >= scan.oiMin)
      && (scan.slopeMin === null || row.slope !== null && row.slope >= scan.slopeMin)
      && (!scan.breakout || row.breakout === 'above' || row.breakout === 'below')
      && (!scan.resonance || (row.daily === 'up' || row.daily === 'down') && row.daily === row.weekly)
  }), 'ratio', true)
}

export function verifiedBoardOwners(owners: DominantContractItem[]) {
  const symbols = new Set<string>()
  for (const owner of owners) {
    const symbol = owner.product.toLowerCase()
    if (symbols.has(symbol) || !owner.actual_contract || !physicalContract(symbol, owner.actual_contract)
      || !/^\d{4}-\d{2}-\d{2}$/.test(owner.dominant_mapping_date)) throw new Error('INVALID_DOMINANT_DIRECTORY')
    symbols.add(symbol)
  }
  return owners.filter(owner => !isRetiredProduct(owner.product))
}

/** A physical series is eligible only for the verified rank-one owner and mapping day. */
const qualityLabels: Record<string, string> = {
  daily_price_interrupted: '日线从最后一次缺价后重算',
  weekly_price_interrupted: '周线从最后一次缺价后重算',
  daily_rewarming: '日线预热中',
  weekly_rewarming: '周线预热中',
  weekly_history_unavailable: '周线历史覆盖待核验',
  weekly_price_unavailable: '周线价格待核验',
}
export function boardQualityText(row: BoardRow) {
  return row.qualityReasons?.map(reason => qualityLabels[reason]).filter(Boolean).join(' · ') ?? ''
}

export function researchFailureLabel(owner: DominantContractItem, error: unknown): string {
  const contract = owner.actual_contract.toUpperCase()
  const response = (error as { response?: { status?: number; data?: { detail?: { code?: string } } } })?.response
  if (response?.status === 409 && response.data?.detail?.code === 'PRICE_UNAVAILABLE') {
    return `${contract} 部分历史价格不可用，无法更新指标`
  }
  if (error instanceof Error && ['STALE_MAPPING', 'RESEARCH_OWNER_OR_DAY_UNVERIFIED'].includes(error.message)) {
    return `${contract} 合约或日期待核验`
  }
  return `${contract} 指标读取失败`
}

export function researchBoardItem(owner: DominantContractItem, result: ProductResearchResponse): ResearchRow {
  const symbol = owner.product.toLowerCase(), contract = owner.actual_contract.toUpperCase()
  const last = result.recent_daily.at(-1), previous = result.recent_daily.at(-2)
  if (result.symbol !== symbol || result.series_kind !== 'contract' || result.contract !== contract || result.metric_contract !== contract
    || result.current_dominant !== contract || result.dominant_mapping_date !== owner.dominant_mapping_date
    || !/^\d{4}-\d{2}-\d{2}$/.test(result.as_of) || result.as_of > owner.dominant_mapping_date || !last || last.trading_day !== result.as_of
    || !Number.isFinite(last.close) || last.close <= 0 || !Number.isFinite(last.volume) || last.volume < 0) throw new Error('RESEARCH_OWNER_OR_DAY_UNVERIFIED')
  const finite = (value: unknown) => typeof value === 'number' && Number.isFinite(value) ? value : null
  const daily = result.daily_trend, weekly = result.weekly_trend
  if (!Object.hasOwn(trendLabel, daily) || !Object.hasOwn(trendLabel, weekly)) throw new Error('RESEARCH_TREND_INVALID')
  const hourlyEnd = result.hourly_bar_end
  const verifiedHour = result.hourly_trading_day === result.as_of && typeof hourlyEnd === 'string'
    && Number.isFinite(Date.parse(hourlyEnd)) && result.hourly_trend && Object.hasOwn(trendLabel, result.hourly_trend)
  const history = result.recent_daily.slice(-32)
  return {
    hourly: verifiedHour ? result.hourly_trend! : 'unavailable', hourlyBarEnd: verifiedHour ? hourlyEnd : null,
    history: history.every((bar, i) => Number.isFinite(bar.close) && bar.close > 0 && (!i || history[i-1]!.trading_day < bar.trading_day)) ? history.map(bar => bar.close) : undefined,
    daily_range_break: result.daily_range_break ?? null,
    symbol, actual_contract: contract, product_name: owner.product_name, exchange: owner.exchange, sector: owner.sector,
    data_as_of: result.as_of, dominant_mapping_date: owner.dominant_mapping_date, close: last.close,
    price_change_1d: previous && previous.trading_day < last.trading_day && Number.isFinite(previous.close) && previous.close > 0 ? last.close / previous.close - 1 : null,
    price_change_5d: null, volume: last.volume, open_interest: finite(last.open_interest),
    oi_change_1d: finite(result.oi_change_1d), volume_ratio20: finite(result.volume_ratio20), ema21_slope_bps: finite(result.ema21_slope_bps),
    atr14_percentile252: finite(result.atr14_percentile252), daily_trend: daily, weekly_trend: weekly,
    reason_codes: result.quality_reasons ?? [], dailyState: daily, weeklyState: weekly,
    alignment: alignmentFor(daily, weekly),
  }
}
