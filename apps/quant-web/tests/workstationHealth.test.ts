import { deepEqual } from 'node:assert/strict'
import { test } from 'node:test'
import type { RuntimeHealthResponse } from '../src/api/runtime.ts'
import { marketGapGroups } from '../src/utils/workstationHealth.ts'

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
