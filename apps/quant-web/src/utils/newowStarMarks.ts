interface PriceBar {
  readonly open: number
  readonly high: number
  readonly low: number
  readonly close: number
}

interface StarMark {
  index: number
  text: string
  color: string
  below: boolean
}

// calcMainRiseBand uses calcMAFrom, which includes partial windows from the
// first bar and sums from newest to oldest. Preserve its rounding at the gates.
function pageMean(values: readonly number[], period: number, i: number) {
  const count = Math.min(period, i + 1)
  let sum = 0
  for (let offset = 0; offset < count; offset++) sum += values[i - offset]!
  return sum / count
}

function highLow(bars: readonly PriceBar[], period: number, i: number) {
  let high = bars[i]!.high
  let low = bars[i]!.low
  for (let j = Math.max(0, i - period + 1); j < i; j++) {
    high = Math.max(high, bars[j]!.high)
    low = Math.min(low, bars[j]!.low)
  }
  return { high, low }
}

function pageOscillator(bars: readonly PriceBar[], period: number) {
  const raw = bars.map((bar, i) => {
    const { high, low } = highLow(bars, period, i)
    return high === low ? 50 : (bar.close - low) / (high - low) * 100
  })
  return raw.map((_, i) => Number(pageMean(raw, 3, i).toFixed(4)))
}

/** Public ★ chart annotations for one contiguous calculation owner. */
export function newowStarMarks(bars: readonly PriceBar[]): StarMark[] {
  const close = bars.map(bar => bar.close)
  const high = bars.map(bar => bar.high)
  const ma120 = close.map((_, i) => pageMean(close, 120, i))
  const fast = pageOscillator(bars, 10)
  const slow = pageOscillator(bars, 20)
  const marks: StarMark[] = []
  const red = '#E53935', green = '#4CAF50', blue = '#2979FF'
  for (let i = 1; i < bars.length; i++) {
    const z = ma120[i]!, prevZ = ma120[i - 1]!
    const highBias = z === 0 ? null : Number(((pageMean(high, 5, i) - z) / z).toFixed(4))
    const closeBias = z === 0 ? null : Number(((pageMean(close, 5, i) - z) / z).toFixed(4))
    const f = fast[i]!, prevF = fast[i - 1]!
    const s = slow[i]!, prevS = slow[i - 1]!
    const fastPeak = i >= 2 && f < prevF && prevF > fast[i - 2]!
    const slowTrough = i >= 2 && s > prevS && prevS < slow[i - 2]!

    // These six independent gates preserve the page's D1–D6 order on shared bars.
    if (prevF >= 95 && f < 95 && highBias !== null && highBias > 0.3) {
      marks.push({ index: i, text: '★S逃命', color: red, below: false })
    }
    if (prevF >= 93 && f < 93 && prevZ / z > 0.997) {
      const range = highLow(bars, 30, i)
      if (range.high / range.low > 1.1) marks.push({ index: i, text: '★S逃', color: green, below: false })
    }
    if (close[i]! < z && z < prevZ && prevF > 90 && fastPeak) {
      marks.push({ index: i, text: '★S跑', color: blue, below: false })
    }
    if (close[i]! > z && prevS < 30 && slowTrough) {
      marks.push({ index: i, text: '★B', color: red, below: true })
    }
    if (prevS < 7 && slowTrough && closeBias !== null && closeBias < -0.1) {
      marks.push({ index: i, text: '★B', color: green, below: true })
    }
    if (prevS <= 5 && s > 5 && closeBias !== null && closeBias < -0.3) {
      marks.push({ index: i, text: '★B', color: blue, below: true })
    }
  }
  return marks
}
