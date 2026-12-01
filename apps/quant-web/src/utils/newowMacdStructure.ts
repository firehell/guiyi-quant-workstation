// Public calcMainRiseBand v3.5.11, MACD chart annotations (DF/TY/K3/K33).
type Value = number | null
type Truth = boolean | null
type Kind = 'bottom-dull' | 'top-dull' | 'bottom-structure' | 'top-structure'
interface Bar { open: number; high: number; low: number; close: number }
export interface NewowMacdStructureMark { index: number; kind: Kind }

const less = (a: Value, b: Value): Truth => a === null || b === null ? null : a < b
const greater = (a: Value, b: Value): Truth => less(b, a)
const atLeast = (a: Value, b: Value): Truth => a === null || b === null ? null : a >= b
const and = (...xs: Truth[]): Truth => xs.includes(false) ? false : xs.includes(null) ? null : true
const or = (...xs: Truth[]): Truth => xs.includes(true) ? true : xs.includes(null) ? null : false
const isFalse = (value: Truth): Truth => value === null ? null : !value
const scaled = (value: Value, k: number): Value => value === null ? null : value * k

function ema(values: Value[], period: number, seed: number) {
  const alpha = 2 / (period + 1)
  let previous = seed
  return values.map((v, i) => {
    if (i && v !== null) previous = alpha * v + (1 - alpha) * previous
    return previous
  })
}

function crossAbove(a: number[], b: number[]) {
  return a.map((v, i) => i > 0 && a[i - 1] <= b[i - 1] && v > b[i])
}

function latestEvent(events: boolean[]) {
  let last = -1
  return events.map((event, i) => {
    if (event) last = i
    return last
  })
}

function barsSince(events: boolean[]) {
  return latestEvent(events).map((last, i) => last < 0 ? -1 : i - last)
}

// LLV/HHV from the last crossing inclusive. A missing close invalidates the
// entire dynamic window until the next crossing; DIFF has its own window.
function extrema(values: Value[], starts: boolean[], opposing: number[], choose: (a: number, b: number) => number) {
  let extreme: Value = null
  const current = values.map((value, i) => {
    if (starts[i]) extreme = value
    else extreme = extreme === null || value === null ? null : choose(extreme, value)
    return extreme
  })
  // REF(X,BARSLAST(opposing)+1) reads immediately before the last opposing cross.
  const prior = current.map((_, i) => current[opposing[i] - 1] ?? null)
  const third = prior.map((_, i) => prior[opposing[i] - 1] ?? null)
  return { current, prior, third }
}

// The public COUNT inputs used here are projected with value === true first.
// A short or nonpositive window stays unknown independently of that projection.
function countTrue(values: Truth[]) {
  const prefix = [0]
  for (const v of values) prefix.push(prefix[prefix.length - 1] + Number(v === true))
  return (i: number, width: number): Value =>
    width < 1 || i + 1 < width ? null : prefix[i + 1] - prefix[i + 1 - width]
}

function formed(values: Truth[]) {
  return values.map((v, i) => and(v, isFalse(values[i - 1] ?? null)) === true)
}

type Extremes = ReturnType<typeof extrema>

function topDisappearance(close: Value[], diff: number[], dea: number[], high: Extremes, difHigh: Extremes,
  direct: Truth[], skipped: Truth[], dull: Truth[], structure: Truth[], topFormed: boolean[]) {
  const countStructure = countTrue(structure)
  const again = dull.map((v, i) => and(greater(countStructure(i, 5), 0), v, greater(diff[i] * 0.99, diff[i - 1] ?? null)))
  const repeated = again.map((v, i) => and(v, isFalse(again[i - 1] ?? null)))
  const topEvent = dull.map((v, i) => or(and(v, isFalse(dull[i - 1] ?? null), diff[i] > dea[i]), repeated[i]) === true)
  const sinceEvent = barsSince(topEvent)
  const sinceCross = barsSince(crossAbove(diff.map(() => 0), diff))
  const offset = barsSince(topFormed).map(distance => distance - 1)
  const within = offset.map((n, i) => n < sinceEvent[i] && n < sinceCross[i])
  const lost = offset.map((n, i) => {
    const reference = i - n
    // N6 in the source compares CLOSE with both historic highs using '<'.
    return and(within[i], less(close[i], n < 0 ? null : high.current[reference] ?? null),
      less(close[i], n < 0 ? null : high.prior[reference] ?? null))
  })
  const countLost = countTrue(lost)
  const disappearance = offset.map((n, i) => {
    const count = countLost(i, n)
    return and(count === null ? null : count === 1, isFalse(lost[i - 1] ?? null), within[i])
  })
  return dull.map((v, i) => {
    const structureGone = and(disappearance[i], isFalse(disappearance[i - 1] ?? null), isFalse(disappearance[i - 2] ?? null)) === true
    const dullGone = and(diff[i] > dea[i], or(
      and(direct[i - 1] ?? null, atLeast(difHigh.current[i], difHigh.prior[i])),
      and(skipped[i - 1] ?? null, atLeast(difHigh.current[i], difHigh.third[i])),
    ))
    return and(or(structureGone, dullGone), isFalse(v), isFalse(repeated[i])) === true
  })
}

/** Run separately on each contiguous physical-contract calculation segment. */
export function newowMacdStructure(bars: readonly Bar[]): NewowMacdStructureMark[] {
  if (bars.length < 35) return []
  const close = bars.map(bar => {
    const value = Number(bar?.close)
    return Number.isFinite(value) && value > 0 ? value : null
  })
  // A missing seed makes every subsequent EMA/DIFF unknown on the public page.
  if (close[0] === null) return []
  const fast = ema(close, 12, close[0])
  const slow = ema(close, 26, close[0])
  const diff = fast.map((v, i) => v - slow[i])
  const dea = ema(diff, 9, diff[0])
  const macd = diff.map((v, i) => (v - dea[i]) * 2)
  const dead = crossAbove(dea, diff)
  const gold = crossAbove(diff, dea)
  const lastDead = latestEvent(dead)
  const lastGold = latestEvent(gold)
  const low = extrema(close, dead, lastGold, Math.min)
  const dl = extrema(diff, dead, lastGold, Math.min)
  const high = extrema(close, gold, lastDead, Math.max)
  const dh = extrema(diff, gold, lastDead, Math.max)

  const bottom = diff.map((v, i) => {
    const direct = and(less(low.current[i], low.prior[i]), greater(dl.current[i], dl.prior[i]), less(dl.prior[i], 0))
    const skipped = and(less(low.current[i], low.third[i]), less(dl.current[i], dl.prior[i]),
      greater(dl.current[i], dl.third[i]), less(dl.third[i], 0), v < dea[i])
    return and(less(macd[i - 1] ?? null, 0), or(direct, skipped))
  })
  const directTop = diff.map((_, i) => and(greater(high.current[i], high.prior[i]), less(dh.current[i], dh.prior[i]),
    greater(macd[i - 1] ?? null, 0), greater(dh.prior[i], 0)))
  const skippedTop = diff.map((_, i) => and(greater(high.current[i], high.third[i]), greater(dh.current[i], dh.prior[i]),
    less(dh.current[i], dh.third[i]), greater(macd[i - 1] ?? null, 0), greater(dh.third[i], 0)))
  const top = directTop.map((v, i) => or(v, skippedTop[i]))
  const bottomStructure = diff.map((v, i) => and(greater(v, diff[i - 1] ?? null), bottom[i - 1] ?? null, less(scaled(dl.current[i], 0.9884), v)))
  const topStructure = diff.map((v, i) => and(less(v, diff[i - 1] ?? null), top[i - 1] ?? null, greater(scaled(dh.current[i], 0.99), v)))
  const k3 = formed(bottomStructure)
  const k33 = formed(topStructure)
  const k22 = topDisappearance(close, diff, dea, high, dh, directTop, skippedTop, top, topStructure, k33)
  const countK3 = countTrue(k3)
  const countK33 = countTrue(k33)
  const countK22 = countTrue(k22)
  const marks: NewowMacdStructureMark[] = []
  for (let i = 0; i < bars.length; i++) {
    if (k3[i]) marks.push({ index: i, kind: 'bottom-structure' })
    if (k33[i]) marks.push({ index: i, kind: 'top-structure' })
    if (bottom[i] === true && countK3(i, 10) === 0) marks.push({ index: i, kind: 'bottom-dull' })
    if (top[i] === true && countK33(i, 20) === 0 && countK22(i, 20) === 0) marks.push({ index: i, kind: 'top-dull' })
  }
  return marks
}
