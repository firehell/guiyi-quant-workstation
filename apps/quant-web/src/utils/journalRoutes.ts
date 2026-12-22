import type { CalendarSource, JournalFill, PendingFills, PendingSource } from '../api/tradeJournal.ts'

export const paperSources: PendingSource[] = ['SUBING_PAPER', 'HTDY_LOCAL_PAPER']
export const journalAccounts: Record<CalendarSource, string> = {
  SUBING_PAPER: '苏冰共享 Paper', HTDY_LOCAL_PAPER: '火天大有 FOUR644', SIMNOW: 'SimNow 原生仿真',
}
export const fillActions: Record<string, string> = {
  OPEN: '开仓', ADD: '加仓', REDUCE: '减仓', STOP: '止损', TAKE_PROFIT: '止盈', CLOSE: '平仓',
  CLOSETODAY: '平今', CLOSEYESTERDAY: '平昨', CLOSE_TODAY: '平今', CLOSE_YESTERDAY: '平昨',
  BUY: '买入', SELL: '卖出', ENTER: '开仓', EXIT: '退出',
}

export function journalFillLink(fillSource: CalendarSource, fillScope: string, day: string, fillId: string) {
  return { name: 'trade-journal', query: { day, tab: 'cases', caseMode: 'fills', fillSource, fillScope, fillId } }
}

export function isJournalDay(day: unknown): day is string {
  if (typeof day !== 'string' || day.startsWith('0000-') || !/^\d{4}-\d{2}-\d{2}$/.test(day)) return false
  const stamp = Date.parse(day)
  return Number.isFinite(stamp) && new Date(stamp).toISOString().startsWith(day)
}

export function isCalendarSource(value: unknown): value is CalendarSource {
  return typeof value === 'string' && Object.hasOwn(journalAccounts, value)
}

export function isJournalIdentity(value: unknown): value is string {
  return typeof value === 'string' && value.length > 0 && value.length <= 256 && value === value.trim()
}

function validNativeId(source: CalendarSource, value: unknown): value is string {
  return isJournalIdentity(value) && (source !== 'HTDY_LOCAL_PAPER' || /^[1-9]\d*$/.test(value))
}

/** A source may be omitted for the day browser only. Never repair a broken deep link with today's defaults. */
export function journalFillTarget(query: Record<string, unknown>, day: string) {
  const { fillSource, fillScope, fillId } = query
  const source = fillSource === undefined ? 'SUBING_PAPER' : fillSource
  if (!isCalendarSource(source) || (fillScope !== undefined && !isJournalIdentity(fillScope))) return null
  if (query.day !== undefined && (!isJournalDay(query.day) || query.day !== day)) return null
  if (fillId !== undefined && (fillSource === undefined || !fillScope || !query.day || !validNativeId(source, fillId))) return null
  return { source, scope: fillScope ?? '', nativeId: fillId }
}

export function isJournalFill(fill: JournalFill, source: CalendarSource, day?: string, product?: string) {
  return isJournalDay(fill.trading_day) && (!day || day === fill.trading_day)
    && validNativeId(source, fill.native_id) && /^(?:[A-Z]{1,3})[0-9]{1,2}(0[1-9]|1[0-2])$/.test(fill.contract)
    && (!product || product === fill.contract.replace(/\d+$/, ''))
    && (fill.direction === 'LONG' || fill.direction === 'SHORT') && isJournalIdentity(fill.action)
    && (fill.case_id === null || isJournalIdentity(fill.case_id))
    && Number.isFinite(Date.parse(fill.occurred_at)) && /(?:Z|[+-]\d{2}:\d{2})$/.test(fill.occurred_at)
}

// Date.parse truncates the sub-millisecond precision present in the source timestamps.
function fraction(at: string) {
  return Number(at.match(/\.(\d{1,9})/)?.[1]?.padEnd(9, '0') ?? 0)
}

// Same-time fills retain the server order within each account. Account order is independent of request latency.
export function mergePendingFills(pages: Partial<Record<PendingSource, PendingFills>>) {
  const rows = paperSources.flatMap(source => {
    const page = pages[source]
    if (!page?.scope || source !== page.source || page.status !== 'AVAILABLE') return []
    const scope = page.scope
    return page.items.map(fill => ({ source, scope, fill }))
  })
  return rows.sort((a, b) => Date.parse(b.fill.occurred_at) - Date.parse(a.fill.occurred_at)
    || fraction(b.fill.occurred_at) - fraction(a.fill.occurred_at))
}
