import type { RuntimeHealthResponse, RuntimeMarketCoverage } from '../api/runtime.ts'
import type { SimulationWorkspace } from '../api/simulationCenter.ts'
import type { StrategyProjection } from '../api/strategyCenter.ts'

export const instant = (at?: string | null) => at ? Date.parse(at) : NaN

type SimAccount = SimulationWorkspace['accounts'][number]

export function delayedMarketHold(account: SimAccount) {
  const failure = account.last_readback_failure
  return account.status === 'MANUAL_REQUIRED' && failure?.reason === 'SIMNOW_SHARED_DELAYED_AFTER_ACTIVATION'
    && !failure.recovered_at && instant(failure.failed_at) >= instant(account.observed_at)
}

/** Only collapse the strategy warning when both independent reads identify the same hold. */
export function sharedHtdyHold(fact?: StrategyProjection, simulation?: SimulationWorkspace) {
  if (fact?.status !== 'UNVERIFIED' || fact.diagnostic || fact.domain_status || fact.accounts?.length !== 1
    || simulation?.source !== 'SIMNOW_CTP' || simulation.status !== 'AVAILABLE') return
  const bound = fact.accounts[0]
  const account = simulation.accounts.find(row => row.alias === bound?.alias)
  if (!account?.alias || !bound || !delayedMarketHold(account) || !delayedMarketHold(bound)
    || !account.pilot?.strategies?.includes('htdy_60m') || !bound.pilot?.strategies?.includes('htdy_60m')
    || account.pilot.status !== 'MANUAL_REQUIRED' || bound.pilot.status !== account.pilot.status
    || !account.pilot.contract || bound.pilot.contract !== account.pilot.contract
    || !Number.isFinite(instant(bound.status_at)) || bound.status_at !== account.status_at
    || bound.observed_at !== account.observed_at) return
  const a = account.last_readback_failure
  const b = bound.last_readback_failure
  if (a && b && Number.isInteger(a.generation) && a.generation === b.generation
    && a.failed_at === b.failed_at && a.unresolved_order === false && b.unresolved_order === false) return account
}

// Weekly audit findings remain visible in logs and exceptions.
export const listedService = (id: string) => id !== 'weekly_audit'

export function serviceProgress(health?: RuntimeHealthResponse) {
  const states = Object.entries(health?.runtime_identity?.services ?? {})
    .filter(([id]) => listedService(id)).map(([, service]) => service.process_state)
  const known = states.filter(state => state === 'running' || state === 'idle' || state === 'unloaded')
  return { running: known.filter(state => state === 'running').length, known: known.length, unknown: states.length - known.length }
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
