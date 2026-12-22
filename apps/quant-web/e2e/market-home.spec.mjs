import { expect, test as base } from '@playwright/test'
import { detailBar, detailResearch, installDetailFakeWebSocket, mockMarketDetail } from './market-detail.helpers.mjs'
import { lightHomeOverview, lightHomeOverviewWithUnavailablePrice } from './fixtures/market-home-light.mjs'

const market = '/api/v1/market'
const directory = market + '/product-directory'
const mapping = market + '/dominants'
const research = market + '/research/product'
const spot = market + '/spot-quotes'
const months = market + '/contract-directory'
const runtimePath = '/api/runtime/health'
const accountPath = '/api/v1/subing-portfolio/status'
const allowed = new Set([runtimePath, directory, mapping, research, spot, months])

// A chart has its own reads. The board must not prefetch messages, alerts, overview,
// Newow projections, reference cards or capabilities, including on back/refresh.
const test = base.extend({
  reads: [async ({ page }, use) => {
    const reads = [], errors = [], chartTeardown = []
    let chartOpened = false
    page.on('framenavigated', frame => {
      if (frame === page.mainFrame() && new URL(frame.url()).pathname === '/market/chart') chartOpened = true
    })
    page.on('pageerror', error => errors.push(error.message))
    page.on('request', request => {
      const url = new URL(request.url())
      if (!url.pathname.startsWith('/api/') || new URL(page.url()).pathname !== '/market') return
      // Leaving a Newow chart can start then immediately abort the chart's account read.
      if (chartOpened && request.method() === 'GET' && url.pathname === accountPath) {
        chartTeardown.push(request)
        return
      }
      reads.push(url)
      if (request.method() !== 'GET' || !allowed.has(url.pathname)) errors.push(request.method() + ' ' + url.pathname)
    })
    await installDetailFakeWebSocket(page)
    await use(path => reads.filter(url => url.pathname === path))
    expect(errors).toEqual([])
    for (const request of chartTeardown) expect(request.failure()?.errorText).toContain('ERR_ABORTED')
  }, { auto: true }],
})

function runtime(status = 'ok') {
  return { status, generated_at: '2026-09-02T01:00:00Z', readonly: true, would_start_services: false, would_enqueue_jobs: false, components: {} }
}

function product(symbol, product_name, sector, daily_trend, weekly_trend, change) {
  return {
    symbol, product_name, sector, exchange: symbol === 'jm' ? 'DCE' : 'SHFE',
    actual_contract: symbol.toUpperCase() + '2601', dominant_mapping_date: '2026-09-02', data_as_of: '2026-09-02',
    close: 100, price_change_1d: change, daily_trend, weekly_trend, reason_codes: [],
    volume_ratio20: 1.2, oi_change_1d: null,
  }
}
function products() {
  return [product('ag', '白银', 'precious', 'up', 'up', 0.01), product('jm', '焦煤', 'black', 'down', 'down', -0.02)]
}

function productResearch(item) {
  const { symbol, actual_contract: contract, data_as_of: day, price_change_1d: change } = item
  const previous = new Date(Date.parse(day) - 86_400_000).toISOString().slice(0, 10)
  function bar(date, close) {
    return { ...detailBar(symbol, 0, close), physical_contract: contract, trading_day: date, bar_end: date + 'T07:00:00Z' }
  }
  // The board derives change from two D1 closes. PP's prior close is invalid,
  // whereas a missing history segment supplies only the recovered day's bar.
  const recent_daily = [bar(day, Number(item.close))]
  if (change !== null) recent_daily.unshift(bar(previous, Number(item.close) / (1 + Number(change))))
  else if (contract === 'PP2609') recent_daily.unshift(bar(previous, 0))
  return {
    ...detailResearch(symbol), product_name: item.product_name, exchange: item.exchange, sector: item.sector,
    series_kind: 'contract', contract, metric_contract: contract, current_dominant: contract,
    dominant_mapping_date: item.dominant_mapping_date, as_of: day, recent_daily,
    daily_trend: item.daily_trend, weekly_trend: item.weekly_trend, quality_reasons: item.reason_codes,
    volume_ratio20: item.volume_ratio20, oi_change_1d: item.oi_change_1d,
  }
}

async function mockBoard(page, items = products(), health = runtime()) {
  const options = items.map(({ symbol, product_name, exchange, sector }) => ({ product: symbol, product_name, exchange, sector }))
  await mockMarketDetail(page, { products: options })
  await page.route('**/api/v1/subing-portfolio/status', route =>
    route.fulfill({ json: { status: 'NOT_STARTED', run_id: null, products: [], account: {}, auto_order: false } }))
  await page.route(url => url.pathname.startsWith('/api/'), async route => {
    const { pathname, searchParams: query } = new URL(route.request().url())
    if (new URL(page.url()).pathname !== '/market' || pathname === accountPath) return route.fallback()
    if (pathname === directory) return route.fulfill({ json: { items: options } })
    if (pathname === runtimePath) return route.fulfill({ json: health })
    if (pathname === mapping) return route.fulfill({ json: {
      items: items.map(({ actual_contract, dominant_mapping_date }, index) =>
        ({ ...options[index], actual_contract, dominant_mapping_date })),
    } })
    if (pathname === spot) return route.fulfill({ json: { quotes: {} } })
    const item = items.find(row => row.symbol === query.get('symbol'))
    if (pathname === months && item) return route.fulfill({ json: {
      symbol: item.symbol, items: [{ contract: item.actual_contract, frequencies: ['1d'] }],
    } })
    if (pathname === research && item) {
      expect(Object.fromEntries(query)).toEqual({
        board_quality: 'true', symbol: item.symbol, series_kind: 'contract', contract: item.actual_contract,
      })
      return route.fulfill({ json: productResearch(item) })
    }
    return route.abort()
  })
}

const nav = page => page.getByRole('navigation', { name: '我的看盘功能导航' })
const watch = page => page.getByRole('navigation', { name: '工作站主导航' }).getByRole('link', { name: '看盘', exact: true })
const search = page => page.getByRole('combobox', { name: '搜索品种' })
const filter = page => page.getByRole('searchbox', { name: '筛选期货行情' })
const table = page => page.getByRole('table')
const rows = page => table(page).getByRole('row').filter({ has: page.getByRole('button', { name: '看图 ›' }) })
const quote = (page, name = '白银 AG') => table(page).getByRole('row').filter({ has: page.getByRole('button', { name, exact: true }) })
const cell = (row, column) => row.getByRole('cell').nth(column)
const metric = (page, label) => page.getByRole('article').filter({ hasText: label }).locator('strong')
const sector = (page, name) => page.locator('.board-sectors').getByRole('button', { name, exact: true })
const sort = (page, name) => table(page).getByRole('button', { name, exact: true })
const symbols = page => table(page).locator('.board-name small')
const switchPanel = (page, name) => nav(page).getByRole('link', { name }).click()

async function ready(page, count = 2, url = '/market') {
  await page.goto(url)
  await expect(metric(page, '已加载日线指标')).toHaveText(`${count} / ${count}`)
  await expect(rows(page)).toHaveCount(count)
}

async function expectChart(page, symbol, view = 'newow', contract) {
  await expect(page.locator('.market-detail-page')).toBeVisible()
  await expect(page.locator('.market-board-page')).toHaveCount(0)
  const url = new URL(page.url())
  expect(url.pathname).toBe('/market/chart')
  expect(Object.fromEntries(url.searchParams)).toEqual({
    view, symbol, frequency: '1d', ...(contract ? { series_kind: 'contract', contract } : { series_kind: 'actual_dominant' }),
  })
}

function expectInitialReads(reads, items = products()) {
  for (const path of [directory, mapping, runtimePath]) expect(reads(path), path).toHaveLength(1)
  expect(reads(research).map(url => url.searchParams.get('symbol')).sort()).toEqual(items.map(item => item.symbol).sort())
  expect(reads(spot).map(url => url.searchParams.get('source')).sort()).toEqual(['rqdata', 'sunsirs', 'supplement'])
  expect(reads(months)).toHaveLength(0)
}

async function expectNoRetiredPanels(page) {
  await expect(page.getByRole('link', { name: /消息/ })).toHaveCount(0)
  await expect(page.getByRole('button', { name: /消息|研究观察|苏冰预警/ })).toHaveCount(0)
  await expect(page.getByText(/历史消息|有新消息|研究观察|目标价|策略计算中|加载更多|非实时行情|买观察|卖观察/)).toHaveCount(0)
  await expect(page.locator('.market-dashboard-page, .strategy-sort, .market-message-filters')).toHaveCount(0)
}

test('the workstation opens the chart and its 行情总览 link reaches the board', async ({ page }) => {
  await mockBoard(page)
  await page.goto('/')
  await expect(page.locator('.market-detail-page')).toBeVisible()
  const initial = new URL(page.url())
  expect(initial.pathname).toBe('/market/chart')
  expect(Object.fromEntries(initial.searchParams)).toEqual({
    view: 'free', symbol: 'jm', frequency: '60m', series_kind: 'actual_dominant',
  })
  await expect(watch(page)).toHaveAttribute('aria-current', 'page')
  await switchPanel(page, '行情总览')
  await expect(page).toHaveURL(/\/market$/)
  await expect(metric(page, '已加载日线指标')).toHaveText('2 / 2')
  await expectNoRetiredPanels(page)
  await watch(page).click()
  await expect(page).toHaveURL(initial.href)
  await expect(page.locator('.market-detail-page')).toBeVisible()
})

test('看盘 keeps one keyboard search and opens a daily indicator chart without selecting a strategy', async ({ page }) => {
  await mockBoard(page)
  await ready(page)
  await expect(watch(page)).toHaveAttribute('aria-current', 'page')
  await expect(nav(page).getByRole('link')).toHaveText(['行情总览', '图表工作台', '市场扫描'])
  await expect(nav(page).getByRole('link', { name: '行情总览' })).toHaveAttribute('aria-current', 'page')
  await expect(search(page)).toHaveCount(1)
  await search(page).fill('jm')
  await expect(page.getByRole('option', { name: /焦煤.*JM/ })).toBeVisible()
  await search(page).press('Enter')
  await expectChart(page, 'jm')
  await expect(watch(page)).toHaveAttribute('aria-current', 'page')
  await expect(nav(page).getByRole('link', { name: '图表工作台' })).toHaveAttribute('aria-current', 'page')
  await expect(search(page)).toHaveAttribute('placeholder', /焦煤 JM/)
  const list = page.getByRole('listbox', { name: '搜索品种' })
  await expect(list).toHaveCount(0)
  await search(page).click()
  await expect(page.getByRole('option', { name: /焦煤.*JM/ })).toBeVisible()
  await search(page).press('Escape')
  await expect(list).toHaveCount(0)
})

test('a Chinese product name opens the same safe default by mouse', async ({ page }) => {
  await mockBoard(page)
  await ready(page)
  await search(page).fill('白银')
  await page.getByRole('option', { name: /白银.*AG/ }).click()
  await expectChart(page, 'ag')
})

for (const key of ['tab', 'panel']) {
  test(`retired ${key}=messages bookmarks discard message state without fetching it`, async ({ page, reads }) => {
    await mockBoard(page)
    await ready(page, 2, `/market?${key}=messages&symbol=jm&frequency=1w&action=BUILD&cursor=old`)
    await expect(page).toHaveURL(/\/market$/)
    await expectNoRetiredPanels(page)
    expectInitialReads(reads)
  })
}

test('board, scanner and contract list share the directory without exposing messages or strategy cards', async ({ page, reads }) => {
  await mockBoard(page)
  await ready(page)
  await expectNoRetiredPanels(page)
  await switchPanel(page, '市场扫描')
  await expect(page.getByRole('heading', { name: '市场扫描' })).toBeVisible()
  await expect(nav(page).getByRole('link', { name: '市场扫描' })).toHaveAttribute('aria-current', 'page')
  await expectNoRetiredPanels(page)
  await page.getByRole('link', { name: '合约列表' }).click()
  await expect(page.getByRole('heading', { name: '合约列表' })).toBeVisible()
  await expectNoRetiredPanels(page)
  await switchPanel(page, '行情总览')
  await expect(metric(page, '已加载日线指标')).toHaveText('2 / 2')
  expect(reads(directory)).toHaveLength(1)
  expect(reads(research)).toHaveLength(2)
})

for (const contract of [false, true]) {
  test(`contracts open a free chart with ${contract ? 'a fixed month' : 'the actual dominant series'}`, async ({ page, reads }) => {
    await mockBoard(page)
    await page.goto('/market?panel=contracts')
    await page.getByRole('searchbox', { name: '搜索合约' }).fill('jm2601')
    await expect(page.getByText('1 个合约')).toBeVisible()
    const row = table(page).getByRole('row').filter({ hasText: '焦煤' })
    await expect(row).toContainText('2026-09-02')
    expect(reads(research)).toHaveLength(0)
    await row.getByRole('button', { name: contract ? '指定合约' : '真实主力' }).click()
    await expectChart(page, 'jm', 'free', contract ? 'JM2601' : undefined)
  })
}

async function sendMinute(page, type, time, overrides = {}) {
  const day = overrides.trading_day ?? '2026-09-02'
  const item = {
    symbol: 'ag', physical_contract: 'AG2601', trading_day: day, bar_end: day + 'T' + time + ':00Z',
    price: '112.5', previous_close: '100', price_change: '0.125', source: 'completed_1m',
    availability: 'live', phase: 'TRADING', reason: null, ...overrides,
  }
  await page.evaluate(frame => {
    const sockets = window.__marketDetailSockets.filter(socket =>
      !socket.closed && new URL(socket.url, location.href).pathname === '/api/v1/market/research/home-live/ws')
    if (sockets.length !== 1) throw new Error('Expected one active home socket')
    sockets[0].onmessage({ data: JSON.stringify(frame) })
  }, {
    type, schema_version: 1, observed_at: day + 'T' + time + ':01Z',
    ...(type === 'quote' ? { item } : { items: [item] }),
    ...(type === 'reset' ? { reason: 'AUTHORITY_CHANGED' } : { scope: 'operational' }),
  })
}

test('one operational socket overlays a completed minute, drops older quotes and retains the disconnected snapshot', async ({ page, reads }) => {
  await mockBoard(page)
  await ready(page)
  const row = quote(page)
  await sendMinute(page, 'snapshot', '02:31')
  await expect(page.locator('.board-heading')).toContainText('分钟行情已连接 · 10:31')
  await expect(cell(row, 3)).toHaveText('112.50')
  await expect(cell(row, 7)).toHaveText('+12.50%')
  await expect(row.locator('.board-name')).toHaveAttribute('aria-expanded', 'false')
  await expect(page.locator('.board-side')).toContainText('已完成分钟')
  await expect(page.getByRole('img', { name: '白银日线收盘价走势' })).toBeVisible()
  await expect(page.locator('.board-spark figcaption')).toHaveText('最近 2 根日线 · 截至 2026-09-02')
  await sendMinute(page, 'quote', '02:32', { bar_end: '2026-09-02T02:30:00Z', price: '99', price_change: '-0.01' })
  await expect(cell(row, 3)).toHaveText('112.50')
  await page.evaluate(() => window.__marketDetailSockets.find(item => item.url.includes('/research/home-live/ws')).close())
  await expect(page.locator('.board-heading')).toContainText('断线保留最新快照 · 10:31')
  await expect(cell(row, 3)).toHaveText('112.50')
  await expect(cell(row, 7)).toHaveText('+12.50%')
  expectInitialReads(reads)
})

test('an authority reset rechecks the mapping once and never attaches the old daily indicators to the next contract', async ({ page, reads }) => {
  await mockBoard(page)
  await ready(page)
  await sendMinute(page, 'snapshot', '02:31')
  await sendMinute(page, 'quote', '02:32', { price: '113', price_change: '0.13' })
  await sendMinute(page, 'quote', '02:33', { price: '114', price_change: '0.14' })
  const row = quote(page)
  await expect(cell(row, 3)).toHaveText('114.00')
  await expect(cell(row, 11)).toHaveText('1.20')
  expectInitialReads(reads)
  await sendMinute(page, 'reset', '02:31', {
    physical_contract: 'AG2701', trading_day: '2026-09-03', price: '120', previous_close: null, price_change: null,
  })
  await expect.poll(() => reads(mapping).length).toBe(2)
  await expect(cell(row, 2)).toHaveText('AG2701')
  await expect(cell(row, 3)).toHaveText('120.00')
  await expect(cell(row, 7)).toHaveText('—')
  await expect(cell(row, 11)).toHaveText('—')
  await expect(cell(row, 12)).toHaveAttribute('title', '待核验 / 待核验')
  await expect(metric(page, '市场广度')).toHaveText('— / —')
  await expect(metric(page, '已加载日线指标')).toHaveText('1 / 2')
  expect(reads(mapping)).toHaveLength(2)
})

test('daily and weekly states include neutral, unavailable and divergence without exposing strategy targets', async ({ page, reads }) => {
  const items = [
    ...products(),
    product('au', '黄金', 'precious', 'neutral', 'neutral', 0),
    product('rb', '螺纹钢', 'steel', 'unavailable', 'unavailable', null),
    product('cu', '铜', 'nonferrous', 'up', 'down', 0.03),
  ]
  items[0].volume_ratio20 = 1.5
  items[3].volume_ratio20 = null
  await mockBoard(page, items)
  await ready(page, 5)
  await expect(metric(page, '观察品种')).toHaveText('5')
  await expect(metric(page, '市场广度')).toHaveText('2 / 1')
  await expect(metric(page, '成交活跃')).toHaveText('1 个')
  await expect(page.getByText('日线量比 ≥ 1.5 · 有值 4 个')).toBeVisible()
  for (const [name, change, trends, label] of [
    ['白银 AG', '+1.00%', '↑ / ↑', '偏多 / 偏多'], ['焦煤 JM', '-2.00%', '↓ / ↓', '偏空 / 偏空'],
    ['黄金 AU', '0.00%', '→ / →', '中性 / 中性'], ['螺纹钢 RB', '—', '— / —', '待核验 / 待核验'],
    ['铜 CU', '+3.00%', '↑ / ↓', '偏多 / 偏空'],
  ]) {
    const row = quote(page, name)
    await expect(cell(row, 7)).toHaveText(change)
    await expect(cell(row, 12)).toHaveText(trends)
    await expect(cell(row, 12)).toHaveAttribute('title', label)
  }
  await expect(page.locator('.board-rank')).toHaveCount(4)
  await expect(page.locator('.board-rank').first()).toContainText('铜')
  await expectNoRetiredPanels(page)
  expectInitialReads(reads, items)
})

test('same-day spot and basis stay separate from the physical close and mismatched dates never yield a basis', async ({ page }) => {
  await mockBoard(page)
  await page.route('**/market/spot-quotes?**', route => {
    const source = new URL(route.request().url()).searchParams.get('source')
    const quotes = {
      rqdata: { ag: { source: 'rqdata', code: 'AG9999.SGEX', instrument: '白银', price: '125', unit: '元/千克', date: '2026-09-02' } },
      sunsirs: { jm: { instrument: '焦煤', price: '120', unit: '元/吨', date: '2026-09-01' } },
    }
    return route.fulfill({ json: { quotes: quotes[source] ?? {} } })
  })
  await ready(page)
  const ag = quote(page), jm = quote(page, '焦煤 JM')
  await expect(page.getByText('现货参考 2/2 · 同日 1 · 筛选 2')).toBeVisible()
  await expect(cell(ag, 3)).toHaveText('100.00')
  await expect(cell(ag, 4)).toHaveText('125.00')
  await expect(cell(ag, 5)).toHaveText('+25.00')
  await expect(cell(ag, 6)).toHaveText('+20.00%')
  await expect(cell(jm, 4)).toContainText('2026-09-01')
  await expect(cell(jm, 4)).toHaveAttribute('title', /与当前期货交易日不一致，?不计算基差/)
  await expect(cell(jm, 5)).toHaveText('—')
  await expect(cell(jm, 6)).toHaveText('—')
})

test('keeps 43 target-day D1 participants visible when PP2609 price change is unavailable', async ({ page, reads }) => {
  const { items, summary } = lightHomeOverviewWithUnavailablePrice()
  await mockBoard(page, items)
  await ready(page, 43)
  const pp = quote(page, '聚丙烯 PP')
  await expect(cell(pp, 2)).toHaveText('PP2609')
  await expect(cell(pp, 3)).toHaveText('1,234.50')
  await expect(cell(pp, 4)).toHaveText('—')
  await expect(cell(pp, 7)).toHaveText('—')
  await expect(metric(page, '市场广度')).toHaveText(`${summary.price_up_count} / ${summary.price_down_count}`)
  await search(page).fill('pp')
  await expect(page.getByRole('option', { name: /聚丙烯.*PP/ })).toBeVisible()
  expectInitialReads(reads, items)
})

test('change sorts 43 products in both directions, keeping missing values last and ties by symbol', async ({ page, reads }) => {
  const { items } = lightHomeOverviewWithUnavailablePrice()
  // Use equal closes for equal returns, with deliberately nonalphabetical input.
  for (const item of items) if (item.price_change_1d !== null) item.close = 100
  items.reverse()
  await mockBoard(page, items)
  await ready(page, 43)
  const ordered = direction => items.filter(row => row.price_change_1d !== null)
    .sort((a, b) => direction * (Number(a.price_change_1d) - Number(b.price_change_1d)) || a.symbol.localeCompare(b.symbol))
    .map(row => row.symbol.toUpperCase()).concat('PP')
  await expect(symbols(page)).toHaveText(ordered(-1))
  await sort(page, '涨跌幅 ↓').press('Space')
  await expect(symbols(page)).toHaveText(ordered(1))
  await sort(page, '涨跌幅 ↑').press('Enter')
  await expect(symbols(page)).toHaveText(ordered(-1))
  await sort(page, '品种 ↕').click()
  await expect(symbols(page)).toHaveText(items.map(row => row.symbol.toUpperCase()).sort())
  expectInitialReads(reads, items)
})

test('taxonomy filters all 43 products locally and keyboard row entry opens the selected reference chart', async ({ page, reads }) => {
  const { items } = lightHomeOverview()
  await mockBoard(page, items)
  await ready(page, 43)
  await sector(page, '贵金属').click()
  await expect(sector(page, '贵金属')).toHaveAttribute('aria-pressed', 'true')
  await expect(rows(page)).toHaveCount(2)
  await expect(page.locator('.board-toolbar')).toContainText('筛选 2')
  await expect(metric(page, '观察品种')).toHaveText('43')
  await expect(quote(page)).toBeVisible()
  await expect(quote(page, '黄金 AU')).toBeVisible()
  await sector(page, '全部').click()
  await expect(rows(page)).toHaveCount(43)
  await filter(page).fill('AG2611')
  await expect(rows(page)).toHaveCount(1)
  const button = quote(page).locator('.board-name')
  await button.focus()
  await button.press('Enter')
  await expect(button).toHaveAttribute('aria-expanded', 'true')
  await expect(table(page).locator('.board-expanded')).toContainText('AG2611')
  expectInitialReads(reads, items)
  await table(page).getByRole('button', { name: '牛哇参考' }).press('Enter')
  await expectChart(page, 'ag')
})

test('favorite, query and ranking actions change selection without refetching the board', async ({ page, reads }) => {
  await mockBoard(page)
  await ready(page)
  await quote(page).getByRole('button', { name: '加入自选 白银' }).click()
  await page.getByRole('button', { name: '★ 自选 1' }).click()
  await expect(symbols(page)).toHaveText(['AG'])
  await expect(quote(page).getByRole('button', { name: '移出自选 白银' })).toHaveAttribute('aria-pressed', 'true')
  await sector(page, '贵金属').click()
  await filter(page).fill('焦煤')
  await expect(page.getByText('没有匹配品种')).toBeVisible()
  await expect(page.getByRole('button', { name: '打开看盘 ›' })).toBeDisabled()
  const ranked = page.locator('.board-rank')
  await expect(ranked.first()).toContainText('焦煤')
  await ranked.first().click()
  await expect(filter(page)).toHaveValue('')
  await expect(sector(page, '全部')).toHaveAttribute('aria-pressed', 'true')
  await expect(rows(page)).toHaveCount(2)
  await expect(page.locator('.board-side')).toContainText('JM2601')
  await expect(quote(page, '焦煤 JM').locator('.board-name')).toHaveAttribute('aria-expanded', 'true')
  expectInitialReads(reads)
  await page.getByRole('button', { name: '打开看盘 ›' }).click()
  await expectChart(page, 'jm', 'free')
})

test('sector and explicit sort survive reload and browser back without rereading the daily series', async ({ page, reads }) => {
  const { items } = lightHomeOverview()
  await mockBoard(page, items)
  await ready(page, 43)
  await sector(page, '贵金属').click()
  await sort(page, '涨跌幅 ↓').click()
  await page.reload()
  await expect(metric(page, '已加载日线指标')).toHaveText('43 / 43')
  await expect(symbols(page)).toHaveText(['AG', 'AU'])
  await expect(sort(page, '涨跌幅 ↑')).toHaveClass(/active/)
  await expect(sector(page, '贵金属')).toHaveAttribute('aria-pressed', 'true')
  await expect.poll(() => reads(research).length).toBe(86)
  await quote(page).getByRole('button', { name: '看图 ›' }).click()
  await expectChart(page, 'ag')
  await page.goBack()
  await expect(symbols(page)).toHaveText(['AG', 'AU'])
  await expect(sort(page, '涨跌幅 ↑')).toHaveClass(/active/)
  await expect(sector(page, '贵金属')).toHaveAttribute('aria-pressed', 'true')
  expect(reads(research)).toHaveLength(86)
})

test('a saved sector removed from the product directory recovers to the full list', async ({ page }) => {
  await mockBoard(page)
  await ready(page)
  await sector(page, '贵金属').click()
  await page.evaluate(() => {
    const key = 'guiyi.market-home.preferences.v1'
    const value = JSON.parse(localStorage.getItem(key))
    localStorage.setItem(key, JSON.stringify({ ...value, sector: 'removed-sector' }))
  })
  await page.reload()
  await expect(metric(page, '已加载日线指标')).toHaveText('2 / 2')
  await expect(rows(page)).toHaveCount(2)
  await expect(sector(page, '全部')).toHaveAttribute('aria-pressed', 'true')
})

test('returns to the last quote in the actual workstation scroll container', async ({ page, reads }) => {
  const { items } = lightHomeOverview()
  await mockBoard(page, items)
  await ready(page, 43)
  const last = rows(page).last()
  await last.scrollIntoViewIfNeeded()
  const scrolled = () => page.locator('.ws-content').evaluate(node => node.scrollTop)
  const before = await scrolled()
  expect(before).toBeGreaterThan(500)
  const symbol = (await last.locator('.board-name small').innerText()).toLowerCase()
  await last.getByRole('button', { name: '看图 ›' }).click()
  await expectChart(page, symbol)
  await page.goBack()
  await expect(rows(page)).toHaveCount(43)
  await expect.poll(async () => Math.abs(await scrolled() - before)).toBeLessThan(10)
  await expect(last).toBeInViewport()
  expect(reads(research)).toHaveLength(43)
  expect(reads(mapping)).toHaveLength(1)
  expect(reads(directory)).toHaveLength(1)
})

test('the retired menu sort does not override the visible default', async ({ page }) => {
  await page.addInitScript(() => {
    localStorage.setItem('guiyi.market-home.preferences.v1', JSON.stringify({
      version: 1, sector: '', sort: 'close', sortDirection: 'desc', compactDensity: false, detailFrequency: '1d', focusRailCollapsed: true,
    }))
  })
  const items = products()
  items[1].close = 120
  await mockBoard(page, items)
  await ready(page)
  await expect(sort(page, '涨跌幅 ↓')).toHaveClass(/active/)
  await expect(symbols(page)).toHaveText(['AG', 'JM'])
})

for (const state of ['corrupt', 'blocked']) {
  test(`${state} preferences fall back safely and never prevent local filtering and sorting`, async ({ page, reads }) => {
    await page.addInitScript(state => {
      const keys = ['guiyi.market-home.preferences.v1', 'guiyi.watch.v1:quote:sort', 'guiyi.watch.v1:quote:descending']
      if (state === 'corrupt') {
        for (const key of keys) localStorage.setItem(key, '{invalid')
        return
      }
      for (const method of ['getItem', 'setItem']) {
        const original = Storage.prototype[method]
        Storage.prototype[method] = function (key, ...args) {
          if (keys.includes(key)) throw new DOMException('blocked', 'SecurityError')
          return original.call(this, key, ...args)
        }
      }
    }, state)
    await mockBoard(page)
    await ready(page)
    await expect(symbols(page)).toHaveText(['AG', 'JM'])
    await sort(page, '涨跌幅 ↓').click()
    await expect(symbols(page)).toHaveText(['JM', 'AG'])
    await sector(page, '黑色系').click()
    await expect(symbols(page)).toHaveText(['JM'])
    expectInitialReads(reads)
  })
}

test('initial directory outage does not invent product totals, daily data or strategy targets', async ({ page, reads }) => {
  await mockBoard(page)
  await page.route('**/market/product-directory', route => route.fulfill({ status: 503, json: {} }))
  await page.goto('/market')
  await expect(page.getByRole('alert')).toContainText('品种目录读取失败。')
  await expect(metric(page, '观察品种')).toHaveText('—')
  await expect(metric(page, '市场广度')).toHaveText('— / —')
  await expect(metric(page, '已加载日线指标')).toHaveText('— / —')
  await expect(rows(page)).toHaveCount(0)
  await expect(page.getByText('暂无可读取的品种目录及行情')).toBeVisible()
  await expect(page.getByRole('button', { name: '打开看盘 ›' })).toBeDisabled()
  await expectNoRetiredPanels(page)
  expect(reads(mapping)).toHaveLength(0)
  expect(reads(research)).toHaveLength(0)
})

for (const state of ['loading', 'failed', 'empty']) {
  test(`product directory stays searchable when the dominant mapping is ${state}`, async ({ page, reads }) => {
    const items = [...products(), product('au', '黄金', 'precious', 'neutral', 'neutral', 0)]
    await mockBoard(page, items)
    let release
    const pending = new Promise(resolve => { release = resolve })
    await page.route('**/market/dominants', async route => {
      if (state === 'loading') {
        await pending
        return route.fallback()
      }
      return state === 'empty' ? route.fulfill({ json: { items: [] } }) : route.fulfill({ status: 503, json: {} })
    })
    try {
      await page.goto('/market')
      await expect(rows(page)).toHaveCount(3)
      await expect(page.locator('.board-notice')).toContainText({
        loading: '正在读取', failed: '主力映射读取失败', empty: '部分日线指标暂不可用',
      }[state])
      await expect(metric(page, '已加载日线指标')).toHaveText('— / 3')
      await expect(metric(page, '市场广度')).toHaveText('— / —')
      await expect(cell(quote(page), 2)).toHaveText('—')
      await expect(cell(quote(page), 3)).toHaveText('—')
      for (const [query, name] of [['黄金', /黄金.*AU/], ['jm', /焦煤.*JM/]]) {
        await search(page).fill(query)
        await expect(page.getByRole('option', { name })).toBeVisible()
        await search(page).press('Escape')
      }
      await filter(page).fill('黄金')
      await expect(symbols(page)).toHaveText(['AU'])
      expect(reads(directory)).toHaveLength(1)
      expect(reads(mapping)).toHaveLength(1)
      expect(reads(research)).toHaveLength(0)
    } finally { release() }
    if (state === 'loading') {
      await expect(metric(page, '已加载日线指标')).toHaveText('3 / 3')
      await expect(symbols(page)).toHaveText(['AU'])
      expectInitialReads(reads, items)
    }
  })
}

test('directory retries at the next visible minute and keeps accepted options after a failed 24-hour refresh', async ({ page, reads }) => {
  await page.clock.install({ time: new Date('2026-09-02T08:00:00Z') })
  await mockBoard(page)
  let fail = true
  await page.route('**/market/product-directory', route => fail ? route.fulfill({ status: 503, json: {} }) : route.fallback())
  await page.goto('/market')
  await expect(page.getByText('品种目录读取失败。', { exact: true })).toBeVisible()
  await search(page).fill('焦煤')
  await expect(page.getByText('目录加载失败，无法安全切换品种。')).toBeVisible()
  fail = false
  await page.clock.fastForward(60_001)
  await expect(page.getByRole('option', { name: /焦煤.*JM/ })).toBeVisible()
  await expect(metric(page, '已加载日线指标')).toHaveText('2 / 2')
  fail = true
  await page.clock.fastForward(23 * 60 * 60_000)
  expect(reads(directory)).toHaveLength(2)
  await page.clock.fastForward(60 * 60_000 + 60_001)
  await expect(page.getByText('目录刷新失败，已保留上次选项。')).toBeVisible()
  await expect(page.getByRole('option', { name: /焦煤.*JM/ })).toBeVisible()
  await expect(rows(page)).toHaveCount(2)
  await expect(cell(quote(page), 3)).toHaveText('100.00')
  expect(reads(directory)).toHaveLength(3)
})

test('expired mapping refresh retains prior quotes with an explicit stale date and recovers on the next tick', async ({ page, reads }) => {
  await page.clock.install({ time: new Date('2026-09-02T08:00:00Z') })
  await mockBoard(page)
  await ready(page)
  let fail = true
  await page.route('**/market/dominants', route => fail ? route.fulfill({ status: 503, json: {} }) : route.fallback())
  await page.clock.fastForward(61_000)
  await expect(page.locator('.board-warning')).toContainText('保留截至 2026-09-02 的日周数据，部分品种待核验。')
  await expect(page.getByText('历史快照 · 2026-09-02')).toBeVisible()
  await expect(cell(quote(page), 3)).toHaveText('100.00')
  await expect(metric(page, '已加载日线指标')).toHaveText('2 / 2')
  expect(reads(mapping)).toHaveLength(2)
  fail = false
  await page.clock.fastForward(61_000)
  await expect(page.getByText('收盘 · 2026-09-02', { exact: true })).toBeVisible()
  await expect(page.locator('.board-warning')).toHaveCount(0)
  expect(reads(mapping)).toHaveLength(3)
  expect(reads(directory)).toHaveLength(1)
  expect(reads(research)).toHaveLength(2)
})

for (const state of ['price unavailable', 'wrong contract', 'stale mapping', 'transport failure']) {
  test(`daily research with ${state} stays out of counts and can recover independently`, async ({ page }) => {
    const items = products()
    await mockBoard(page, items)
    let broken = true
    await page.route('**/market/research/product?**', route => {
      if (!broken || new URL(route.request().url()).searchParams.get('symbol') !== 'ag') return route.fallback()
      const snapshot = productResearch(items[0])
      switch (state) {
        case 'price unavailable': return route.fulfill({ status: 409, json: { detail: { code: 'PRICE_UNAVAILABLE' } } })
        case 'wrong contract': return route.fulfill({ json: { ...snapshot, metric_contract: 'AG2602' } })
        case 'stale mapping': return route.fulfill({ json: { ...snapshot, dominant_mapping_date: '2026-09-01' } })
        default: return route.fulfill({ status: 503, json: {} })
      }
    })
    await page.goto('/market')
    const label = state === 'price unavailable' ? '部分历史价格不可用，无法更新指标'
      : state === 'transport failure' ? '指标读取失败' : '合约或日期待核验'
    await expect(page.locator('.board-notice')).toContainText('AG2601 ' + label)
    await expect(metric(page, '已加载日线指标')).toHaveText('1 / 2')
    await expect(metric(page, '市场广度')).toHaveText('0 / 1')
    await expect(cell(quote(page), 3)).toHaveText('—')
    await expect(cell(quote(page), 12)).toHaveAttribute('title', '待核验 / 待核验')
    await expect(cell(quote(page, '焦煤 JM'), 7)).toHaveText('-2.00%')
    broken = false
    await page.getByRole('button', { name: '刷新当前面板' }).click()
    await expect(metric(page, '已加载日线指标')).toHaveText('2 / 2')
    await expect(page.locator('.board-notice, .board-warning')).toHaveCount(0)
    await expect(cell(quote(page), 7)).toHaveText('+1.00%')
  })
}

async function expectNoPageOverflow(page) {
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
  expect(await page.locator('.ws-content').evaluate(node => node.scrollWidth <= node.clientWidth)).toBe(true)
}

for (const width of [1440, 390]) {
  test(`maintenance v3 and weekly history summaries stay out of home at ${width}px`, async ({ page, reads }, testInfo) => {
    await page.setViewportSize({ width, height: 900 })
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
    await mockBoard(page, products(), health)
    await ready(page)
    await expect(page.getByText(/盘后维护|每周历史审计|Runtime 降级|读取校验|运行结果待确认|已提交发布|JM2609/)).toHaveCount(0)
    await expectNoPageOverflow(page)
    expectInitialReads(reads)
    await page.screenshot({ path: testInfo.outputPath(`maintenance-${width}.png`), fullPage: true })
  })
}

async function expectDarkBoard(page, columns) {
  await expectNoPageOverflow(page)
  await expect(page.locator('.market-board-page')).toHaveCSS('background-color', 'rgb(13, 19, 27)')
  await expect(page.locator('.board-panel').filter({ has: table(page) })).toHaveCSS('background-color', 'rgb(21, 30, 41)')
  await expect(table(page).locator('td.positive').first()).toHaveCSS('color', 'rgb(255, 112, 122)')
  await expect(table(page).locator('td.negative').first()).toHaveCSS('color', 'rgb(87, 204, 145)')
  await expect(table(page).getByRole('columnheader')).toHaveText([
    '', '品种 ↕', '物理合约', '最新价 ↕', '现货价 ↕', '基差 ↕', '基差率 ↕', '涨跌幅 ↓',
    '成交量 ↕', '持仓量 ↕', '增仓率 ↕', '量比 ↕', '日线 / 周线', '',
  ])
  await expect(table(page).getByRole('columnheader', { name: /涨跌幅/ })).toBeVisible()
  await expect(table(page).getByRole('columnheader', { name: '日线 / 周线' })).toBeVisible()
  const cards = page.getByRole('article')
  await expect(cards).toHaveCount(4)
  const positions = await cards.evaluateAll(nodes => nodes.map(node => node.getBoundingClientRect().x))
  expect(new Set(positions).size).toBe(columns)
  const container = await page.locator('.ws-content').evaluate(node => node.clientWidth)
  const grid = await page.locator('.board-grid').boundingBox()
  expect(grid.width).toBeGreaterThan(Math.min(1850, container) * 0.92)
  expect(grid.width).toBeLessThanOrEqual(Math.min(1850, container))
}

for (const [width, height] of [[1280, 800], [1440, 900], [1920, 1080], [2560, 1440]]) {
  test(`dark 43-product market fills the available board at ${width}px with keyboard focus on the last row`, async ({ page, reads }, testInfo) => {
    await page.setViewportSize({ width, height })
    const { items } = lightHomeOverview()
    await mockBoard(page, items)
    await ready(page, 43)
    await expectDarkBoard(page, 4)
    const panel = await page.locator('.board-table-wrap').boundingBox()
    const aside = await page.locator('.board-side').boundingBox()
    expect(aside.x).toBeGreaterThan(panel.x + panel.width)
    await page.screenshot({ path: testInfo.outputPath(`market-board-${width}.png`), animations: 'disabled' })
    const last = rows(page).last()
    await last.scrollIntoViewIfNeeded()
    await expect(last).toBeInViewport()
    await expect(watch(page)).toBeInViewport()
    const button = last.locator('.board-name')
    await button.focus()
    await expect(button).toBeFocused()
    await expect(button).toHaveCSS('outline-style', 'solid')
    await button.press('Enter')
    await expect(button).toHaveAttribute('aria-expanded', 'true')
    await expect(table(page).locator('.board-expanded')).toBeVisible()
    expectInitialReads(reads, items)
  })
}

test('390px dark market scrolls within the table, keeps the side panel below it and opens the selected chart', { tag: '@contract-alignment' }, async ({ page, reads }, testInfo) => {
  await page.setViewportSize({ width: 390, height: 844 })
  await mockBoard(page)
  await ready(page)
  await expectDarkBoard(page, 2)
  const wrap = page.locator('.board-table-wrap')
  const panel = await wrap.boundingBox()
  expect((await page.locator('.board-side').boundingBox()).y).toBeGreaterThan(panel.y + panel.height)
  expect(await wrap.evaluate(node => node.scrollWidth > node.clientWidth)).toBe(true)
  await expectNoRetiredPanels(page)
  await page.screenshot({ path: testInfo.outputPath('market-board-390.png'), fullPage: true, animations: 'disabled' })
  await quote(page).locator('.board-name').click()
  await expect(table(page).locator('.board-expanded')).toContainText('日线 偏多 / 周线 偏多')
  const action = quote(page).getByRole('button', { name: '看图 ›' })
  await action.scrollIntoViewIfNeeded()
  await expect(action).toBeInViewport()
  expect(await wrap.evaluate(node => node.scrollLeft)).toBeGreaterThan(0)
  await expectNoPageOverflow(page)
  expectInitialReads(reads)
  await action.click()
  await expectChart(page, 'ag')
})

for (const width of [1440, 390]) {
  for (const interrupted of [true, false]) {
    test(`${interrupted ? 'interrupted' : 'insufficient'} daily history keeps the recovered price at ${width}px`, async ({ page }, testInfo) => {
      await page.setViewportSize({ width, height: 900 })
      const items = products()
      Object.assign(items[0], {
        reason_codes: interrupted ? ['daily_price_interrupted', 'daily_rewarming'] : [],
        daily_trend: 'unavailable', price_change_1d: null, volume_ratio20: null,
      })
      await mockBoard(page, items)
      await ready(page)
      const row = quote(page)
      await expect(cell(row, 3)).toHaveText('100.00')
      await expect(cell(row, 7)).toHaveText('—')
      await expect(cell(row, 11)).toHaveText('—')
      await expect(cell(row, 12).locator('[data-trend]').first()).toHaveAttribute('data-trend', 'unavailable')
      await row.locator('.board-name').click()
      const side = page.locator('.board-side')
      await expect(side).toContainText('已完成日线 · 2026-09-02')
      await expect(table(page).locator('.board-expanded')).toContainText('日线 待核验 / 周线 偏多')
      await expectNoRetiredPanels(page)
      if (interrupted) {
        const notice = '日线从最后一次缺价后重算 · 日线预热中'
        await expect(cell(row, 12)).toHaveAttribute('title', '待核验 / 偏多 · ' + notice)
        await expect(cell(row, 12).getByText('断点')).toBeVisible()
        const quality = side.getByText(notice, { exact: true })
        await quality.scrollIntoViewIfNeeded()
        await expect(quality).toBeInViewport()
        expect((await quality.boundingBox()).height).toBeGreaterThan(15)
        await page.screenshot({ path: testInfo.outputPath(`quality-${width}.png`) })
      } else {
        await expect(cell(row, 12)).toHaveAttribute('title', '待核验 / 偏多')
        await expect(side).not.toContainText('预热')
        await expect(row).not.toContainText('断点')
      }
      await expectNoPageOverflow(page)
    })
  }

  for (const rewarming of [false, true]) {
    test(`weekly interruption discloses ${rewarming ? 'rewarming' : 'recovered trend'} at ${width}px`, async ({ page }) => {
      await page.setViewportSize({ width, height: 900 })
      const items = products()
      items[0].reason_codes = ['weekly_price_interrupted', ...(rewarming ? ['weekly_rewarming'] : [])]
      items[0].weekly_trend = rewarming ? 'unavailable' : 'up'
      await mockBoard(page, items)
      await ready(page)
      const row = quote(page)
      await row.locator('.board-name').click()
      const notice = '周线从最后一次缺价后重算' + (rewarming ? ' · 周线预热中' : '')
      await expect(cell(row, 12)).toHaveAttribute('title', (rewarming ? '偏多 / 待核验 · ' : '偏多 / 偏多 · ') + notice)
      await expect(cell(row, 12).getByText('断点')).toBeVisible()
      await expect(page.locator('.board-side').getByText(notice, { exact: true })).toBeVisible()
      await expect(cell(row, 7)).toHaveText('+1.00%')
      await expect(cell(row, 11)).toHaveText('1.20')
      await expectNoPageOverflow(page)
    })
  }
}
