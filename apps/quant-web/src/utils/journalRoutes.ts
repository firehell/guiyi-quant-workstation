import type { CalendarSource } from '../api/tradeJournal.ts'

export function journalFillLink(fillSource: CalendarSource, fillScope: string, day: string, fillId: string) {
  return { name: 'trade-journal', query: { day, tab: 'cases', caseMode: 'fills', fillSource, fillScope, fillId } }
}

export function isJournalDay(day: unknown): day is string {
  if (typeof day !== 'string' || !/^\d{4}-\d{2}-\d{2}$/.test(day)) return false
  const stamp = Date.parse(day)
  return Number.isFinite(stamp) && new Date(stamp).toISOString().startsWith(day)
}
