// NEWOW 分时 v3.5.5 页面观察。两种模式均使用整段输入，历史标记可随新点重绘。
export type MinuteMode = 1 | 2
export interface MinutePoint { price: number; volume: number }
export interface MinuteSignal { index: number; type: 'buy' | 'sell'; price: number }

function rollingExtreme(values: number[], period: number, choose: (a: number, b: number) => number) {
  return values.map((value, index) => {
    for (let j = Math.max(0, index - period + 1); j < index; j++) value = choose(value, values[j])
    return value
  })
}

function windowMean(values: number[], start: number, end: number) {
  let sum = 0
  for (let i = start; i <= end; i++) sum += values[i]
  return sum / (end - start + 1)
}

function sma(values: number[], period: number, seed: number) {
  let previous = seed
  return values.map(value => previous = (value + previous * (period - 1)) / period)
}

function ema(values: number[], period: number) {
  const alpha = 2 / (period + 1)
  let previous = values[0] ?? 0
  return values.map(value => previous = value * alpha + previous * (1 - alpha))
}

function filter15(conditions: boolean[]) {
  let last = -Infinity
  return conditions.map((condition, i) => {
    if (!condition || i - last < 15) return false
    last = i
    return true
  })
}

function newow1Series(prices: number[], highs: number[], lows: number[]) {
  const high240 = rollingExtreme(prices, 240, Math.max)
  const low240 = rollingExtreme(prices, 240, Math.min)
  const zhongxian = prices.map((_, i) => {
    const reference = prices[Math.max(0, i - 240)]
    const low = Math.min(reference, low240[i])
    const range = Math.max(reference, high240[i]) - low
    return ((low + range * 7 / 8) + (low + range * 0.5 / 8)) / 2
  })

  const high55 = rollingExtreme(highs, 55, Math.max)
  const low55 = rollingExtreme(lows, 55, Math.min)
  const raw = prices.map((price, i) => {
    const range = high55[i] - low55[i]
    return range > 0 ? (price - low55[i]) / range * 100 : 50
  })
  const smoothed = sma(raw, 5, 0)
  const slow = sma(smoothed, 3, 0)
  const trendLine = ema(smoothed.map((v, i) => 3 * v - 2 * slow[i]), 3)
  // FILTER consumes its oscillator condition even when the later price test fails.
  const lowEvents = filter15(trendLine.map(v => v <= 11))
  const highEvents = filter15(trendLine.map(v => v > 89))
  const bb0 = trendLine.map((v, i) => i > 0 && trendLine[i - 1] < 11 && v >= 11 && prices[i] < zhongxian[i])
  const aa = trendLine.map((v, i) => v < 11 && lowEvents[i] && prices[i] < zhongxian[i])
  const dd0 = trendLine.map((v, i) => i > 0 && trendLine[i - 1] > 89 && v <= 89 && prices[i] > zhongxian[i])
  const cc = trendLine.map((v, i) => v > 89 && highEvents[i] && prices[i] > zhongxian[i])
  return { trendLine, zhongxian, bb0, aa, dd0, cc }
}

function forceSeries(prices: number[], opens: number[], highs: number[], lows: number[]) {
  const average = prices.map((p, i) => (lows[i] + opens[i] + p + highs[i]) / 4)
  const previous = average.map((_, i) => average[Math.max(0, i - 1)])
  // The two denominator series are signed differently; both use 1 at exact zero.
  function force(values: number[], choose: (a: number, b: number) => number, extreme: number[]) {
    const changes = values.map((value, i) => value - previous[i])
    const absolute = changes.map(Math.abs)
    const signed = changes.map(value => choose(value, 0))
    const numerator = sma(absolute, 13, absolute[0] ?? 0)
    const denominator = sma(signed, 10, signed[0] ?? 0)
    const strength = ema(numerator.map((v, i) => v / (denominator[i] || 1)), 10)
    return ema(strength.map((v, i) => values[i] === extreme[i] ? v : 0), 3)
  }
  const var5f = force(lows, Math.max, rollingExtreme(lows, 10, Math.min))
  const var51 = force(highs, Math.min, rollingExtreme(highs, 10, Math.max))
  const upperMax = Math.max(0.01, ...var5f) * 1.05
  const lowerMax = Math.max(0.01, ...var51.map(Math.abs)) * 1.05
  const entry = var5f.map((v, i) => i > 0 && v > var5f[i - 1])
  const wash = var5f.map((v, i) => i > 0 && v < var5f[i - 1])
  const lift = var51.map((v, i) => i >= 2 && v > var51[i - 1] && Math.abs(v) >= lowerMax * 0.35)
  const distribute = var51.map((v, i) => i >= 2 && v < var51[i - 1] && Math.abs(v) >= lowerMax * 0.2)
  return { var5f, var51, upperMax, lowerMax, entry, wash, lift, distribute }
}

function minuteBands(prices: number[], previousClose: number) {
  const high30 = rollingExtreme(prices, 30, Math.max)
  const low30 = rollingExtreme(prices, 30, Math.min)
  const previousTwoMean = (values: number[]) => values.map((_, i) =>
    (values[Math.max(0, i - 1)] + values[Math.max(0, i - 2)]) / 2)
  let high = previousClose
  let low = previousClose
  const var6Arr: number[] = []
  const var7Arr: number[] = []
  for (const price of prices) {
    high = Math.max(high, price)
    low = Math.min(low, price)
    var6Arr.push(low + (high - low) * 0.875)
    var7Arr.push(low + (high - low) * 0.0625)
  }
  return {
    var1: previousTwoMean(high30), var2: previousTwoMean(low30),
    hhv33: rollingExtreme(prices, 33, Math.max), llv33: rollingExtreme(prices, 33, Math.min),
    var6Arr, var7Arr,
  }
}

function minuteSignals(prices: number[], volumes: number[], bands: ReturnType<typeof minuteBands>, mode: MinuteMode) {
  const signals: MinuteSignal[] = []
  const { var6Arr, var7Arr } = bands
  const n = var6Arr.length
  if (!n) return signals
  const mean = windowMean(prices, 0, n - 1)
  let lastBuy = -Infinity
  let lastSell = -Infinity
  for (let i = 2; i < n; i++) {
    if (mode === 1) {
      // The original algorithm reapplies the final thresholds to every past point.
      const buyLevel = var7Arr[n - 1]
      const sellLevel = var6Arr[n - 1]
      if (prices[i - 2] > buyLevel && prices[i - 1] > buyLevel && prices[i] <= buyLevel)
        signals.push({ index: i, type: 'buy', price: buyLevel })
      if (prices[i - 2] < sellLevel && prices[i - 1] < sellLevel && prices[i] >= sellLevel)
        signals.push({ index: i, type: 'sell', price: sellLevel })
      continue
    }
    if (i < 5 || i > n - 6 || volumes[i] < windowMean(volumes, Math.max(0, i - 20), i - 1) * 0.3) continue
    if (prices[i - 2] > var7Arr[i - 2] && prices[i - 1] > var7Arr[i - 1] && prices[i] <= var7Arr[i]
        && prices[i] < mean && i - lastBuy >= 8) {
      signals.push({ index: i, type: 'buy', price: prices[i] })
      lastBuy = i
    }
    if (prices[i - 2] < var6Arr[i - 2] && prices[i - 1] < var6Arr[i - 1] && prices[i] >= var6Arr[i]
        && prices[i] > mean && i - lastSell >= 8) {
      signals.push({ index: i, type: 'sell', price: prices[i] })
      lastSell = i
    }
  }
  return signals
}

/** One physical-contract trading day in session order; volume is the 1m increment. */
export function calculateMinute(points: readonly MinutePoint[], previousClose: number, mode: MinuteMode) {
  const prices = points.map(point => point.price)
  const volumes = points.map(point => point.volume)
  let sum = 0
  const averagePrices = prices.map((price, i) => (sum += price) / (i + 1))
  const volumeMa5 = volumes.map((_, i) => windowMean(volumes, Math.max(0, i - 4), i))

  const bands = minuteBands(prices.length >= (mode === 1 ? 2 : 10) ? prices : [], previousClose)
  const var8 = mode === 1 ? bands.var7Arr.map((v, i) =>
    i > 0 && prices[i - 1] <= bands.var7Arr[i - 1] && prices[i] > v) : []
  const signals = minuteSignals(prices, volumes, bands, mode)

  const panePrices = prices.length >= 2 ? prices : []
  const opens = panePrices.map((_, i) => i ? prices[i - 1] : previousClose)
  const highs = panePrices.map((v, i) => Math.max(v, opens[i]))
  const lows = panePrices.map((v, i) => Math.min(v, opens[i]))
  return {
    prices, volumes, averagePrices, volumeMa5, ...bands, var8, signals,
    newow1: newow1Series(panePrices, highs, lows),
    mainForce: forceSeries(panePrices, opens, highs, lows),
  }
}
