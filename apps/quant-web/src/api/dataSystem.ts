import request from './request'
import type { MarketFrequency } from '@/types/market'

export type ContractMonthQuery = { symbol: string; contract: string; month: string }

export interface ContractDirectoryPage {
  items: {
    contract: string
    month: string | null
    listed_date: string | null
    expired_date: string | null
    multiplier: number | null
    frequencies: MarketFrequency[]
  }[]
  next_before: string | null
}

export interface TradingDayFacts {
  symbol: string
  trading_day: string
  is_trading: boolean | null
  rank1: string | null
  windows: { start: string; end: string }[]
  session_issue: string | null
}

export interface CoverageCell {
  state: 'complete' | 'missing' | 'not_applicable' | 'unknown'
  reason: string | null
  expected: string[]
  verified: string[]
  first_missing: string | null
}

export interface MonthCoverage extends ContractMonthQuery {
  as_of: string
  days: { day: string; cells: Record<MarketFrequency, CoverageCell> }[]
  partitions: Record<MarketFrequency, {
    rows: number
    start: string | null
    end: string | null
    source_start: string | null
    source_end: string | null
    quality_sha256: string | null
  } | null>
}

export interface MaintenanceHistory {
  state: 'available' | 'no_evidence'
  items: {
    command: 'data.contract-session-repair' | 'data.contract-warmup'
    status: string
    receipt_sha256: string
    plan_sha256: string
    frequencies: MarketFrequency[]
    start: string
    through: string
    sessions: { start: string; end: string }[]
    applied: number
    blocked: number
    failed: number
    publications: { frequency: MarketFrequency; content_sha256: string }[]
  }[]
}

export function readContractDirectory(symbol: string, before: string | undefined, signal: AbortSignal) {
  return request.get<never, ContractDirectoryPage>('/market/data-system/contracts', { params: { symbol, before }, signal })
}

export function readTradingDay(symbol: string, trading_day: string, signal: AbortSignal) {
  return request.get<never, TradingDayFacts>('/market/data-system/calendar', { params: { symbol, trading_day }, signal })
}

export function readMonthCoverage(query: ContractMonthQuery, catalogOnly: boolean, signal: AbortSignal) {
  return request.get<never, MonthCoverage>('/market/data-system/coverage', {
    params: { ...query, catalog_only: catalogOnly }, signal,
  })
}

export function readMaintenanceHistory(query: ContractMonthQuery, signal: AbortSignal) {
  return request.get<never, MaintenanceHistory>('/market/data-system/maintenance', { params: query, signal })
}

interface DevelopNightRepair {
  trading_day: string
  cutoff: string
  derived_count: number
  items: {
    symbol: string
    contract: string
    last_1m: string
    minute_count: number
    repaired_count: number
    corrected_count: number
  }[]
}

export function readDevelopNightRepair(signal: AbortSignal) {
  return request.get<never, DevelopNightRepair>('/market/develop/night-repair', { signal })
}
