import { equal, deepEqual } from 'node:assert/strict'
import { test } from 'node:test'
import type { RuntimeHealthResponse } from '../src/api/runtime.ts'
import { formalOperationsUrl } from '../src/utils/formalOperations.ts'
import { componentRows, marketGapGroups } from '../src/utils/workstationHealth.ts'

test('only develop operations routes go to the fixed formal origin', () => {
  equal(formalOperationsUrl('develop', 'operations'), 'http://localhost:5173/workstation')
  equal(formalOperationsUrl('develop', 'system', '#quality'), 'http://localhost:5173/system#quality')
  equal(formalOperationsUrl('develop', 'system', '#//example.test'), 'http://localhost:5173/system')
  equal(formalOperationsUrl('develop', 'strategies'), undefined)
  equal(formalOperationsUrl('production', 'operations'), undefined)
  equal(formalOperationsUrl('candidate-preview', 'system'), undefined)
})

test('only the explicit night repair preview stays in the local read-only API', () => {
  equal(formalOperationsUrl('develop', 'system', '#quality', { night_repair: '1' }), undefined)
  equal(formalOperationsUrl('develop', 'system', '#quality', { night_repair: '0' }), 'http://localhost:5173/system#quality')
  equal(formalOperationsUrl('develop', 'system', '#runtime', { night_repair: '1' }), 'http://localhost:5173/system#runtime')
})

test('market gaps retain their coordinates and retired alert records stay out of operations', () => {
  const first = '2026-11-27T13:01:00Z'
  const second = '2026-11-30T01:01:00Z'
  const snapshot = { components: {
    live_market: { coverage: {
      jm: { state: 'lagging', first_missing_bar_end: first },
      rb: { state: 'lagging', first_missing_bar_end: first },
      ec: { state: 'lagging', first_missing_bar_end: second },
    } },
    alert: { coverage: {
      'subing:jm:5m': { state: 'evaluation_failed', frequency: '5m', input_error_code: 'MARKET_READ_WINDOW_INCOMPLETE' },
      'subing:rb:5m': { state: 'evaluation_failed', frequency: '5m', input_error_code: 'MARKET_READ_WINDOW_INCOMPLETE' },
      'subing:ec:1w': { state: 'warming_up', frequency: '1w' },
    } },
  } } as unknown as RuntimeHealthResponse
  deepEqual(marketGapGroups(snapshot), [[first, 2], [second, 1]])
  equal(componentRows(snapshot).some(row => String(row.key) === 'alert'), false)
})

test('quality jump preserves only the source coordinates on the fixed formal origin', () => {
  const url = new URL(formalOperationsUrl('develop', 'system', '#quality', {
    contract: 'RB2701', frequency: '5m', endpoint: '2026-12-01T10:00:00+08:00', redirect: 'https://example.test',
  })!)
  equal(url.origin, 'http://localhost:5173')
  equal(url.searchParams.get('contract'), 'RB2701')
  equal(url.searchParams.get('frequency'), '5m')
  equal(url.searchParams.get('endpoint'), '2026-12-01T10:00:00+08:00')
  equal(url.searchParams.has('redirect'), false)
})
