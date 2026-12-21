import type { RuntimeHealthResponse, RuntimeMarketCoverage } from '../api/runtime.ts'

export const instant = (at?: string | null) => at ? Date.parse(at) : NaN

// Weekly audit findings remain visible in logs and exceptions.
export const listedService = (id: string) => id !== 'weekly_audit'

export const isAppService = (id: string) => id === 'api' || id === 'web'
export const tableService = (id: string) => listedService(id) && !isAppService(id)

export function serviceProgress(health?: RuntimeHealthResponse) {
  const states = Object.entries(health?.runtime_identity?.services ?? {})
    .filter(([id]) => tableService(id)).map(([, service]) => service.process_state)
  const known = states.filter(state => state === 'running' || state === 'idle' || state === 'unloaded')
  return {
    running: known.filter(state => state === 'running').length,
    idle: known.filter(state => state === 'idle').length, unloaded: known.filter(state => state === 'unloaded').length,
    total: states.length, unknown: states.length - known.length,
  }
}

export function coverageProgress(health?: RuntimeHealthResponse) {
  const live = health?.components.live_market
  const entries = Object.entries(live?.coverage ?? {})
  const due = entries.filter(([, row]) => row.state !== 'not_due' && Number.isFinite(instant(row.expected_bar_end)))
  return {
    due: due.length,
    complete: due.filter(([, row]) => row.state === 'ok' && !row.first_missing_bar_end
      && instant(row.last_observed_bar_end) >= instant(row.expected_bar_end)).length,
    unknown: Math.max(live?.operational_count ?? 0, entries.length) - due.length
      - entries.filter(([, row]) => row.state === 'not_due').length,
    notDue: entries.length > 0 && entries.every(([, row]) => row.state === 'not_due')
      && entries.length >= (live?.operational_count ?? 0),
  }
}

const minute = 60_000

/** Classify only minutes proved by the source's first gap, last observation and session windows. */
export function completedMinuteStrip(row: RuntimeMarketCoverage) {
  const due = instant(row.expected_bar_end)
  const last = instant(row.last_observed_bar_end)
  const gap = instant(row.first_missing_bar_end)
  if (!['ok', 'pending', 'lagging'].includes(row.state) || !Number.isFinite(due)
    || !Number.isFinite(last) || !row.sessions?.length) return []
  const windows = row.sessions.map(window => ({ start: instant(window.start), end: instant(window.end) }))
  if (!windows.some(({ start, end }) => start < due && due <= end && (due - start) % minute === 0)) return []
  const gapProven = Number.isFinite(gap) && windows.some(({ start, end }) => start < gap && gap <= end
    && (gap - start) % minute === 0)
  if ((row.first_missing_bar_end && !gapProven) || (gapProven && gap > due)
    || (row.state === 'ok' && (row.first_missing_bar_end || last < due))
    || (row.state !== 'ok' && !gapProven)) return []
  const ends = new Set<number>()
  for (const { start, end } of windows) {
    if (!Number.isFinite(start) || !Number.isFinite(end) || end <= start) continue
    const through = start + Math.floor((Math.min(end, due) - start) / minute) * minute
    for (let at = through, count = 0; at > start && count < 12; at -= minute, count++) ends.add(at)
  }
  return [...ends].sort((a, b) => a - b).slice(-12).map(at => ({
    at: new Date(at).toISOString(),
    state: at === gap || at > last && gapProven ? 'missing'
      : at === last || at < last && (row.state === 'ok' || gapProven && at < gap) ? 'arrived' : 'unknown',
  }))
}
