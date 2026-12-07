import { deepEqual } from 'node:assert/strict'
import { test } from 'node:test'
import { liveCoverageIssue } from '../src/utils/workstationHealth.ts'

test('live coverage counts proven endpoints separately from unverified rows', () => {
  const end = '2026-12-04T13:01:00Z'
  const cases = [
    { state: 'unverified', expected_bar_end: null },
    { state: 'unverified', expected_bar_end: end },
    { state: 'lagging', first_missing_bar_end: end },
    { state: 'pending', first_missing_bar_end: end },
    { state: 'lagging', first_missing_bar_end: 'invalid' },
    { state: 'not_due' },
    { state: 'ok' },
  ]
  deepEqual(cases.map(liveCoverageIssue), ['unverified', 'unverified', 'gap', 'gap', 'unverified', null, null])
})
