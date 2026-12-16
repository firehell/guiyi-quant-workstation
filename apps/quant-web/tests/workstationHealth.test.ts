import { deepEqual } from 'node:assert/strict'
import { test } from 'node:test'
import type { RuntimeHealthResponse } from '../src/api/runtime.ts'
import { indicatorArchiveLabel, marketGapGroups } from '../src/utils/workstationHealth.ts'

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

test('archive progress distinguishes receipt wait, generation and completed readback', () => {
  deepEqual(indicatorArchiveLabel({ status: 'pending', indicator_archive_stage: 'waiting_archive' }), '等待归档凭证')
  deepEqual(indicatorArchiveLabel({ status: 'pending', indicator_archive_stage: 'calculating' }), '正在生成副图')
  deepEqual(indicatorArchiveLabel({ status: 'ok', indicator_archive_stage: 'current' }), '归档已更新')
  deepEqual(indicatorArchiveLabel({ status: 'degraded', indicator_archive_stage: 'partial' }), '部分归档不可用')
  deepEqual(indicatorArchiveLabel(), '暂无读回')
})
