import { deepEqual } from 'node:assert/strict'
import { test } from 'node:test'
import type { RuntimeHealthResponse } from '../src/api/runtime.ts'
import { componentRows, marketGapGroups, systemIndicator } from '../src/utils/workstationHealth.ts'

test('market gaps group products by the first missing completed minute', () => {
  const first = '2026-11-27T13:01:00Z'
  const second = '2026-11-30T01:01:00Z'
  const snapshot = { components: {
    live_market: { coverage: {
      jm: { state: 'lagging', first_missing_bar_end: first },
      rb: { state: 'lagging', first_missing_bar_end: first },
      ec: { state: 'lagging', first_missing_bar_end: second },
    } },
  } } as unknown as RuntimeHealthResponse
  deepEqual(marketGapGroups(snapshot), [[first, 2], [second, 1]])
})

test('health only lists active services when presented with a retired archive diagnosis', () => {
  const snapshot = { components: {
    db: { status: 'ok' }, redis: { status: 'ok' }, live_market: { status: 'ok' }, after_market: { status: 'ok' },
    indicator_archive: { status: 'degraded' }, reference_worker: { status: 'degraded' },
  } } as unknown as RuntimeHealthResponse
  deepEqual(componentRows(snapshot).map(row => row.key), ['db', 'redis', 'live_market', 'after_market'])
})

import { coverageLabel, displayCoverage, liveCoverageBreakdown, orderPreparation, preparationStatus } from '../src/utils/workstationHealth.ts'
import type { RuntimeLiveMarketHealth, PreparationRow } from '../src/api/runtime.ts'

test('only confirmed closed instruments without a missing minute leave the attention count', () => {
  const live = {
    configured_enabled: true, status: 'ok', operational_count: 2, coverage_state: 'unverified',
    phase_by_product: { zn: 'TRADING', ic: 'CLOSED' },
    coverage: { zn: { state: 'ok' }, ic: { state: 'unverified' } },
  } as unknown as RuntimeLiveMarketHealth
  deepEqual(coverageLabel(live), 'ok')
  deepEqual(displayCoverage(live).ic.state, 'closed')
  deepEqual(live.coverage!.ic.state, 'unverified')
  deepEqual(liveCoverageBreakdown(displayCoverage(live)), { gap: 0, unverified: 0 })
  deepEqual(coverageLabel({ ...live, error_type: 'live_heartbeat_stale' }), 'unverified')
  deepEqual(coverageLabel({ ...live, phase_by_product: undefined }), 'unverified')
  live.coverage!.ic.first_missing_bar_end = '2026-12-17T07:00:00Z'
  deepEqual(liveCoverageBreakdown(displayCoverage(live)), { gap: 1, unverified: 0 })
})

test('preparation orders exceptions and rolls first and never treats an absent frequency as ready', () => {
  const row = (product: string, previous: string, status: string): PreparationRow => ({
    product, previous, contract: product.toUpperCase() + '2703', trading_day: '2026-12-18', through: '2026-12-17',
    units: Object.fromEntries(['1m', '5m', '15m', '30m', '60m', '1d', '1w'].map(f => [f, { status }])),
  })
  const stable = row('a', 'A2703', 'READY')
  const changed = row('ic', 'IC2612', 'READY')
  const failed = row('zn', 'ZN2701', 'READBACK_REQUIRED')
  const pending = row('fu', 'FU2701', 'WAITING_DEPENDENCY')
  deepEqual(orderPreparation([stable, changed, failed, pending]).map(r => r.product), ['zn', 'fu', 'ic', 'a'])
  delete stable.units['1m']
  deepEqual(preparationStatus(stable), 'pending')
})

test('shared status distinguishes stale reads, coverage gaps and unrelated task failures', () => {
  const now = Date.parse('2026-12-22T01:23:00Z')
  const health = { generated_at: new Date(now).toISOString(), status: 'ok', components: {
    live_market: { status: 'ok', coverage: { JM: { state: 'ok' } } },
    db: { status: 'ok' }, redis: { status: 'ok' }, after_market: { status: 'ok' },
  } } as unknown as RuntimeHealthResponse
  deepEqual(systemIndicator(health, now), '运行状态')
  deepEqual(systemIndicator(health, now + 180000), '状态待核验')
  deepEqual(systemIndicator(undefined, now), '状态待核验')
  health.components.after_market.status = 'missed'
  deepEqual(systemIndicator(health, now), '运行待查')
  health.components.live_market.coverage = { JM: { state: 'stale' } }
  deepEqual(systemIndicator(health, now), '行情待查')
  health.components.live_market.coverage = { JM: { state: 'lagging', first_missing_bar_end: '2026-12-22T01:22:00Z' } }
  deepEqual(systemIndicator(health, now), '行情缺口 1')
})
