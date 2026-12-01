import { equal, deepEqual } from 'node:assert/strict'
import { test } from 'node:test'
import type { RuntimeHealthResponse } from '../src/api/runtime.ts'
import { formalOperationsUrl } from '../src/utils/formalOperations.ts'
import { alertFailureGroups, marketGapGroups } from '../src/utils/workstationHealth.ts'

test('only develop operations routes go to the fixed formal origin', () => {
  equal(formalOperationsUrl('develop', 'operations'), 'http://localhost:5173/workstation')
  equal(formalOperationsUrl('develop', 'system', '#quality'), 'http://localhost:5173/system#quality')
  equal(formalOperationsUrl('develop', 'system', '#//example.test'), 'http://localhost:5173/system')
  equal(formalOperationsUrl('develop', 'strategies'), undefined)
  equal(formalOperationsUrl('production', 'operations'), undefined)
  equal(formalOperationsUrl('candidate-preview', 'system'), undefined)
})

test('market gaps and alert failures retain their separate evidence', () => {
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
  deepEqual(alertFailureGroups(snapshot), [{ rule: 'subing', period: '5m', code: 'MARKET_READ_WINDOW_INCOMPLETE', count: 2 }])
})
