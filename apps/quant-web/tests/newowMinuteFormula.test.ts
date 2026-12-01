import assert from 'node:assert/strict'
import { createHash } from 'node:crypto'
import { readFileSync } from 'node:fs'
import test from 'node:test'
import { calculateMinute } from '../src/utils/newowMinuteFormula.ts'

// Golden values were captured by executing the original v3.5.5 calcTdxMinute[V1]
// and numeric sections of drawMinuteChart, drawMinuteSub and drawMinuteMainForce.
// Each hash covers the unrounded JSON values for all 321 points. The latter two
// panels were captured before canvas coordinates and text collision filtering.
const golden = JSON.parse(readFileSync(new URL('./fixtures/newowMinute.v3.5.5.json', import.meta.url), 'utf8'))
const sample = Array.from({ length: 321 }, (_, i) => ({
  price: 199 + Math.abs(i % 71 - 35) + (i % 9) / 8 + (i < 10 ? 13 : 0) + (i > 285 ? -17 : 0),
  volume: i % 13 === 0 ? 4 : 80 + i % 31,
}))
function checkColumns(data: Record<string, unknown>, hashes: Record<string, string>) {
  for (const [column, expected] of Object.entries(hashes)) {
    const digest = createHash('sha256').update(JSON.stringify(data[column])).digest('hex')
    assert.equal(digest, expected, column)
  }
}
function fromPrices(prices: number[]) {
  return prices.map(price => ({ price, volume: 100 }))
}

test('public main chart and both modes match the original page on the full trading-day vector', () => {
  for (const mode of [1, 2] as const) {
    const result = calculateMinute(sample, 220.5, mode)
    const columns = Object.fromEntries(Object.entries<string>(golden.main).filter(([key]) => mode === 1 || key !== 'var8'))
    checkColumns(result, columns)
    if (mode === 2) assert.deepEqual(result.var8, [])
    assert.deepEqual(result.signals, golden.signals[mode - 1])
  }
})

test('NEWOW1 trend, midpoint and four point conditions match original public function', () => {
  checkColumns(calculateMinute(sample, 220.5, 2).newow1, golden.newow1)
})

test('main force signed arrays, scales and four colored column conditions match original public function', () => {
  checkColumns(calculateMinute(sample, 220.5, 1).mainForce, golden.mainForce)
})

test('mode 1 repaints past prices and signal membership with the final observed range', () => {
  const points = fromPrices([100, 100, 90, 100, 100, 110])
  const before = calculateMinute(points.slice(0, 3), 100, 1)
  assert.deepEqual(before.signals, [{ index: 2, type: 'buy', price: 90.625 }])
  const after = calculateMinute(points, 100, 1)
  assert.deepEqual(after.signals, [
    { index: 2, type: 'buy', price: 91.25 }, { index: 5, type: 'sell', price: 107.5 },
  ])
  const extended = calculateMinute([...points, { price: 70, volume: 100 }], 100, 1)
  assert.deepEqual(extended.signals.map(s => s.index), [5, 6])
})

test('mode 2 edge windows, equal volume threshold, 8-point cooldown and point reference prices', () => {
  const prices = Array<number>(27).fill(100)
  for (const i of [1, 5, 8, 13, 22]) prices[i] = 90
  for (const i of [2, 7, 16, 21]) prices[i] = 110
  const points = fromPrices(prices)
  points[5].volume = 30
  points[16].volume = 0
  const result = calculateMinute(points, 100, 2)
  assert.deepEqual(result.signals, [
    { index: 5, type: 'buy', price: 90 }, { index: 7, type: 'sell', price: 110 },
    { index: 13, type: 'buy', price: 90 }, { index: 21, type: 'sell', price: 110 },
  ])
  points[5].volume = 29
  assert.deepEqual(calculateMinute(points, 100, 2).signals.map(s => s.index), [7, 8, 21])
})

test('mode 2 uses the entire input mean and can revoke an old signal after the session extends', () => {
  const points = fromPrices([100, 90, 110, 100, 100, 90, 100, 100, 100, 100, 100])
  assert.deepEqual(calculateMinute(points, 100, 2).signals, [{ index: 5, type: 'buy', price: 90 }])
  const extension = fromPrices(Array<number>(25).fill(70))
  assert.equal(calculateMinute([...points, ...extension], 100, 2).signals.some(s => s.index === 5), false)
})

test('short series, flat ranges and per-minute volume preserve page seeds and warmups', () => {
  const points = fromPrices(Array<number>(10).fill(50))
  assert.deepEqual(calculateMinute([], 50, 1).signals, [])
  assert.deepEqual(calculateMinute(points.slice(0, 1), 50, 1).newow1.trendLine, [])
  assert.equal(calculateMinute(points.slice(0, 2), 50, 1).var1.length, 2)
  const short = calculateMinute(points.slice(0, 9), 50, 2)
  assert.deepEqual(short.var1, [])
  assert.equal(short.newow1.trendLine.length, 9)
  const result = calculateMinute(points, 50, 2)
  assert.equal(result.var1.length, 10)
  assert.deepEqual(result.mainForce.var51, Array<number>(10).fill(0))
  assert.equal(result.newow1.trendLine[0], 30 - 2 * (10 / 3))
  const volumes = [80, 10, 90, 0, 30, 5]
  const bars = points.slice(0, 6).map((p, i) => ({ ...p, volume: volumes[i] }))
  assert.deepEqual(calculateMinute(bars, 50, 1).volumeMa5, [80, 45, 60, 45, 42, 27])
})
