import { expect, test } from '@playwright/test'
import { buildNewowFixtureEnvelopeForTest as envelope, installNewowProductFixtures, newowRoute } from './newow-product.helpers.mjs'
import { detailBar, mockMarketDetail } from './market-detail.helpers.mjs'

function chartBars() {
  // A fixed test path with bottom dullness on bars 62/63, a structure on 64,
  // and stars before and after that run. Use one verified contract and segment.
  const days = []
  const day = new Date('2026-09-03T07:00:00Z')
  while (days.length < 90) {
    if (day.getUTCDay() !== 0 && day.getUTCDay() !== 6) days.unshift(day.toISOString())
    day.setUTCDate(day.getUTCDate() - 1)
  }
  let state = 4, close = 165
  return days.map((barEnd, i) => {
    state = (Math.imul(state, 1664525) + 1013904223) >>> 0
    close = Math.max(25, close + state % 27 - 13)
    return { ...detailBar('rb', i, close), physical_contract: 'RB2605', open: close, high: close + 1, low: close - 1,
      bar_end: barEnd, trading_day: barEnd.slice(0, 10), source_bar_sha256: (i + 1).toString(16).padStart(64, '0') }
  })
}

function historicalChart(bars, strategy) {
  const chart = envelope('chart', strategy)
  const value = chart.chart.value
  const revision = chart.meta.input_content_sha256
  const { trading_day, bar_end: cutoff } = bars.at(-1)
  const base = value.bars[0]
  value.chart_from = bars[0].trading_day
  value.chart_through = trading_day
  value.actions = value.hints = value.price_unavailable_days = []
  value.bars = bars.map(bar => ({ ...base, bar_end: bar.bar_end, trading_day: bar.trading_day,
    open: String(bar.open), high: String(bar.high), low: String(bar.low), close: String(bar.close),
    volume: bar.volume, open_interest: bar.open_interest }))
  value.frames = bars.map(({ bar_end }) => ({ ...value.frames[0], bar_end, action_ids: [], hint_ids: [] }))
  if (value.trend_channel) value.trend_channel.points = bars.map(({ bar_end }) => ({ ...value.trend_channel.points[0], bar_end }))
  const frames = bars.map((bar, i) => ({ ...value.frames[i], product: 'rb', strategy, frequency: '1d',
    trading_day: bar.trading_day, physical_contract: bar.physical_contract, source_bar_sha256: bar.source_bar_sha256,
    segment_id: base.segment_id, calculation_segment_id: base.calculation_segment_id,
    formula_versions: chart.meta.identity.formula_versions, actions: [], hints: [] }))
  const auxiliaries = Object.fromEntries(['zhaoyao_mirror', 'up_down_energy', 'main_force_control', 'trend_reversal']
    .map(component => [component, envelope('auxiliary', strategy, '1d', false, null, { component })]))
  for (const section of [chart, ...Object.values(auxiliaries)]) {
    section.meta = { ...chart.meta, as_of: cutoff, shared_input_proof: {
      schema_version: 'newow_shared_input_proof_v1', market_input_sha256: revision, auxiliary_input_sha256: revision,
    } }
  }
  return { source: 'canonical_recompute', trading_day, revision, cutoff, chart, frames, auxiliaries }
}

async function installSavedChart(page, bars) {
  await mockMarketDetail(page, { barsPage: () => ({ bars, resolvedContractSegments: [
    { contract: bars[0].physical_contract, start_trading_day: bars[0].trading_day, end_trading_day: bars.at(-1).trading_day },
  ] }) })
  await page.route('**/api/v1/market/newow/historical-chart?**', route => {
    const strategy = new URL(route.request().url()).searchParams.get('strategy')
    return route.fulfill({ json: historicalChart(bars, strategy) })
  })
}

async function observeDrawing(page) {
  // Observe the actual main-pane Canvas API, including the filled triangle;
  // a count of available indicator values would not prove they were drawn.
  await page.addInitScript(() => {
    const proto = CanvasRenderingContext2D.prototype
    window.sharedMarkPaint = { star: 0, dull: 0, triangle: 0, labels: 0, duplicates: 0 }
    const paths = new WeakMap()
    const stars = new Set()
    let lastFrame = null
    for (const method of ['beginPath', 'moveTo', 'lineTo', 'fill', 'fillText']) {
      const original = proto[method]
      proto[method] = function (...args) {
        if (this.canvas.closest('[data-testid="kline-shell"], [data-testid="newow-product-chart-stage"]')) {
          const seen = window.sharedMarkPaint
          if (method === 'beginPath') paths.set(this, [])
          if (method === 'moveTo' || method === 'lineTo') paths.get(this)?.push(args)
          if (method === 'fillText') {
            seen.labels++
            if (String(args[0]).startsWith('★')) {
              seen.star++
              const frame = document.timeline.currentTime
              if (frame !== lastFrame) { stars.clear(); lastFrame = frame }
              const rect = this.canvas.getBoundingClientRect()
              const key = [args[0], this.fillStyle, rect.x + args[1], rect.y + args[2]].join('|')
              if (stars.has(key)) seen.duplicates++
              stars.add(key)
            }
            if (args[0] === '□' || args[0] === '○') seen.dull++
          }
          if (method === 'fill') {
            const path = paths.get(this)
            if (path?.length === 3 && ['#ff3b30', '#34c759'].includes(this.fillStyle)) {
              const [tip, right, left] = path
              if (Math.abs(right[0] - left[0]) === 12 && right[1] === left[1] && Math.abs(tip[1] - left[1]) === 11) seen.triangle++
            }
          }
        }
        return original.apply(this, args)
      }
    }
  })
}

test('saved workstation draws shared markings on the price canvas and honors both switches and pure mode', async ({ page }) => {
  test.skip(process.env.VITE_GUIYI_MARKET_FOUNDATION !== '1', 'Saved chart frames require the market foundation build')
  await installSavedChart(page, chartBars())
  await observeDrawing(page)
  await page.goto('/market/chart?symbol=rb&view=newow&strategy=trend&frequency=1d&series_kind=actual_dominant')
  const shell = page.getByTestId('kline-shell')
  await expect(shell).toBeVisible()
  let width = 1400
  async function freshPaint(star, macd) {
    // Start a fresh paint after the Vue update, resizing the pane to force the
    // underlying chart to render even when the last visible mark was hidden.
    await page.evaluate(() => { window.sharedMarkPaint = { star: 0, dull: 0, triangle: 0, labels: 0, duplicates: 0 } })
    await page.setViewportSize({ width: width++, height: 900 })
    await expect.poll(() => page.evaluate(() => {
      const { labels, star, dull, triangle } = window.sharedMarkPaint
      return [labels > 0, star > 0, dull > 0, triangle > 0]
    })).toEqual([true, star, macd, macd])
    expect(await page.evaluate(() => window.sharedMarkPaint.duplicates)).toBe(0)
    await expect(shell.locator('.newow-main-hints span').filter({ hasText: '★' })).toHaveCount(0)
  }
  await expect(page.getByTestId('newow-auto-source')).toBeVisible()
  await freshPaint(true, true)
  await page.getByRole('button', { name: '标注设置', exact: true }).click()
  const drawer = page.getByRole('dialog', { name: '图表设置' })
  const stars = drawer.getByRole('checkbox', { name: /抄底逃顶/ })
  const structure = drawer.getByRole('checkbox', { name: /MACD 钝化/ })
  const pure = drawer.getByRole('checkbox', { name: '纯净模式' })
  await expect(stars).toBeChecked()
  await expect(structure).toBeChecked()
  await stars.uncheck()
  await freshPaint(false, true)
  await structure.uncheck()
  await stars.check()
  await freshPaint(true, false)
  await structure.check()
  await pure.check()
  await freshPaint(false, false)
  await pure.uncheck()
  await freshPaint(true, true)

  // Each strategy reads its own recomputed frames. The shared annotations must
  // still be attached to the same actual workstation price-pane renderer.
  await drawer.getByRole('button', { name: '完成' }).click()
  for (const [name, strategy] of [['震荡', 'oscillation'], ['主升浪', 'main_rise'], ['双策略', 'trend']]) {
    const read = page.waitForResponse(response => {
      const url = new URL(response.url())
      return url.pathname.endsWith('/newow/historical-chart') && url.searchParams.get('strategy') === strategy && response.ok()
    })
    const button = page.getByRole('group', { name: '牛哇策略' }).getByRole('button', { name, exact: true })
    await button.click()
    await read
    await expect(button).toHaveAttribute('aria-pressed', 'true')
    await expect(page.getByTestId('newow-auto-source')).toContainText('Canonical 历史复算')
    await freshPaint(true, true)
  }
})

test('preview without a saved chart does not display shared source marks', async ({ page }) => {
  test.skip(process.env.VITE_GUIYI_MARKET_FOUNDATION === '1', 'Preview configuration only')
  const fixture = await installNewowProductFixtures(page)
  await observeDrawing(page)
  await page.goto(newowRoute('trend', '1d', '&newow_source=after-market'))
  await expect(page).toHaveURL(url => !url.searchParams.has('newow_source'))
  await expect(page.getByTestId('newow-product-chart-stage')).toBeVisible()
  await expect(page.getByTestId('newow-auto-source')).toHaveCount(0)
  expect(fixture.requests.some(({ url }) => url.pathname.endsWith('/market/newow/historical-chart'))).toBe(false)
  await expect.poll(() => page.evaluate(() => window.sharedMarkPaint.labels)).toBeGreaterThan(0)
  const { star, dull, triangle } = await page.evaluate(() => window.sharedMarkPaint)
  expect([star, dull, triangle]).toEqual([0, 0, 0])
})
