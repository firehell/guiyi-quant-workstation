import assert from 'node:assert/strict'
import test from 'node:test'

import { cautionPriceRow, chartCautionMarks, chartCautionVisible, productChartCautions } from '../src/utils/newowChartCaution.ts'
import type { NewowChartValue } from '../src/types/newowProduct.ts'

function samples(prices: number[]) {
  return prices.map((close, index) => {
    const time = new Date(Date.UTC(2026, 6, 1 + index, 7)).toISOString()
    return {
      bar_end: time, trading_day: time.slice(0, 10), close: String(close),
      physical_contract: 'CU2609', calculation_segment_id: 'calculation-A', segment_id: 'segment-A',
      observation_eligible: true, completed: true,
    }
  })
}
const selected = (prices: number[]) => {
  const rows = samples(prices).map(cautionPriceRow)
  return chartCautionMarks(rows, '60m').map(mark => rows.findIndex(row => row.time === mark.bar_end))
}

test('v3.5.11 public calcZhaoyaoMirror golden includes only dingA rising edges', () => {
  // strategy-detail.html SHA256 624f8216ebafd26f911665bef6473ec188326c87c9b0b772783b7d3cf408d836.
  // The original returned confirmed peaks [0,9,19,30,44], plus a repainting candidate at 62.
  const prices = Array<number>(64).fill(94)
  Object.assign(prices, { 0: 100, 9: 103, 19: 104, 30: 110, 31: 103, 44: 113, 45: 108, 62: 111, 63: 108 })
  assert.deepEqual(selected(prices), [0, 30, 44, 62])
  prices[63] = 114
  assert.deepEqual(selected(prices), [0, 30, 44], 'higher final close repaints the candidate and last dingA is zero')
  assert.deepEqual(selected([100, ...Array(18).fill(94)]), [])
  assert.deepEqual(selected([100, ...Array(19).fill(95)]), [0])
})

test('daily original states suppress solid geometry only within their own precedence', () => {
  const rows = samples(Array(32).fill(100)).map(cautionPriceRow)
  const marks = (n: number, frequency: string, state: string) =>
    chartCautionMarks(rows.slice(0, n), frequency, new Map([[rows[0]!.day, state]])).length
  for (const state of ['预警', '观察中', '已失效']) {
    assert.equal(marks(31, '1d', state), 0)
    for (const frequency of ['1w', '60m']) assert.equal(marks(31, frequency, state), 1)
  }
  assert.equal(marks(32, '1d', '已失效'), 1)
  assert.equal(marks(31, '1d', '已确认'), 1)
  for (const state of ['已确认', '已推送', undefined]) assert.equal(chartCautionVisible(0, '1d', 0, state), false)
})

test('unmatched frames, calculation boundaries, and unconfirmed rows split the price run', () => {
  const bars = samples(Array(38).fill(100))
  const frames = bars.map(bar => ({ bar_end: bar.bar_end }))
  const marks = (changed: typeof bars, timeline = frames) => productChartCautions({
    bars: changed, frames: timeline,
  } as unknown as NewowChartValue, '1d').map(mark => mark.bar_end)
  assert.deepEqual(marks(bars), [bars[0]!.bar_end])
  const split = (key: 'physical_contract' | 'calculation_segment_id') => bars.map((bar, i) => i < 19 ? bar : { ...bar, [key]: 'changed' })
  assert.deepEqual(marks(split('physical_contract')), [])
  assert.deepEqual(marks(split('calculation_segment_id')), [])
  for (const override of [{ completed: false }, { observation_eligible: false }, { calculation_segment_id: '' }, { close: 'NaN' }]) {
    assert.deepEqual(marks(bars.map((bar, i) => i === 19 ? { ...bar, ...override } : bar)), [])
  }
  assert.deepEqual(marks(bars.filter((_, i) => i !== 19)), [])
  assert.deepEqual(marks(bars, frames.filter((_, i) => i !== 19)), [])
  assert.deepEqual(marks(bars, []), [])
})

test('assembled mirror painter marks the same bars as the main chart for daily and hourly axes', async () => {
  const { paintNewowAuxiliaryPrimitive } = await import('../src/components/market/detail/newow/newowAuxiliaryLayer.ts')
  const { buildNewowProductChartModel, chartMarkerTime } = await import('../src/components/market/detail/newow/newowProductChartPrimitives.ts')
  const { NewowZhaoyaoMirrorPrimitive } = await import('../src/components/market/detail/newow/newowZhaoyaoMirrorPrimitive.ts')
  const bars = samples([106, ...Array(16).fill(99), 110, 104, 103]).map(bar => ({
    ...bar, open: bar.close, high: bar.close, low: bar.close, source_identity: 'fixture', volume: 1,
  }))
  const frames = bars.map(bar => ({ bar_end: bar.bar_end, status: { status: 'ready' }, main_values: {}, action_ids: [], hint_ids: [] }))
  for (const frequency of ['1d', '60m'] as const) {
    const model = buildNewowProductChartModel({ meta: { identity: { frequency, product: 'cu', strategy: 'trend' } },
      value: { bars, frames, actions: [], hints: [] } } as never)
    const points = bars.map((bar, index) => ({ index, time: chartMarkerTime(bar.bar_end, frequency, bar.trading_day), value: 1 }))
    const series = [{ key: 'entry', points }, { key: 'caution', points: points.map(point => ({ ...point, value: 50 })) }]
    const mirror = new NewowZhaoyaoMirrorPrimitive()
    const markedTimes: unknown[] = []
    mirror.setData = rows => { markedTimes.push(...rows.filter(row => row.caution === 50).map(row => row.time)) }
    const cutoff = paintNewowAuxiliaryPrimitive(mirror, { component: 'zhaoyao_mirror', series } as never, null, model, 12)
    assert.equal(cutoff, bars.at(-1)!.bar_end)
    assert.deepEqual(model.chartCautions!.map(mark => mark.bar_end), [bars[0]!.bar_end, bars[17]!.bar_end])
    assert.deepEqual(markedTimes, model.chartCautions!.map(mark => chartMarkerTime(mark.bar_end, frequency, mark.trading_day)))
  }
})
