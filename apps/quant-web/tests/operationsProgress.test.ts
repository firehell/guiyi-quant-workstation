import assert from 'node:assert/strict'
import test from 'node:test'
import type { RuntimeHealthResponse, RuntimeMarketCoverage } from '../src/api/runtime.ts'
import { completedMinuteStrip, coverageProgress, serviceProgress } from '../src/utils/operationsProgress.ts'

const at = (minute: number) => `2026-12-02T14:${String(minute).padStart(2, '0')}:00+08:00`
const row: RuntimeMarketCoverage = {
  state: 'lagging', expected_bar_end: at(31), last_observed_bar_end: at(29),
  first_missing_bar_end: at(26), sessions: [{ start: at(0), end: at(59) }],
}
test('first gap and last observation prove specific minutes, leaving intervening gaps unknown', () => {
  const strip = completedMinuteStrip(row)
  assert.equal(strip.length, 12)
  assert.deepEqual(strip.map(cell => cell.state), [
    'arrived', 'arrived', 'arrived', 'arrived', 'arrived', 'arrived',
    'missing', 'unknown', 'unknown', 'arrived', 'missing', 'missing',
  ])
  assert.deepEqual(completedMinuteStrip({ ...row, sessions: [] }), [])
  assert.deepEqual(completedMinuteStrip({ ...row, first_missing_bar_end: '2026-12-01T14:26:00+08:00' }), [])
})

test('online services do not mask delayed business, and closed products are outside the denominator', () => {
  const health = {
    runtime_identity: { services: { live_market: { process_state: 'running' }, after_market: { process_state: 'idle' }, weekly_audit: { process_state: 'idle' }, unknown: {} } },
    components: { live_market: { operational_count: 4, coverage: {
      JM: row, CU: { state: 'ok', expected_bar_end: at(31), last_observed_bar_end: at(31) },
      RB: { state: 'not_due', expected_bar_end: at(29) }, AU: { state: 'unverified' },
    } } },
  } as unknown as RuntimeHealthResponse
  assert.deepEqual(serviceProgress(health), { running: 1, idle: 1, unloaded: 0, total: 3, unknown: 1 })
  assert.deepEqual(coverageProgress(health), { due: 2, complete: 1, unknown: 1, notDue: false })
  health.components.live_market.coverage = Object.fromEntries(['JM', 'CU', 'RB', 'AU'].map(key => [key, { state: 'not_due' }]))
  assert.deepEqual(coverageProgress(health), { due: 0, complete: 0, unknown: 0, notDue: true })
})

test('overview counts the four system table services and separates scheduled jobs', () => {
  const running = { process_state: 'running' }
  const idle = { process_state: 'idle' }
  const services = { api: running, web: running, weekly_audit: idle, after_market: idle,
    late_provider_recovery: idle, live_market: running, 'market-feed': running }
  const health = { runtime_identity: { services } } as unknown as RuntimeHealthResponse
  assert.deepEqual(serviceProgress(health), { running: 2, idle: 2, unloaded: 0, total: 4, unknown: 0 })
  services.live_market = { process_state: 'unloaded' }
  assert.deepEqual(serviceProgress(health), { running: 1, idle: 2, unloaded: 1, total: 4, unknown: 0 })
})
