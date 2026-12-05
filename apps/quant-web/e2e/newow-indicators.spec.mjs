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

test('market chart shows four independent panes, browses a historical date and reads the separate archive', async ({ page }) => {
  let currentReads = 0, archiveReads = 0
  const oldReads = []
  await page.route(url => url.pathname.startsWith('/api/'), route => {
    const { pathname, searchParams } = new URL(route.request().url())
    if (/\/reference-trading|newow\/(historical-chart|after-close|product|messages)|\/market\/messages/.test(pathname)) oldReads.push(pathname)
    if (pathname.endsWith('/product-directory')) return route.fulfill({ json: {
      items: [{ product: 'rb', product_name: '螺纹钢', exchange: 'SHFE', sector: '黑色' }],
    } })
    if (pathname.endsWith('/market/bars/page')) {
      const selected = searchParams.get('before') === archivedSnapshot.cutoff ? archivedBars : bars
      return route.fulfill({ json: {
        request: { symbol: 'rb', frequency: searchParams.get('frequency'), series_kind: searchParams.get('series_kind'),
          contract: searchParams.get('contract'), before: searchParams.get('before'), limit: Number(searchParams.get('limit')) },
        canonical_coverage: { start: archivedBars[0].bar_end, end: bars.at(-1).bar_end },
        bars: selected, page: { has_more_before: false, next_before: null },
        resolved_contract_segments: [{ contract: selected[0].physical_contract, start_trading_day: selected[0].trading_day,
          end_trading_day: selected.at(-1).trading_day }],
      } })
    }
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
  await page.goto('/market/chart?view=newow&symbol=rb&strategy=trend&newow_mode=dual&newow_source=after-market&frequency=1d')
  await expect(page.getByRole('tab', { name: '牛哇指标' })).toHaveAttribute('aria-selected', 'true')
  await expect(page.getByRole('tab', { name: '火天大有' })).toHaveCount(0)
  await expect(page.getByTestId('newow-indicator-source')).toContainText('Canonical 指标')
  expect(new URL(page.url()).searchParams.has('strategy')).toBe(false)
  expect(archiveReads).toBe(0)
  for (const [component, label] of components) {
    await page.getByRole('group', { name: '切换首个副图' }).getByRole('button', { name: label }).click()
    await expect(page.locator(`[data-workstation-pane="newow.${component}"]`)).toBeVisible()
  }
  await page.getByRole('button', { name: '盘后归档副图' }).click()
  await expect(page.getByTestId('newow-independent-indicator-archive')).toContainText('盘后归档 · 截至 ' + archiveDay)
  expect(archiveReads).toBe(1)
  await page.getByRole('button', { name: '历史回看' }).click()
  await expect(page.getByRole('group', { name: '历史回看' })).toBeVisible()
  await page.getByLabel('历史交易日').fill(oldDay)
  await expect(page).toHaveURL(new RegExp('trading_day=' + oldDay))
  await expect(page.getByTestId('kline-shell')).toBeVisible()
  await expect(page.getByRole('button', { name: '盘后归档副图' })).toHaveCount(0)
  expect(currentReads).toBeGreaterThan(1)
  expect(oldReads).toEqual([])
  expect(errors).toEqual([])
})
