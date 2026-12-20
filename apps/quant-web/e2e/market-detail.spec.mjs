import { expect, test } from '@playwright/test'
import { buildNewowSplitFixtureEnvelopeForTest, installNewowProductFixtures, newowRoute, productRequests, assertNoUnexpectedRequests } from './newow-product.helpers.mjs'

import {
  detailBar,
  installDetailFakeWebSocket,
  mockMarketDetail,
  mountLayerDiagnostics,
  navigateClient,
  trendGenericBars,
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
  await expect(quote.getByText('最近日线收盘价', { exact: true })).toBeVisible()
  const source = quote.getByText(/^已完成日线/)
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
  await mountLayerDiagnostics(page)
  const diagnostics = workspace.locator('.chart-layer-diagnostics')
  await diagnostics.getByText('图层诊断', { exact: true }).click()
  const range = diagnostics.locator('.chart-layer-diagnostics__row').filter({ hasText: 'range_detector · 预热中' })
  await range.locator('summary').click()
  await expect(range).toContainText('warming_up')
  await expect(range).toContainText('range_detector_lux_v1')
})

test('Free offers chart recovery when no Bars are available', async ({ page }) => {
  await mockMarketDetail(page, { barsPage: () => ({ bars: [] }) })
  await page.goto(freeJm)
  await expect(page.getByText('当前窗口缺少可核验的行情', { exact: true })).toBeVisible()
  await expect(page.getByRole('button', { name: '重新读取当前窗口' })).toBeVisible()
  await expect(page.locator('.chart-layer-diagnostics')).toHaveCount(0)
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
    chart.value.prependWindow(bars)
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
  let releasePeriod
  const periodGate = new Promise(resolve => { releasePeriod = resolve })
  await page.route('**/api/v1/market/bars/page?**', async route => {
    if (new URL(route.request().url()).searchParams.get('frequency') === '60m') await periodGate
    return route.fallback()
  })
  await page.goto('/market/chart?symbol=jm&view=free&series_kind=contract&contract=JM2605&frequency=15m')
  await expect(page.locator('[data-detail-ready="true"]')).toBeVisible()
  await expect(page.getByTestId('kline-shell').locator('canvas').first()).toBeVisible()
  const periods = page.getByRole('group', { name: '周期', exact: true })
  await periods.getByRole('button', { name: '60分钟', exact: true }).click()
  await expect.poll(() => new URL(page.url()).searchParams.get('frequency')).toBe('60m')
  const retained = page.getByTestId('market-retained-period-chart')
  try {
    await expect(retained).toContainText('正在加载60分钟图表')
    await expect(retained).toContainText('当前显示上一份15分钟图层')
    await expect(retained.locator('img')).toBeVisible()
    await expect(page.getByTestId('kline-shell')).toHaveCount(0)
  } finally { releasePeriod() }
  await expect(retained).toHaveCount(0)
  await expect(page.getByTestId('kline-shell').locator('canvas').first()).toBeVisible()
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
        study, formula_version: study === 'macd' ? 'talib_macd_12_26_9_v1'
          : ['bdma', 'bd'].includes(study) ? `tdx_${study}_v1` : `talib_${study}_v1`,
        backend_version: ['bdma', 'bd'].includes(study) ? 'guiyi_tdx_math_v1' : 'ta-lib:fixture',
        parameters_hash: { bdma: '50b7571dd68c97ae', bd: '2156c6e63488e477' }[study] ?? 'b'.repeat(16),
        points: bars.map((bar, index) => point(bar, index, study)),
      })),
    }],
  }
}

async function seedFreeEmaPreferences(page, optionalEmaIndicators = []) {
  await page.addInitScript(indicators => {
    const key = 'guiyi.market.detail.preferences.v2'
    if (localStorage.getItem(key) === null) {
      localStorage.setItem(key, JSON.stringify({ version: 2, free: { optionalEmaIndicators: indicators } }))
    }
  }, optionalEmaIndicators)
}

async function trackStudyPaths(page, colors = ['#e6b963']) {
  await page.addInitScript(colors => {
    const proto = CanvasRenderingContext2D.prototype
    const { beginPath, lineTo, stroke } = proto
    const paths = new WeakMap()
    window.studyStrokes = new Map(colors.map(color => [color, new Map()]))
    proto.beginPath = function () {
      paths.set(this, [])
      return beginPath.call(this)
    }
    proto.lineTo = function (x, y) {
      paths.get(this)?.push(x)
      return lineTo.call(this, x, y)
    }
    proto.stroke = function (...args) {
      const path = paths.get(this)
      if (path?.length) window.studyStrokes.get(this.strokeStyle)?.set(path[0], path.length)
      return stroke.apply(this, args)
    }
  }, colors)
  return () => page.evaluate(() => [...window.studyStrokes.values()].map(paths => [...paths.values()]))
}

async function mockContractRoll(page) {
  const groups = ['JM2601', 'JM2605'].map((contract, i) => {
    const day = i ? '2026-09-03' : '2026-09-02'
    return [0, 1, 2].map(j => {
      const bar = detailBar('jm', j, 100 + 30 * i + j)
      return { ...bar, trading_day: day, physical_contract: contract, bar_end: day + bar.bar_end.slice(10) }
    })
  })
  const bars = groups.flat()
  const resolvedContractSegments = groups.map(([first]) => ({
    contract: first.physical_contract, start_trading_day: first.trading_day, end_trading_day: first.trading_day,
  }))
  await mockMarketDetail(page, { barsPage: ({ url }) => url.searchParams.get('frequency') === '15m'
    ? { bars, resolvedContractSegments } : undefined })
  return { bars, groups }
}

test('HTDY joins all three lines across a roll without horizontal last-price lines', async ({ page }) => {
  await mockContractRoll(page)
  const strokes = await trackStudyPaths(page, ['#60c9b4', '#74cce7', '#ebad62'])
  await page.goto(freeJm.replace('view=free', 'view=htdy'))
  // Six samples per channel, five edges including the roll, no extra price lines.
  await expect.poll(strokes).toEqual([[5], [5], [5]])

  const replaceWindow = change => page.getByTestId('kline-shell').evaluate((node, change) => {
    const chart = node.__vueParentComponent
    const bars = chart.props.bars.map((bar, index) => ({
      ...bar, physicalContract: 'JM2601',
      calculationSegmentId: change === 'reset' && index >= 3 ? 'second' : 'first',
      confirmed: !(change === 'preview' && index === 2),
    }))
    window.studyStrokes.forEach(paths => paths.clear())
    chart.exposed.replaceBars(bars)
  }, change)
  await replaceWindow('reset')
  await expect.poll(strokes).toEqual([[2, 2], [2, 2], [2, 2]])
  await replaceWindow('preview')
  await expect.poll(strokes).toEqual([[1, 2], [1, 2], [1, 2]])
})

test('HTDY keeps one path per channel when paging within the same physical contract', async ({ page }) => {
  const days = Array.from({ length: 300 }, (_, i) => new Date(Date.UTC(2025, 0, 1 + i, 7)))
    .filter(day => ![0, 6].includes(day.getUTCDay())).slice(0, 200)
  const bars = days.map((day, i) => ({
    ...detailBar('jm', i), trading_day: day.toISOString().slice(0, 10), bar_end: day.toISOString(),
  }))
  await mockMarketDetail(page, { barsPage: ({ url }) => {
    if (url.searchParams.get('frequency') !== '1d') return
    return url.searchParams.has('before') ? { bars: bars.slice(0, 50) } : {
      bars: bars.slice(50), page: { has_more_before: true, next_before: bars[50].bar_end },
    }
  } })
  const strokes = await trackStudyPaths(page, ['#60c9b4', '#74cce7', '#ebad62'])
  await page.goto('/market/chart?symbol=jm&view=htdy&series_kind=actual_dominant&frequency=1d')
  await expect(page.getByTestId('kline-shell')).toHaveAttribute('data-chart-viewport-ready', 'true')
  for (let i = 0; i < 7; i++) await page.getByRole('button', { name: '缩小', exact: true }).click()
  await expect(page.getByText('已到最早可用数据', { exact: true })).toBeVisible()
  await expect.poll(async () => (await strokes()).map(paths => Math.max(...paths))).toEqual([199, 199, 199])
})

test('Free EMA21 joins adjacent valid points across a contract price gap', async ({ page }) => {
  await seedFreeEmaPreferences(page, ['ema_21'])
  const { bars, groups } = await mockContractRoll(page)
  await page.route('**/api/v1/market/indicators/chart-window?**', route => {
    const studies = new URL(route.request().url()).searchParams.get('studies')
    const wire = chartStudyWire(bars, studies)
    wire.segments = groups.map(group => {
      const segment = chartStudyWire(group, studies, bar => ({
        status: 'READY', values: { value: bar.close }, diagnostic: null,
      })).segments[0]
      const { physical_contract, trading_day } = group[0]
      return { ...segment, physical_contract, segment_id: physical_contract + ':' + trading_day }
    })
    return route.fulfill({ json: wire })
  })
  const strokes = await trackStudyPaths(page)
  await page.goto(freeJm)
  // Six points on one path need five edges, including one across the roll.
  await expect.poll(strokes).toEqual([[5]])
})

test('EMA21 draws the valid runs separately across a warm-up gap', async ({ page }) => {
  await seedFreeEmaPreferences(page, ['ema_21'])
  const bars = freeHistory(6)
  await mockMarketDetail(page, { barsPage: ({ url }) => url.searchParams.get('frequency') === '15m' ? { bars } : undefined })
  await page.route('**/api/v1/market/indicators/chart-window?**', route => {
    const { searchParams } = new URL(route.request().url())
    return route.fulfill({ json: chartStudyWire(bars, searchParams.get('studies'), (bar, index) =>
      index === 2 || index === 3
        ? { status: 'WARMING', values: null, diagnostic: 'LOOKBACK_REQUIRED' }
        : { status: 'READY', values: { value: bar.close }, diagnostic: null }) })
  })
  const strokes = await trackStudyPaths(page)
  await page.goto(freeJm)
  const ema21 = page.getByRole('group', { name: '主图指标' }).getByRole('button', { name: /EMA21/ })
  await expect(ema21).toHaveAttribute('aria-pressed', 'true')
  await expect(page.getByTestId('kline-shell')).toHaveCSS('background-color', 'rgb(16, 23, 32)')
  // Each painted path contains one edge. A single path across the gap has three.
  await expect.poll(strokes).toEqual([[1, 1]])
})

test('Free restores enabled EMA preferences after reload', async ({ page }) => {
  await seedFreeEmaPreferences(page)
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
  await seedFreeEmaPreferences(page)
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
  await expect(page.getByText('EMA10、EMA60 预热中，当前合约的有效 K 线不足。')).toBeVisible()
  await expect(page.getByText('当前行情窗口的所选指标暂不可用。')).toHaveCount(0)
})

test('Free BOLL restores on reload, requests only its bounded study and disposes when hidden', async ({ page }) => {
  await seedFreeEmaPreferences(page)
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
  await mountLayerDiagnostics(page)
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

test('Free indicator library independently persists BDMA and adds and disposes the BD pane', async ({ page }) => {
  await seedFreeEmaPreferences(page)
  const bars = freeHistory(30)
  const requests = []
  await mockMarketDetail(page, { barsPage({ url }) {
    return url.searchParams.get('frequency') === '15m' ? { bars } : undefined
  } })
  await page.route('**/api/v1/market/indicators/chart-window?**', route => {
    const params = new URL(route.request().url()).searchParams
    requests.push([params.get('profile'), params.get('studies')])
    return route.fulfill({ json: chartStudyWire(bars, params.get('studies'), (bar, index, study) => ({
      status: 'READY', diagnostic: null,
      values: study === 'bd' ? { value: index % 2 ? 1.35 : -1.25 } : {
        bdma_high: bar.high, bdma_low: bar.low, upper: bar.high + 10, lower: bar.low - 10,
        rsi_marker: index % 2 ? 1 : -1, rsi_marker_price: index % 2 ? bar.high * 1.002 : bar.low * 0.9998,
      },
    })) })
  })
  const pageErrors = []
  page.on('pageerror', error => pageErrors.push(error.message))
  await page.goto(freeJm)
  const shell = page.getByTestId('kline-shell')
  await page.getByRole('button', { name: '指标 I' }).click()
  const search = page.getByRole('textbox', { name: '查找指标' })
  const select = async name => {
    await search.fill(name)
    const row = page.locator('details').filter({ has: page.locator('summary').filter({ hasText: new RegExp(`^${name}\\s*(主图|副图)$`) }) })
    await row.locator('summary').click()
    return row.getByRole('checkbox', { name: `显示 ${name}`, exact: true })
  }
  const bdma = await select('BDMA')
  await expect(bdma).not.toBeChecked()
  await expect(shell).toHaveAttribute('data-bdma-point-count', '0')
  expect(requests).toHaveLength(0)
  await shell.evaluate(node => { window.__tdxPriceCanvas = node.querySelector('canvas') })
  await bdma.check()
  await expect(shell).toHaveAttribute('data-bdma-point-count', '30')
  await expect(shell).toHaveAttribute('data-bdma-marker-count', '30')
  await expect(page.getByTestId('bd-panel-label')).toHaveCount(0)
  const bd = await select('BD')
  await expect(bd).not.toBeChecked()
  await bd.check()
  await expect(shell).toHaveAttribute('data-bd-point-count', '30')
  await expect(page.getByTestId('bd-panel-label')).toContainText('BD (28)')
  await expect(page.getByTestId('secondary-panel-label')).toContainText('MACD')
  expect(requests).toEqual([['free', 'bdma'], ['free', 'bd,bdma']])
  await bdma.uncheck()
  await expect(shell).toHaveAttribute('data-bdma-point-count', '0')
  await expect(shell).toHaveAttribute('data-bd-point-count', '30')
  await expect.poll(() => requests.at(-1)).toEqual(['free', 'bd'])
  await bdma.check()
  await expect(shell).toHaveAttribute('data-bdma-point-count', '30')
  await bd.uncheck()
  await expect(page.getByTestId('bd-panel-label')).toHaveCount(0)
  await expect(shell).toHaveAttribute('data-bd-point-count', '0')
  await expect(shell).toHaveAttribute('data-bdma-point-count', '30')
  expect(await shell.evaluate(node => node.querySelector('canvas') === window.__tdxPriceCanvas)).toBe(true)
  await page.reload()
  await expect(shell).toHaveAttribute('data-bdma-point-count', '30')
  await expect(page.getByTestId('bd-panel-label')).toHaveCount(0)
  await page.goto(freeJm.replace('view=free', 'view=htdy'))
  await expect(page.getByRole('textbox', { name: '查找指标' })).toBeVisible()
  await expect(page.locator('summary').filter({ hasText: /^BDMA\s*主图$/ })).toHaveCount(0)
  expect(pageErrors).toEqual([])
})

test('Free classic patterns keep their independent study and selector', async ({ page }) => {
  await seedFreeEmaPreferences(page)
  const bars = freeHistory(30)
  const requests = []
  await mockMarketDetail(page, { barsPage({ url }) {
    return url.searchParams.get('frequency') === '15m' ? { bars } : undefined
  } })
  await page.route('**/api/v1/market/indicators/chart-window?**', route => {
    const params = new URL(route.request().url()).searchParams
    requests.push([params.get('profile'), params.get('studies')])
    return route.fulfill({ json: {
      source_revision: 'a'.repeat(64),
      patterns: { formula_version: 'guiyi_classic_patterns_v1', status: 'READY', events: [] },
    } })
  })
  await page.goto(freeJm)
  await page.getByRole('button', { name: '形态识别' }).click()
  await expect(page.getByRole('button', { name: '经典形态因子' })).toHaveAttribute('aria-pressed', 'true')
  const panel = page.getByRole('region', { name: '经典形态因子' })
  await panel.getByLabel('形态类型').selectOption('double_bottom')
  await expect(panel.getByText('当前窗口无匹配形态')).toBeVisible()
  await expect.poll(() => requests).toEqual([['free', 'classic_patterns']])
})

test('Free BOLL rejects an incompatible result schema and retries the current indicator', async ({ page }) => {
  const bars = freeHistory(20)
  await mockMarketDetail(page, { barsPage({ url }) {
    return url.searchParams.get('frequency') === '15m' ? { bars } : undefined
  } })
  let calls = 0
  await page.route('**/api/v1/market/indicators/chart-window?**', route => {
    const studies = new URL(route.request().url()).searchParams.get('studies')
    const wire = chartStudyWire(bars, studies, (bar, index, study) => index < 19
      ? { status: 'WARMING', values: null, diagnostic: 'LOOKBACK_REQUIRED' }
      : { status: 'READY', values: study === 'boll' ? { upper: 125, middle: 110, lower: 95 } : { value: bar.close }, diagnostic: null })
    if (studies.split(',').includes('boll') && ++calls === 1) wire.result_schema_version = 'future-feature-result'
    return route.fulfill({ json: wire })
  })
  await page.goto(freeJm)
  const boll = page.getByRole('button', { name: 'BOLL', exact: true })
  await boll.click()
  await expect(page.getByText('当前窗口指标读取失败。')).toBeVisible()
  const chart = page.getByTestId('kline-shell')
  await expect(chart).toHaveAttribute('data-boll-point-count', '0')
  await expect(chart.locator('canvas').first()).toBeVisible()
  await mountLayerDiagnostics(page)
  const diagnostics = page.locator('.market-kline-stage .chart-layer-diagnostics')
  await diagnostics.getByText('图层诊断', { exact: true }).click()
  const bollDiagnostics = diagnostics.locator('details').filter({ has: page.getByText('boll · 指标目录不匹配', { exact: true }) })
  await bollDiagnostics.locator('summary').click()
  await expect(bollDiagnostics.getByText('MARKET_CHART_STUDY_SCHEMA_MISMATCH', { exact: true })).toBeVisible()
  await page.getByRole('button', { name: '重试当前指标' }).click()
  await expect(boll).toHaveAttribute('aria-pressed', 'true')
  await expect(chart).toHaveAttribute('data-boll-point-count', '1')
  await expect(page.getByText(/所选指标截至/)).not.toContainText('—')
  await diagnostics.getByRole('button', { name: '刷新诊断' }).click()
  await expect(diagnostics.getByText('boll · 就绪', { exact: true })).toBeVisible()
  expect(calls).toBe(2)
})

test('Free updates BOLL on completed bars and clears the disconnected study tail', async ({ page }) => {
  await page.addInitScript(() => {
    localStorage.setItem('guiyi.market.detail.preferences.v2', JSON.stringify({
      version: 2, free: { frequency: '15m', optionalEmaIndicators: [] },
    }))
  })
  await installDetailFakeWebSocket(page)
  await mockMarketDetail(page, { live: true })
  const history = [detailBar('jm', 0, 100), detailBar('jm', 1, 101)]
  const completed = detailBar('jm', 2, 102)
  const next = detailBar('jm', 3, 103)
  const day = completed.trading_day
  const contract = completed.physical_contract
  const point = bar => ({ status: 'READY', values: { upper: bar.close + 10, middle: bar.close, lower: bar.close - 10 }, diagnostic: null })
  const base = chartStudyWire(history, 'boll', point)
  const browserState = {
    symbol: 'jm', series_kind: 'actual_dominant', frequency: '15m', operational: true, phase: 'TRADING',
    trading_day: day, live_eligible: true, live_available: true, live_contract: contract,
    canonical_end: history.at(-1).bar_end, status_stream: true, after_market: {},
  }
  await page.route('**/api/v1/market/state?**', route => route.fulfill({ json: browserState }))
  let windowReads = 0
  await page.route('**/api/v1/market/indicators/chart-window?**', route => {
    windowReads++
    return route.fulfill({ json: base })
  })
  function segment(bars) {
    return {
      ...base.segments[0], bars: bars.map(bar => studyBar(bar, 'completed_live')),
      features: [{ ...base.segments[0].features[0], points: bars.map(point) }],
    }
  }
  const tailReads = []
  await page.route('**/api/v1/market/indicators/chart-tail?**', async route => {
    const params = new URL(route.request().url()).searchParams
    const query = Object.fromEntries(params)
    const bars = [completed, next].filter(bar => bar.bar_end <= query.completed_through)
    tailReads.push(query)
    await route.fulfill({ json: { ...base, segments: [segment(bars)], tail_unavailable_reason: null } })
  })
  const send = data => page.evaluate(payload => {
    const socket = window.__marketDetailSockets.find(socket => socket.url.includes('/market/ws') && !socket.closed)
    socket.onmessage?.({ data: JSON.stringify(payload) })
  }, data)
  const shell = page.getByTestId('kline-shell')
  await page.goto(freeJm)
  await expect.poll(() => page.evaluate(() => window.__marketDetailSockets.some(socket => socket.url.includes('/market/ws')))).toBe(true)
  const boll = page.getByRole('button', { name: 'BOLL', exact: true })
  await boll.click()
  await expect(boll).toHaveAttribute('aria-pressed', 'true')
  await expect.poll(() => windowReads).toBe(1)
  await expect(shell).toHaveAttribute('data-boll-point-count', '2')
  await shell.evaluate(node => { window.__studyCanvas = node.querySelector('canvas') })
  await send({ type: 'snapshot', source: 'realtime', trading_day: day, contract, bars: [completed] })
  await expect(shell).toHaveAttribute('data-live-study-point-count', '1')
  await expect(shell).toHaveAttribute('data-boll-point-count', '3')
  expect(tailReads[0]).toEqual({
    symbol: 'jm', series_kind: 'actual_dominant', frequency: '15m', profile: 'free', studies: 'boll',
    canonical_end: history.at(-1).bar_end, source_revision: base.source_revision,
    completed_through: completed.bar_end,
  })

  await send({ type: 'bar', bar: next })
  await expect(shell).toHaveAttribute('data-live-study-point-count', '2')
  await expect(shell).toHaveAttribute('data-boll-point-count', '4')
  expect(tailReads).toHaveLength(2)
  expect(tailReads[1].completed_through).toBe(next.bar_end)
  await shell.evaluate(() => window.__marketDetailSockets.find(socket => socket.url.includes('/market/ws') && !socket.closed).close())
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

  const productSearch = page.getByRole('combobox', { name: '搜索品种' })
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

test('shared quote header identifies independent observation and daily close prices', async ({ page }) => {
  await installDetailFakeWebSocket(page)
  await mockMarketDetail(page)
  await page.goto(freeJm)

  const quote = page.locator('[data-detail-section="quote"]')
  await expect(quote.getByText('最近日线收盘价', { exact: true })).toBeVisible()
  await expect(quote).toContainText('已完成日线 · JM2601 · 截至 2026-09-03 15:00 北京时间')
  await page.evaluate(() => {
    const socket = window.__marketDetailSockets.find(item => new URL(item.url, location.href).pathname === '/api/v1/market/research/home-live/ws')
    socket.onmessage({ data: JSON.stringify({ type: 'snapshot', schema_version: 1, scope: 'operational', observed_at: '2026-09-04T02:32:00Z',
      items: [{ symbol: 'jm', physical_contract: 'JM2601', trading_day: '2026-09-04', bar_end: '2026-09-04T02:31:00Z',
        price: '112.5', previous_close: '101', price_change: '0.11386', source: 'completed_1m', availability: 'live', phase: 'TRADING', reason: null }],
    }) })
  })
  await expect(quote.getByText('报价可用', { exact: true })).toBeVisible()
  await expect(quote.getByText('最新观察价', { exact: true })).toBeVisible()
  await expect(quote.locator('.quote-header__price strong')).toHaveText('112.50')
  await expect(quote).toContainText('已完成 1 分钟行情 · JM2601 · 截至 2026-09-04 10:31 北京时间')
  await expect(quote).toContainText(/日线收盘价 101(?:\.00)? · JM2601 · 2026-09-03/)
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

test('retired alert links recover to the Free chart on explicit navigation', async ({ page }) => {
  await mockMarketDetail(page)
  const retiredReads = []
  await page.route('**/api/alerts/**', route => {
    retiredReads.push(route.request().url())
    return route.abort()
  })
  await page.goto('/market/chart?symbol=jm&view=subing')
  await expect(page.getByRole('heading', { name: '详情页地址无效' })).toBeVisible()
  await page.getByRole('button', { name: '恢复安全设置' }).click()
  await expect(page.locator('[data-detail-workspace="free"]')).toBeVisible()
  await page.getByRole('tab', { name: '火天大有', exact: true }).click()
  await expect(page.getByTestId('htdy-chart-legend')).toBeVisible()
  await expect(page.getByRole('button', { name: /预警/ })).toHaveCount(0)
  expect(retiredReads).toEqual([])
})

test('HTDY focus resolves and keyboard product selection stays in the unified identity', async ({ page }) => {
  await mockMarketDetail(page)
  await page.goto('/market/chart?symbol=jm&overlay=htdy&series_kind=actual_dominant&frequency=30m&focus_bar_end=2026-09-03T02%3A30%3A00Z')
  await expect.poll(() => new URL(page.url()).searchParams.has('focus_bar_end')).toBe(false)
  await page.getByRole('combobox', { name: '搜索品种' }).focus()
  const symbol = page.getByRole('combobox', { name: '搜索品种' })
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
    await page.getByRole('combobox', { name: '搜索品种' }).focus()
    await page.keyboard.press('ArrowDown')
    await expect(page.getByRole('combobox', { name: '搜索品种' })).toBeFocused()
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
  await page.getByRole('combobox', { name: '搜索品种' }).focus()
  const symbol = page.getByRole('combobox', { name: '搜索品种' })
  await expect(symbol).toBeFocused()
  await symbol.fill('rb')
  await symbol.press('Enter')
  await expect.poll(() => new URL(page.url()).searchParams.get('symbol')).toBe('rb')
  expect(new URL(page.url()).searchParams.get('view')).toBe('free')
})

test('product selection closes once, keeps focus, and reopens only after a fresh user focus', async ({ page }) => {
  await mockMarketDetail(page)
  await page.goto(freeJm)
  await page.getByRole('combobox', { name: '搜索品种' }).focus()
  const productSearch = page.getByRole('combobox', { name: '搜索品种' })
  await productSearch.fill('rb')
  await page.getByRole('option', { name: /螺纹钢 RB/ }).click()
  await expect.poll(() => new URL(page.url()).searchParams.get('symbol')).toBe('rb')
  await expect(productSearch).toBeFocused()
  await expect(page.getByRole('listbox', { name: '搜索品种' })).toHaveCount(0)
  await productSearch.blur()
  await productSearch.focus()
  await expect(page.getByRole('listbox', { name: '搜索品种' })).toBeVisible()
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
      expect(colors.background).toBe('rgb(32, 54, 81)')
      expect(colors.height).toBe('28px')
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
  const search = page.getByRole('combobox',{name:'搜索品种'})
  await search.fill('rb'); await search.press('Enter')
  await expect.poll(()=>new URL(page.url()).searchParams.get('symbol')).toBe('rb')
  await expect(toolbar).toContainText('不可用')
  await page.getByRole('tab',{name:'自由看盘',exact:true}).click()
  await toolbar.getByRole('button',{name:'1分钟',exact:true}).click()
  await expect(toolbar).toBeVisible()
  await expect(toolbar.getByRole('button',{name:'1分钟',exact:true})).toHaveCount(0)
  await toolbar.getByRole('button',{name:'15分钟',exact:true}).click()
  await expect.poll(()=>new URL(page.url()).searchParams.get('frequency')).toBe('15m')
  await expect(toolbar).toBeVisible()
  expect(failures).toEqual([])
})
