import assert from 'node:assert/strict'
import test from 'node:test'

import {
  marketHomeViewChartQuery,
  marketHomeUnifiedProductChartQuery,
} from '../src/utils/marketHomeRoutes.ts'

test('sends the ordinary unified product entry to Newow', () => {
  assert.deepEqual(marketHomeUnifiedProductChartQuery('ag', '1w'), {
    view: 'newow', symbol: 'ag', strategy: 'trend', series_kind: 'actual_dominant', contract: undefined,
    frequency: '1w', focus_bar_end: undefined,
  })
})


test('explicit Home view choices preserve symbol and fixed view frequency', () => {
  for (const [view, frequency] of [['newow', '1w'], ['htdy', '1d'], ['free', '1d']] as const) {
    assert.deepEqual(marketHomeViewChartQuery(view, 'ag', view === 'newow' ? '1w' : null), {
      view, symbol: 'ag', ...(view === 'newow' ? { strategy: 'trend' } : {}),
      series_kind: 'actual_dominant', contract: undefined, frequency, focus_bar_end: undefined,
    })
  }
})

test('fails closed when Home has not discovered an open Newow frequency', () => {
  assert.throws(() => marketHomeViewChartQuery('newow', 'ag', null), /capability is required/)
})
