import request from './request'
import { MARKET_FREQUENCIES } from '../types/market.ts'
import { physicalContract } from '../utils/workstationAccounts.ts'
import { createConditionalHomeRead } from './homeConditionalRead'
import { READ_PRIORITY } from '../utils/readAdmission.ts'
import { retryMarketStudyWhenBusy, type MarketChartStudyQuery, type MarketChartStudyTailQuery } from '../utils/marketChartStudies.ts'
import type {
  DominantContractListResponse,
  MarketProductDirectoryResponse,
  MarketBarsPageRequest,
  MarketBarsPageWireResponse,
  MarketFrequency,
  MarketReadState,
  ProductResearchResponse,
  SeriesKind,
} from '@/types/market'
import { normalizeMarketHomeOverviewResponse } from '@/utils/marketHomeTypes'
import { normalizeMarketBarsPageResponse } from './marketWire.ts'
import { isRetiredProduct } from '../utils/retiredProducts.ts'

export { normalizeMarketBarsPageResponse } from './marketWire.ts'

export function normalizeHomeDirectory(value: unknown): DominantContractListResponse {
  const body = value as DominantContractListResponse
  if (!body || !Array.isArray(body.items) || body.items.some(item => !item || typeof item.product !== 'string' || typeof item.product_name !== 'string')) throw new Error('INVALID_HOME_DIRECTORY')
  return { ...body, items: body.items.filter(item => !isRetiredProduct(item.product)) }
}
export const getMarketDominants = createConditionalHomeRead('/market/dominants', normalizeHomeDirectory)

export interface PhysicalContractMonth { contract: string; frequencies: MarketFrequency[] }

export async function getMarketContractDirectory(symbol: string, signal: AbortSignal): Promise<PhysicalContractMonth[]> {
  const result = await request.get<never, { symbol: string; items: PhysicalContractMonth[] }>('/market/contract-directory', { params: { symbol }, signal })
  if (result.symbol !== symbol || !Array.isArray(result.items)
    || result.items.some(item => typeof item?.contract !== 'string' || physicalContract(symbol, item.contract) !== item.contract
      || !Array.isArray(item.frequencies) || !item.frequencies.length || item.frequencies.some(frequency => !MARKET_FREQUENCIES.includes(frequency)))
    || new Set(result.items.map(item => item.contract)).size !== result.items.length) throw new Error('INVALID_CONTRACT_DIRECTORY')
  return result.items
}

export function normalizeMarketProductDirectory(value: unknown): MarketProductDirectoryResponse {
  const body = value as MarketProductDirectoryResponse
  if (!body || !Array.isArray(body.items) || !body.items.length || body.items.some(item =>
    !item || typeof item.product !== 'string' || !item.product.trim()
    || typeof item.product_name !== 'string' || !item.product_name.trim()
    || typeof item.exchange !== 'string' || !item.exchange.trim()
    || typeof item.sector !== 'string' || !item.sector.trim()
    || 'actual_contract' in item || 'dominant_mapping_date' in item)
    || new Set(body.items.map(item => item.product)).size !== body.items.length) throw new Error('INVALID_PRODUCT_DIRECTORY')
  const items = body.items.filter(item => !isRetiredProduct(item.product))
  if (!items.length) throw new Error('INVALID_PRODUCT_DIRECTORY')
  return { ...body, items }
}
export const getMarketProductDirectory = createConditionalHomeRead(
  '/market/product-directory', normalizeMarketProductDirectory, import.meta.env?.MODE === 'develop',
)

export const getMarketHomeOverview = createConditionalHomeRead('/market/research/home-overview', normalizeMarketHomeOverviewResponse)

export function getProductResearch(params: { symbol: string; seriesKind: SeriesKind; contract?: string; includeHourly?: boolean; homeDisplay?: boolean }, signal?: AbortSignal) {
  return request.get<never, ProductResearchResponse>('/market/research/product', {
    signal,
    params: {
      include_hourly: params.includeHourly || undefined,
      home_display: params.homeDisplay || undefined,
      symbol: params.symbol,
      series_kind: params.seriesKind,
      contract: params.seriesKind === 'contract' ? params.contract : undefined,
    },
  }).then((payload) => ({
    ...payload,
    position20: toNumber(payload.position20),
    ema21_slope_bps: toNumber(payload.ema21_slope_bps ?? null),
    distance_to_20d_high: toNumber(payload.distance_to_20d_high),
    distance_to_20d_low: toNumber(payload.distance_to_20d_low),
    volume_ratio20: toNumber(payload.volume_ratio20),
    oi_change_1d: toNumber(payload.oi_change_1d),
    turnover_change_5d: toNumber(payload.turnover_change_5d),
    atr14_percentile252: toNumber(payload.atr14_percentile252),
    recent_daily: payload.recent_daily.map((bar) => ({
      ...bar,
      open: Number(bar.open), high: Number(bar.high), low: Number(bar.low),
      close: Number(bar.close), volume: Number(bar.volume),
      turnover: toNumber(bar.turnover), open_interest: toNumber(bar.open_interest),
    })),
  }))
}

function toNumber(value: number | string | null): number | null {
  return value === null ? null : Number(value)
}

export function getMarketBarsPage(params: MarketBarsPageRequest, signal?: AbortSignal) {
  return request.get<never, MarketBarsPageWireResponse>('/market/bars/page', {
    params, signal, readPriority: params.before ? READ_PRIORITY.history : READ_PRIORITY.foreground,
  })
    .then(normalizeMarketBarsPageResponse)
}

// Includes the server's bounded 12-second admission wait and 8-second calculation.
const CHART_STUDY_TIMEOUT_MS = 22_000

export function getMarketChartStudyDisplay(params: MarketChartStudyQuery, signal: AbortSignal): Promise<unknown> {
  return retryMarketStudyWhenBusy(() => request.get<never, unknown>('/market/indicators/chart-window', {
    params, signal, timeout: CHART_STUDY_TIMEOUT_MS, readPriority: READ_PRIORITY.visibleDetail,
  }), signal)
}

export function getMarketChartStudyTail(params: MarketChartStudyTailQuery, signal: AbortSignal): Promise<unknown> {
  return request.get<never, unknown>('/market/indicators/chart-tail', {
    params, signal, timeout: CHART_STUDY_TIMEOUT_MS, readPriority: READ_PRIORITY.visibleDetail,
  })
}

export interface MarketStateRequest {
  seriesKind: SeriesKind
  symbol: string
  contract?: string
  frequency: MarketFrequency
}

export function getMarketState(params: MarketStateRequest, signal?: AbortSignal) {
  return request.get<never, MarketReadState>('/market/state', {
    signal,
    timeout: 5_000,
    params: {
      series_kind: params.seriesKind,
      symbol: params.symbol,
      contract: params.seriesKind === 'contract' ? params.contract : undefined,
      frequency: params.frequency,
    },
  })
}

export interface MarketChartProgress {
  phase: MarketReadState['phase']
  trading_day: string | null
  contract: string | null
  status: 'historical' | 'waiting' | 'unknown' | 'source' | 'confirmation' | 'confirmed'
  expected_end: string | null
  source_end: string | null
  source_received_at: string | null
  completed_end: string | null
}

export function getMarketChartProgress(identity: MarketStateRequest, signal: AbortSignal) {
  return request.get<never, MarketChartProgress>('/market/chart-progress', {
    signal,
    timeout: 5_000,
    params: {
      series_kind: identity.seriesKind,
      symbol: identity.symbol,
      contract: identity.contract,
      frequency: identity.frequency,
    },
  })
}

export function getMinuteSession(symbol: string, tradingDay: string, signal: AbortSignal) {
  return request.get<never, import('../utils/newowMinuteMarket').MinuteSession>('/market/minute-session', {
    params: { symbol, trading_day: tradingDay }, signal, readPriority: READ_PRIORITY.visibleDetail,
  })
}

export function getNewowStatusObservation(query: import('../composables/useNewowPublicTradeFacts').StatusQuery, signal: AbortSignal) {
  return request.get<never, import('../composables/useNewowPublicTradeFacts').StatusObservation>('/market/newow/status-observation', {
    params: query, signal, readPriority: READ_PRIORITY.visibleDetail,
  })
}
