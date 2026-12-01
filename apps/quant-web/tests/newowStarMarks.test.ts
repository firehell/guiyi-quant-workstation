import assert from 'node:assert/strict'
import test from 'node:test'
import { newowStarMarks } from '../src/utils/newowStarMarks.ts'

const style = {
  D1: { text: '★S逃命', color: '#E53935', below: false },
  D2: { text: '★S逃', color: '#4CAF50', below: false },
  D3: { text: '★S跑', color: '#2979FF', below: false },
  D4: { text: '★B', color: '#E53935', below: true },
  D5: { text: '★B', color: '#4CAF50', below: true },
  D6: { text: '★B', color: '#2979FF', below: true },
}
const wave = (i: number, period: number) => Math.abs(i % period - period / 2)
const bars = Array.from({ length: 360 }, (_, i) => {
  const close = 70 + 4 * wave(i + 29, 96) + 2 * wave(i + 5, 26)
  return { open: close + (i % 3 - 1) / 8, high: close + (i % 5) / 4 + 0.25, low: close - (i % 7) / 5 - 0.25, close }
})

// Captured by running the public v3.5.11 calcMAFrom and the D1–D6 block in
// calcMainRiseBand. Source SHA256 624f8216ebafd26f911665bef6473ec188326c87c9b0b772783b7d3cf408d836.
const original = [
  [10,'D5'], [17,'D5'], [59,'D1'], [69,'D1'], [82,'D4'], [87,'D4'], [101,'D5'],
  [108,'D5'], [115,'D5'], [117,'D6'], [123,'D3'], [164,'D1'], [164,'D2'], [178,'D4'],
  [192,'D5'], [199,'D5'], [206,'D5'], [212,'D5'], [214,'D6'], [223,'D3'], [260,'D1'],
  [271,'D4'], [276,'D4'], [290,'D5'], [297,'D5'], [304,'D5'], [309,'D6'], [318,'D3'], [358,'D1'],
] as const

test('all six public star labels preserve price gates, same-bar order, color and side', () => {
  assert.deepEqual(newowStarMarks(bars), original.map(([index, gate]) => ({ index, ...style[gate] })))
})

test('short lookbacks use the public partial-window averages and do not repaint earlier bars', () => {
  for (const n of [0, 1, 2, 10, 11, 119, 120, 165, 359]) {
    assert.deepEqual(newowStarMarks(bars.slice(0, n)),
      original.filter(([i]) => i < n).map(([index, gate]) => ({ index, ...style[gate] })))
  }
  for (const price of [0, 25]) {
    const flat = Array.from({ length: 150 }, () => ({ open: price, high: price, low: price, close: price }))
    assert.deepEqual(newowStarMarks(flat), [])
  }
})
