import assert from 'node:assert/strict'
import test from 'node:test'
import { matchingNewowFillRuns, newowFillMarkers, newowFillWindows } from '../src/utils/newowBacktestFills.ts'
import type { BarData } from '../src/types/market.ts'

const run = matchingNewowFillRuns('jm', '30m')[0]!
const bar = (time: string, trading_day = '2026-11-30', physicalContract = 'JM2701'): BarData => ({
  marketSource: 'canonical', confirmed: true, time, trading_day, physicalContract,
  open: 1511, high: 1516, low: 1509, close: 1515, volume: 100,
})

test('only registered product, strategy and period combinations are eligible', () => {
  const both = { '15m': ['trend', 'oscillation'], '30m': ['trend', 'oscillation'], '60m': ['trend', 'oscillation'] }
  const completeProducts = [
    'ag', 'al', 'ao', 'ap', 'au', 'bu', 'c', 'cf', 'cj', 'cu', 'ec', 'fg', 'fu', 'hc', 'i',
    'j', 'jm', 'l', 'lc', 'lh', 'm', 'ma', 'ni', 'oi', 'p', 'pb', 'pf', 'pg', 'pk', 'pl', 'pp',
    'pr', 'ps', 'px', 'rb', 'rm', 'ru', 'sa', 'sc', 'sf', 'sh', 'sm', 'sn', 'sr', 'ss',
    'ta', 'ur', 'v', 'y', 'zn',
  ]
  const expected: Record<string, Record<string, string[]>> = {
    ...Object.fromEntries(completeProducts.map(product => [product, both])),
    si: both,
  }
  const periods = ['15m', '30m', '60m']
  const listingDates: Record<string, string> = {
    ao: '2023-06-19', ec: '2023-08-18', lc: '2023-07-21', pl: '2025-07-22',
    pr: '2024-08-30', ps: '2024-12-26', px: '2023-09-15', sh: '2023-09-15',
  }
  const runs = Object.entries(expected).flatMap(([product, admitted]) => periods.flatMap(period => {
    const matches = matchingNewowFillRuns(product, period)
    assert.deepEqual(matches.map(run => run.strategy), admitted[period], product + '/' + period)
    for (const run of matches) {
      assert.equal(run.product, product)
      assert.equal(run.frequency, period)
      if (product === 'si' && run.strategy === 'trend') {
        const starts: Record<string, string> = { '15m': '2023-01-04', '30m': '2023-01-13', '60m': '2023-02-02' }
        assert.equal(run.since, starts[period])
      } else if (listingDates[product]) assert.ok(run.since > listingDates[product]!, product + '/' + period)
      else assert.equal(run.since, '2023-01-01')
      assert.equal(run.through, '2026-12-02')
      assert.match(run.runId, /^[0-9a-f]{32}$/)
      assert.match(run.resultDigest, /^[0-9a-f]{64}$/)
      assert.ok(run.contracts.length > 0)
      assert.ok(run.contracts.every(contract => new RegExp('^' + product.toUpperCase() + '[0-9]{3,4}$').test(contract)))
    }
    return matches
  }))
  assert.equal(runs.length, 306)
  assert.equal(new Set(runs.map(run => run.runId)).size, runs.length)
  for (const product of Object.keys(expected)) {
    for (const period of ['1m', '5m', '1d', '1w']) {
      assert.deepEqual(matchingNewowFillRuns(product, period), [])
    }
  }
  for (const product of ['a', 'b', 'bz', 'eb', 'eg', 'ic', 'im', 'jd', 'unknown']) {
    for (const period of periods) assert.deepEqual(matchingNewowFillRuns(product, period), [])
  }
})

test('request windows are bounded, stable while panning and absent outside recorded coverage', () => {
  const bars = [
    bar('2026-07-06T03:00:00Z', '2026-07-06', 'JM2609'),
    bar('2026-08-18T03:00:00Z', '2026-08-18', 'JM2609'),
    bar('2026-08-19T03:00:00Z', '2026-08-19'),
    bar('2026-11-27T15:00:00Z'),
    bar('2026-11-30T01:30:00Z'),
    bar('2026-12-03T03:00:00Z', '2026-12-03'),
  ]
  const full = newowFillWindows(run, bars, { from: bars[0]!.time, through: bars[4]!.time })
  assert.deepEqual([...new Set(full.map(item => item.contract))], ['JM2609', 'JM2701'])
  assert.ok(full.every(item => Date.parse(item.through) - Date.parse(item.after) <= 31 * 86_400_000))
  const local = newowFillWindows(run, bars, { from: bars[3]!.time, through: bars[4]!.time })
  assert.ok(local.length && local.every(item => item.contract === 'JM2701'))
  assert.deepEqual(local, newowFillWindows(run, bars, { from: '2026-11-27T14:58:00Z', through: bars[4]!.time }))
  assert.deepEqual(newowFillWindows(run, bars, { from: bars[5]!.time, through: bars[5]!.time }), [])
})

test('a 45-day visible span splits into reusable non-overlapping API windows', () => {
  const bars = Array.from({ length: 46 }, (_, index) => {
    const time = new Date(Date.UTC(2026, 8, 1 + index, 3)).toISOString()
    return bar(time, time.slice(0, 10))
  })
  const windows = newowFillWindows(run, bars, { from: bars[0]!.time, through: bars.at(-1)!.time })
  assert.equal(windows.length, 4)
  for (let index = 1; index < windows.length; index++) {
    assert.equal(windows[index - 1]!.through, windows[index]!.after)
  }
})

test('executes no nearest-bar or cross-contract placement and deduplicates native fill IDs', () => {
  const anchor = bar('2026-11-27T15:00:00Z')
  const fill = {
    native_trade_id: 'real-id', contract: 'JM2701', trading_day: '2026-11-30',
    chart_bar_end: '2026-11-27T23:00:00+08:00', native_fill_at: '2026-11-27T22:32:00+08:00',
    modeled_fill_at: '2026-11-27T22:31:00+08:00',
    side: 'SELL', position_effect: 'CLOSE', price: '1515', quantity: 1,
  }
  const markers = newowFillMarkers(run, [anchor], [fill, fill])
  assert.equal(markers.length, 1)
  assert.equal(markers[0]!.time, anchor.time)
  assert.equal(markers[0]!.label, '回测平仓')
  assert.match(markers[0]!.tooltip!, /22:32.*1515.*1 手/)
  for (const rejected of [
    bar(anchor.time, '2026-11-27'), bar(anchor.time, '2026-11-30', 'JM2609'),
    bar('2026-11-27T15:01:00Z'), { ...anchor, confirmed: false },
  ]) assert.deepEqual(newowFillMarkers(run, [rejected], [fill]), [])
})
