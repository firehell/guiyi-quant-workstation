import { test, expect } from '@playwright/test'
import { buildNewowFixtureEnvelopeForTest } from './newow-product.helpers.mjs'

const components = [
  ['zhaoyao_mirror', '主力照妖镜'],
  ['up_down_energy', '涨跌动能'],
  ['main_force_control', '主力控盘'],
  ['trend_reversal', '趋势转折'],
]
const revision = 'a'.repeat(64), receipt = 'b'.repeat(64)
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
const archivedBars = bars.map((bar, index) => ({
  ...bar, bar_end: prior(bar.bar_end), trading_day: prior(bar.bar_end).slice(0, 10),
  source_bar_sha256: String(index + 3).repeat(64),
}))
const archivedPanes = structuredClone(paneData)
for (const pane of Object.values(archivedPanes)) {
  for (const segment of pane.value.segments) segment.bar_ends = segment.bar_ends.map(prior)
}
const archiveDay = archivedBars.at(-1).trading_day
const archivedSnapshot = { trading_day: archiveDay, cutoff: archivedBars.at(-1).bar_end,
  revision: 'c'.repeat(64), bars: archivedBars, pane_data: archivedPanes }

test('indicator browser clients read four independent panes, a historical date and the separate archive', async ({ page }) => {
  let currentReads = 0, archiveReads = 0
  const oldReads = []
  await page.route(url => url.pathname.startsWith('/api/'), route => {
    const { pathname, searchParams } = new URL(route.request().url())
    if (/\/reference-trading|newow\/(historical-chart|after-close|product|messages)|\/market\/messages/.test(pathname)) oldReads.push(pathname)
    if (pathname.endsWith('/newow/indicators')) {
      currentReads++
      expect(searchParams.has('strategy')).toBe(false)
      expect(searchParams.get('product')).toBe('rb')
      expect(searchParams.get('frequency')).toBe('1d')
      if (searchParams.get('trading_day') === archiveDay) return route.fulfill({ json: archivedSnapshot })
      if (searchParams.get('trading_day') === oldDay) {
        return route.fulfill({ json: {
          ...snapshot, bars: bars.slice(0, 1), cutoff: bars[0].bar_end, trading_day: oldDay, pane_data: {},
        } })
      }
      return route.fulfill({ json: snapshot })
    }
    if (pathname.endsWith('/newow/archived-indicators')) {
      archiveReads++
      const { bars: _bars, ...archive } = archivedSnapshot
      return route.fulfill({ json: { ...archive, status: 'ready', receipt } })
    }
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
  expect(archiveReads).toBe(0)
  const result = await page.evaluate(async oldDay => {
    const { readNewowIndicators, parseIndicatorPanes } = await import('/src/api/newowIndicators.ts')
    const { readNewowIndicatorArchive } = await import('/src/api/newowIndicatorArchive.ts')
    const signal = new AbortController().signal
    const archive = await readNewowIndicatorArchive('rb', '1d', signal)
    const historical = trading_day => readNewowIndicators({ product: 'rb', frequency: '1d', trading_day }, signal)
    const archived = await historical(archive.trading_day)
    const old = await historical(oldDay)
    return { receipt: archive.receipt, day: archive.trading_day, sameRevision: archived.revision === archive.revision,
      components: Array.from(parseIndicatorPanes(archive.pane_data, archived.bars, archive.cutoff).keys()),
      previous: old.trading_day, previousBars: old.bars.length, previousPanes: old.panes.size }
  }, oldDay)
  expect(result.components.sort()).toEqual(current.components)
  expect(result).toMatchObject({ day: archiveDay, receipt, sameRevision: true, previous: oldDay, previousBars: 1, previousPanes: 0 })
  expect(archiveReads).toBe(1)
  expect(currentReads).toBe(3)
  expect(oldReads).toEqual([])
  expect(errors).toEqual([])
})
