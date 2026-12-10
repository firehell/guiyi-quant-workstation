import { homeProjection } from './fixtures/home-projection.mjs'
import { expect, test } from '@playwright/test'
import { detailBar, detailResearch, mockMarketDetail, installDetailFakeWebSocket } from './market-detail.helpers.mjs'
import { lightHomeOverview, lightHomeOverviewWithUnavailablePrice } from './fixtures/market-home-light.mjs'

function overview() {
  return {
    status: 'ready', target_as_of: '2026-09-02', data_as_of: '2026-09-02', freshness: 'fresh',
    active_count: 2, participant_count: 2, stale_count: 0, unavailable_count: 0,
    summary: { price_up_count: 1, price_down_count: 1, price_flat_count: 0, price_unavailable_count: 0, daily_up_count: 1, daily_down_count: 1, daily_neutral_count: 0, daily_unavailable_count: 0, aligned_up_count: 1, aligned_down_count: 1 },
    items: [item('ag', '白银', 'precious', 'up', 'up'), item('jm', '焦煤', 'black', 'down', 'down')],
    sectors: [{ sector: 'precious', active_count: 1, participant_count: 1, median_price_change_1d: '0.01' }, { sector: 'black', active_count: 1, participant_count: 1, median_price_change_1d: '-0.02' }],
  }
}
function item(symbol, product_name, sector, daily_trend, weekly_trend) {
  return { symbol, product_name, sector, exchange: 'DCE', actual_contract: `${symbol.toUpperCase()}2601`, dominant_mapping_date: '2026-09-02', data_as_of: '2026-09-02', close: '100', price_change_1d: daily_trend === 'up' ? '0.01' : '-0.01', price_change_5d: null, volume_ratio20: '1.2', oi_change_1d: null, atr14_percentile252: null, daily_trend, weekly_trend, reason_codes: [] }
}
function allTableStatesOverview() {
  const value = overview()
  value.items = [
    item('ag', '白银', 'black', 'up', 'up'),
    item('jm', '焦煤', 'black', 'down', 'down'),
    item('au', '黄金', 'black', 'neutral', 'neutral'),
    item('rb', '螺纹钢', 'black', 'unavailable', 'unavailable'),
    item('cu', '沪铜', 'black', 'up', 'down'),
  ]
  value.active_count = value.participant_count = 5
  value.summary = { price_up_count: 2, price_down_count: 3, price_flat_count: 0, price_unavailable_count: 0, daily_up_count: 2, daily_down_count: 1, daily_neutral_count: 1, daily_unavailable_count: 1, aligned_up_count: 1, aligned_down_count: 1 }
  value.sectors = [{ sector: 'black', active_count: 5, participant_count: 5, median_price_change_1d: '0.01' }]
  return value
}
function degradedStaleOverview() {
  const value = overview()
  value.status = 'degraded'
  value.freshness = 'stale'
  value.participant_count = 1
  value.stale_count = 1
  value.summary = { price_up_count: 1, price_down_count: 0, price_flat_count: 0, price_unavailable_count: 0, daily_up_count: 1, daily_down_count: 0, daily_neutral_count: 0, daily_unavailable_count: 0, aligned_up_count: 1, aligned_down_count: 0 }
  value.items = [value.items[0]]
  value.sectors = [{ ...value.sectors[0] }, { ...value.sectors[1], participant_count: 0 }]
  return value
}
function overviewWithDailyGap(reasonCodes) {
  const value = overview()
  value.items[0].reason_codes = reasonCodes
  value.items[0].daily_trend = 'unavailable'
  value.items[0].price_change_1d = null
  value.items[0].volume_ratio20 = null
  value.summary.price_up_count = 0
  value.summary.price_unavailable_count = 1
  value.summary.daily_up_count = 0
  value.summary.daily_unavailable_count = 1
  value.summary.aligned_up_count = 0
  value.sectors[0].median_price_change_1d = null
  return value
}
function runtime(status = 'degraded') { return { status, generated_at: '2026-09-02T01:00:00Z', readonly: true, would_start_services: false, would_enqueue_jobs: false, components: {} } }
function dailyCapabilities() {
  return {
    schema_version: 'newow_product_capabilities_v3', release_stage: 'daily', open_frequencies: ['1d'],
    deferred_frequencies: [
      { frequency: '1w', reason_code: 'NEWOW_WEEKLY_RELEASE_PENDING' },
      { frequency: '60m', reason_code: 'NEWOW_HOURLY_RELEASE_PENDING' },
    ],
    open_sections: ['chart', 'auxiliary', 'reference', 'comparator'],
    deferred_sections: [{ section: 'explanation', reason_code: 'NEWOW_CROSS_FREQUENCY_INPUTS_NOT_OPEN' }],
  }
}
function message(id, { symbol = 'ag', strategy = 'trend', frequency = '1d', kind = 'BUILD', barEnd = '2026-09-02T07:00:00Z' } = {}) {
  const tradingDay = '2026-09-02'
  return {
    id: String(id), stream_id: `${symbol}-${strategy}-${frequency}`, revision_id: 'reference-revision',
    symbol, strategy, frequency, contract: `${symbol.toUpperCase()}2601`, bar_end: barEnd,
    trading_day: tradingDay, observed_at: barEnd, page_parity: true, executable: false,
    point: { kind: 'action', trading_day: tradingDay, formula_versions: ['reference-fixture-v1'], value: { kind, reference_price: '100' } },
  }
}
const newowSource = { newow: { status: 'ready', truncated: false, limit: 500 } }
function historyPage(items = [message(1), message(2, { symbol: 'jm', strategy: 'oscillation', frequency: '60m', kind: 'CLEAR' })], nextCursor = null) {
  return { items, nextCursor }
}
function historyEvents(start, count) {
  return Array.from({ length: count }, (_, offset) => {
    const id = start + offset
    return message(id, { barEnd: new Date(Date.UTC(2026, 8, 2, 7, 0, id)).toISOString() })
  })
}
function actualHomeScrollTop() {
  return (document.querySelector('.ws-content') ?? document.scrollingElement)?.scrollTop ?? 0
}
async function chooseHomeSort(page) {
  await page.getByRole('button', { name: /^涨跌幅排序/ }).click()
}

async function emitHomeLive(page, payload) {
  await page.evaluate((value) => {
    const socket = window.__marketDetailSockets.find((item) => new URL(item.url, location.href).pathname === '/api/v1/market/research/home-live/ws')
    if (!socket) throw new Error('home live socket missing')
    socket.onmessage?.({ data: JSON.stringify(value) })
  }, payload)
}
function liveItem(overrides = {}) {
  return { symbol: 'ag', physical_contract: 'AG2601', trading_day: '2026-09-02', bar_end: '2026-09-02T02:31:00Z', price: '112.5', previous_close: '100', price_change: '0.125', source: 'completed_1m', availability: 'live', phase: 'TRADING', reason: null, ...overrides }
}

async function mockMarketHomeApi(page, requests, currentOverview = overview(), currentRuntime = runtime(), currentHistory = historyPage()) {
  const snapshotCutoff = new Date().toISOString()
  requests.pageErrors = []
  page.on('pageerror', error => requests.pageErrors.push(error.message))
  await page.route(url => url.pathname.startsWith('/api/'), route => route.abort('blockedbyclient'))
  await mockMarketDetail(page)
  await installDetailFakeWebSocket(page)
  requests.all = []
  requests.unexpected = []
  page.on('request', (request) => requests.all.push({ method: request.method(), url: new URL(request.url()) }))
  await page.route(url => url.pathname.startsWith('/api/'), async (route) => {
    const url = new URL(route.request().url())
    if (route.request().method() !== 'GET') { requests.unexpected.push(route.request().method()); return route.abort('blockedbyclient') }
    if (url.pathname === '/api/v1/market/newow/product-capabilities') {
      requests.push(url.pathname)
      return route.fulfill({ json: dailyCapabilities() })
    }
    if (url.pathname === '/api/v1/market/newow/home-projection') {
      const products = lightHomeOverview().items.map(item => item.symbol)
      return route.fulfill({ json: homeProjection(products.map(product => ({ product, strategies: {
          trend: { '1d': { status: 'warming', state: null }, '1w': { status: 'warming', state: null } },
          oscillation: { '1d': { status: 'warming', state: null }, '1w': { status: 'warming', state: null } },
        } })), '2026-09-02T03:00:00Z') })
    }
    if (url.pathname === '/api/v1/reference-trading/newow/messages') return route.fulfill({ json: { items: [], truncated: false } })
    if (url.pathname === '/api/v1/market/spot-quotes') return route.fulfill({ json: { quotes: {} } })
    if (new URL(page.url()).pathname === '/market/chart') return route.fallback()
    // The overview's sparkline reads a bounded daily page for the displayed physical contract.
    if (url.pathname === '/api/v1/market/bars/page'
      && url.searchParams.get('series_kind') === 'contract' && url.searchParams.has('contract')
      && url.searchParams.get('frequency') === '1d' && url.searchParams.get('limit') === '32'
      && !url.searchParams.has('before')) return route.fallback()
    const allowed = new Set(['/api/v1/market/product-directory', '/api/v1/market/research/home-overview', '/api/runtime/health', '/api/market/messages'])
    if (route.request().method() !== 'GET' || !allowed.has(url.pathname)) {
      requests.unexpected.push(`${route.request().method()} ${url.pathname}`)
      return route.abort('blockedbyclient')
    }
    requests.push(url.pathname)
    if (url.pathname === '/api/v1/market/product-directory') return route.fulfill({ json: { items: lightHomeOverview().items.map(({ symbol, product_name, exchange, sector }) => ({ product: symbol, product_name, exchange, sector })) } })
    if (url.pathname.endsWith('/market/research/home-overview')) { const value = typeof currentOverview === 'function' ? currentOverview() : currentOverview; return value === null ? route.abort() : route.fulfill({ json: value }) }
    if (url.pathname === '/api/runtime/health') return route.fulfill({ json: typeof currentRuntime === 'function' ? currentRuntime() : currentRuntime })
    if (url.pathname === '/api/market/messages') {
      const cursor = url.searchParams.get('cursor')
      requests.push(`history:${url.searchParams.get('strategy') ?? 'all'}:${url.searchParams.get('symbol') ?? 'all'}:${cursor ?? 'first'}`)
      const history = typeof currentHistory === 'function' ? currentHistory(url) : currentHistory
      if (history === null) return route.abort()
      return route.fulfill({ json: {
        dataset_hash: 'fixture-unchanged-source',
        items: history.items.map(event => ({ source: 'newow', id: event.id, symbol: event.symbol, bar_end: event.bar_end, event })),
        next_cursor: history.nextCursor, available_count: history.items.length, coverage: 'complete',
        sources: newowSource, snapshot: { cutoff: snapshotCutoff },
      } })
    }
    return route.abort('blockedbyclient')
  })
}

test('top navigation exposes market, messages, and one keyboard product search', async ({ page }) => {
  const requests = []
  await mockMarketHomeApi(page, requests)
  await page.goto('/market')
  await expect(page.getByRole('link', { name: '我的看盘', exact: true })).toHaveAttribute('aria-current', 'page')
  await expect(page.getByRole('link', { name: '消息与信号', exact: true })).not.toHaveAttribute('aria-current', 'page')
  await expect(page.locator('.market-home-header details')).toHaveCount(0)
  const search = page.getByRole('combobox', { name: '搜索品种' })
  await search.fill('jm')
  await expect(page.getByRole('option', { name: /焦煤.*JM/ })).toBeVisible()
  await search.press('Enter')
  await expect(page).toHaveURL(/view=newow.*symbol=jm.*strategy=trend.*frequency=1d/)
  await expect(page.locator('.market-dashboard-page')).toHaveCount(0)
  const detail = page.locator('.market-detail-page')
  await expect(detail).toBeVisible()
  await expect(page.getByRole('link', { name: '我的看盘', exact: true })).toBeVisible()
  const detailSearch = page.getByRole('combobox', { name: '搜索品种' })
  await expect(detailSearch).toHaveAttribute('placeholder', /焦煤 JM/)
  await expect(page.getByRole('listbox', { name: '搜索品种' })).toHaveCount(0)
  await detailSearch.click()
  await expect(page.getByRole('option', { name: /焦煤.*JM/ })).toBeVisible()
  await detailSearch.press('Escape')
  await expect(page.getByRole('listbox', { name: '搜索品种' })).toHaveCount(0)
})

for (const width of [1164, 700, 390]) {
  test(`market navigation stays in place between overview and chart at ${width}px`, async ({ page }) => {
    await mockMarketHomeApi(page, [])
    await page.setViewportSize({ width, height: 1315 })
    await page.goto('/market')
    const header = page.locator('.market-context')
    const nav = page.getByRole('navigation', { name: '我的看盘功能导航' })
    const overview = nav.getByRole('link', { name: '行情总览' })
    const chart = nav.getByRole('link', { name: '图表工作台' })
    const search = header.getByRole('combobox', { name: /搜索.*品种/ })
    const geometry = async () => ({
      mast: await page.locator('.ws-mast').boundingBox(),
      content: await page.locator('.ws-content').boundingBox(),
      header: await header.boundingBox(),
      search: await search.boundingBox(),
    })

    await expect(search).toBeVisible()
    const overviewLayout = await geometry()
    await chart.click()
    await expect(chart).toHaveAttribute('aria-current', 'page')
    await expect(header.getByRole('button', { name: '合约列表' })).toBeVisible()
    expect(await geometry()).toEqual(overviewLayout)

    await overview.click()
    await expect(overview).toHaveAttribute('aria-current', 'page')
    await expect(header.getByRole('button', { name: '刷新当前面板' })).toBeVisible()
    expect(await geometry()).toEqual(overviewLayout)
  })
}

test('messages send Newow filters and navigate to the reference strategy', async ({ page }) => {
  const requests = [], queries = []
  await mockMarketHomeApi(page, requests, overview(), runtime(), url => {
    queries.push(new URL(url))
    return historyPage()
  })
  await page.goto('/market')
  await page.getByRole('link', { name: '消息与信号', exact: true }).click()
  await page.getByRole('combobox', { name: '筛选策略' }).selectOption('oscillation')
  const search = page.getByRole('searchbox', { name: '搜索消息' })
  await search.fill('JM')
  await search.press('Enter')
  await expect.poll(() => queries.at(-1)?.searchParams.get('search')).toBe('JM')
  expect(queries.at(-1).searchParams.get('strategy')).toBe('oscillation')
  expect(queries.at(-1).searchParams.has('source')).toBe(false)
  expect(queries.at(-1).searchParams.has('rule_code')).toBe(false)
  await page.locator('.board-event').filter({ hasText: /焦煤.*清仓/ }).getByRole('button', { name: /定位图表/ }).click()
  await expect(page).toHaveURL(/view=newow.*symbol=jm.*strategy=oscillation.*frequency=60m/)
  await page.goBack()
  await expect(page.getByRole('link', { name: '消息与信号', exact: true })).toHaveAttribute('aria-current', 'page')
  await expect(page.getByRole('combobox', { name: '筛选策略' })).toHaveValue('oscillation')
  await expect(search).toHaveValue('JM')
})

test('messages restore two loaded pages, the next cursor, and the real home scroll position after detail', async ({ page }) => {
  const requests = []
  const currentHistory = (url) => {
    const before = url.searchParams.get('cursor')
    if (before === 'page-2') return historyPage(historyEvents(25, 24), 'page-3')
    if (before === 'page-3') return historyPage(historyEvents(49, 1), null)
    return historyPage(historyEvents(1, 24), 'page-2')
  }
  await mockMarketHomeApi(page, requests, overview(), runtime(), currentHistory)
  await page.goto('/market')
  await page.getByRole('link', { name: '消息与信号', exact: true }).click()
  const messageButtons = page.locator('.board-event')
  await expect(messageButtons).toHaveCount(24)
  await page.getByRole('button', { name: '加载更多' }).click()
  await expect(messageButtons).toHaveCount(48)
  const last = messageButtons.last()
  await last.scrollIntoViewIfNeeded()
  const before = await page.evaluate(actualHomeScrollTop)
  expect(before).toBeGreaterThan(500)
  const historyReads = requests.filter((value) => String(value).startsWith('history:')).length
  expect(historyReads).toBe(2)

  await last.getByRole('button', { name: /定位图表/ }).click()
  await expect(page).toHaveURL(/\/market\/chart/)
  await page.goBack()
  await expect(messageButtons).toHaveCount(48)
  await expect.poll(() => page.evaluate(actualHomeScrollTop)).toBeGreaterThan(before - 10)
  await expect.poll(() => requests.filter((value) => String(value).startsWith('history:')).length).toBe(historyReads)
  const more = page.getByRole('button', { name: '加载更多' })
  await expect(more).toBeEnabled()
  await more.click()
  await expect(messageButtons).toHaveCount(49)
  expect(requests.filter((value) => String(value).endsWith(':page-3'))).toHaveLength(1)
})

test('one operational socket overlays same-contract 1m price and keeps stale value on disconnect', async ({ page }) => {
  const requests = []
  await mockMarketHomeApi(page, requests)
  await page.goto('/market')
  await expect(page.locator('.strategy-list-item')).toHaveCount(2)
  expect(await page.evaluate(() => window.__marketDetailSockets.filter((item) => new URL(item.url, location.href).pathname === '/api/v1/market/research/home-live/ws').length)).toBe(1)
  await emitHomeLive(page, { type: 'snapshot', schema_version: 1, observed_at: '2026-09-02T02:31:01Z', scope: 'operational', items: [liveItem()] })
  await expect(page.getByText(/分钟行情已连接 · 10:31/)).toBeVisible()
  const row = page.locator('.strategy-list-item').filter({ hasText: '白银' })
  await expect(row.locator('.list-price')).toContainText('112.5')
  await expect(row.locator('.list-change')).toHaveText('+12.50%')
  await expect(page.locator('.list-details')).toHaveCount(0)
  await emitHomeLive(page, { type: 'quote', schema_version: 1, observed_at: '2026-09-02T02:32:01Z', item: liveItem({ bar_end: '2026-09-02T02:30:00Z', price: '99' }) })
  await expect(row.locator('.list-price')).toContainText('112.5')
  await page.evaluate(() => window.__marketDetailSockets.find((item) => new URL(item.url, location.href).pathname === '/api/v1/market/research/home-live/ws').onclose?.())
  await expect(row.locator('.list-price')).toContainText('112.5')
  await expect(page.getByText(/断线保留最新快照 · 10:31/)).toBeVisible()
})

test('authority reset invalidates the overview identity before applying a new contract price', async ({ page }) => {
  const currentOverview = () => {
    const value = overview()
    return value
  }
  const requests = []
  await mockMarketHomeApi(page, requests, currentOverview)
  await page.goto('/market')
  await expect(page.locator('.strategy-list-item')).toHaveCount(2)
  await emitHomeLive(page, { type: 'snapshot', schema_version: 1, observed_at: '2026-09-02T02:31:01Z', scope: 'operational', items: [liveItem()] })
  await emitHomeLive(page, { type: 'quote', schema_version: 1, observed_at: '2026-09-02T02:32:01Z', item: liveItem({ bar_end: '2026-09-02T02:32:00Z', price: '113' }) })
  await emitHomeLive(page, { type: 'quote', schema_version: 1, observed_at: '2026-09-02T02:33:01Z', item: liveItem({ bar_end: '2026-09-02T02:33:00Z', price: '114' }) })
  await expect(page.locator('.strategy-list-item').filter({ hasText: '白银' }).locator('.list-price')).toContainText('114')
  expect(requests.filter((value) => value.endsWith?.('/home-overview'))).toHaveLength(1)
  await emitHomeLive(page, { type: 'reset', schema_version: 1, observed_at: '2026-09-03T02:31:01Z', reason: 'AUTHORITY_CHANGED', items: [liveItem({ physical_contract: 'AG2701', trading_day: '2026-09-03', price: '120', previous_close: null, price_change: null })] })
  await expect.poll(() => requests.filter((value) => value.endsWith?.('/home-overview')).length).toBe(2)
  const row = page.locator('.strategy-list-item').filter({ hasText: '白银' })
  await expect(row.locator('.list-price')).toContainText('120')
  await expect(row.locator('.list-change')).toHaveText('—')
})

function expectHomeReads(requests, overviewCount = 1, runtimeCount = overviewCount, capabilityCount = overviewCount) {
  expect(requests.unexpected).toEqual([])
  expect(requests.pageErrors).toEqual([])
  expect(requests.filter(path => path.endsWith('/home-overview'))).toHaveLength(overviewCount)
  expect(requests.filter(path => path === '/api/runtime/health')).toHaveLength(runtimeCount)
  expect(requests.filter(path => path === '/api/alerts/current-events')).toHaveLength(0)
  expect(requests.filter(path => path === '/api/v1/market/newow/product-capabilities')).toHaveLength(capabilityCount)
}

for (const width of [1440, 390]) {
  test(`maintenance and weekly history summaries stay out of home at ${width}px`, async ({ page }, testInfo) => {
    await page.setViewportSize({ width, height: 900 })
    const requests = []
    const health = runtime('degraded')
    health.components = {
      after_market: { status: 'degraded', run_state: 'running', expected_trading_day: '2026-09-02',
        current_run: { scheduled_date: '2026-09-02', started_at: '2026-09-02T10:05:00Z', products: ['jm'],
          attempt: 1, stage: 'reading', current_symbol: 'jm', updated_at: '2026-09-02T10:06:00Z',
          current_partition: { dataset: ['contract', 'jm', 'JM2609', '1m'], year: 2026, month: 9 },
          elapsed_seconds: 64.2, counters: { reading: { completed: 7 }, publishing: { completed: 2 } } } },
      weekly_audit: { status: width === 390 ? 'findings' : 'passed', readonly: true, scope: 'operational_full_history',
        through: '2026-08-28', finding_count: width === 390 ? 2 : 0, updated_at: '2026-08-29T01:02:00Z' },
    }
    await mockMarketHomeApi(page, requests, overview(), health)
    await page.goto('/market')
    await expect(page.locator('.strategy-list-item')).toHaveCount(2)
    await expect(page.getByText(/盘后维护.*读取校验.*7 次操作/)).toHaveCount(0)
    await expect(page.getByText(/盘后维护.*contract\/JM2609.*1m.*2026-09.*累计 64.2 秒/)).toHaveCount(0)
    await expect(page.getByText(/盘后维护.*已提交发布 2 次操作/)).toHaveCount(0)
    await expect(page.getByText(/盘后维护.*运行结果待确认/)).toHaveCount(0)
    await expect(page.getByText('Runtime 降级', { exact: true })).toHaveCount(0)
    await expect(page.getByText(width === 390 ? /每周历史审计.*发现历史问题.*2026-08-28/ : /每周历史审计.*审计通过.*2026-08-28/)).toHaveCount(0)
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true)
    expectHomeReads(requests)
    await page.screenshot({ path: testInfo.outputPath(`maintenance-${width}.png`), fullPage: true })
  })
}

test('dark full-width market uses only overview and Runtime reads without a research observation panel', async ({ page }) => {
  const requests = []
  await mockMarketHomeApi(page, requests, overview(), runtime('ready'))
  await page.goto('/market')
  await expect(page.locator('.strategy-list-item')).toHaveCount(2)
  await expect(page.locator('.market-dashboard-page')).toHaveCSS('background-color', 'rgb(21, 30, 41)')
  await expect(page.locator('.n-layout-sider, .n-layout-header, .toolbar')).toHaveCount(0)
  await expect(page.getByRole('combobox', { name: '搜索品种' })).toBeVisible()
  await expect(page.getByText(/非实时行情/)).toHaveCount(0)
  await expect(page.getByRole('button', { name: /研究观察/ })).toHaveCount(0)
  await expect(page.getByText('AG · 火天大有 · 买观察 · 15m')).toHaveCount(0)
  expectHomeReads(requests)
})

test('Newow reference messages are isolated to the messages tab', async ({ page }) => {
  const requests = []
  await mockMarketHomeApi(page, requests)
  await page.goto('/market')
  await expect(page.locator('.strategy-list-item')).toHaveCount(2)
  expect(requests).not.toContain('/api/market/messages')
  await page.getByRole('link', { name: '消息', exact: true }).click()
  await expect(page.getByRole('button', { name: /焦煤.*清仓参考/ })).toBeVisible()
  await expect(page.getByRole('button', { name: '苏冰预警', exact: true })).toHaveCount(0)
  expect(requests.unexpected).toEqual([])
})

test('distinguishes empty message history from an unavailable request', async ({ page }) => {
  let current = historyPage([])
  const requests = []
  await mockMarketHomeApi(page, requests, overview(), runtime(), () => current)
  await page.goto('/market')
  await page.getByRole('link', { name: '消息与信号', exact: true }).click()
  const list = page.getByRole('region', { name: '历史消息' })
  await expect(list.getByText('来源读取正常，当前查询范围暂无匹配消息。')).toBeVisible()
  current = null
  await list.getByRole('combobox', { name: '筛选策略' }).selectOption('trend')
  await expect(list.getByText('消息来源读取失败，请刷新重试。')).toBeVisible()
  await expect(list.getByText(/暂无匹配消息/)).toHaveCount(0)
})

test('quote badges and pending strategy icons never invent a target', async ({ page }) => {
  const requests = []
  const value = allTableStatesOverview()
  await mockMarketHomeApi(page, requests, value, runtime('ready'))
  await page.goto('/market')
  await expect(page.locator('.strategy-list-item')).toHaveCount(5)
  await expect(page.locator('.list-change').first()).toHaveText('+1.00%')
  await expect(page.locator('.list-change').nth(1)).toHaveText('-1.00%')
  await expect(page.locator('.list-change').first().locator('span')).toHaveCSS('background-color', 'rgb(55, 37, 47)')
  await expect(page.locator('.list-reference')).toHaveCount(5)
  await expect(page.locator('.list-reference').first()).toHaveText('--')
  await expect(page.getByText('预估目标价')).toHaveCount(0)
  const pending = page.locator('.list-periods').getByRole('img', { name: '数据不足', exact: true })
  await expect(pending).toHaveCount(10)
  await expect(pending.first()).toBeVisible()
  expectHomeReads(requests)
})

test('change header orders 43 products in both directions then restores source order without requests', async ({ page }) => {
  const requests = []
  const value = lightHomeOverview()
  await mockMarketHomeApi(page, requests, value)
  await page.goto('/market')
  await page.locator('summary').filter({ hasText: '牛哇盘后策略摘要' }).click()
  await expect(page.locator('.strategy-list-item')).toHaveCount(43)
  await expect(page.locator('.strategy-sort')).toHaveCount(0)
  const symbols = () => page.locator('.strategy-list-item .product-name small > span:first-child').allTextContents().then(names => names.map(name => name.toLowerCase()))
  const button = page.getByRole('button', {name:/^涨跌幅排序/})
  const sorted = direction => [...value.items].sort((a,b) => {
    if (a.price_change_1d === null || b.price_change_1d === null) return a.price_change_1d === b.price_change_1d ? a.symbol.localeCompare(b.symbol) : a.price_change_1d === null ? 1 : -1
    return (Number(a.price_change_1d)-Number(b.price_change_1d))*direction || a.symbol.localeCompare(b.symbol)
  }).map(row=>row.symbol)
  await button.click()
  await expect(button).toHaveAttribute('aria-label','涨跌幅排序，当前降序')
  expect(await symbols()).toEqual(sorted(-1))
  await button.press('Space')
  await expect(button).toHaveAttribute('aria-label','涨跌幅排序，当前升序')
  expect(await symbols()).toEqual(sorted(1))
  await button.press('Enter')
  await expect(button).toHaveAttribute('aria-pressed','false')
  expect(await symbols()).toEqual(value.items.map(row=>row.symbol))
  expectHomeReads(requests)
})

test('keeps 43 target-day D1 participants visible when PP2609 price change is unavailable', async ({ page }) => {
  const requests = []
  const value = lightHomeOverviewWithUnavailablePrice()
  const pp = value.items.find((item) => item.symbol === 'pp')
  await mockMarketHomeApi(page, requests, value, runtime('ready'))
  await page.route('**/api/v1/market/dominants', route => route.fulfill({ json: {
    items: value.items.map(item => ({ ...item, product: item.symbol })),
  } }))
  const researchReads = []
  await page.route('**/api/v1/market/research/product?**', async route => {
    const query = new URL(route.request().url()).searchParams
    const item = value.items.find(candidate => candidate.symbol === query.get('symbol'))
    expect(item).toBeDefined()
    expect(query.get('series_kind')).toBe('contract')
    expect(query.get('contract')).toBe(item.actual_contract)
    researchReads.push(item.symbol)
    await route.fulfill({ json: {
      ...detailResearch(item.symbol), ...item, series_kind: 'contract', contract: item.actual_contract,
      metric_contract: item.actual_contract, current_dominant: item.actual_contract, as_of: item.data_as_of,
      recent_daily: [{ ...detailBar(item.symbol, 0, Number(item.close)), physical_contract: item.actual_contract,
        trading_day: item.data_as_of, bar_end: item.data_as_of + 'T07:00:00Z' }],
    } })
  })
  await page.goto('/market')

  const table = page.getByRole('table')
  await expect(table.getByRole('row').filter({ has: page.getByRole('button', { name: '看图 ›' }) })).toHaveCount(43)
  const ppRow = table.getByRole('row').filter({ has: page.getByRole('button', { name: `${pp.product_name} PP` }) })
  await expect(ppRow.getByRole('cell').nth(2)).toHaveText('PP2609')
  await expect(ppRow.getByRole('cell').nth(4)).toHaveText('—')
  await expect(page.getByText('已加载日线指标', { exact: true }).locator('..').locator('strong')).toHaveText('43 / 43')
  const search = page.getByRole('combobox', { name: '搜索品种' })
  await search.fill('pp')
  await expect(page.getByRole('option', { name: new RegExp(`${pp.product_name}.*PP`) })).toBeVisible()
  expect(new Set(researchReads)).toEqual(new Set(value.items.map(item => item.symbol)))
  expect(requests.pageErrors).toEqual([])
})

test('sector counts use authority and filtering toggles locally with keyboard row entry', async ({ page }) => {
  const requests = []
  const value = lightHomeOverview()
  await mockMarketHomeApi(page, requests, value)
  await page.goto('/market')
  const precious = page.getByRole('button', { name: /贵金属\s*2/ })
  await precious.click()
  await expect(precious).toHaveAttribute('aria-pressed', 'true')
  await expect(page.locator('.strategy-list-item')).toHaveCount(2)
  await chooseHomeSort(page)
  await precious.click()
  await expect(page.locator('.strategy-list-item')).toHaveCount(43)
  expectHomeReads(requests)
  const cardReads = requests.all.filter(item => item.url.pathname.endsWith('/home-projection')).map(item => item.url.pathname)
  expect(cardReads.length).toBeGreaterThan(0)
  expect(new Set(cardReads).size).toBe(cardReads.length)
  await page.getByRole('button', { name: '白银展开策略摘要' }).press('Enter')
  await page.getByRole('link', { name: '白银趋势策略详情' }).press('Enter')
  await expect(page).toHaveURL(/view=newow.*symbol=ag.*strategy=trend.*series_kind=actual_dominant.*frequency=1d/)
})

test('sort and sector survive refresh and browser back while absent sector recovers to all', async ({ page }) => {
  const requests = []
  await mockMarketHomeApi(page, requests, lightHomeOverview())
  await page.goto('/market')
  await page.getByRole('button', { name: /贵金属\s*2/ }).click()
  await chooseHomeSort(page)
  await page.reload()
  await expect(page.locator('.strategy-list-item')).toHaveCount(2)
  await expect(page.getByRole('button', {name:'涨跌幅排序，当前降序',exact:true})).toHaveAttribute('aria-pressed', 'true')
  expectHomeReads(requests, 2)
  const detailStrategySettled = page.waitForEvent('requestfailed', request => new URL(request.url()).pathname === '/api/v1/market/newow/strategy-detail')
  await page.getByRole('button', { name: '白银展开策略摘要' }).click()
  await page.getByRole('link', { name: '白银趋势策略详情' }).click()
  await expect(page).toHaveURL(/view=newow.*symbol=ag/)
  await expect(page.locator('.market-dashboard-page')).toHaveCount(0)
  await detailStrategySettled
  await expect(page.locator('[data-detail-workspace="newow"]')).toBeVisible()
  const returnRequestStart = requests.all.length
  requests.length = 0
  await page.goBack()
  await expect(page.locator('.strategy-list-item')).toHaveCount(2)
  await expect(page.getByRole('button', {name:'涨跌幅排序，当前降序',exact:true})).toHaveAttribute('aria-pressed', 'true')
  await expect.poll(() => requests.all.slice(returnRequestStart).filter(({ method, url }) => method === 'GET' && url.pathname === '/api/v1/market/newow/product-capabilities').length).toBe(0)
  expectHomeReads(requests, 0, 1, 0)
  await page.evaluate(() => {
    const key = 'guiyi.market-home.preferences.v1'
    const value = JSON.parse(localStorage.getItem(key))
    localStorage.setItem(key, JSON.stringify({ ...value, sector: 'removed-sector' }))
  })
  await page.reload()
  await expect(page.locator('.strategy-list-item')).toHaveCount(43)
  await expect(page.getByRole('button', { name: /全部\s*43/ }).first()).toHaveAttribute('aria-pressed', 'true')
  expect(requests.unexpected).toEqual([])
})

test('restores the actual 43-row layout scroll position immediately after browser back', async ({ page }) => {
  const requests = []
  await mockMarketHomeApi(page, requests, lightHomeOverview())
  await page.goto('/market')
  await expect(page.locator('.strategy-list-item')).toHaveCount(43)
  const last = page.locator('.strategy-list-item').last()
  await last.scrollIntoViewIfNeeded()
  const before = await page.evaluate(() => {
    const content = document.querySelector('.content--market-home')
    const nested = content?.querySelector('.n-layout-scroll-container')
    return Math.max(content?.scrollTop ?? 0, nested?.scrollTop ?? 0, document.scrollingElement?.scrollTop ?? 0)
  })
  expect(before).toBeGreaterThan(500)
  await last.getByRole('button', { name: /展开策略摘要/ }).click()
  await last.getByRole('link', { name: /策略详情/ }).click()
  await expect(page).toHaveURL(/\/market\/chart/)
  const returnRequestStart = requests.all.length
  requests.length = 0
  await page.goBack()
  await expect(page.locator('.strategy-list-item')).toHaveCount(43)
  await expect.poll(() => page.evaluate(() => {
    const content = document.querySelector('.content--market-home')
    const nested = content?.querySelector('.n-layout-scroll-container')
    return Math.max(content?.scrollTop ?? 0, nested?.scrollTop ?? 0, document.scrollingElement?.scrollTop ?? 0)
  })).toBeGreaterThan(before - 10)
  await expect.poll(() => requests.filter(path => path === '/api/runtime/health').length).toBe(1)
  await expect.poll(() => requests.all.slice(returnRequestStart).filter(({ method, url }) => method === 'GET' && url.pathname === '/api/v1/market/newow/product-capabilities').length).toBe(0)
  expectHomeReads(requests, 0, 1, 0)
})

test('legacy menu-only sorting restores as default instead of an invisible active sort', async ({page}) => {
  const requests=[]
  const value=lightHomeOverview()
  await mockMarketHomeApi(page,requests,value)
  await page.addInitScript(()=>{
    localStorage.setItem('guiyi.market-home.preferences.v1',JSON.stringify({
      version:1,sector:'',sort:'close',sortDirection:'desc',compactDensity:false,detailFrequency:'1d',focusRailCollapsed:true,
    }))
  })
  await page.goto('/market')
  await expect(page.locator('.strategy-list-item')).toHaveCount(43)
  await expect(page.getByRole('button',{name:'涨跌幅排序，当前默认',exact:true})).toHaveAttribute('aria-pressed','false')
  const symbols=await page.locator('.strategy-list-item .product-name small > span:first-child').allTextContents()
  expect(symbols.map(value=>value.toLowerCase())).toEqual(value.items.map(row=>row.symbol))
})

test('invalid and blocked preferences fall back safely without hiding available rows', async ({ page }) => {
  const requests = []
  await mockMarketHomeApi(page, requests, overview())
  await page.addInitScript(() => { try { localStorage.setItem('guiyi.market-home.preferences.v1', '{invalid') } catch {} })
  await page.goto('/market')
  await expect(page.locator('.strategy-list-item')).toHaveCount(2)
  await expect(page.getByRole('button', {name:'涨跌幅排序，当前默认',exact:true})).toHaveAttribute('aria-pressed', 'false')
  await page.addInitScript(() => {
    const getItem = Storage.prototype.getItem
    const setItem = Storage.prototype.setItem
    Storage.prototype.getItem = function (key) {
      if (key === 'guiyi.market-home.preferences.v1') throw new DOMException('blocked', 'SecurityError')
      return getItem.call(this, key)
    }
    Storage.prototype.setItem = function (key, value) {
      if (key === 'guiyi.market-home.preferences.v1') throw new DOMException('blocked', 'SecurityError')
      return setItem.call(this, key, value)
    }
  })
  await page.reload()
  await expect(page.locator('.strategy-list-item')).toHaveCount(2)
  await chooseHomeSort(page)
  await expect(page.getByRole('button', {name:'涨跌幅排序，当前降序',exact:true})).toHaveAttribute('aria-pressed', 'true')
  expectHomeReads(requests, 2)
})

test('header product search opens the safe default Newow route', async ({ page }) => {
  const requests = []
  await mockMarketHomeApi(page, requests, overview())
  await page.goto('/market')
  await expect(page.getByRole('heading', { name: '行情总览' })).toBeVisible()
  const quotes = page.getByRole('table')
  await expect(quotes.getByRole('cell', { name: 'AG2601', exact: true })).toBeVisible()
  await expect(quotes.getByRole('cell', { name: 'JM2601', exact: true })).toBeVisible()
  const search = page.getByRole('group', { name: '页面工具' }).getByRole('combobox', { name: '搜索品种' })
  await search.fill('白银')
  await page.getByRole('option', { name: /白银.*AG/ }).click()
  await expect(page).toHaveURL(/\/market\/chart\?/)
  const url = new URL(page.url())
  expect(url.pathname).toBe('/market/chart')
  expect(url.searchParams.get('view')).toBe('newow')
  expect(url.searchParams.get('symbol')).toBe('ag')
  expect(url.searchParams.get('strategy')).toBe('trend')
  expect(url.searchParams.get('frequency')).toBe('1d')
  expect(url.searchParams.get('series_kind')).toBe('actual_dominant')
  expect(requests.unexpected).toEqual([])
})

test('expired overview revalidation retains stale facts and exposes failure', async ({ page }) => {
  await page.clock.install()
  let attempts = 0
  const requests = []
  await mockMarketHomeApi(page, requests, () => ++attempts === 1 ? degradedStaleOverview() : null)
  await page.goto('/market')
  await expect(page.locator('.strategy-list-item')).toHaveCount(1)
  await expect(page.locator('.strategy-list-item .market-state-icon--up')).toHaveCount(0)
  // The home has no manual refresh control. Its visible timer revalidates the five-minute cache.
  await page.clock.fastForward(6 * 60_000)
  await expect.poll(() => attempts).toBe(2)
  await expect(page.getByRole('alert').filter({ hasText: /刷新失败.*上一份成功快照/ })).toBeVisible()
  await expect(page.locator('.strategy-list-item')).toHaveCount(1)
  await expect(page.locator('.strategy-list-item .market-state-icon--up')).toHaveCount(0)
})

test('initial unavailable snapshot invents no counts and no target or product rows', async ({ page }) => {
  const requests = []
  await mockMarketHomeApi(page, requests, null)
  await page.goto('/market')
  await expect(page.getByText(/没有可展示的上一份成功快照/)).toBeVisible()
  await expect(page.locator('.strategy-list-item')).toHaveCount(0)
  await expect(page.getByText(/可用\s*—\s*\/\s*—/)).toHaveCount(0)
  await page.getByRole('combobox', { name: '搜索品种' }).focus()
  await expect(page.getByRole('option', { name: /黄金.*AU/ })).toBeVisible()
  await expect(page.getByText('目录加载失败，无法安全切换品种。', { exact: true })).toHaveCount(0)
  expectHomeReads(requests)
})

for (const [width, height] of [[1280, 800], [1440, 900], [1920, 1080], [2560, 1440]]) {
  test(`43-product dark home fills ${width}px without overflow and supports row focus while scrolling`, async ({ page }) => {
    await page.setViewportSize({ width, height })
    const requests = []
    await mockMarketHomeApi(page, requests, lightHomeOverview())
    await page.goto('/market')
    await page.locator('summary').filter({ hasText: '牛哇盘后策略摘要' }).click()
    await expect(page.locator('.strategy-list-item')).toHaveCount(43)
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
    const list = await page.locator('.strategy-list').boundingBox()
    expect(list.width).toBeGreaterThan((await page.locator('.ws-content').boundingBox()).width * .92)
    await expect(page).toHaveScreenshot(`market-home-${width}.png`, { animations: 'disabled', maxDiffPixels: 500 })
    await page.locator('.strategy-list-item').last().scrollIntoViewIfNeeded()
    await expect(page.locator('.strategy-list-item').last()).toBeInViewport()
    await expect(page.getByRole('link', { name: '我的看盘', exact: true })).toBeVisible()
    await page.locator('.strategy-list-item').last().getByRole('button', { name: /展开策略摘要/ }).focus()
    await expect(page.locator('.strategy-list-item').last().getByRole('button', { name: /展开策略摘要/ })).toHaveCSS('outline-style', 'solid')
    expectHomeReads(requests)
  })
}

test('390px compatibility retains readable market and messages without horizontal overflow', { tag: '@contract-alignment' }, async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 })
  await page.clock.setFixedTime(new Date('2026-09-02T08:00:00Z'))
  const snapshot = overview()
  await mockMarketHomeApi(page, [], snapshot)
  await page.route('**/api/v1/market/product-directory', route => route.fulfill({ json: {
    items: snapshot.items.map(({ symbol, product_name, exchange, sector }) => ({ product: symbol, product_name, exchange, sector })),
  } }))
  await page.goto('/market')
  const quotes = page.getByRole('table')
  const quoteViewport = page.locator('.board-table-wrap')
  const pageFits = () => page.locator('.ws-content').evaluate(content =>
    document.documentElement.scrollWidth <= innerWidth && content.scrollWidth <= content.clientWidth + 1)
  await expect(quotes.getByRole('columnheader', { name: /涨跌幅/ })).toBeVisible()
  await expect(quotes.getByRole('row')).toHaveCount(3)
  await expect(quotes.getByRole('cell', { name: '↑ / ↑', exact: true })).toBeVisible()
  await expect(quotes.getByRole('cell', { name: '↓ / ↓', exact: true })).toBeVisible()
  await expect(page.getByText('日线样本不足', { exact: true })).toBeVisible()
  expect(await pageFits()).toBe(true)
  expect(await quoteViewport.evaluate(el => el.scrollWidth > el.clientWidth)).toBe(true)
  await expect(quoteViewport).toHaveScreenshot('market-home-390-list.png', { animations: 'disabled', maxDiffPixels: 400 })
  await expect(page).toHaveScreenshot('market-home-390.png', { fullPage: true, animations: 'disabled', maxDiffPixels: 400 })
  await page.getByRole('link', { name: '消息', exact: true }).click()
  await expect(page.getByRole('region', { name: '历史消息' }).getByRole('heading', { name: '参考动作记录' })).toBeVisible()
  expect(await pageFits()).toBe(true)
  await page.getByRole('link', { name: '行情总览' }).click()
  const silver = quotes.getByRole('button', { name: /^白银/ })
  await silver.click()
  await expect(silver).toHaveAttribute('aria-expanded', 'true')
  await quotes.getByRole('button', { name: '牛哇参考', exact: true }).click()
  await expect(page).toHaveURL(/view=newow.*symbol=ag/)
})

for (const state of ['loading', 'failed', 'empty']) {
  test(`product directory remains usable when overview is ${state}`, async ({ page }) => {
    const requests = []
    await mockMarketHomeApi(page, requests)
    let release
    const pending = new Promise(resolve => { release = resolve })
    await page.route('**/market/research/home-overview', async route => {
      if (state === 'loading') await pending
      if (state !== 'empty') return route.abort()
      const value = overview()
      value.status = 'degraded'; value.freshness = 'unavailable'
      value.participant_count = 0; value.unavailable_count = 2; value.items = []
      value.summary = Object.fromEntries(Object.keys(value.summary).map(key => [key, 0]))
      value.sectors = value.sectors.map(item => ({ ...item, participant_count: 0, median_price_change_1d: null }))
      return route.fulfill({ json: value })
    })
    try {
      await page.goto('/market')
      if (state === 'empty') {
        await expect(page.locator('.market-home-empty')).toContainText('暂无可用品种')
        await expect(page.getByText('行情快照暂不可用；没有可展示的上一份成功快照。')).toHaveCount(0)
      }
      const search = page.getByRole('combobox', { name: '搜索品种' })
      await search.fill('黄金')
      await expect(page.getByRole('option', { name: /黄金.*AU/ })).toBeVisible()
      await search.press('Escape')
      await page.getByRole('link', { name: '消息与信号', exact: true }).click()
      await page.getByRole('button', { name: '筛选' }).click()
      await page.locator('.market-message-filters select').selectOption('au')
      await expect.poll(() => requests.includes('history:all:au:first')).toBe(true)
      await page.locator('.market-message-filters select').selectOption('jm')
      await expect.poll(() => requests.includes('history:all:jm:first')).toBe(true)
      expect(requests.filter(path => path === '/api/v1/market/product-directory')).toHaveLength(1)
      expect(requests.unexpected).toEqual([])
      expect(requests.pageErrors).toEqual([])
    } finally { release() }
  })
}


test('directory automatic retry and expiry retain accepted options independently from quotes', async ({ page }) => {
  await page.clock.install({ time: new Date('2026-09-02T08:00:00Z') })
  const requests = []
  await mockMarketHomeApi(page, requests)
  let fail = true
  let directoryReads = 0
  await page.route('**/market/product-directory', route => {
    directoryReads++
    return fail ? route.abort() : route.fallback()
  })
  await page.goto('/market')
  const quotes = page.getByRole('table')
  const silver = quotes.getByRole('row').filter({ has: page.getByRole('cell', { name: 'AG2601', exact: true }) })
  const quote = silver.getByRole('cell', { name: '+1.00%', exact: true })
  await expect(quote).toBeVisible()
  const search = page.getByRole('group', { name: '页面工具' }).getByRole('combobox', { name: '搜索品种' })
  const gold = page.getByRole('option', { name: /黄金.*AU/ })
  await search.fill('黄金')
  await expect(page.getByText('目录加载失败，无法安全切换品种。', { exact: true })).toBeVisible()
  await expect(gold).toHaveCount(0)
  expect(directoryReads).toBe(1)
  fail = false
  // A failed directory is retried on the next visible one-minute tick.
  await page.clock.fastForward(60_001)
  await expect(gold).toBeVisible()
  expect(directoryReads).toBe(2)
  fail = true
  // A successful directory has a 24-hour TTL; revalidation failure must retain its options.
  await page.clock.fastForward(24 * 60 * 60_000 + 60_001)
  await expect(page.getByRole('alert').filter({ hasText: '目录刷新失败，已保留上次选项。' })).toBeVisible()
  await expect(gold).toBeVisible()
  await expect(quote).toBeVisible()
  expect(directoryReads).toBe(3)
})

for (const width of [1440, 390]) {
  test(`source price gap keeps recovered quote and unavailable change at width ${width}`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 })
    const value = overviewWithDailyGap(['daily_price_interrupted', 'daily_rewarming'])
    await mockMarketHomeApi(page, [], value)
    await page.goto('/market')
    const row = page.locator('.strategy-list-item').filter({ hasText: '白银' })
    await expect(row).toBeVisible()
    const quality = row.locator('.list-quality-note')
    await expect(quality).toHaveText('历史日线曾有无效价格；日趋势重新预热中')
    await expect(quality).toBeVisible()
    expect((await quality.boundingBox()).height).toBeGreaterThan(15)
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
    await expect(row.locator('.list-price')).toContainText('100')
    await expect(row.locator('.list-change')).toHaveText('—')
    await expect(page.locator('.market-home-snapshot')).toContainText('数据为上一完整交易日收盘价')
    await page.screenshot({ path: `/private/tmp/guiyi-home-quality-${width}.png` })
    // Quality is exposed on each product now, rather than in a removed global disclosure.
    const pending = row.locator('.list-periods').getByRole('img', { name: '数据不足', exact: true })
    await expect(pending).toHaveCount(2)
    await expect(pending.first()).toBeVisible()
    await expect(row.locator('.list-reference')).toHaveText('--')
    await expect(row.locator('.market-state-icon--up')).toHaveCount(0)
  })

  test(`unknown daily history gap preserves quote without describing rewarming at width ${width}`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 })
    const value = overviewWithDailyGap(['daily_history_unavailable'])
    await mockMarketHomeApi(page, [], value)
    await page.goto('/market')
    const row = page.locator('.strategy-list-item').filter({ hasText: '白银' })
    const quality = row.locator('.list-quality-note')
    await expect(quality).toHaveText('日线历史不完整；日线指标不可用')
    await expect(quality).toBeVisible()
    expect((await quality.boundingBox()).height).toBeGreaterThan(15)
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
    await expect(row).not.toContainText('重新预热中')
    await expect(row.locator('.list-price')).toContainText('100')
    await expect(row.locator('.list-change')).toHaveText('—')
  })
}

test('messages disclose partial source coverage and expose all supported frequency filters', async ({ page }) => {
  const requests = []
  await mockMarketHomeApi(page, requests)
  let source = { ...newowSource.newow, excluded_streams: 1 }
  let status = 200
  await page.route('**/api/market/messages?**', route => route.fulfill({ status, json: {
    items: [], next_cursor: null, available_count: 0, coverage: 'partial',
    sources: { newow: source },
    snapshot: { cutoff: '2026-10-15T08:00:00Z' },
  } }))
  await page.goto('/market')
  await page.getByRole('link', { name: '消息与信号', exact: true }).click()
  const list = page.getByRole('region', { name: '历史消息' })
  await expect(list.getByText(/来源覆盖不完整，当前读到 0 条。/)).toBeVisible()
  const period = list.getByRole('combobox', { name: '筛选周期' })
  await expect(period.locator('option')).toHaveText(['全部周期', '60分钟', '日线', '周线'])
  source = { ...source, status: 'unavailable' }
  await period.selectOption('60m')
  await expect(period).toHaveValue('60m')
  await expect(list.getByText('消息来源读取失败，请刷新重试。')).toBeVisible()
  await expect(list.getByText(/当前读到 0 条/)).toHaveCount(0)
  status = 504
  await page.getByRole('button', { name: '刷新', exact: true }).click()
  await expect(list.getByText('消息来源读取超时，请刷新重试。')).toBeVisible()
})


test('missing projections display computing without requesting strategy computation', async ({ page }) => {
  const requests = []
  await mockMarketHomeApi(page, requests)
  await page.route('**/api/v1/market/newow/home-projection', route => {
    const value = homeProjection(lightHomeOverview().items.map(item => ({ product: item.symbol, strategies: Object.fromEntries(['trend','oscillation'].map(strategy => [strategy, Object.fromEntries(['1d','1w'].map(period => [period, {status:'unavailable',state:null}]))])) })))
    for (const item of value.items) { item.projection_status = 'missing'; item.computed_at = null; item.period_status = {'1d':'missing','1w':'missing'} }
    return route.fulfill({json:value})
  })
  await page.goto('/market')
  await expect(page.locator('.strategy-list-item').first()).toContainText('计算中')
  expect(requests.all.some(item => /home-cards|home-card-performance|home-card-display-cache/.test(item.url.pathname))).toBe(false)
})

test('message types restore twenty-row pages and cursor without a second request', async ({ page }) => {
  const requests = []
  await mockMarketHomeApi(page, requests, overview(), runtime(), url => historyPage(historyEvents(url.searchParams.get('cursor') ? 21 : 1, 20), url.searchParams.get('cursor') ? 'third' : 'second'))
  await page.goto('/market')
  await page.getByRole('link', { name: '消息', exact: true }).click()
  const rows = page.locator('.market-message-list > button')
  await expect(rows).toHaveCount(20)
  await page.getByRole('button', { name: '加载更多', exact: true }).click()
  await expect(rows).toHaveCount(40)
  await page.getByRole('button', { name: '趋势策略', exact: true }).click()
  await expect(rows).toHaveCount(20)
  const before = requests.filter(value => value.startsWith('history:')).length
  await page.getByRole('button', { name: '全部策略', exact: true }).click()
  await expect(rows).toHaveCount(40)
  await page.waitForTimeout(100)
  expect(requests.filter(value => value.startsWith('history:')).length).toBe(before)
  await page.getByRole('button', { name: '加载更多', exact: true }).click()
  await expect.poll(() => requests.filter(value => value.endsWith(':third')).length).toBe(1)
  expect(requests.pageErrors).toEqual([])
})

test('message search debounces typing and Enter/filter submit the latest text once', async ({ page }) => {
  const requests = [], queries = []
  await mockMarketHomeApi(page, requests, overview(), runtime(), url => { queries.push(new URL(url)); return historyPage() })
  await page.goto('/market')
  await page.getByRole('link', { name: '消息', exact: true }).click()
  await expect(page.locator('.market-message-list > button')).toHaveCount(2)
  const search = page.getByRole('searchbox', { name: '搜索消息' })
  await search.fill('j'); await search.fill('jm')
  await page.waitForTimeout(150); expect(queries).toHaveLength(1)
  await expect.poll(() => queries.length).toBe(2)
  expect(queries.at(-1).searchParams.get('search')).toBe('jm')
  await search.fill('ag'); await search.press('Enter')
  await expect.poll(() => queries.length).toBe(3)
  await page.waitForTimeout(400); expect(queries).toHaveLength(3)
  await search.fill('rb'); await page.getByRole('button', { name: '趋势策略', exact: true }).click()
  await expect.poll(() => queries.length).toBe(4)
  expect(queries.at(-1).searchParams.get('search')).toBe('rb')
  await page.waitForTimeout(400); expect(queries).toHaveLength(4)
  expect(requests.pageErrors).toEqual([])
})

test('a changed background message snapshot waits for clicking the update notice', async ({ page }) => {
  const requests = []
  await mockMarketHomeApi(page, requests)
  let version = 1
  await page.route('**/api/market/messages?**', route => {
    const event = historyEvents(version, 1)[0]
    return route.fulfill({ json: {
      dataset_hash: `version-${version}`, items: [{ source: 'newow', id: String(event.id), symbol: event.symbol, bar_end: event.bar_end, event }],
      next_cursor: null, resume_cursor: null, available_count: 1, coverage: 'complete', sources: newowSource, snapshot: { cutoff: new Date().toISOString() },
    } })
  })
  await page.goto('/market')
  await page.getByRole('link', { name: '消息', exact: true }).click()
  const firstTime = await page.locator('.market-message-list time').getAttribute('datetime')
  await page.clock.setFixedTime(new Date(Date.now() + 31_000))
  version = 2
  await page.getByRole('button', { name: '趋势策略', exact: true }).click()
  await expect(page.locator('.market-message-list > button')).toHaveCount(1)
  await page.getByRole('button', { name: '全部策略', exact: true }).click()
  const notice = page.getByRole('button', { name: '消息已更新，点击查看', exact: true })
  await expect(notice).toBeVisible()
  await expect(page.locator('.market-message-list time')).toHaveAttribute('datetime', firstTime)
  await notice.click()
  await expect(notice).toHaveCount(0)
  await expect(page.locator('.market-message-list time')).not.toHaveAttribute('datetime', firstTime)
  expect(requests.pageErrors).toEqual([])
})


for (const width of [1440, 390]) {
  for (const rewarming of [false, true]) {
    test(`weekly source quality disclosure rewarming=${rewarming} at width ${width}`, async ({ page }) => {
      await page.setViewportSize({ width, height: 900 })
      const reasons = ['weekly_price_interrupted', ...(rewarming ? ['weekly_rewarming'] : [])]
      await mockMarketHomeApi(page, [], overviewWithDailyGap(reasons))
      await page.goto('/market')
      const row = page.locator('.strategy-list-item').filter({ hasText: '白银' })
      const quality = row.locator('.list-quality-note')
      if (rewarming) {
        await expect(quality).toHaveText('历史周线曾受源价格异常影响；周趋势重新预热中')
        await expect(quality).toBeVisible()
      } else {
        await expect(quality).toHaveCount(0)
      }
      expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
    })
  }
}
