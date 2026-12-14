import { isRecordingTradingDay, newowRecordingWindow } from './newowRecording.ts'
import { parseHomeContext } from './newowHomeContext.ts'
import { MARKET_FREQUENCIES, type MarketFrequency } from '../types/market.ts'
import { isRetiredProduct } from './retiredProducts.ts'
import {
  MARKET_DETAIL_VIEWS,
  NEWOW_FREQUENCIES,
  NEWOW_STRATEGIES,
  type MarketDetailIdentity,
  type NewowStrategy,
  type MarketDetailRouteErrorCode,
  type MarketDetailRouteResult,
  type MarketDetailView,
  type MarketDetailViewRestore,
  type DetailSeriesKind,
} from '../types/marketDetail.ts'

/** Only strategy-owned content changes; the product, series and period stay fixed. */
export function isNewowStrategySwitch(previous: MarketDetailIdentity | null, next: MarketDetailIdentity): boolean {
  return previous?.view === 'newow' && next.view === 'newow'
    && (previous.strategy !== next.strategy || previous.newowMode !== next.newowMode)
    && NEWOW_STRATEGIES.includes(previous.strategy!) && NEWOW_STRATEGIES.includes(next.strategy!)
    && previous.symbol === next.symbol && previous.frequency === next.frequency
    && previous.newowTest === next.newowTest
    && previous.seriesKind === next.seriesKind && previous.contract === next.contract
}

export function isMarketDetailPeriodSwitch(previous: MarketDetailIdentity, next: MarketDetailIdentity): boolean {
  if (previous.frequency === next.frequency) return false
  return JSON.stringify({ ...serializeMarketDetailIdentity(previous), frequency: undefined })
    === JSON.stringify({ ...serializeMarketDetailIdentity(next), frequency: undefined })
}

const SERIES_KINDS = new Set<DetailSeriesKind>(['actual_dominant', 'contract'])
const FREQUENCIES = new Set<MarketFrequency>(MARKET_FREQUENCIES)
const NEWOW_FREQUENCY_SET = new Set<MarketFrequency>(NEWOW_FREQUENCIES)
const NEWOW_STRATEGY_SET = new Set<string>(NEWOW_STRATEGIES)
export function parseMarketDetailRoute(query: Record<string, unknown>): MarketDetailRouteResult {
  const symbol = normalizeSymbol(query.symbol)
  if (symbol && isRetiredProduct(symbol)) return invalid('PRODUCT_RETIRED', symbol, null)
  return parseChartIdentity(query)
}

/** A retired trade bookmark can locate its exact receipt without activating a market chart. */
export function retiredTradeArchiveIdentity(query: Record<string, unknown>): MarketDetailIdentity | null {
  const symbol = normalizeSymbol(query.symbol)
  if (!symbol || !isRetiredProduct(symbol) || query.view !== 'free' || query.series_kind !== 'contract'
    || typeof query.ref_trade !== 'string' || !query.ref_trade) return null
  const route = parseChartIdentity(query)
  return route.kind === 'valid' && route.identity.focusBarEnd ? route.identity : null
}

function parseChartIdentity(query: Record<string, unknown>): MarketDetailRouteResult {
  if (query.series_kind === 'continuous') {
    query = { ...query, series_kind: 'actual_dominant' }
    delete query.contract
    delete query.focus_bar_end
  }
  const omittedView = query.view === undefined
  const requestedView = omittedView ? (query.overlay === 'htdy' ? 'htdy' : 'free') : scalar(query.view)
  const symbol = normalizeSymbol(query.symbol)
  if (symbol && (requestedView === 'subing' || query.subing_alerts !== undefined)) {
    return invalid('DETAIL_SUBING_IDENTITY_INVALID', symbol, recoveryFor('free', symbol))
  }
  if (requestedView === undefined || requestedView === 'trend' || !isView(requestedView)) return invalid('DETAIL_VIEW_UNKNOWN', symbol, null)
  if (!symbol) return invalid('DETAIL_SYMBOL_INVALID', null, null)
  const viewValue = requestedView

  if (query.overlay !== undefined && query.overlay !== (viewValue === 'htdy' ? 'htdy' : 'none')) {
    return invalid('DETAIL_OVERLAY_INVALID', symbol, recoveryFor(viewValue, symbol))
  }
  if (omittedView) query = { ...query, series_kind: query.series_kind === undefined ? 'actual_dominant' : query.series_kind, frequency: query.frequency === undefined ? '15m' : query.frequency }

  const isNewow = viewValue === 'newow'
  const strategy = isNewow
    ? query.strategy === undefined ? 'trend' : parseNewowStrategy(query.strategy)
    : undefined
  if ((isNewow && !strategy) || (!isNewow && query.strategy !== undefined)) {
    return invalid('DETAIL_STRATEGY_INVALID', symbol, recoveryFor(viewValue, symbol))
  }

  const recompute = query.newow_source === 'canonical-recompute'
  if ((query.newow_source !== undefined && (!isNewow || (!recompute && query.newow_source !== 'after-market')
      || query.newow_test !== undefined || query.home_context !== undefined))
    || (recompute && query.series_kind !== undefined && query.series_kind !== 'actual_dominant')
    || (query.trading_day !== undefined && (!recompute || !isRecordingTradingDay(query.trading_day)
      || query.trading_day > newowRecordingWindow().through))
    || (query.source_revision !== undefined && (!recompute || !query.trading_day
      || typeof query.source_revision !== 'string' || !/^[0-9a-f]{64}$/.test(query.source_revision)))) {
    return invalid('DETAIL_NEWOW_IDENTITY_INVALID', symbol, recoveryFor(viewValue, symbol))
  }
  if (query.strategy_model !== undefined) {
    return invalid('DETAIL_NEWOW_IDENTITY_INVALID', symbol, recoveryFor(viewValue, symbol))
  }
  if (query.newow_test !== undefined && (!isNewow || strategy !== 'oscillation'
    || !['osc-test', 'osc-test2', 'osc-test3', 'osc-test4','osc-test5'].includes(String(query.newow_test)) || typeof query.newow_test !== 'string')) {
    return invalid('DETAIL_NEWOW_IDENTITY_INVALID', symbol, recoveryFor(viewValue, symbol))
  }

  if (query.newow_mode !== undefined && (!isNewow || query.newow_mode !== 'dual' || strategy !== 'trend')) {
    return invalid('DETAIL_NEWOW_IDENTITY_INVALID', symbol, recoveryFor(viewValue, symbol))
  }

  const seriesKind = query.series_kind === undefined && isNewow
    ? 'actual_dominant'
    : parseSeriesKind(query.series_kind)
  if (!seriesKind) return invalid('DETAIL_SERIES_KIND_INVALID', symbol, recoveryFor(viewValue, symbol))
  const frequency = query.frequency === undefined && isNewow
    ? '1d'
    : parseFrequency(query.frequency)
  if (!frequency) return invalid('DETAIL_FREQUENCY_INVALID', symbol, recoveryFor(viewValue, symbol))

  const rawContract = scalar(query.contract)
  if (seriesKind === 'contract') {
    const contract = normalizeContract(rawContract)
    if (!contract || contract.replace(/\d+$/, '').toLowerCase() !== symbol) return invalid('DETAIL_CONTRACT_REQUIRED', symbol, recoveryFor(viewValue, symbol))
    if (hasFocus(query) && !allowsFocus(viewValue, seriesKind, frequency)) {
      return invalid('DETAIL_FOCUS_INVALID', symbol, recoveryFor(viewValue, symbol))
    }
    if (query.home_context !== undefined) return invalid('DETAIL_HOME_CONTEXT_INVALID', symbol, recoveryFor(viewValue, symbol))
    const result = valid(viewValue, symbol, seriesKind, frequency, contract, query.focus_bar_end, strategy ?? undefined)
    return applyNewowOptions(result, query)
  }
  if (query.contract !== undefined) return invalid('DETAIL_SERIES_KIND_INVALID', symbol, recoveryFor(viewValue, symbol))
  const result = valid(viewValue, symbol, seriesKind, frequency, undefined, query.focus_bar_end, strategy ?? undefined)
  if (result.kind === 'valid' && query.home_context !== undefined) {
    const context = viewValue === 'newow' ? parseHomeContext(query.home_context,result.identity) : null
    if (!context) return invalid('DETAIL_HOME_CONTEXT_INVALID',symbol,recoveryFor(viewValue,symbol))
    result.identity.homeContext=context
  }
  return applyNewowOptions(result, query)
}

/** Public chart routes retain the market window from older bookmarks. */
export function retiredMarketChartQuery<T extends Record<string, unknown>>(query: T): T {
  const next = { ...query } as Record<string, unknown>
  if (next.view === 'trend') next.view = 'newow'
  if (next.view === 'subing') next.view = 'free'
  for (const name of Object.keys(next)) {
    if (name.startsWith('ref_') || ['newow_test', 'home_context', 'subing_alerts'].includes(name)
      || (next.view !== 'newow' && ['strategy', 'newow_mode'].includes(name))) delete next[name]
  }
  if (query.ref_trade !== undefined) delete next.focus_bar_end
  if (next.view !== 'newow' || next.newow_source === 'after-market') delete next.newow_source
  return next as T
}

export function activeMarketDetailRoute(query: Record<string, unknown>): MarketDetailRouteResult {
  const activeQuery = retiredMarketChartQuery(query)
  const result = parseMarketDetailRoute(activeQuery)
  if (result.kind === 'valid' && activeQuery.strategy === undefined) delete result.identity.strategy
  return result
}

export function serializeActiveMarketDetailIdentity(identity: MarketDetailIdentity) {
  return retiredMarketChartQuery(serializeMarketDetailIdentity(identity))
}

function applyNewowOptions(result: MarketDetailRouteResult, query: Record<string, unknown>): MarketDetailRouteResult {
  if (result.kind === 'valid' && query.newow_source === 'after-market') result.identity.newowSource = 'after-market'
  if (result.kind === 'valid' && query.newow_source === 'canonical-recompute') {
    result.identity.newowSource = 'canonical-recompute'
    if (typeof query.trading_day === 'string') result.identity.newowTradingDay = query.trading_day
    if (typeof query.source_revision === 'string') result.identity.newowRevision = query.source_revision
  }
  if (result.kind === 'valid' && query.newow_test) result.identity.newowTest = query.newow_test as MarketDetailIdentity['newowTest']
  if (result.kind === 'valid' && query.newow_mode === 'dual') result.identity.newowMode = 'dual'
  return result
}

export function serializeMarketDetailIdentity(identity: MarketDetailIdentity): Record<string, string | undefined> {
  const view = identity.view
  const focusBarEnd = allowsFocus(view, identity.seriesKind, identity.frequency)
    && isIsoInstant(identity.focusBarEnd)
    ? identity.focusBarEnd
    : undefined
  return {
    view,
    symbol: identity.symbol,
    ...(identity.view === 'newow' ? { strategy: identity.strategy, ...(identity.newowSource ? { newow_source: identity.newowSource } : {}), ...(identity.newowTest ? { newow_test: identity.newowTest } : {}), ...(identity.newowMode ? { newow_mode: identity.newowMode } : {}) } : {}),
    ...(identity.view === 'newow' && identity.newowSource === 'canonical-recompute'
      ? { trading_day: identity.newowTradingDay, source_revision: identity.newowRevision } : {}),
    series_kind: identity.seriesKind === 'contract' ? 'contract' : 'actual_dominant',
    contract: identity.seriesKind === 'contract' ? identity.contract : undefined,
    frequency: identity.frequency,
    focus_bar_end: focusBarEnd,
    ...(identity.view==='newow' && parseHomeContext(identity.homeContext,identity) ? {home_context:JSON.stringify(identity.homeContext)} : {}),
  }
}

export function resolveViewSwitchIdentity(
  view: MarketDetailView,
  symbol: string,
  previous: MarketDetailIdentity | null,
  restore: MarketDetailViewRestore,
): MarketDetailIdentity {
  const target = view === 'trend' ? 'newow' : view
  const previousChart = previous && sameSymbol(previous.symbol, symbol)
    && (previous.seriesKind !== 'contract' || previous.contract) ? previous : null
  const chart = previousChart
    ? { seriesKind: previousChart.seriesKind, frequency: previousChart.frequency,
      ...(previousChart.seriesKind === 'contract' ? { contract: previousChart.contract } : {}) }
    : target === 'newow' ? { seriesKind: 'actual_dominant' as const, frequency: '1d' as const }
    : { ...restore[target], seriesKind: 'actual_dominant' as const }
  if (target !== 'newow') return { view: target, symbol, ...chart }
  const saved = previousChart?.view === 'newow' ? previousChart : restore.newow
  return {
    view: 'newow', symbol, ...chart, strategy: view === 'trend' ? 'trend' : saved.strategy ?? 'trend',
    ...(view !== 'trend' && saved.newowTest ? { newowTest: saved.newowTest } : {}),
    ...(view !== 'trend' && saved.newowMode ? { newowMode: saved.newowMode } : {}),
  }
}

function valid(
  view: MarketDetailView,
  symbol: string,
  seriesKind: DetailSeriesKind,
  frequency: MarketFrequency,
  contract: string | undefined,
  focus: unknown,
  strategy?: NewowStrategy,
): MarketDetailRouteResult {
  if (focus !== undefined) {
    const focusBarEnd = scalar(focus)
    if (!allowsFocus(view, seriesKind, frequency) || !isIsoInstant(focusBarEnd)) {
      return invalid('DETAIL_FOCUS_INVALID', symbol, recoveryFor(view, symbol))
    }
    return {
      kind: 'valid',
      identity: {
        view, symbol, seriesKind, frequency, focusBarEnd,
        ...(strategy ? { strategy } : {}),
        ...(contract ? { contract } : {}),
      },
    }
  }
  return {
    kind: 'valid',
    identity: { view, symbol, seriesKind, frequency, ...(strategy ? { strategy } : {}), ...(contract ? { contract } : {}) },
  }
}

function invalid(
  code: MarketDetailRouteErrorCode,
  symbol: string | null,
  recovery: MarketDetailIdentity | null,
): MarketDetailRouteResult {
  return { kind: 'invalid', code, recovery: symbol ? recovery : null }
}

function recoveryFor(view: MarketDetailView, symbol: string): MarketDetailIdentity {
  if (view === 'trend') {
    return { view: 'newow', symbol, strategy: 'trend', seriesKind: 'actual_dominant', frequency: '1d' }
  }
  if (view === 'newow') {
    return { view, symbol, strategy: 'trend', seriesKind: 'actual_dominant', frequency: '1d' }
  }
  return { view, symbol, seriesKind: 'actual_dominant', frequency: '15m' }
}

function scalar(value: unknown): string | undefined {
  return typeof value === 'string' ? value : undefined
}

function isView(value: string): value is MarketDetailView {
  return (MARKET_DETAIL_VIEWS as readonly string[]).includes(value)
}

function parseSeriesKind(value: unknown): DetailSeriesKind | null {
  const candidate = scalar(value)
  return candidate && SERIES_KINDS.has(candidate as DetailSeriesKind) ? candidate as DetailSeriesKind : null
}

function parseFrequency(value: unknown): MarketFrequency | null {
  const candidate = scalar(value)
  return candidate && FREQUENCIES.has(candidate as MarketFrequency) ? candidate as MarketFrequency : null
}

function parseNewowStrategy(value: unknown): NewowStrategy | null {
  const candidate = scalar(value)
  return candidate && NEWOW_STRATEGY_SET.has(candidate) ? candidate as NewowStrategy : null
}

function normalizeSymbol(value: unknown): string | null {
  const candidate = scalar(value)?.trim().toLowerCase()
  return candidate && /^[a-z]+$/.test(candidate) ? candidate : null
}

function sameSymbol(left: string, right: string): boolean {
  return left.trim().toLowerCase() === right.trim().toLowerCase()
}

function normalizeContract(value: string | undefined): string | null {
  const candidate = value?.trim().toUpperCase()
  return candidate && /^[A-Z]+\d+$/.test(candidate) ? candidate : null
}

function hasFocus(query: Record<string, unknown>): boolean {
  return query.focus_bar_end !== undefined
}

function allowsFocus(view: MarketDetailView, seriesKind: DetailSeriesKind, frequency: MarketFrequency): boolean {
  return (view === 'free' && (seriesKind === 'contract' || frequency === '15m'))
    || (view === 'htdy' && seriesKind === 'actual_dominant')
    || (view === 'trend' && seriesKind === 'actual_dominant' && frequency === '1d')
    || (view === 'newow' && seriesKind === 'actual_dominant' && NEWOW_FREQUENCY_SET.has(frequency))
}

function isIsoInstant(value: string | undefined): value is string {
  if (!value || !/^\d{4}-(\d{2})-(\d{2})T(\d{2}):(\d{2}):(\d{2})(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})$/.test(value)) return false
  const parts = value.match(/^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2}):(\d{2})/)!
  const [year, month, day, hour, minute, second] = parts.slice(1).map(Number)
  const calendar = new Date(Date.UTC(year, month - 1, day))
  return calendar.getUTCFullYear() === year
    && calendar.getUTCMonth() === month - 1
    && calendar.getUTCDate() === day
    && hour <= 23 && minute <= 59 && second <= 59
    && Number.isFinite(Date.parse(value))
}

export function originalNewowCombinationSupported(identity: MarketDetailIdentity): boolean {
  return !(identity.strategy === 'main_rise' && ['5m','15m','30m'].includes(identity.frequency))
}
