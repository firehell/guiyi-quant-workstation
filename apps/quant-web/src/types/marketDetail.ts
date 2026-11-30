import type { AlertEvent, MarketFrequency, SeriesKind } from './market.ts'
import type { MarketDetailIconName } from '../utils/marketDetailIcons.ts'

export const MARKET_DETAIL_VIEWS = ['newow', 'trend', 'htdy', 'subing', 'free'] as const
export type MarketDetailView = (typeof MARKET_DETAIL_VIEWS)[number]

export const NEWOW_STRATEGIES = ['trend', 'oscillation', 'main_rise'] as const
export type NewowStrategy = (typeof NEWOW_STRATEGIES)[number]
export const NEWOW_FREQUENCIES = ['1w', '1d', '60m', '30m', '15m', '5m'] as const
export type NewowFrequency = (typeof NEWOW_FREQUENCIES)[number]
export type DetailSeriesKind = Exclude<SeriesKind, 'continuous'>

export interface FlexibleViewRestore {
  seriesKind: 'actual_dominant'
  frequency: MarketFrequency
}

export interface MarketDetailViewRestore {
  newow: {
    strategy: NewowStrategy
    newowTest?: MarketDetailIdentity['newowTest']
    newowMode?: MarketDetailIdentity['newowMode']
    /** Chart period survives switching even when this strategy cannot evaluate it. */
    frequency: NewowFrequency | '1m'
  }
  htdy: FlexibleViewRestore
  free: FlexibleViewRestore
}

export interface MarketDetailIdentity {
  view: MarketDetailView
  symbol: string
  strategy?: NewowStrategy
  /** Presentation mode; fusion is not a fourth strategy kernel. */
  newowMode?: 'dual'
  newowSource?: 'after-market' | 'canonical-recompute'
  newowTradingDay?: string
  newowRevision?: string
  newowTest?: 'osc-test' | 'osc-test2' | 'osc-test3' | 'osc-test4' | 'osc-test5'
  seriesKind: DetailSeriesKind
  contract?: string
  frequency: MarketFrequency
  homeContext?: import('../utils/newowHomeContext.ts').NewowHomeContext
  focusBarEnd?: string
  showSubingAlerts?: true
}

export type MarketDetailRouteErrorCode =
  | 'DETAIL_VIEW_UNKNOWN'
  | 'DETAIL_SYMBOL_INVALID'
  | 'DETAIL_NEWOW_IDENTITY_INVALID'
  | 'DETAIL_STRATEGY_INVALID'
  | 'DETAIL_TREND_IDENTITY_INVALID'
  | 'DETAIL_SUBING_IDENTITY_INVALID'
  | 'DETAIL_SERIES_KIND_INVALID'
  | 'DETAIL_FREQUENCY_INVALID'
  | 'DETAIL_CONTRACT_REQUIRED'
  | 'DETAIL_FOCUS_INVALID'
  | 'DETAIL_HOME_CONTEXT_INVALID'
  | 'DETAIL_OVERLAY_INVALID'

export type MarketDetailRouteResult =
  | { kind: 'invalid'; code: MarketDetailRouteErrorCode; recovery: MarketDetailIdentity | null }
  | { kind: 'valid'; identity: MarketDetailIdentity }

export type MarketDetailAlertEvent = AlertEvent

export type MarketDetailSource =
  | 'market'
  | 'newow'
  | 'htdy_display'
  | 'alert_event'
  | 'runtime'
  | 'generic_indicator'

export interface MarketDetailFact {
  id: string
  label: string
  value: string
  tone: 'default' | 'up' | 'down' | 'warning' | 'unavailable'
  source: MarketDetailSource
  icon?: MarketDetailIconName
}

export interface MarketDetailDisclosureRow {
  label: string
  value: string
  source: MarketDetailSource
}

export interface MarketDetailDisclosureSection {
  id: string
  title: string
  summary: string
  updatedAt: string | null
  tone: 'default' | 'warning' | 'unavailable'
  rows: readonly MarketDetailDisclosureRow[]
}

export interface MarketDetailHeaderModel {
  symbol: string
  productName: string
  exchange: string
  sector: string
  frequency: MarketFrequency
  tradingDay: string | null
  seriesKind: SeriesKind
  displayContract: string | null
  asOf: string | null
  open: number | null
  high: number | null
  low: number | null
  close: number | null
  change: number | null
  pct: number | null
  volume: number | null
  turnover: number | null
  openInterest: number | null
  phase: string
  displaySource: string
  freshness: 'fresh' | 'stale' | 'unavailable'
  afterMarketFailed?: boolean
  extendedSections: readonly MarketDetailDisclosureSection[]
}

/** A view-owned history entry; Slice A deliberately does not define strategy history semantics. */
export interface MarketDetailHistoryItem {
  id: string
  label: string
  occurredAt: string
  timeLabel?: string
  source: MarketDetailSource
  barEnd?: string
  contract?: string
  markerType?: string
  formulaVersion?: string
  notificationAttemptedAt?: string | null
}

export interface DetailViewModel {
  view: MarketDetailView
  identity: MarketDetailIdentity
  asOf: string | null
  semanticBanner: {
    text: string
    tone: 'info' | 'warning'
  }
  facts: readonly MarketDetailFact[]
  disclosureSections: readonly MarketDetailDisclosureSection[]
  history: readonly MarketDetailHistoryItem[]
  dataStatus: 'ready' | 'stale' | 'unavailable'
}
