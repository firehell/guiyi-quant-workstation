import { expect, test } from '@playwright/test'
import { buildNewowSplitFixtureEnvelopeForTest, installNewowProductFixtures, newowRoute, productRequests, assertNoUnexpectedRequests } from './newow-product.helpers.mjs'

import {
  detailBar,
  htdyEvent,
  installDetailFakeWebSocket,
  mockMarketDetail,
  navigateClient,
  trendGenericBars,
  subingEvent,
  subingRule,
} from './market-detail.helpers.mjs'

const freeJm = '/market/chart?symbol=jm&view=free&series_kind=actual_dominant&frequency=15m'

function freeHistory(total) {
  return Array.from({ length: total }, (_, index) => detailBar('jm', index, 100 + index))
}

async function mockPagedFreeHistory(page, total = 900) {
  const all = freeHistory(total)
  return mockMarketDetail(page, {
    barsPage({ url }) {
      const before = url.searchParams.get('before')
      const end = before ? all.findIndex(bar => bar.bar_end === before) : all.length
      expect(end).toBeGreaterThan(0)
      const start = Math.max(0, end - 300)
      const bars = all.slice(start, end)
      return { bars, page: { has_more_before: start > 0, next_before: start > 0 ? bars[0].bar_end : null } }
    },
  })
}

async function mockDetailDailyQuote(page, options = {}) {
  return mockMarketDetail(page, {
    barsPage({ url, symbol }) {
      if (url.searchParams.get('frequency') !== '1d') return undefined
      const bars = trendGenericBars(symbol)
      const upper = symbol.toUpperCase()
      return {
        bars,
        resolvedContractSegments: [
          { contract: `${upper}2601`, start_trading_day: bars[0].trading_day, end_trading_day: bars[3].trading_day },
          { contract: `${upper}2605`, start_trading_day: bars[4].trading_day, end_trading_day: bars.at(-1).trading_day },
        ],
      }
    },
    ...options,
  })
}

async function unifiedShellVisual(page) {
  return page.locator('main.market-detail-page').evaluate((element) => {
    const style = getComputedStyle(element)
    const navigation = element.querySelector('.market-navigation')
    const quote = element.querySelector('.quote-header')
    if (!navigation || !quote) throw new Error('unified shell chrome is missing')
    const navigationStyle = getComputedStyle(navigation)
    const quoteStyle = getComputedStyle(quote)
    const navigationBox = navigation.getBoundingClientRect()
    return {
      background: style.backgroundColor,
      color: style.color,
      paddingLeft: style.paddingLeft,
      paddingRight: style.paddingRight,
      navigationMarginLeft: navigationStyle.marginLeft,
      navigationMarginRight: navigationStyle.marginRight,
      navigationLeft: navigationBox.left,
      navigationRight: navigationBox.right,
      quoteDisplay: quoteStyle.display,
      quoteUnified: quote.classList.contains('quote-header--unified'),
    }
  })
}

async function enableRangeDetector(page) {
  const control = page.getByRole('group', { name: '主图指标' }).getByRole('button', { name: /箱体识别/ })
  await control.click()
  await expect(control).toHaveAttribute('aria-pressed', 'true')
}

test('missing view migrates to the unified Free identity', async ({ page }) => {
  await mockMarketDetail(page)
  await page.goto('/market/chart?symbol=jm&series_kind=actual_dominant&frequency=15m')

  await expect(page.locator('[data-detail-ready="true"]')).toBeVisible()
  expect(new URL(page.url()).searchParams.get('view')).toBe('free')
  expect(new URL(page.url()).searchParams.get('frequency')).toBe('15m')
})

// Shell tests serve existing typed chart fixtures but explicitly leave lazy research unavailable.
// Record those reads separately so they cannot hide premature requests before verification.
async function installNewowShellFixture(page, options = {}) {
  const state = await installNewowProductFixtures(page, options)
  state.secondaryRequests = []
  await page.route('**/api/v1/market/newow/strategy-detail**', route => {
    const url = new URL(route.request().url())
    if (!['reference', 'explanation'].includes(url.searchParams.get('section'))) return route.fallback()
    expect(route.request().method()).toBe('GET')
    state.secondaryRequests.push(url)
    return route.fulfill({ status: 503, json: { detail: 'Explicit fixture: shell-only research unavailable' } })
  })
  return state
}

test('Newow daily route keeps only a bounded price preview until the current chart is verified', { tag: '@contract-alignment' }, async ({ page }) => {
  const state = await installNewowShellFixture(page, { deferOnce: 'trend:1d:chart' })
  await page.goto(newowRoute())

  const preview = page.getByRole('region', { name: '价格预览', exact: true })
  await expect(preview.locator('canvas').first()).toBeVisible()
  await expect(preview).toContainText('截止')
  await expect(preview).toContainText('策略确认后显示')
  await expect(page.getByTestId('newow-product-chart-stage')).toHaveCount(0)
  await expect.poll(() => productRequests(state, 'chart').length).toBe(1)
  const currentChart = productRequests(state, 'chart')[0].url
  expect(currentChart.searchParams.get('resolve_current')).toBe('true')
  expect(currentChart.searchParams.has('as_of')).toBe(false)
  expect(productRequests(state, 'reference')).toHaveLength(0)
  expect(productRequests(state, 'explanation')).toHaveLength(0)
  expect(state.secondaryRequests).toHaveLength(0)
  const prices = state.requests.filter(item => item.url.pathname.endsWith('/bars/page'))
  expect(prices).toHaveLength(1)
  expect(Object.fromEntries(prices[0].url.searchParams)).toEqual({
    series_kind: 'actual_dominant', symbol: 'rb', frequency: '1d', limit: '500',
  })
  expect(state.requests.filter(item => /\/(daily|weekly)-snapshot$/.test(item.url.pathname))).toHaveLength(0)

  await expect.poll(() => state.deferred.has('trend:1d:chart')).toBe(true)
  await state.deferred.get('trend:1d:chart')()
  await expect(page.getByTestId('newow-product-chart-stage')).toBeVisible()
  await expect(preview).toHaveCount(0)
  await expect(page.locator('.quote-header__price strong')).not.toHaveText('—')
  expect(state.requests.filter(item => item.url.pathname.endsWith('/bars/page'))).toHaveLength(1)
  assertNoUnexpectedRequests(state)
})

test('Free mounts its generic workspace without the legacy sidebar or strategy markers', async ({ page }) => {
  await mockMarketDetail(page)
  await page.goto(freeJm)

  const shell = page.locator('[data-detail-ready="true"]')
  await expect(shell).toBeVisible()
  await expect(shell.getByText('焦煤', { exact: true }).first()).toBeVisible()
  await expect(page.getByTestId('product-check-sidebar')).toHaveCount(0)
  await expect(page.locator('.product-workspace__sidebar')).toHaveCount(0)
  await expect(shell.locator('[data-detail-workspace="free"]')).toBeVisible()
  await expect(page.getByTestId('kline-shell')).toHaveAttribute('data-alert-marker-count', '0')
  await expect(page.getByTestId('kline-shell')).toHaveAttribute('data-research-marker-count', '0')
  await expect(page.getByTestId('kline-shell')).toHaveAttribute('data-rendered-marker-count', '0')
  await expect(page.getByText('火天大有（原始观察）', { exact: true })).toHaveCount(0)
  await expect(shell.locator('[data-detail-workspace="free"]').getByText(/SuBing|牛哇|Newow/, { exact: false })).toHaveCount(0)

  const order = await shell.locator('[data-detail-section]').evaluateAll((nodes) => nodes.map((node) => node.getAttribute('data-detail-section')))
  expect(order.slice(0, 4)).toEqual(['topbar', 'quote', 'view-nav', 'workspace-slot'])
})

test('Newow HTDY and Free share one visual shell while preserving quote semantics', { tag: '@contract-alignment' }, async ({ page }) => {
  const state = await installNewowShellFixture(page)
  await page.goto(newowRoute())
  await expect(page.getByTestId('newow-product-chart-stage')).toBeVisible()

  const quote = page.locator('.quote-header')
  await expect(quote.locator('.quote-header__price strong')).not.toHaveText('—')
  await expect(quote.locator('[title="日涨跌（较前一日收盘）"]')).toBeVisible()
  await expect(quote).toContainText('报价过时')
  const source = quote.getByText(/^日线报价/)
  const retainedSource = await source.innerText()
  const retainedPrice = await quote.locator('.quote-header__price strong').innerText()
  const newowVisual = await unifiedShellVisual(page)
  expect(newowVisual.quoteUnified).toBe(true)
  expect(newowVisual.navigationMarginLeft).toBe('-24px')
  expect(newowVisual.navigationMarginRight).toBe('-24px')
  expect(newowVisual.navigationLeft).toBe(0)
  expect(newowVisual.navigationRight).toBe(page.viewportSize().width)

  await page.getByRole('tab', { name: '火天大有' }).click()
  await expect(page).toHaveURL(/view=htdy/)
  await expect(page.locator('[data-detail-workspace="htdy"]')).toBeVisible()
  await expect(source).toHaveText(retainedSource)
  await expect(quote.locator('.quote-header__price strong')).toHaveText(retainedPrice)
  await expect(quote).toContainText('报价过时')
  expect(await unifiedShellVisual(page)).toEqual(newowVisual)

  await page.getByRole('tab', { name: '自由看盘' }).click()
  await expect(page).toHaveURL(/view=free/)
  await expect(page.locator('[data-detail-workspace="free"]')).toBeVisible()
  await expect(source).toHaveText(retainedSource)
  await expect(quote.locator('.quote-header__price strong')).toHaveText(retainedPrice)
  await expect(quote).toContainText('报价过时')
  expect(await unifiedShellVisual(page)).toEqual(newowVisual)
  assertNoUnexpectedRequests(state)
})

test('Free Range warm-up has a 1280 by 800 baseline and does not create a strategy marker', { tag: '@contract-alignment' }, async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 800 })
  await mockMarketDetail(page)
  await page.goto(freeJm)

  await enableRangeDetector(page)
  const workspace = page.locator('[data-detail-workspace="free"]')
  await expect(workspace).toHaveAttribute('data-range-detector-status', 'insufficient')
  await expect(workspace.locator('.free-workspace__hint')).toContainText('同合约／质量分段预热不足')
  await expect(workspace.locator('.free-workspace__hint')).toContainText('历史图形参考；加载更早数据可能修订箱体。')
  await expect(page.getByTestId('kline-shell')).toHaveAttribute('data-alert-marker-count', '0')
  await expect(page.getByTestId('kline-shell')).toHaveAttribute('data-rendered-marker-count', '0')
  await expect(page.getByTestId('kline-shell')).toHaveAttribute('data-chart-viewport-ready', 'true')
  await page.mouse.move(0, 0)
  await expect(page.locator('[data-detail-workspace="free"]')).toHaveScreenshot('market-detail-free-range-1280x800.png', {
    animations: 'disabled', caret: 'hide', maxDiffPixels: 400,
  })
})

test('Free Range warms the first visible Bar with at least 520 preceding same-segment Bars', { tag: '@contract-alignment' }, async ({ page }) => {
  const requests = await mockPagedFreeHistory(page)
  await page.goto(freeJm)

  await enableRangeDetector(page)
  await expect.poll(() => requests.filter(url => url.pathname.endsWith('/bars/page')).length).toBeGreaterThanOrEqual(3)
  const workspace = page.locator('[data-detail-workspace="free"]')
  await expect(workspace).toHaveAttribute('data-range-detector-status', 'ready')
  const firstVisible = await workspace.getAttribute('data-range-detector-visible-from')
  expect(firstVisible).not.toBeNull()
  expect(freeHistory(900).filter(bar => Date.parse(bar.bar_end) < Date.parse(firstVisible)).length).toBeGreaterThanOrEqual(520)
  await expect(workspace.locator('.free-workspace__hint')).toContainText('历史图形参考；加载更早数据可能修订箱体。')
  await expect(workspace.locator('.free-workspace__hint')).not.toContainText('预热不足')
  await expect(page.getByTestId('kline-shell')).toHaveAttribute('data-rendered-marker-count', '0')
})

test('Free discloses insufficient same-segment history and revisable Range graphics', { tag: '@contract-alignment' }, async ({ page }) => {
  await mockMarketDetail(page)
  await page.goto(freeJm)

  await enableRangeDetector(page)
  const workspace = page.locator('[data-detail-workspace="free"]')
  await expect(workspace).toHaveAttribute('data-range-detector-status', 'insufficient')
  await expect(workspace.locator('.free-workspace__hint')).toContainText('同合约／质量分段预热不足')
  await expect(workspace.locator('.free-workspace__hint')).toContainText('历史图形参考；加载更早数据可能修订箱体。')
  const diagnostics = workspace.locator('.chart-layer-diagnostics')
  await diagnostics.getByText('图层诊断', { exact: true }).click()
  const range = diagnostics.locator('.chart-layer-diagnostics__row').filter({ hasText: 'range_detector · 预热中' })
  await range.locator('summary').click()
  await expect(range).toContainText('warming_up')
  await expect(range).toContainText('range_detector_lux_v1')
})

test('Free selected Range reports missing input when no Bars are available', async ({ page }) => {
  await mockMarketDetail(page, { barsPage: () => ({ bars: [] }) })
  await page.goto(freeJm)
  await enableRangeDetector(page)
  const diagnostics = page.locator('[data-detail-workspace="free"] .chart-layer-diagnostics')
  await diagnostics.getByText('图层诊断', { exact: true }).click()
  await expect(diagnostics.getByText('range_detector · 缺少输入', { exact: true })).toHaveCount(1)
})

test('Free pagination keeps an away-from-latest viewport while prepending history', async ({ page }) => {
  const requests = await mockPagedFreeHistory(page, 600)
  await page.goto(freeJm)

  const chart = page.locator('.chart')
  await chart.scrollIntoViewIfNeeded()
  const chartBox = await chart.boundingBox()
  await page.mouse.move(chartBox.x + chartBox.width * 0.94, chartBox.y + chartBox.height * 0.5)
  await page.mouse.down()
  await page.mouse.move(chartBox.x + chartBox.width * 0.08, chartBox.y + chartBox.height * 0.5, { steps: 12 })
  await page.mouse.up()
  for (let index = 0; index < 2; index += 1) {
    await page.mouse.move(chartBox.x + chartBox.width * 0.08, chartBox.y + chartBox.height * 0.5)
    await page.mouse.down()
    await page.mouse.move(chartBox.x + chartBox.width * 0.94, chartBox.y + chartBox.height * 0.5, { steps: 12 })
    await page.mouse.up()
  }

  await expect.poll(() => requests.filter((url) => url.pathname.endsWith('/bars/page')).length).toBeGreaterThanOrEqual(2)
  await expect(page.getByRole('button', { name: '回到最新', exact: true })).toBeVisible()
})

test('Free keeps return-to-latest without restoring retired fullscreen controls', { tag: '@contract-alignment' }, async ({ page }) => {
  await mockPagedFreeHistory(page, 600)
  await page.goto(freeJm)

  const shell = page.getByTestId('kline-shell')
  await expect(shell).toHaveAttribute('data-chart-viewport-ready', 'true')
  const chart = page.locator('.chart')
  await chart.scrollIntoViewIfNeeded()
  const chartBox = await chart.boundingBox()
  for (let index = 0; index < 2; index += 1) {
    await page.mouse.move(chartBox.x + chartBox.width * 0.08, chartBox.y + chartBox.height * 0.5)
    await page.mouse.down()
    await page.mouse.move(chartBox.x + chartBox.width * 0.94, chartBox.y + chartBox.height * 0.5, { steps: 12 })
    await page.mouse.up()
  }
  const previous = await shell.getAttribute('data-visible-from')
  expect(previous).toBeTruthy()
  const latest = page.getByRole('button', { name: '回到最新', exact: true })
  await expect(latest).toHaveCount(1)
  await latest.click()
  await expect.poll(async () => Date.parse(await shell.getAttribute('data-visible-from'))).toBeGreaterThan(Date.parse(previous))

  await expect(page.getByRole('button', { name: '全屏图表', exact: true })).toHaveCount(0)
  await expect(page.getByRole('button', { name: '退出全屏', exact: true })).toHaveCount(0)
  expect(await page.evaluate(() => document.fullscreenElement)).toBeNull()
})

async function appVueModuleUrl(page) {
  // Reuse the app's Vite version URL so mounted probes share Vue's renderer state.
  return (await page.waitForFunction(() => performance.getEntriesByType('resource')
    .find(entry => new URL(entry.name).pathname === '/node_modules/.vite/deps/vue.js')?.name)).jsonValue()
}

test('shared K-line keeps its automatic target when earlier history arrives before frame stabilization', async ({ page }) => {
  await mockMarketDetail(page)
  await page.goto(freeJm)
  const vueUrl = await appVueModuleUrl(page)
  const nativeUrl = await (await page.waitForFunction(() => performance.getEntriesByType('resource')
    .find(entry => new URL(entry.name).pathname.endsWith('/lightweight-charts.js'))?.name)).jsonValue()
  const beforeFrame = await page.evaluate(async ({ vueUrl, nativeUrl }) => {
    const [{ createApp, h, nextTick, ref }, { createChart }, { default: KlineChart }, { DETAIL_CHART_SESSION, createDetailChartSession }] = await Promise.all([
      import(vueUrl), import(nativeUrl), import('/src/components/kline/KlineChart.vue'), import('/src/utils/detailChartSession.ts'),
    ])
    const root = document.createElement('div')
    root.style.width = '1200px'
    root.id = 'prepend-before-stable'
    document.body.append(root)
    let native
    const session = createDetailChartSession({ createChart(...args) { native = createChart(...args); return native } })
    const chart = ref(null)
    const start = Date.parse('2026-09-03T01:00:00Z')
    const bars = Array.from({ length: 30 }, (_, index) => ({
      time: new Date(start + index * 900_000).toISOString(), trading_day: '2026-09-03', physicalContract: 'JM2601',
      open: 100, high: 104, low: 99, close: 103, volume: 10, confirmed: true,
    }))
    const app = createApp({ render: () => h(KlineChart, { ref: chart, bars: bars.slice(10), seriesKind: 'actual_dominant' }) })
    app.provide(DETAIL_CHART_SESSION, session)
    app.mount(root)
    await nextTick()
    const readyBefore = root.querySelector('[data-chart-viewport-ready]').dataset.chartViewportReady
    const countBefore = session.length()
    chart.value.prependBars(bars.slice(0, 10))
    window.__prependBeforeStable = {
      read: () => native.timeScale().getVisibleLogicalRange(),
      stop: () => { app.unmount(); session.dispose(); root.remove() },
    }
    return { readyBefore, countBefore, countAfter: session.length(), userRange: session.viewport() }
  }, { vueUrl, nativeUrl })
  try {
    expect(beforeFrame).toEqual({ readyBefore: 'false', countBefore: 20, countAfter: 30, userRange: null })
    await expect(page.locator('#prepend-before-stable [data-chart-viewport-ready]')).toHaveAttribute('data-chart-viewport-ready', 'true')
    expect(await page.evaluate(() => window.__prependBeforeStable.read())).toEqual({ from: 9.5, to: 29.5 })
  } finally {
    await page.evaluate(() => window.__prependBeforeStable.stop())
  }
})

test('shared K-line focus retries an unresolved target and clears it on identity replacement', async ({ page }) => {
  await mockMarketDetail(page)
  await page.goto(freeJm)
  await page.evaluate(async vueUrl => {
    const { createApp, h, ref } = await import(vueUrl)
    const { default: MarketKlineStage } = await import('/src/components/market/detail/MarketKlineStage.vue')
    const bars = [
      { time: '2026-09-03T02:30:00Z', open: 100, high: 102, low: 99, close: 101, volume: 1000, openInterest: 2000 },
      { time: '2026-09-03T02:45:00Z', open: 101, high: 103, low: 100, close: 102, volume: 1001, openInterest: 2001 },
    ]
    const focus = ref('2026-09-03T00:00:00Z')
    const identity = ref('focus-a')
    const resolved = []
    const app = createApp({
      setup() {
        return () => h(MarketKlineStage, {
          bars,
          mutation: { kind: 'replace', bars },
          loading: false,
          error: null,
          period: '15m',
          seriesKind: 'actual_dominant',
          visibleMainIndicators: [],
          rangeDetectorSourceIdentity: 'focus-test',
          rangeDetectorAnchorTime: null,
          identityKey: identity.value,
          focusBarEnd: focus.value,
          onFocusResolved: (value) => resolved.push(value),
        })
      },
    })
    const host = document.createElement('div')
    host.id = 'focus-stage-contract'
    document.body.append(host)
    app.mount(host)
    window.__marketKlineFocusContract = { focus, identity, resolved, app }
  }, await appVueModuleUrl(page))

  await expect(page.locator('#focus-stage-contract').getByRole('button', { name: '回到最新', exact: true })).toHaveCount(0)
  await page.evaluate(() => { window.__marketKlineFocusContract.focus.value = '2026-09-03T02:45:00Z' })
  await expect(page.locator('#focus-stage-contract').getByRole('button', { name: '回到最新', exact: true })).toBeVisible()
  await expect.poll(() => page.evaluate(() => window.__marketKlineFocusContract.resolved)).toEqual(['2026-09-03T02:45:00Z'])
  await page.evaluate(() => {
    window.__marketKlineFocusContract.identity.value = 'focus-b'
    window.__marketKlineFocusContract.focus.value = null
  })
  await expect(page.locator('#focus-stage-contract').getByRole('button', { name: '回到最新', exact: true })).toHaveCount(0)
})

test('shared K-line focus also resolves an existing daily trading day', async ({ page }) => {
  await mockMarketDetail(page)
  await page.goto(freeJm)
  await page.evaluate(async vueUrl => {
    const { createApp, h } = await import(vueUrl)
    const { default: MarketKlineStage } = await import('/src/components/market/detail/MarketKlineStage.vue')
    const bars = [
      { time: '2026-09-01T07:00:00Z', trading_day: '2026-09-01', open: 100, high: 102, low: 99, close: 101, volume: 1000, openInterest: 2000 },
      { time: '2026-09-02T07:00:00Z', trading_day: '2026-09-02', open: 101, high: 103, low: 100, close: 102, volume: 1001, openInterest: 2001 },
    ]
    const resolved = []
    const app = createApp({
      setup() {
        return () => h(MarketKlineStage, {
          bars,
          mutation: { kind: 'replace', bars },
          loading: false,
          error: null,
          period: '1d',
          seriesKind: 'actual_dominant',
          visibleMainIndicators: [],
          rangeDetectorSourceIdentity: 'focus-daily-test',
          rangeDetectorAnchorTime: null,
          identityKey: 'focus-daily',
          focusBarEnd: '2026-09-02T07:00:00Z',
          onFocusResolved: (value) => resolved.push(value),
        })
      },
    })
    const host = document.createElement('div')
    host.id = 'focus-daily-stage-contract'
    document.body.append(host)
    app.mount(host)
    window.__marketKlineDailyFocusContract = { resolved, app }
  }, await appVueModuleUrl(page))

  await expect(page.locator('#focus-daily-stage-contract').getByRole('button', { name: '回到最新', exact: true })).toBeVisible()
  await expect.poll(() => page.evaluate(() => window.__marketKlineDailyFocusContract.resolved)).toEqual(['2026-09-02T07:00:00Z'])
})

test('Free explicit contract identity survives visible frequency selection and reload', async ({ page }) => {
  const requests = await mockMarketDetail(page, {
    barsPage: ({ url, symbol }) => url.searchParams.get('series_kind') === 'contract'
      ? { bars: [0, 1].map(index => ({ ...detailBar(symbol, index), physical_contract: 'JM2605' })) }
      : undefined,
  })
  await page.goto('/market/chart?symbol=jm&view=free&series_kind=contract&contract=JM2605&frequency=15m')
  await expect(page.locator('[data-detail-ready="true"]')).toBeVisible()
  const periods = page.getByRole('group', { name: '周期', exact: true })
  await periods.getByRole('button', { name: '60分钟', exact: true }).click()
  await expect.poll(() => new URL(page.url()).searchParams.get('frequency')).toBe('60m')
  await page.reload()
  await expect(page.locator('[data-detail-ready="true"]')).toBeVisible()
  expect(new URL(page.url()).searchParams.get('series_kind')).toBe('contract')
  expect(new URL(page.url()).searchParams.get('contract')).toBe('JM2605')
  await expect.poll(() => requests.some(url => (
    url.pathname.endsWith('/bars/page') && url.searchParams.get('series_kind') === 'contract'
    && url.searchParams.get('contract') === 'JM2605' && url.searchParams.get('frequency') === '60m'
  ))).toBe(true)
})

test('Free uses one visible frequency surface and the shared indicator controls', async ({ page }) => {
  await mockMarketDetail(page)
  await page.goto(freeJm)
  const periods = page.getByRole('group', { name: '周期', exact: true })
  await expect(periods).toHaveCount(1)
  await expect(periods.getByRole('button', { name: '15分钟', exact: true })).toHaveAttribute('aria-pressed', 'true')
  await expect(page.getByRole('button', { name: '15分钟', exact: true })).toHaveCount(1)
  await expect(page.getByRole('group', { name: '主图指标', exact: true })).toBeVisible()
  await expect(page.getByRole('tab', { name: '自由看盘', exact: true })).toHaveAttribute('aria-selected', 'true')
  await expect(page.getByLabel('指定合约')).toHaveCount(0)
})

test('Free migrates legacy continuous links and keeps 60-minute and daily navigation', async ({ page }) => {
  const requests = await mockMarketDetail(page)
  await page.goto('/market/chart?symbol=jm&view=free&series_kind=continuous&frequency=15m')
  await expect.poll(() => new URL(page.url()).searchParams.get('series_kind')).toBe('actual_dominant')
  await expect(page.getByText('已切换为真实主力序列', { exact: true })).toBeVisible()
  await expect(page.getByRole('button', { name: '主连', exact: true })).toHaveCount(0)
  const frequencyControls = page.getByRole('group', { name: '周期' })
  await frequencyControls.getByRole('button', { name: '60分钟', exact: true }).click()
  await expect.poll(() => new URL(page.url()).searchParams.get('frequency')).toBe('60m')
  await frequencyControls.getByRole('button', { name: '日线', exact: true }).click()
  await expect.poll(() => new URL(page.url()).searchParams.get('frequency')).toBe('1d')
  await expect.poll(() => requests.some(url => url.pathname.endsWith('/bars/page') && url.searchParams.get('frequency') === '1d')).toBe(true)
  expect(requests.some(url => url.searchParams.get('series_kind') === 'continuous')).toBe(false)
})

function studyBar(bar, source) {
  return {
    bar_end: bar.bar_end, trading_day: bar.trading_day, source,
    open: String(bar.open), high: String(bar.high), low: String(bar.low),
    close: String(bar.close), volume: String(bar.volume),
    source_bar_sha256: bar.source_bar_sha256 ?? 'c'.repeat(64),
  }
}

function chartStudyWire(bars, requestedStudies, point = () => ({ status: 'WARMING', values: null, diagnostic: 'LOOKBACK_REQUIRED' })) {
  return {
    schema_version: 'guiyi_market_chart_studies_v1', result_schema_version: 'guiyi_feature_result_v1',
    symbol: 'jm', series_kind: 'actual_dominant', contract: null, frequency: '15m',
    as_of: bars.at(-1).bar_end, source_revision: 'a'.repeat(64), unavailable_reason: null,
    segments: [{
      physical_contract: 'JM2601', segment_id: 'JM2601:2026-09-03', calculation_anchor: bars[0].bar_end,
      bars: bars.map(bar => studyBar(bar, 'canonical')),
      features: requestedStudies.split(',').map(study => ({
        study, formula_version: study === 'macd' ? 'talib_macd_12_26_9_v1' : `talib_${study}_v1`,
        backend_version: 'ta-lib:fixture', parameters_hash: 'b'.repeat(16),
        points: bars.map(point),
      })),
    }],
  }
}

test('Free restores enabled EMA preferences after reload', async ({ page }) => {
  await mockMarketDetail(page)
  const requests = []
  const bars = [detailBar('jm', 0, 100), detailBar('jm', 1, 101)]
  await page.route('**/api/v1/market/indicators/chart-window?**', route => {
    const params = new URL(route.request().url()).searchParams
    requests.push(Object.fromEntries(params))
    return route.fulfill({ json: chartStudyWire(bars, params.get('studies')) })
  })
  await page.goto(freeJm)

  const ema10 = page.getByRole('group', { name: '主图指标' }).getByRole('button', { name: /EMA10/ })
  await expect(ema10).toBeVisible()
  expect(requests).toHaveLength(0)
  await ema10.click()
  await expect(ema10).toHaveAttribute('aria-pressed', 'true')
  await expect.poll(() => requests.length).toBe(1)
  expect(requests[0]).toEqual({
    symbol: 'jm', series_kind: 'actual_dominant', frequency: '15m', profile: 'free',
    first: bars[0].bar_end, last: bars.at(-1).bar_end, count: '2', studies: 'ema10',
  })
  await page.reload()
  await expect(page.getByRole('group', { name: '主图指标' }).getByRole('button', { name: /EMA10/ })).toHaveAttribute('aria-pressed', 'true')
  await expect.poll(() => requests.length).toBe(2)
  expect(requests[1]).toEqual(requests[0])
})

test('Free recovers the newest EMA selection when a superseded load still occupies the worker', async ({ page }) => {
  await mockMarketDetail(page)
  const requests = []
  const bars = [detailBar('jm', 0, 100), detailBar('jm', 1, 101)]
  let releaseFirst
  await page.route('**/api/v1/market/indicators/chart-window?**', async route => {
    const studies = new URL(route.request().url()).searchParams.get('studies')
    requests.push(studies)
    if (studies === 'ema10') {
      await new Promise(resolve => { releaseFirst = resolve })
      await route.fulfill({ json: chartStudyWire(bars, studies) }).catch(() => {})
      return
    }
    if (requests.length === 2) {
      releaseFirst()
      return route.fulfill({ status: 503, json: { detail: { code: 'MARKET_CHART_STUDY_BUSY' } } })
    }
    return route.fulfill({ json: chartStudyWire(bars, studies) })
  })
  await page.goto(freeJm)

  const indicators = page.getByRole('group', { name: '主图指标' })
  await indicators.getByRole('button', { name: /EMA10/ }).click()
  await expect.poll(() => requests).toEqual(['ema10'])
  const recovered = page.waitForResponse(response => response.url().includes('/market/indicators/chart-window')
    && new URL(response.url()).searchParams.get('studies') === 'ema10,ema60' && response.ok())
  await indicators.getByRole('button', { name: /EMA60/ }).click()
  await recovered
  expect(requests).toEqual(['ema10', 'ema10,ema60', 'ema10,ema60'])
  await expect(page.getByText('当前行情窗口的所选指标暂不可用。')).toHaveCount(0)
})

test('Free BOLL restores on reload, requests only its bounded study and disposes when hidden', async ({ page }) => {
  const bars = freeHistory(20)
  await mockMarketDetail(page, { barsPage({ url }) {
    return url.searchParams.get('frequency') === '15m' ? { bars } : undefined
  } })
  const requests = []
  await page.route('**/api/v1/market/indicators/chart-window?**', route => {
    const params = new URL(route.request().url()).searchParams
    requests.push(Object.fromEntries(params))
    return route.fulfill({ json: chartStudyWire(bars, params.get('studies'), (_bar, index) => index < 19
      ? { status: 'WARMING', values: null, diagnostic: 'LOOKBACK_REQUIRED' }
      : { status: 'READY', values: { upper: 125, middle: 110, lower: 95 }, diagnostic: null }) })
  })
  await page.goto(freeJm)

  const boll = page.getByRole('button', { name: 'BOLL', exact: true })
  const chart = page.getByTestId('kline-shell')
  await expect(boll).toHaveAttribute('aria-pressed', 'false')
  await expect(chart).toHaveAttribute('data-boll-point-count', '0')
  expect(requests).toHaveLength(0)
  await boll.click()
  await expect(chart).toHaveAttribute('data-boll-point-count', '1')
  expect(requests).toHaveLength(1)
  expect(requests[0].studies).toBe('boll')
  expect(requests[0].count).toBe('20')
  const diagnostics = page.locator('.market-kline-stage .chart-layer-diagnostics')
  await diagnostics.getByText('图层诊断', { exact: true }).click()
  await diagnostics.getByText('boll · 就绪', { exact: true }).click()
  await expect(diagnostics).toContainText('talib_boll_v1')
  await page.reload()
  await expect(boll).toHaveAttribute('aria-pressed', 'true')
  await expect(chart).toHaveAttribute('data-boll-point-count', '1')
  expect(requests).toEqual([requests[0], requests[0]])
  await boll.click()
  await expect(chart).toHaveAttribute('data-boll-point-count', '0')
  await page.reload()
  await expect(boll).toHaveAttribute('aria-pressed', 'false')
  await expect(chart).toHaveAttribute('data-boll-point-count', '0')
  expect(requests).toHaveLength(2)
})

test('Free BOLL rejects an incompatible result schema and recovers on a fresh selection', async ({ page }) => {
  const bars = freeHistory(20)
  await mockMarketDetail(page, { barsPage({ url }) {
    return url.searchParams.get('frequency') === '15m' ? { bars } : undefined
  } })
  let calls = 0
  await page.route('**/api/v1/market/indicators/chart-window?**', route => {
    const wire = chartStudyWire(bars, 'boll', (_bar, index) => index < 19
      ? { status: 'WARMING', values: null, diagnostic: 'LOOKBACK_REQUIRED' }
      : { status: 'READY', values: { upper: 125, middle: 110, lower: 95 }, diagnostic: null })
    if (++calls === 1) wire.result_schema_version = 'future-feature-result'
    return route.fulfill({ json: wire })
  })
  await page.goto(freeJm)
  const boll = page.getByRole('button', { name: 'BOLL', exact: true })
  await boll.click()
  await expect(page.getByText('当前行情窗口的所选指标暂不可用。')).toBeVisible()
  const chart = page.getByTestId('kline-shell')
  await expect(chart).toHaveAttribute('data-boll-point-count', '0')
  await expect(chart.locator('canvas').first()).toBeVisible()
  const diagnostics = page.locator('.market-kline-stage .chart-layer-diagnostics')
  await diagnostics.getByText('图层诊断', { exact: true }).click()
  await diagnostics.getByText('boll · 指标目录不匹配', { exact: true }).click()
  await expect(diagnostics.getByText('MARKET_CHART_STUDY_SCHEMA_MISMATCH', { exact: true })).toBeVisible()
  await boll.click()
  await diagnostics.getByRole('button', { name: '刷新诊断' }).click()
  await expect(diagnostics.getByText('boll · 指标目录不匹配', { exact: true })).toHaveCount(0)
  await boll.click()
  await expect(chart).toHaveAttribute('data-boll-point-count', '1')
  await diagnostics.getByRole('button', { name: '刷新诊断' }).click()
  await expect(diagnostics.getByText('boll · 就绪', { exact: true })).toBeVisible()
  expect(calls).toBe(2)
})

test('Free charts verified completed BOLL and only the current tick preview, then clears the disconnected tail', async ({ page }) => {
  await installDetailFakeWebSocket(page)
  await mockMarketDetail(page, { live: true })
  const history = [detailBar('jm', 0, 100), detailBar('jm', 1, 101)]
  const completed = detailBar('jm', 2, 102)
  const day = completed.trading_day
  const contract = completed.physical_contract
  const point = bar => ({ status: 'READY', values: { upper: bar.close + 10, middle: bar.close, lower: bar.close - 10 }, diagnostic: null })
  const base = chartStudyWire(history, 'boll', point)
  const browserState = {
    symbol: 'jm', series_kind: 'actual_dominant', frequency: '15m', operational: true, phase: 'TRADING',
    trading_day: day, live_eligible: true, live_available: true, live_contract: contract,
    canonical_end: history.at(-1).bar_end, display_preview: true, after_market: {},
  }
  await page.route('**/api/v1/market/state?**', route => route.fulfill({ json: browserState }))
  let windowReads = 0
  await page.route('**/api/v1/market/indicators/chart-window?**', route => {
    windowReads++
    return route.fulfill({ json: base })
  })
  function segment(bar, source) {
    return {
      ...base.segments[0], bars: [studyBar(bar, source)],
      features: [{ ...base.segments[0].features[0], points: [point(bar)] }],
    }
  }
  const tailReads = []
  let seenActivity
  await page.route('**/api/v1/market/indicators/chart-tail?**', async route => {
    const params = new URL(route.request().url()).searchParams
    const query = Object.fromEntries(params)
    const activity = params.get('include_preview') === 'true' ? seenActivity : null
    const response = { ...base, segments: [segment(completed, 'completed_live')], tail_unavailable_reason: null,
      preview: activity ? { generation: activity.generation, observed_at: activity.observed_at,
        received_at: activity.received_at, segment: segment(activity.bar, 'active_preview') } : null }
    if (activity) {
      await new Promise(resolve => tailReads.push({ query, resume: resolve }))
    } else {
      tailReads.push({ query })
    }
    await route.fulfill({ json: response }).catch(() => {})
  })
  const send = data => page.evaluate(payload => {
    const socket = window.__marketDetailSockets.find(socket => socket.url.includes('/market/ws') && !socket.closed)
    socket.onmessage?.({ data: JSON.stringify(payload) })
  }, data)
  const activity = tick => ({
    contract, generation: 'generation-1',
    observed_at: `2026-09-03T03:01:0${tick}Z`, received_at: `2026-09-03T03:01:0${tick}Z`,
    bar: detailBar('jm', 3, 102 + tick),
  })
  const shell = page.getByTestId('kline-shell')
  await page.goto(freeJm)
  await expect.poll(() => page.evaluate(() => window.__marketDetailSockets.some(socket => socket.url.includes('/market/ws')))).toBe(true)
  await page.getByRole('button', { name: 'BOLL', exact: true }).click()
  await expect(shell).toHaveAttribute('data-boll-point-count', '2')
  await shell.evaluate(node => { window.__studyCanvas = node.querySelector('canvas') })
  await send({ type: 'snapshot', source: 'realtime', trading_day: day, contract, bars: [completed] })
  await expect(shell).toHaveAttribute('data-live-study-point-count', '1')
  await expect(shell).toHaveAttribute('data-boll-point-count', '3')
  expect(tailReads[0].query).toEqual({
    symbol: 'jm', series_kind: 'actual_dominant', frequency: '15m', profile: 'free', studies: 'boll',
    canonical_end: history.at(-1).bar_end, source_revision: base.source_revision,
    completed_through: completed.bar_end, include_preview: 'false',
  })

  seenActivity = activity(1)
  await send({ type: 'preview', quote: null, activity: seenActivity })
  await expect.poll(() => tailReads.length).toBe(2)
  for (const tick of [2, 3, 4]) {
    seenActivity = activity(tick)
    await send({ type: 'preview', quote: null, activity: seenActivity })
  }
  expect(tailReads).toHaveLength(2)
  tailReads[1].resume()
  await expect.poll(() => tailReads.length).toBe(3)
  await expect(shell).toHaveAttribute('data-preview-study-point-count', '0')
  tailReads[2].resume()
  await expect(shell).toHaveAttribute('data-preview-study-point-count', '1')
  await expect(shell).toHaveAttribute('data-boll-point-count', '3')

  seenActivity = activity(5)
  await send({ type: 'preview', quote: null, activity: seenActivity })
  await expect.poll(() => tailReads.length).toBe(4)
  await shell.evaluate(() => window.__marketDetailSockets.find(socket => socket.url.includes('/market/ws') && !socket.closed).close())
  tailReads[3].resume()
  await expect(shell).toHaveAttribute('data-preview-study-point-count', '0')
  await expect(shell).toHaveAttribute('data-live-study-point-count', '0')
  await expect(shell).toHaveAttribute('data-boll-point-count', '2')
  expect(await shell.evaluate(node => node.querySelector('canvas') === window.__studyCanvas)).toBe(true)
  expect(windowReads).toBe(1)
})

test('Free recovers each expired live-study seed while Canonical prices stay fixed', async ({ page }) => {
  await installDetailFakeWebSocket(page)
  await mockMarketDetail(page, { live: true })
  const bars = freeHistory(4)
  const history = bars.slice(0, 2)
  const live = bars.slice(2)
  const point = bar => ({ status: 'READY', values: { upper: bar.close + 10, middle: bar.close, lower: bar.close - 10 }, diagnostic: null })
  const base = chartStudyWire(history, 'boll', point)
  const revisions = ['a', 'b', 'c'].map(digit => digit.repeat(64))
  let windowReads = 0
  await page.route('**/api/v1/market/indicators/chart-window?**', route =>
    route.fulfill({ json: { ...base, source_revision: revisions[windowReads++] } }))
  const readRevisions = []
  await page.route('**/api/v1/market/indicators/chart-tail?**', route => {
    const params = new URL(route.request().url()).searchParams
    const revision = params.get('source_revision')
    readRevisions.push(revision)
    const last = params.get('completed_through')
    if (revision === revisions[0] || (revision === revisions[1] && last === live[1].bar_end)) {
      return route.fulfill({ status: 409, json: { detail: { code: 'MARKET_CHART_STUDY_BASE_EXPIRED' } } })
    }
    const completed = live.filter(bar => bar.bar_end <= last)
    return route.fulfill({ json: { ...base, source_revision: revision, segments: [{
      ...base.segments[0], bars: completed.map(bar => studyBar(bar, 'completed_live')),
      features: [{ ...base.segments[0].features[0], points: completed.map(point) }],
    }] } })
  })
  const send = data => page.evaluate(payload => {
    const socket = window.__marketDetailSockets.find(socket => socket.url.includes('/market/ws') && !socket.closed)
    socket.onmessage?.({ data: JSON.stringify(payload) })
  }, data)
  const shell = page.getByTestId('kline-shell')
  await page.goto(freeJm)
  await expect.poll(() => page.evaluate(() => window.__marketDetailSockets.some(socket => socket.url.includes('/market/ws')))).toBe(true)
  await page.getByRole('button', { name: 'BOLL', exact: true }).click()
  await expect(shell).toHaveAttribute('data-boll-point-count', '2')
  await send({ type: 'snapshot', source: 'realtime', trading_day: live[0].trading_day, contract: live[0].physical_contract, bars: [live[0]] })
  await expect(shell).toHaveAttribute('data-live-study-point-count', '1')
  await send({ type: 'bar', bar: live[1] })
  await expect(shell).toHaveAttribute('data-live-study-point-count', '2')
  await expect(shell).toHaveAttribute('data-boll-point-count', '4')
  expect(windowReads).toBe(3)
  expect(readRevisions).toEqual([revisions[0], revisions[1], revisions[1], revisions[2]])
})

test('Free can switch the existing THS auxiliary pane to independent TA-Lib MACD and back', async ({ page }) => {
  const bars = freeHistory(40)
  await mockMarketDetail(page, { barsPage: () => ({ bars }) })
  const requests = []
  await page.route('**/api/v1/market/indicators/chart-window?**', route => {
    const params = new URL(route.request().url()).searchParams
    requests.push(params.get('studies'))
    return route.fulfill({ json: chartStudyWire(bars, 'macd', () => ({
      status: 'READY', values: { dif: 1, dea: 0.5, histogram: 0.5 }, diagnostic: null,
    })) })
  })
  await page.goto(freeJm)
  const shell = page.getByTestId('kline-shell')
  const selector = page.getByRole('button', { name: 'TA-Lib MACD' })
  await expect(selector).toHaveAttribute('aria-pressed', 'false')
  await expect.poll(async () => Number(await shell.getAttribute('data-macd-point-count'))).toBeGreaterThan(0)
  await shell.evaluate(node => { window.__studyCanvas = node.querySelector('canvas') })
  expect(requests).toEqual([])
  await selector.click()
  await expect(selector).toHaveAttribute('aria-pressed', 'true')
  await expect(shell).toHaveAttribute('data-talib-macd-point-count', '40')
  await expect(shell).toHaveAttribute('data-macd-point-count', '0')
  await selector.click()
  await expect(shell).toHaveAttribute('data-talib-macd-point-count', '0')
  await expect.poll(async () => Number(await shell.getAttribute('data-macd-point-count'))).toBeGreaterThan(0)
  expect(await shell.evaluate(node => node.querySelector('canvas') === window.__studyCanvas)).toBe(true)
  expect(requests).toEqual(['macd'])
  await selector.click()
  await expect(selector).toHaveAttribute('aria-pressed', 'true')
  await page.reload()
  await expect(selector).toHaveAttribute('aria-pressed', 'true')
  await expect(shell).toHaveAttribute('data-talib-macd-point-count', '40')
})

test('Free clears a contract when the product changes and keeps HTDY preferences untouched', async ({ page }) => {
  const recursiveUpdates = []
  page.on('console', (message) => {
    if (message.text().includes('Maximum recursive updates exceeded')) recursiveUpdates.push(message.text())
  })
  await page.addInitScript(() => {
    localStorage.setItem('guiyi.market.detail.preferences.v1', JSON.stringify({
      version: 1, lastView: 'htdy',
      htdy: { seriesKind: 'continuous', frequency: '30m', optionalEmaIndicators: ['ema_60'], showRangeDetector: true },
      free: { seriesKind: 'actual_dominant', frequency: '15m', optionalEmaIndicators: [], showRangeDetector: false },
    }))
  })
  await mockMarketDetail(page)
  await page.goto('/market/chart?symbol=jm&view=free&series_kind=contract&contract=JM2605&frequency=15m')

  const productSearch = page.getByRole('combobox', { name: '搜索60品种' })
  await productSearch.fill('rb')
  await expect(page.getByRole('option', { name: /\bRB\b/ })).toBeVisible()
  await productSearch.press('Enter')
  await expect.poll(() => new URL(page.url()).searchParams.get('series_kind')).toBe('actual_dominant')
  expect(new URL(page.url()).searchParams.has('contract')).toBe(false)
  await expect(page.getByText('已切换品种，指定合约已清除并回到真实主力。')).toBeVisible()
  await enableRangeDetector(page)
  const preferences = await page.evaluate(() => JSON.parse(localStorage.getItem('guiyi.market.detail.preferences.v2')))
  expect(recursiveUpdates).toEqual([])
  expect(preferences.lastView).toBe('htdy')
  expect(preferences.htdy).toEqual({ seriesKind: 'actual_dominant', frequency: '30m', optionalEmaIndicators: ['ema_60'], showRangeDetector: true })
})

test('shared quote header exposes quote availability and display source', async ({ page }) => {
  await mockMarketDetail(page)
  await page.goto(freeJm)

  const quote = page.locator('[data-detail-section="quote"]')
  await expect(quote.getByText('报价可用', { exact: true })).toBeVisible()
  await expect(quote).toContainText('15分钟收盘')
  await expect(quote).toContainText('截至 2026-09-03 10:45 北京时间')
})

test('invalid identity fails closed and only recovers after an explicit click', async ({ page }) => {
  await mockMarketDetail(page)
  await page.goto('/market/chart?symbol=jm&view=free&series_kind=actual_dominant&frequency=2m')

  await expect(page.getByRole('heading', { name: '详情页地址无效' })).toBeVisible()
  expect(new URL(page.url()).searchParams.get('frequency')).toBe('2m')
  await page.getByRole('button', { name: '恢复安全设置' }).click()
  await expect(page.locator('[data-detail-ready="true"]')).toBeVisible()
  expect(new URL(page.url()).searchParams.get('frequency')).toBe('15m')
})

test('Free, HTDY, and SuBing remain isolated workspaces with only SuBing Event facts', { tag: '@contract-alignment' }, async ({ page }) => {
  const stored = { ...subingEvent('jm'), formula_version: 'subing-diagnostic-fixture' }
  const requests = await mockDetailDailyQuote(page, {
    alertEvents: ({ url }) => url.searchParams.get('rule_code') === 'subing_ths_alert_15m_v1' ? [stored] : [],
    alertRules: [subingRule()],
  })
  await page.goto(freeJm)
  await expect(page.locator('[data-detail-workspace="free"]')).toBeVisible()
  await expect(page.getByTestId('kline-shell')).toHaveAttribute('data-research-marker-count', '0')

  await page.goto('/market/chart?symbol=jm&view=htdy&series_kind=actual_dominant&frequency=15m')
  await expect(page.locator('[data-detail-ready="true"]')).toBeVisible()
  await expect(page.locator('[data-detail-workspace="htdy"]')).toBeVisible()
  await expect(page.getByText('实时信号统一记录于60分钟；当前周期保留指标图表。')).toBeVisible()
  await expect(page.locator('.observed-records')).toHaveCount(0)
  expect(requests.alertRequests.filter(({ url }) => url.searchParams.get('rule_code') === 'htdy_original_15m')).toHaveLength(0)
  await page.getByRole('group', { name: '周期', exact: true }).getByRole('button', { name: '60分钟', exact: true }).click()
  const htdyAudit = page.locator('[data-detail-workspace="htdy"] .observed-records')
  await expect(htdyAudit).toBeVisible()
  await htdyAudit.locator('summary').click()
  await expect(htdyAudit).toContainText('当前已加载图表范围未读到实际观察记录；不以历史重算补齐。')
  const htdyRequests = requests.alertRequests.filter(({ url }) => url.searchParams.get('rule_code') === 'htdy_original_15m')
  expect(htdyRequests.length).toBeGreaterThan(0)
  expect(htdyRequests.every(({ url }) => url.searchParams.get('frequency') === '60m')).toBe(true)

  await page.goto('/market/chart?symbol=jm&view=subing')
  await expect(page.locator('[data-detail-ready="true"]')).toBeVisible()
  await expect(page.locator('[data-detail-workspace="free"]')).toBeVisible()
  const subingAudit = page.locator('[data-detail-workspace="free"] .observed-records')
  await subingAudit.locator('summary').click()
  await expect(subingAudit).toContainText('首次事件仅在审计视图展示，不覆盖盘后 Canonical 历史')
  await expect(page.getByTestId('kline-shell')).toHaveAttribute('data-alert-marker-count', '1')
  const diagnostics = page.locator('.market-kline-stage .chart-layer-diagnostics')
  await diagnostics.getByText('图层诊断', { exact: true }).click()
  const source = diagnostics.locator('.chart-layer-diagnostics__row').filter({ hasText: 'alerts · 就绪' })
  await source.locator('summary').click()
  await expect(source).toContainText('alert-event:9')
  await expect(source).toContainText('subing-diagnostic-fixture')
  await expect(source).toContainText('2026-09-03T02:45:00.000Z')
  await expect(subingAudit.locator('tbody')).toContainText('2026-09-03 10:45')
  await expect(subingAudit.locator('tbody')).toContainText('买入观察')
  await expect(page.getByRole('button', { name: '参考记录', exact: true })).toHaveCount(0)
  expect(requests.alertRequests.every(({ method }) => method === 'GET')).toBe(true)
  expect(requests.newowRequests).toEqual([])
})

test('a deferred SuBing marker paint failure clears drawn provenance and keeps the stored event', async ({ page }) => {
  const errors = []
  page.on('pageerror', error => errors.push(error.message))
  await page.addInitScript(() => {
    const state = window.guiyiAlertPaintProbe = { failed: 0 }
    const fillText = CanvasRenderingContext2D.prototype.fillText
    CanvasRenderingContext2D.prototype.fillText = function (text, ...args) {
      if (text === 'S↑') {
        state.failed++
        throw new Error('injected deferred native marker text')
      }
      return fillText.call(this, text, ...args)
    }
  })
  await mockDetailDailyQuote(page, {
    alertEvents: ({ url }) => url.searchParams.get('rule_code') === 'subing_ths_alert_15m_v1' ? [subingEvent('jm')] : [],
    alertRules: [subingRule()],
  })
  await page.goto('/market/chart?symbol=jm&view=subing')
  const chart = page.getByTestId('kline-shell')
  await expect.poll(() => page.evaluate(() => window.guiyiAlertPaintProbe.failed)).toBeGreaterThan(0)
  await expect(chart).toHaveAttribute('data-rendered-marker-count', '0')
  await expect(chart).toHaveAttribute('data-alert-marker-count', '1')
  await expect(chart.locator('canvas').first()).toBeVisible()
  const diagnostics = page.locator('.market-kline-stage .chart-layer-diagnostics')
  await diagnostics.getByText('图层诊断', { exact: true }).click()
  await expect(diagnostics.getByText('display_markers · 渲染错误', { exact: true })).toBeVisible()
  const alerts = diagnostics.locator('.chart-layer-diagnostics__row').filter({ hasText: 'alerts · 渲染错误' })
  await alerts.locator('summary').click()
  await expect(alerts).toContainText('CHART_RENDERER_PAINT_FAILED')
  await expect(alerts).not.toContainText('alert-event:9')
  expect(errors).toEqual([])
})

test('SuBing omits removed disclosure cards and empty history for all runtime states', async ({ page }) => {
  let errorType = 'evaluation_warming_up'
  await mockDetailDailyQuote(page, {
    alertRules: [subingRule()],
    subingRuntimeRuleStatus: () => ({ error_type: errorType }),
  })
  for (const state of ['evaluation_warming_up', 'evaluation_failed']) {
    errorType = state
    await page.goto('/market/chart?symbol=jm&view=subing')
    await expect(page.locator('[data-detail-ready="true"]')).toBeVisible()
    const workspace = page.locator('[data-detail-workspace="free"]')
    await expect(workspace.locator('.observed-records__audit')).toBeVisible()
    await expect(workspace.locator('.detail-insight-deck')).toHaveCount(0)
    for (const title of ['最新已保存预警', '触发口径', '运行与通知']) {
      await expect(workspace.getByRole('button', {name: new RegExp(title)})).toHaveCount(0)
    }
    await expect(workspace.getByRole('tab', {name:'历史记录',exact:true})).toHaveCount(0)
  }
})

test('SuBing current MACD and immutable history remain usable on desktop and mobile', async ({ page }) => {
  await mockDetailDailyQuote(page, {
    barsPage: ({ url, symbol }) => url.searchParams.get('frequency') === '15m'
      ? { bars: Array.from({ length: 40 }, (_, index) => detailBar(symbol, index, 100 + index)) }
      : undefined,
    alertEvents: ({ url }) => url.searchParams.get('rule_code') === 'subing_ths_alert_15m_v1' ? [subingEvent('jm')] : [],
    alertRules: [subingRule()],
  })
  await page.goto('/market/chart?symbol=jm&view=subing')
  await expect.poll(async () => Number(await page.getByTestId('kline-shell').getAttribute('data-macd-point-count'))).toBeGreaterThan(30)
  await expect(page.getByText('MACD · MA21 金死叉', { exact: true })).toBeVisible()
  await expect(page.getByTestId('kline-shell')).toHaveAttribute('data-alert-marker-count', '1')
  for (const width of [1440, 390]) {
    await page.setViewportSize({ width, height: width === 390 ? 844 : 900 })
    await page.getByRole('button', { name: '预警记录', exact: true }).click()
    const history = page.locator('.observed-records tbody')
    await expect(history).toContainText('2026-09-03 10:45')
    await expect(history).toContainText('JM2601')
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
  }
})

test('SuBing has stable desktop and narrow viewport visuals with selectable history', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 })
  await mockDetailDailyQuote(page, {
    barsPage: ({ url, symbol }) => url.searchParams.get('frequency') === '15m'
      ? { bars: Array.from({ length: 40 }, (_, index) => detailBar(symbol, index, 100 + index)) }
      : undefined,
    alertEvents: ({ url }) => url.searchParams.get('rule_code') === 'subing_ths_alert_15m_v1' ? [subingEvent('jm')] : [],
    alertRules: [subingRule()],
  })
  await page.goto('/market/chart?symbol=jm&view=subing')
  const workspace = page.locator('[data-detail-workspace="free"]')
  await expect(workspace).toBeVisible()
  const chart = page.getByTestId('kline-shell')
  await chart.scrollIntoViewIfNeeded()
  for (const label of ['5分钟', '15分钟', '30分钟', '60分钟', '日线', '周线']) await expect(page.getByRole('button', { name: label, exact: true })).toBeVisible()
  await expect(page).toHaveScreenshot('market-detail-subing-1440x900.png', {
    animations: 'disabled', caret: 'hide', maxDiffPixels: 500,
  })

  await page.setViewportSize({ width: 390, height: 844 })
  await page.getByRole('button', { name: '预警记录', exact: true }).click()
  await expect(page.locator('.observed-records tbody')).toContainText('2026-09-03 10:45')
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true)
  await expect(page).toHaveScreenshot('market-detail-subing-390x844.png', {
    animations: 'disabled', caret: 'hide', maxDiffPixels: 500,
  })
})

test('SuBing layer toggles in Free without replacing the chart and preserves the stored Event detail', async ({ page }) => {
  const event = subingEvent('jm')
  event.subing_alignment = {
    status: 'PASS', policy_version: 'fixture-alignment', as_of: event.bar_end, observed_at: event.detected_at,
    periods: ['5m', '15m', '30m', '60m', '1d', '1w'].map(frequency => ({
      frequency, contract: event.contract, bar_end: event.bar_end,
      close: '1512.00', ema21: '1500.00', direction: 'LONG', reason: null,
    })),
  }
  const requests = await mockDetailDailyQuote(page, {
    alertEvents: ({ url }) => url.searchParams.get('rule_code') === 'subing_ths_alert_15m_v1' ? [event] : [],
    alertRules: [subingRule()],
  })
  await page.goto(freeJm)
  const chart = page.getByTestId('kline-shell')
  const toggle = page.getByRole('button', { name: '苏冰预警', exact: true })
  const records = page.getByRole('region', { name: '苏冰预警记录', exact: true })
  await expect(chart).toHaveAttribute('data-chart-viewport-ready', 'true')
  await expect(toggle).toHaveAttribute('aria-pressed', 'false')
  await expect(page.getByRole('tab', { name: '苏冰预警' })).toHaveCount(0)
  await expect(records).toHaveCount(0)
  expect(requests.alertRequests).toHaveLength(0)
  await chart.evaluate(node => { window.__freeChartWithSubing = node })
  await toggle.click()
  await expect(toggle).toHaveAttribute('aria-pressed', 'true')
  await expect(chart).toHaveAttribute('data-alert-marker-count', '1')
  await expect(page).toHaveURL(/view=free.*subing_alerts=1/)
  await page.getByRole('button', { name: '预警记录', exact: true }).click()
  await records.getByRole('button', { name: '定位图表', exact: true }).click()
  await records.getByRole('button', { name: '预警详情', exact: true }).click()
  const details = page.getByRole('dialog', { name: '苏冰预警详情' })
  await expect(details).toContainText('2026-09-03 10:45')
  await expect(details).toContainText('JM2601')
  await expect(details).toContainText('六周期同向')
  await expect(details.locator('tbody tr')).toHaveCount(6)
  await details.getByRole('button', { name: '关闭' }).click()
  await toggle.click()
  await expect(toggle).toHaveAttribute('aria-pressed', 'false')
  await expect(chart).toHaveAttribute('data-alert-marker-count', '0')
  await expect(records).toHaveCount(0)
  expect(await chart.evaluate(node => node === window.__freeChartWithSubing)).toBe(true)
})

test('SuBing consumes its exact AlertEvent focus once', async ({ page }) => {
  await mockDetailDailyQuote(page, {
    alertEvents: ({ url }) => url.searchParams.get('rule_code') === 'subing_ths_alert_15m_v1' ? [subingEvent('jm')] : [],
    alertRules: [subingRule()],
  })
  const focus = '2026-09-03T02:45:00.000Z'
  await page.goto(`/market/chart?symbol=jm&view=subing&focus_bar_end=${encodeURIComponent(focus)}`)
  await expect(page.locator('[data-detail-ready="true"]')).toBeVisible()
  await expect(page.getByTestId('kline-shell')).toHaveAttribute('data-alert-marker-count', '1')
  await expect(page.getByRole('button', { name: '苏冰预警', exact: true })).toHaveAttribute('aria-pressed', 'true')
  await expect(page).toHaveURL(/view=free.*subing_alerts=1/)
  await expect.poll(() => new URL(page.url()).searchParams.has('focus_bar_end')).toBe(false)
})

test('SuBing focus remains visible after viewport readiness settles', async ({ page }) => {
  await mockDetailDailyQuote(page, {
    barsPage: ({ url, symbol }) => url.searchParams.get('frequency') === '15m'
      ? { bars: Array.from({ length: 600 }, (_, index) => detailBar(symbol, index, 100 + index)) }
      : undefined,
    alertEvents: ({ url }) => url.searchParams.get('rule_code') === 'subing_ths_alert_15m_v1' ? [subingEvent('jm')] : [],
    alertRules: [subingRule()],
  })
  const focus = '2026-09-03T02:45:00.000Z'
  await page.goto(`/market/chart?symbol=jm&view=subing&focus_bar_end=${encodeURIComponent(focus)}`)
  await expect(page.getByTestId('kline-shell')).toHaveAttribute('data-chart-viewport-ready', 'true')
  await expect.poll(() => new URL(page.url()).searchParams.has('focus_bar_end')).toBe(false)
  const range = await page.getByTestId('kline-shell').evaluate((element) => {
    const instance = element.__vueParentComponent
    return instance?.setupState?.chart?.timeScale().getVisibleLogicalRange() ?? null
  })
  expect(range).not.toBeNull()
  expect(range.from).toBeLessThanOrEqual(1)
  expect(range.to).toBeGreaterThanOrEqual(1)
  expect(range.to - range.from).toBeLessThan(100)
})

test('HTDY keeps seven historical periods but only 60m resolves immutable Event focus', async ({ page }) => {
  const cases = [
    ['1m', '2026-09-03T02:30:00.000Z', '2026-09-03'],
    ['5m', '2026-09-03T02:30:00.000Z', '2026-09-03'],
    ['15m', '2026-09-03T02:30:00.000Z', '2026-09-03'],
    ['30m', '2026-09-03T02:30:00.000Z', '2026-09-03'],
    ['60m', '2026-09-03T02:30:00.000Z', '2026-09-03'],
    ['1d', '2026-07-02T02:45:00.000Z', '2026-07-02', '2026-07-02T02:46:00.000Z'],
    ['1w', '2026-07-08T02:45:00.000Z', '2026-07-08', '2026-07-08T02:46:00.000Z'],
  ]
  let currentCase = null
  const requests = await mockMarketDetail(page, {
    barsPage: ({ url, symbol }) => {
      const frequency = url.searchParams.get('frequency')
      if (frequency === '1d' || frequency === '1w') {
        const total = frequency === '1w' ? 10 : 60
        return { bars: Array.from({ length: total }, (_, index) => {
          const day = new Date(Date.UTC(2026, 6, 1 + index * (frequency === '1w' ? 7 : 1))).toISOString().slice(0, 10)
          return { ...detailBar(symbol, index, 100 + index), bar_end: `${day}T07:00:00.000Z`, trading_day: day }
        }) }
      }
      return { bars: Array.from({ length: 60 }, (_, index) => detailBar(symbol, index, 100 + index)) }
    },
    alertEvents: () => currentCase ? [htdyEvent('jm', currentCase[0], currentCase[1], currentCase[2], currentCase[3])] : [],
  })
  for (const [frequency, focus, tradingDay, detectedAt] of cases) {
    currentCase = [frequency, focus, tradingDay, detectedAt]
    const beforeReads = requests.alertRequests.filter(({ url }) => url.pathname.endsWith('/events')).length
    await page.goto(`/market/chart?symbol=jm&view=htdy&series_kind=actual_dominant&frequency=${frequency}&focus_bar_end=${encodeURIComponent(focus)}`)
    await expect(page.locator('[data-detail-ready="true"]')).toBeVisible()
    await expect(page.getByTestId('kline-shell')).toBeVisible()
    expect(new URL(page.url()).searchParams.get('frequency')).toBe(frequency)
    if (frequency === '60m') {
      await page.locator('.observed-records__audit summary').click()
      await expect(page.locator('.observed-records__table')).toContainText('买入观察')
      await expect(page.getByTestId('kline-shell')).toHaveAttribute('data-alert-marker-count', '1')
    } else {
      await expect(page.getByText('实时信号统一记录于60分钟；当前周期保留指标图表。')).toBeVisible()
      await expect(page.locator('.observed-records')).toHaveCount(0)
      await expect(page.getByTestId('kline-shell')).toHaveAttribute('data-alert-marker-count', '0')
      await page.waitForTimeout(100)
      expect(requests.alertRequests.filter(({ url }) => url.pathname.endsWith('/events'))).toHaveLength(beforeReads)
    }
    await expect.poll(() => new URL(page.url()).searchParams.has('focus_bar_end')).toBe(false)
  }
  const eventRequests = requests.alertRequests.filter(({ url }) => url.pathname.endsWith('/events'))
  expect(eventRequests.length).toBeGreaterThanOrEqual(1)
  expect(new Set(eventRequests.map(({ url }) => url.searchParams.get('frequency')))).toEqual(new Set(['60m']))
  expect(eventRequests.every(({ url }) => url.searchParams.get('rule_code') === 'htdy_original_15m')).toBe(true)
  expect(requests.alertRequests.every(({ method }) => method !== 'PUT')).toBe(true)

  const before = eventRequests.length
  currentCase = ['60m', '2026-09-03T02:30:00.000Z', '2026-09-03']
  await page.goto('/market/chart?symbol=jm&view=htdy&series_kind=continuous&frequency=60m')
  await expect(page.locator('[data-detail-ready="true"]')).toBeVisible()
  await expect.poll(() => requests.alertRequests.filter(({ url }) => url.pathname.endsWith('/events')).length).toBeGreaterThan(before)
  const beforeContract = requests.alertRequests.filter(({ url }) => url.pathname.endsWith('/events')).length
  await page.goto('/market/chart?symbol=jm&view=htdy&series_kind=contract&contract=JM2601&frequency=60m')
  await expect(page.locator('[data-detail-ready="true"]')).toBeVisible()
  expect(requests.alertRequests.filter(({ url }) => url.pathname.endsWith('/events'))).toHaveLength(beforeContract)
})

test('HTDY keeps last successful immutable Event evidence when a later Event refresh fails', async ({ page }) => {
  await page.clock.install({ time: new Date('2026-09-03T03:00:00.000Z') })
  let eventCalls = 0
  await mockMarketDetail(page, {
    alertEvents: () => (++eventCalls === 1 ? [htdyEvent('jm', '60m')] : 'error'),
  })
  await page.goto('/market/chart?symbol=jm&view=htdy&series_kind=actual_dominant&frequency=60m')
  await expect(page.getByTestId('kline-shell')).toHaveAttribute('data-alert-marker-count', '1')
  await expect(page.locator('.observed-records__audit summary')).toBeVisible()
  expect(eventCalls).toBe(1)
  await page.clock.runFor(30_000)
  await expect.poll(() => eventCalls).toBe(2)
  await expect(page.getByTestId('kline-shell')).toHaveAttribute('data-alert-marker-count', '1')
  await page.locator('.observed-records__audit summary').click()
  await expect(page.locator('.observed-records__table')).toContainText('买入观察')
  await expect(page.locator('.observed-records__table')).toContainText('2026-09-03 10:45 北京时间')
  await expect(page.locator('.observed-records__audit')).toContainText('实际预警读取未完成或失败')
})

test('HTDY focus resolves and keyboard product selection stays in the unified identity', async ({ page }) => {
  await mockMarketDetail(page)
  await page.goto('/market/chart?symbol=jm&overlay=htdy&series_kind=actual_dominant&frequency=30m&focus_bar_end=2026-09-03T02%3A30%3A00Z')
  await expect.poll(() => new URL(page.url()).searchParams.has('focus_bar_end')).toBe(false)
  await page.getByRole('combobox', { name: '搜索60品种' }).focus()
  const symbol = page.getByRole('combobox', { name: '搜索60品种' })
  await expect(symbol).toBeFocused()
  await symbol.fill('rb')
  await symbol.press('Enter')
  await expect.poll(() => new URL(page.url()).searchParams.get('symbol')).toBe('rb')
  expect(new URL(page.url()).searchParams.get('view')).toBe('htdy')
  expect(new URL(page.url()).searchParams.get('frequency')).toBe('30m')
  await expect(page.getByText('返回旧版详情')).toHaveCount(0)
})

test('a late JM response cannot overwrite a newer RB identity', async ({ page }) => {
  await mockMarketDetail(page, { researchDelayMs: { jm: 400 } })
  await page.goto(freeJm)
  await navigateClient(page, '/market/chart?symbol=rb&view=free&series_kind=actual_dominant&frequency=15m')

  const shell = page.locator('[data-detail-ready="true"]')
  await expect(shell.getByText('螺纹钢', { exact: true }).first()).toBeVisible()
  await expect(shell.getByText('201', { exact: true })).toBeVisible()
  await page.waitForTimeout(500)
  await expect(shell.getByText('螺纹钢', { exact: true }).first()).toBeVisible()
  await expect(shell.getByText('201', { exact: true })).toBeVisible()
})

test('leaving the Free shell closes its live series resource', async ({ page }) => {
  await installDetailFakeWebSocket(page)
  await mockMarketDetail(page, { live: true })
  await page.route('**/api/v1/market/newow/strategy-detail**', route => route.abort('blockedbyclient'))
  await page.goto(freeJm)

  await expect(page.locator('[data-detail-ready="true"]')).toBeVisible()
  await expect.poll(() => page.evaluate(() => (
    window.__marketDetailSockets?.filter((socket) => socket.url.includes('/api/v1/market/ws') && !socket.closed).length ?? 0
  ))).toBeGreaterThan(0)

  await navigateClient(page, '/market/chart?symbol=jm&view=newow&strategy=trend&series_kind=actual_dominant&frequency=1d')
  await expect(page.locator('[data-detail-workspace="newow"]')).toBeVisible()
  await expect.poll(() => page.evaluate(() => (
    window.__marketDetailSockets
      ?.filter((socket) => socket.url.includes('/api/v1/market/ws'))
      .every((socket) => socket.closed) ?? false
  ))).toBe(true)
})

test('390px shell shows inline market facts and does not invent history', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 })
  await mockMarketDetail(page)
  await page.goto(freeJm)
  await expect(page.getByText('OHLCV · 15分钟收盘', { exact: true })).toBeVisible()
  await expect(page.getByText('报价可用', { exact: true })).toBeVisible()
  for (const name of ['开', '高', '低', '成交量', '持仓量']) await expect(page.getByRole('term').filter({ hasText: new RegExp(`^${name}$`) })).toBeVisible()
  await expect(page.getByRole('button', { name: /更多行情数据/ })).toHaveCount(0)
  await expect(page.getByRole('button', { name: '历史记录' })).toHaveCount(0)
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true)
  await expect(page.locator('[data-detail-workspace="free"]')).toHaveScreenshot('market-detail-free-390.png', {
    animations: 'disabled', caret: 'hide', maxDiffPixels: 400,
  })
})

test('market facts dialog closes when its identity changes', async ({ page }) => {
  await mockMarketDetail(page)
  await page.goto(freeJm)

  await page.evaluate(async vueUrl => {
    const { createApp, h, ref } = await import(vueUrl)
    const { default: MarketFactsDialog } = await import('/src/components/market/detail/MarketFactsDialog.vue')
    const host = document.createElement('div')
    host.id = 'market-facts-dialog-browser-contract'
    document.body.append(host)
    const open = ref(true)
    const identity = ref('free:jm:actual_dominant:15m')
    createApp({
      setup: () => () => h(MarketFactsDialog, {
        open: open.value,
        title: '行情数据详情测试',
        identityKey: identity.value,
        onClose: () => { open.value = false },
      }),
    }).mount(host)
    window.__changeMarketFactsIdentity = () => { identity.value = 'free:rb:actual_dominant:15m' }
  }, await appVueModuleUrl(page))

  const dialog = page.getByRole('dialog', { name: '行情数据详情测试' })
  await expect(dialog).toBeVisible()
  await page.evaluate(() => window.__changeMarketFactsIdentity())
  await expect(dialog).not.toBeVisible()
})

test('mobile history drawer traps focus, closes with Escape, and restores its trigger', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 })
  await mockMarketDetail(page)
  await page.goto(freeJm)
  await page.evaluate(async vueUrl => {
    const { createApp, h, ref } = await import(vueUrl)
    const { default: MarketDetailDrawer } = await import('/src/components/market/detail/MarketDetailDrawer.vue')
    const host = document.createElement('div')
    host.id = 'drawer-browser-contract'
    document.body.append(host)
    const open = ref(false)
    const app = createApp({
      setup() {
        return () => h('div', [
          h('button', { id: 'drawer-trigger', onClick: () => { open.value = true } }, '打开历史'),
          h(MarketDetailDrawer, {
            open: open.value,
            title: '历史记录',
            onClose: () => { open.value = false },
          }, { default: () => h('button', { id: 'drawer-action' }, '历史项') }),
        ])
      },
    })
    app.mount(host)
    window.__marketDetailDrawerContractApp = app
  }, await appVueModuleUrl(page))

  const trigger = page.locator('#drawer-trigger')
  await trigger.click()
  const dialog = page.getByRole('dialog', { name: '历史记录' })
  await expect(dialog).toBeVisible()
  await expect(page.getByRole('button', { name: '关闭' })).toBeFocused()
  await page.locator('#drawer-action').focus()
  await page.keyboard.press('Tab')
  await expect(page.getByRole('button', { name: '关闭' })).toBeFocused()
  await page.keyboard.press('Escape')
  await expect(dialog).toHaveCount(0)
  await expect(trigger).toBeFocused()
})

for (const width of [1440, 390]) {
  test(`unified migrated Free preview and keyboard at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 })
    await mockMarketDetail(page, { barsPage() {
      const bars = Array.from({ length: 300 }, (_, index) => {
        const close = 100 + index * 0.03 + Math.sin(index / 9) * 5 + Math.sin(index / 3) * 1.5
        const open = close + Math.cos(index / 4) * 1.2
        return { ...detailBar('jm', index, close), open, high: Math.max(open, close) + 0.8, low: Math.min(open, close) - 0.8 }
      })
      return { bars, page: { has_more_before: false, next_before: null } }
    } })
    await page.goto('/market/chart?symbol=jm&series_kind=contract&contract=JM2601&frequency=60m')
    await expect(page.locator('[data-detail-ready="true"]')).toBeVisible()
    expect(new URL(page.url()).searchParams.get('contract')).toBe('JM2601')
    await page.getByRole('combobox', { name: '搜索60品种' }).focus()
    await page.keyboard.press('ArrowDown')
    await expect(page.getByRole('combobox', { name: '搜索60品种' })).toBeFocused()
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true)
    await expect(page.getByTestId('kline-shell')).toHaveAttribute('data-chart-viewport-ready', 'true')
    await page.locator('[data-detail-section="topbar"]').scrollIntoViewIfNeeded()
    await page.screenshot({ path: `/tmp/market-convergence-free-${width}-top.png`, fullPage: true })
    await page.getByTestId('kline-shell').scrollIntoViewIfNeeded()
    await page.screenshot({ path: `/tmp/market-convergence-free-${width}.png`, fullPage: true })
  })
}

test('unavailable bars still permit keyboard product recovery inside the unified page', async ({ page }) => {
  await mockMarketDetail(page)
  await page.route('**/api/v1/market/bars/page**', async route => {
    await route.fulfill({ status: 409, json: { detail: { code: 'QUERY_WINDOW_EMPTY' } } })
  })
  await page.goto(freeJm)
  await expect(page.getByText('行情事实不可用', { exact: true })).toBeVisible()
  await page.getByRole('combobox', { name: '搜索60品种' }).focus()
  const symbol = page.getByRole('combobox', { name: '搜索60品种' })
  await expect(symbol).toBeFocused()
  await symbol.fill('rb')
  await symbol.press('Enter')
  await expect.poll(() => new URL(page.url()).searchParams.get('symbol')).toBe('rb')
  expect(new URL(page.url()).searchParams.get('view')).toBe('free')
})

test('product selection closes once, keeps focus, and reopens only after a fresh user focus', async ({ page }) => {
  await mockMarketDetail(page)
  await page.goto(freeJm)
  await page.getByRole('combobox', { name: '搜索60品种' }).focus()
  const productSearch = page.getByRole('combobox', { name: '搜索60品种' })
  await productSearch.fill('rb')
  await page.getByRole('option', { name: /螺纹钢 RB/ }).click()
  await expect.poll(() => new URL(page.url()).searchParams.get('symbol')).toBe('rb')
  await expect(productSearch).toBeFocused()
  await expect(page.getByRole('listbox', { name: '搜索60品种' })).toHaveCount(0)
  await productSearch.blur()
  await productSearch.focus()
  await expect(page.getByRole('listbox', { name: '搜索60品种' })).toBeVisible()
})

test('cancelled older migration cannot activate its identity after a newer route', async ({ page }) => {
  const requests = await mockMarketDetail(page)
  await page.goto('/market/chart?symbol=rb&view=free&series_kind=actual_dominant&frequency=15m')
  await expect(page.locator('[data-detail-ready="true"]')).toBeVisible()
  await page.evaluate(async () => {
    const { router } = await import('/src/app/router.ts')
    window.__releaseMigration = null
    router.beforeEach(to => {
      if (to.query.symbol === 'jm' && to.query.view === 'free') return new Promise(resolve => { window.__releaseMigration = resolve })
    })
    await router.push('/market/chart?symbol=jm&frequency=15m')
  })
  await expect.poll(() => page.evaluate(() => typeof window.__releaseMigration)).toBe('function')
  await navigateClient(page, '/market/chart?symbol=rb&view=free&series_kind=actual_dominant&frequency=60m')
  await page.evaluate(() => window.__releaseMigration(true))
  await expect(page.locator('[data-detail-ready="true"]')).toBeVisible()
  expect(new URL(page.url()).searchParams.get('symbol')).toBe('rb')
  await expect(page.locator('.detail-topbar__name')).toHaveText('螺纹钢')
  expect(requests.filter(url => url.pathname.endsWith('/bars/page') && url.searchParams.get('symbol') === 'jm')).toHaveLength(0)
})


for (const view of ['htdy', 'free']) {
  for (const width of [1188, 390]) {
    test(`shared price and period toolbar ${view} width ${width}`, async ({ page }) => {
      await page.setViewportSize({ width, height: 900 })
      await installNewowProductFixtures(page)
      await page.route('**/api/v1/market/newow/strategy-detail**', route => {
        const url = new URL(route.request().url())
        if (url.searchParams.get('section') !== 'chart') return route.fallback()
        return route.fulfill({ json: toolbarChartEnvelope(url) })
      })
      await page.goto(`/market/chart?symbol=rb&view=${view}&series_kind=actual_dominant&frequency=60m`)
      const toolbar = page.getByLabel('主图参考价格', { exact: true })
      await expect(toolbar).toHaveCount(1)
      await expect(page.locator('.detail-view-nav .chart-reference-toolbar')).toHaveCount(0)
      await expect(page.locator(`[data-detail-workspace] .chart-reference-toolbar`)).toHaveCount(1)
      if (view === 'htdy') {
        const layout = await page.locator('.htdy-workspace').evaluate(el => {
          const surface = el.querySelector('.htdy-workspace__chart-surface')
          const toolbar = surface.querySelector('.chart-reference-toolbar').getBoundingClientRect()
          const chart = surface.children[1].getBoundingClientRect()
          const source = el.querySelector('.htdy-workspace__source').getBoundingClientRect()
          return { sourceBefore: source.bottom <= toolbar.top, gap: chart.top - toolbar.bottom }
        })
        expect(layout.sourceBefore).toBe(true)
        expect(Math.abs(layout.gap)).toBeLessThanOrEqual(1)
      }
      await expect(toolbar).toContainText('目标价: 3600.00')
      await expect(toolbar).toContainText('吸筹价: 3400.00')
      const periods = toolbar.getByRole('group', { name: '周期', exact: true })
      await expect(periods.getByRole('button', { name: '1分钟', exact: true })).toHaveCount(view === 'free' ? 1 : 0)
      const selected = periods.getByRole('button', { name: '60分钟', exact: true })
      await expect(selected).toHaveAttribute('aria-pressed', 'true')
      const colors = await selected.evaluate(el => ({ background: getComputedStyle(el).backgroundColor, height: getComputedStyle(el).height }))
      expect(colors.background).toBe('rgb(255, 255, 255)')
      expect(colors.height).toBe('22px')
      expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
      await periods.getByRole('button', { name: '5分钟', exact: true }).click()
      await expect.poll(() => new URL(page.url()).searchParams.get('frequency')).toBe('5m')
      await expect(toolbar).toContainText('目标价: 3600.00')
    })
  }
}


for (const width of [1188, 390]) {
  test(`chart toolbar survives client-side strategy roundtrip width ${width}`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 })
    await installNewowProductFixtures(page)
    await page.goto('/market/chart?symbol=rb&view=htdy&series_kind=actual_dominant&frequency=60m')
    const toolbar = page.locator('[data-detail-workspace] .chart-reference-toolbar')
    for (const [view, label] of [['htdy','火天大有'],['free','自由看盘'],['htdy','火天大有']]) {
      await page.getByRole('tab', { name: label, exact: true }).click()
      await expect(page.locator(`[data-detail-workspace="${view}"] .chart-reference-toolbar`)).toBeVisible()
      await expect(toolbar).toHaveCount(1)
      await expect(toolbar.getByRole('button', { name:'60分钟', exact:true })).toHaveAttribute('aria-pressed','true')
    }
    await page.goBack()
    await expect(page.locator('[data-detail-workspace="free"] .chart-reference-toolbar')).toBeVisible()
    await page.goForward()
    await expect(page.locator('[data-detail-workspace="htdy"] .chart-reference-toolbar')).toBeVisible()
    await page.reload()
    await expect(page.locator('[data-detail-workspace="htdy"] .chart-reference-toolbar')).toBeVisible()
  })
}

function toolbarChartEnvelope(url, target = '3600') {
  const raw = buildNewowSplitFixtureEnvelopeForTest(url)
  const value = raw.chart.value, bar = value.bars.at(-1)
  value.price_reference = {
    surface: 'chart_legend', frequency: raw.meta.identity.frequency, as_of: raw.meta.as_of,
    anchor_bar_end: bar.bar_end, physical_contract: bar.physical_contract,
    segment_id: bar.segment_id, calculation_segment_id: bar.calculation_segment_id,
    input_sha256: 'a'.repeat(64), formula_version: 'newow_chart_legend_hhv_llv10_page_v1',
    adapter_version: 'newow_chart_price_projection_v1',
    target: { raw: target, display: Number(target).toFixed(2), status: { status: 'ready', evidence_status: 'ACTIVE_CODE_VERIFIED', reason_code: null } },
    absorb: { raw: '3400', display: '3400.00', status: { status: 'ready', evidence_status: 'ACTIVE_CODE_VERIFIED', reason_code: null } },
  }
  return raw
}

test('Newow after-market toolbar shows verified chart prices for the selected period', async ({ page }) => {
  await installNewowProductFixtures(page)
  await page.route('**/api/v1/market/newow/historical-chart?*', route => route.fulfill({
    status: 409, json: { detail: { code: 'NEWOW_HISTORICAL_SNAPSHOT_UNAVAILABLE' } },
  }))
  await page.route('**/api/v1/newow/backtests/**', route => route.fulfill({ json: { result: null, last_attempt: null } }))
  await page.route('**/api/v1/market/newow/strategy-detail**', route => {
    const url = new URL(route.request().url())
    if (url.searchParams.get('section') !== 'chart') return route.fallback()
    return route.fulfill({ json: toolbarChartEnvelope(url, url.searchParams.get('frequency') === '15m' ? '3600' : '3800') })
  })
  await page.goto('/market/chart?view=newow&symbol=rb&strategy=trend&newow_source=after-market&series_kind=actual_dominant&frequency=15m')
  const toolbar = page.getByLabel('主图参考价格', { exact: true })
  await expect(page.getByTestId('kline-shell').locator('canvas').first()).toBeVisible()
  await expect(page.locator('.market-kline-stage .chart-layer-diagnostics')).toHaveCount(0)
  await expect(page.getByRole('button', { name: '自动衔接', exact: true })).toHaveCount(0)
  await expect(page.getByRole('button', { name: 'Canonical 历史复算', exact: true })).toHaveCount(0)
  const panes = page.getByRole('group', { name: '切换首个副图' })
  const shell = page.getByTestId('kline-shell')
  const paneLayout = () => panes.evaluate(element => {
    const row = element.closest('tr')
    const nativeRows = Array.from(row.parentElement.children).filter(item => item.querySelector('canvas'))
    const [main, auxiliary] = nativeRows
    const bounds = row.getBoundingClientRect()
    const canvas = row.closest('.tv-lightweight-charts').getBoundingClientRect()
    return {
      afterMain: main.getBoundingClientRect().bottom <= bounds.top,
      beforeAuxiliary: bounds.bottom <= auxiliary.getBoundingClientRect().top,
      timeAxisFits: nativeRows.at(-1).getBoundingClientRect().bottom <= canvas.bottom + 1,
    }
  })
  await expect.poll(paneLayout).toEqual({ afterMain: true, beforeAuxiliary: true, timeAxisFits: true })
  await panes.getByRole('button', { name: '主力控盘', exact: true }).click()
  await expect(shell.locator('[data-workstation-pane]').first()).toContainText('主力控盘')
  await panes.getByLabel('添加副图对照').selectOption('up_down_energy')
  await expect(shell.locator('[data-workstation-pane]').nth(1)).toContainText('涨跌动能')
  await expect.poll(paneLayout).toEqual({ afterMain: true, beforeAuxiliary: true, timeAxisFits: true })
  if (process.env.VITE_GUIYI_MARKET_FOUNDATION !== '1') {
    const archive = page.locator('[data-saved-newow-chart-status="unavailable"]')
    await expect(archive).toContainText('当前预览未启用牛哇盘后归档。')
    await expect(page.getByText(/正在读取盘后归档/)).toHaveCount(0)
  }
  await expect(toolbar).toContainText('目标价: 3600.00')
  await expect(toolbar).toContainText('吸筹价: 3400.00')
  await expect(toolbar).toContainText('参考行情截至')
  await toolbar.getByRole('button', { name: '30分钟', exact: true }).click()
  await expect(toolbar).toContainText('目标价: 3800.00')
})


test('chart toolbar remains usable through delayed prices, rapid switching and stale responses', async ({ page }) => {
  await installNewowProductFixtures(page)
  let release, started, finished
  const gate = new Promise(resolve => { release = resolve })
  const requestStarted = new Promise(resolve => { started = resolve })
  const requestFinished = new Promise(resolve => { finished = resolve })
  await page.route('**/api/v1/market/newow/strategy-detail**', async route => {
    const url = new URL(route.request().url())
    if (url.searchParams.get('section') !== 'chart') return route.fallback()
    if (url.searchParams.get('frequency') === '5m') {
      started(); await gate
      try { await route.fulfill({ json: toolbarChartEnvelope(url, '3700') }) } finally { finished() }
      return
    }
    return route.fulfill({ json: toolbarChartEnvelope(url, url.searchParams.get('frequency') === '30m' ? '3800' : '3600') })
  })
  await page.goto('/market/chart?symbol=rb&view=htdy&series_kind=actual_dominant&frequency=60m')
  const toolbar = page.getByLabel('主图参考价格', { exact:true })
  await expect(toolbar).toContainText('目标价: 3600.00')
  await toolbar.getByRole('button', {name:'5分钟',exact:true}).click()
  await requestStarted
  await expect(toolbar).not.toContainText('3600.00')
  for (const name of ['自由看盘','火天大有']) {
    await page.getByRole('tab',{name,exact:true}).click()
    await expect(toolbar).toBeVisible()
    await expect(toolbar).toHaveCount(1)
  }
  await toolbar.getByRole('button',{name:'30分钟',exact:true}).click()
  await expect(toolbar).toContainText('目标价: 3800.00')
  release(); await requestFinished
  await expect(toolbar).toContainText('目标价: 3800.00')
  await expect(toolbar.getByRole('button',{name:'30分钟',exact:true})).toHaveAttribute('aria-pressed','true')
})

test('chart toolbar supports all analysis tabs without reload', async ({ page }) => {
  await installNewowProductFixtures(page)
  await page.route('**/api/v1/newow/backtests/**', route => route.fulfill({ json: { result: null, last_attempt: null } }))
  await page.goto('/market/chart?symbol=rb&view=htdy&series_kind=actual_dominant&frequency=1d')
  for (const name of ['牛哇参考','火天大有','自由看盘','牛哇参考']) {
    await page.getByRole('tab',{name,exact:true}).click()
    if (name === '牛哇参考') {
      await expect(page.getByRole('group', { name: '牛哇策略' })).toBeVisible()
      for (const strategy of ['趋势', '震荡', '双策略']) {
        await page.getByRole('button', { name: strategy, exact: true }).click()
        await expect(page.getByRole('group', { name: '周期', exact: true }).getByRole('button', { name: '日线', exact: true })).toHaveAttribute('aria-pressed','true')
      }
    } else {
      const toolbar = page.locator('[data-detail-workspace] .chart-reference-toolbar')
      await expect(toolbar).toBeVisible()
      await expect(toolbar).toHaveCount(1)
      await expect(toolbar.getByRole('button',{name:'日线',exact:true})).toHaveAttribute('aria-pressed','true')
      await expect(page.locator('.detail-view-nav .chart-reference-toolbar')).toHaveCount(0)
    }
  }
})

test('chart toolbar survives price failures, market failures, product changes and unsupported periods', async ({ page }) => {
  const failures = []
  page.on('pageerror', error => failures.push(error.message))
  await mockMarketDetail(page)
  await page.route('**/api/v1/market/newow/strategy-detail**', route => route.fulfill({status:503,json:{detail:{code:'NEWOW_DATA_UNAVAILABLE'}}}))
  await page.route('**/api/v1/market/bars/page**', route => route.fulfill({status:503,json:{detail:{code:'DATASET_OR_PARTITION_MISSING'}}}))
  await page.goto('/market/chart?symbol=jm&view=htdy&series_kind=actual_dominant&frequency=60m')
  const toolbar = page.getByLabel('主图参考价格',{exact:true})
  await expect(toolbar).toBeVisible()
  await expect(toolbar).toHaveCount(1)
  await expect(toolbar).toContainText('不可用')
  await toolbar.getByRole('button',{name:'5分钟',exact:true}).click()
  await expect.poll(()=>new URL(page.url()).searchParams.get('frequency')).toBe('5m')
  await expect(toolbar).toBeVisible()
  const search = page.getByRole('combobox',{name:'搜索60品种'})
  await search.fill('rb'); await search.press('Enter')
  await expect.poll(()=>new URL(page.url()).searchParams.get('symbol')).toBe('rb')
  await expect(toolbar).toContainText('不可用')
  await page.getByRole('tab',{name:'自由看盘',exact:true}).click()
  await toolbar.getByRole('button',{name:'1分钟',exact:true}).click()
  await page.getByRole('button',{name:'苏冰预警',exact:true}).click()
  await expect(page.getByText('苏冰预警不支持当前周期或指定合约，行情与当前周期已保留。')).toBeVisible()
  await expect(toolbar).toBeVisible()
  await expect(toolbar.getByRole('button',{name:'1分钟',exact:true})).toHaveCount(0)
  await toolbar.getByRole('button',{name:'15分钟',exact:true}).click()
  await expect.poll(()=>new URL(page.url()).searchParams.get('frequency')).toBe('15m')
  await expect(toolbar).toBeVisible()
  expect(failures).toEqual([])
})

test('HTDY source descriptions remain above the native chart toolbar', async ({ page }) => {
  await installNewowProductFixtures(page)
  await page.goto('/market/chart?symbol=rb&view=htdy&series_kind=actual_dominant&frequency=60m')
  await page.getByRole('button',{name:'实际预警记录',exact:true}).click()
  const workspace = page.locator('[data-detail-workspace="htdy"]')
  const before = () => workspace.evaluate(el => el.querySelector('.htdy-workspace__source').getBoundingClientRect().bottom <= el.querySelector('.chart-reference-toolbar').getBoundingClientRect().top)
  await expect.poll(before).toBe(true)
  await workspace.getByRole('button',{name:'5分钟',exact:true}).click()
  await expect(page.getByText('实时信号统一记录于60分钟；当前周期保留指标图表。')).toBeVisible()
  await expect.poll(before).toBe(true)
})
