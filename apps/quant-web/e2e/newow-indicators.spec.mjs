import { test, expect } from '@playwright/test'
import { buildNewowFixtureEnvelopeForTest } from './newow-product.helpers.mjs'

const components = [
  ['zhaoyao_mirror', '主力照妖镜'],
  ['up_down_energy', '涨跌动能'],
  ['main_force_control', '主力控盘'],
  ['trend_reversal', '趋势转折'],
]
const revision = 'a'.repeat(64)
const chart = buildNewowFixtureEnvelopeForTest('chart', 'trend', '1d').chart.value
const bars = chart.bars.slice(-2).map((row, index) => ({ ...row, turnover: null, source_bar_sha256: String(index + 1).repeat(64) }))
const paneData = Object.fromEntries(components.map(([component]) => {
  const pane = buildNewowFixtureEnvelopeForTest('auxiliary', 'trend', '1d', false, null, { component }).auxiliary
  return [component, { availability: pane.status, formula_version: pane.value.formula_version, value: pane.value }]
}))
const day = bars.at(-1).trading_day
const snapshot = { trading_day: day, cutoff: bars.at(-1).bar_end, revision, bars, pane_data: paneData }
const oldDay = bars[0].trading_day
const prior = (time) => new Date(Date.parse(time) - 7 * 86_400_000).toISOString()
const earlierBars = bars.map((bar, index) => ({
  ...bar, bar_end: prior(bar.bar_end), trading_day: prior(bar.bar_end).slice(0, 10),
  source_bar_sha256: String(index + 3).repeat(64),
}))
const earlierPanes = structuredClone(paneData)
for (const pane of Object.values(earlierPanes)) {
  for (const segment of pane.value.segments) segment.bar_ends = segment.bar_ends.map(prior)
}
const earlierDay = earlierBars.at(-1).trading_day
const earlierSnapshot = { trading_day: earlierDay, cutoff: earlierBars.at(-1).bar_end,
  revision: 'c'.repeat(64), bars: earlierBars, pane_data: earlierPanes }

test('indicator browser clients read four independent panes, a historical date and no archive', async ({ page }) => {
  let currentReads = 0
  const unexpectedReads = []
  await page.route(url => url.pathname.startsWith('/api/'), route => {
    const { pathname, searchParams } = new URL(route.request().url())
    if (pathname.endsWith('/newow/indicators')) {
      currentReads++
      expect(searchParams.has('strategy')).toBe(false)
      expect(searchParams.get('product')).toBe('rb')
      expect(searchParams.get('frequency')).toBe('1d')
      if (searchParams.get('trading_day') === earlierDay) return route.fulfill({ json: earlierSnapshot })
      if (searchParams.get('trading_day') === oldDay) {
        return route.fulfill({ json: {
          ...snapshot, bars: bars.slice(0, 1), cutoff: bars[0].bar_end, trading_day: oldDay, pane_data: {},
        } })
      }
      return route.fulfill({ json: snapshot })
    }
    unexpectedReads.push(pathname)
    return route.fulfill({ status: 503, json: {} })
  })
  const errors = []
  page.on('pageerror', error => errors.push(error.message))
  // Load the real Vite clients without the retired standalone indicators tab.
  await page.goto('/src/api/newowIndicators.ts')
  const current = await page.evaluate(async () => {
    const { readNewowIndicators } = await import('/src/api/newowIndicators.ts')
    const result = await readNewowIndicators({ product: 'rb', frequency: '1d' }, new AbortController().signal)
    return { day: result.trading_day, components: Array.from(result.panes.keys()) }
  })
  expect(current.day).toBe(day)
  expect(current.components.sort()).toEqual(components.map(([component]) => component).sort())
  const result = await page.evaluate(async ({ oldDay, earlierDay }) => {
    const { readNewowIndicators } = await import('/src/api/newowIndicators.ts')
    const signal = new AbortController().signal
    const historical = trading_day => readNewowIndicators({ product: 'rb', frequency: '1d', trading_day }, signal)
    const earlier = await historical(earlierDay)
    const old = await historical(oldDay)
    return { day: earlier.trading_day, revision: earlier.revision, components: Array.from(earlier.panes.keys()),
      previous: old.trading_day, previousBars: old.bars.length, previousPanes: old.panes.size }
  }, { oldDay, earlierDay })
  expect(result.components.sort()).toEqual(current.components)
  expect(result).toMatchObject({ day: earlierDay, revision: earlierSnapshot.revision, previous: oldDay, previousBars: 1, previousPanes: 0 })
  expect(currentReads).toBe(3)
  expect(unexpectedReads).toEqual([])
  expect(errors).toEqual([])
})
