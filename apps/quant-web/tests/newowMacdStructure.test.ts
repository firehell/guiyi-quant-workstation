import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'
import { newowMacdStructure, type NewowMacdStructureMark } from '../src/utils/newowMacdStructure.ts'

// The fixture records indices from the original v3.5.11 calcMainRiseBand,
// reading bottomSignals, topSignals and the □/○ entries of taTextSignals.
type Kind = NewowMacdStructureMark['kind']
const { vectors } = JSON.parse(readFileSync(new URL('./fixtures/newowMacdStructure.v3511.json', import.meta.url), 'utf8')) as {
  vectors: Record<string, Record<Kind, number[]>>
}
function walk(n: number, seed: number) {
  let state = seed
  let price = 1000
  return Array.from({ length: n }, (_, i) => {
    state = (Math.imul(state, 1664525) + 1013904223) >>> 0
    if (i % 39 >= 6) price += state % 25 - 12
    return Math.max(1, price)
  })
}

function check(vector: string, prices: (number | null | undefined)[]) {
  // Exercise raw missing close values that the source normalizes to null.
  const bars = prices.map(price => ({ open: 1000, high: 1005, low: 995, close: price as number }))
  const expected = Object.entries(vectors[vector]).flatMap(([kind, indexes]) => indexes.map(index => ({ index, kind })))
    .sort((a, b) => a.index - b.index)
  assert.deepEqual(newowMacdStructure(bars), expected)
}

test('direct and skipped-peak divergence, continuous runs and both structure edges match original indices', () => {
  check('walk', walk(480, 130))
  check('troughs', walk(359, 7).map((p, i) => i < 40 ? 900 : p))
})

test('invalid inner closes hold the EMA and invalidate the affected price extrema', () => {
  const prices: (number | null | undefined)[] = walk(482, 206)
  prices[83] = null
  prices[123] = 0
  prices[141] = NaN
  prices[211] = undefined
  prices[302] = -1
  check('missing', prices)
})

test('no crossover or missing initial EMA seed leaves previous extrema unknown', () => {
  check('noCross', Array(110).fill(160))
  check('missingSeed', [null, ...walk(359, 7)])
})

test('the first 35-bar calculation can reveal a historical mark on bar index 11', () => {
  check('short', walk(34, 15))
  check('warmup', walk(35, 15))
  assert.deepEqual(vectors.warmup['bottom-dull'], [11])
})

test('top disappearance K22 at 71 suppresses otherwise eligible top dullness at 72', () => {
  check('topGate', walk(200, 18))
  assert.deepEqual(vectors.topGate['top-structure'], [14, 75, 133])
  assert.deepEqual(vectors.topGate['top-dull'], [70, 100, 101, 128, 129, 130, 131, 132, 176])
})
