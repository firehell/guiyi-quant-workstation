import { expect, test } from '@playwright/test'
import { detailBar, detailResearch, installDetailFakeWebSocket, mockMarketDetail } from './market-detail.helpers.mjs'

const day = '2026-09-03'
const products = [
  { product: 'ag', product_name: '白银', exchange: 'SHFE', sector: 'precious' },
  { product: 'jm', product_name: '焦煤', exchange: 'DCE', sector: 'black' },
  { product: 'rb', product_name: '螺纹钢', exchange: 'SHFE', sector: 'steel' },
  { product: 'cu', product_name: '铜', exchange: 'SHFE', sector: 'nonferrous' },
]

async function mockWatch(page, beforeRead = async () => {}) {
  await installDetailFakeWebSocket(page)
  await mockMarketDetail(page)
  await page.route('**/api/market/messages?**', route => route.fulfill({ json: {
    items: [], next_cursor: null, available_count: 0, coverage: 'complete', snapshot: { cutoff: day + 'T09:00:00Z' },
    sources: { newow: { status: 'ready', truncated: false, limit: 300 } },
  } }))
  const reads = []
  const market = { tradingDay: day, ownersUnavailable: false }
  const contracts = new Map(products.map(item => [item.product, item.product.toUpperCase() + '2601']))
  const prices = new Map(products.map(item => [item.product, 100]))
  await page.route('**/api/v1/market/product-directory', route => route.fulfill({ json: { items: products } }))
  await page.route('**/api/v1/market/research/home-overview', route => route.fulfill({ status: 503, json: {} }))
  await page.route('**/api/v1/market/dominants', route => market.ownersUnavailable ? route.fulfill({ status: 503, json: {} }) : route.fulfill({ json: {
    items: products.map(item => ({ ...item, actual_contract: contracts.get(item.product), dominant_mapping_date: market.tradingDay })),
  } }))
  await page.route('**/api/v1/market/research/product?**', async route => {
    const query = new URL(route.request().url()).searchParams
    if (query.get('series_kind') !== 'contract') return route.fallback()
    const symbol = query.get('symbol'), contract = query.get('contract')
    const current = contracts.get(symbol)
    const close = prices.get(symbol)
    const asOf = market.tradingDay
    reads.push({ symbol, contract, asOf, hourly: query.has('include_hourly') })
    await beforeRead(symbol)
    await route.fulfill({ json: {
      ...detailResearch(symbol), series_kind: 'contract', contract, metric_contract: contract,
      current_dominant: current, dominant_mapping_date: asOf, as_of: asOf,
      daily_trend: 'up', weekly_trend: 'up', volume_ratio20: query.has('include_hourly') ? 4 : 2,
      ...(query.has('include_hourly') ? { hourly_trading_day: asOf, hourly_bar_end: asOf + 'T07:00:00Z', hourly_trend: 'up' } : {}),
      recent_daily: [{ ...detailBar(symbol, 0, close), physical_contract: contract, trading_day: asOf, bar_end: asOf + 'T07:00:00Z' }],
    } })
  })
  return { reads, contracts, prices, market }
}
const quote = (page, name) => page.getByRole('row').filter({
  has: page.getByRole('button', { name: new RegExp('^' + name) }),
}).first()
const marketNav = (page, name) => page.getByRole('navigation', { name: '我的看盘功能导航' }).getByRole('link', { name, exact: true })
const shellNav = (page, name) => page.getByRole('navigation', { name: '工作站主导航' }).getByRole('link', { name, exact: true })
const homeSocketIndexes = page => page.evaluate(() => window.__marketDetailSockets.flatMap((socket, index) =>
  socket.url.includes('/research/home-live/ws') && !socket.closed ? [index] : []))

test('retired products stay out of search, saved favorites and the active chart', async ({ page }) => {
  await mockWatch(page)
  await page.route('**/api/v1/subing-portfolio/status', route =>
    route.fulfill({ json: { status: 'NOT_STARTED', products: [], account: {}, auto_order: false } }))
  const retired = ['b', 'bu', 'bz', 'hc', 'l', 'pb', 'pf', 'pg', 'pl', 'pr', 'px', 'rm', 'sf', 'sn', 'ss', 'y']
  await page.addInitScript(symbols => {
    localStorage.setItem('guiyi.workstation.desk.v1.favorites', JSON.stringify([...symbols, 'jm']))
    localStorage.setItem('guiyi.workstation.watchlist.v1', JSON.stringify([
      ...symbols.map(product => ({ product, contract: product.toUpperCase() + '2701', name: product })),
      { product: 'jm', contract: 'JM2601', name: '焦煤' },
    ]))
    localStorage.setItem('guiyi.workstation.chart.v1', JSON.stringify({
      view: 'free', symbol: 'pr', series_kind: 'actual_dominant', frequency: '60m',
    }))
  }, retired)
  const directory = [...products, { product: 'pp', product_name: '聚丙烯', exchange: 'DCE', sector: 'chemical' },
    ...retired.map(product => ({ product, product_name: product, exchange: 'TEST', sector: 'chemical' }))]
  await page.route('**/api/v1/market/product-directory', route => route.fulfill({ json: { items: directory } }))
  await page.goto('/market')
  const search = page.getByRole('combobox', { name: '搜索品种' })
  for (const product of retired) {
    await search.fill(product)
    await expect(page.getByRole('option', { name: new RegExp(`^${product}\\b`, 'i') })).toHaveCount(0)
  }
  await search.fill('pp')
  await expect(page.getByRole('option', { name: /聚丙烯.*PP/ })).toBeVisible()
  await expect(page.getByRole('button', { name: '★ 自选 1' })).toBeVisible()

  const retiredRequests = []
  page.on('request', request => {
    const url = new URL(request.url())
    if (url.pathname.startsWith('/api/') && [...url.pathname.split('/'), url.searchParams.get('symbol'),
      url.searchParams.get('product')].some(value => retired.includes(value))) retiredRequests.push(url.pathname)
  })
  for (const product of retired) {
    await page.goto(`/market/chart?view=free&symbol=${product}&series_kind=actual_dominant&frequency=60m`)
    await expect(page.getByRole('heading', { name: '品种已退役' })).toBeVisible()
  }
  expect(retiredRequests).toEqual([])
  await page.goto('/market/chart')
  await expect(page).toHaveURL(/symbol=jm/)
  await page.getByRole('button', { name: '合约列表' }).click()
  await page.getByRole('button', { name: '重点关注', exact: true }).click()
  await expect(page.getByRole('row').filter({ hasText: 'JM2601' })).toBeVisible()
  for (const product of retired) {
    await expect(page.getByRole('row').filter({ hasText: product.toUpperCase() + '2701' })).toHaveCount(0)
  }
})

test('an explicit retired trade archive bookmark shows the receipt without price reads', async ({ page }) => {
  await mockWatch(page)
  const barEnd = '2026-12-08T07:00:00Z'
  const marketRequests = []
  page.on('request', request => {
    const url = new URL(request.url())
    if (url.pathname.startsWith('/api/v1/market/') &&
      (url.pathname.split('/').includes('pr') || url.searchParams.get('symbol') === 'pr')) marketRequests.push(url.pathname)
  })
  await page.route('**/api/v1/reference-trading/newow/trade-endpoint?**', route => route.fulfill({ json: {
    product: 'pr', frequency: '60m', contract: 'PR2701', bar_end: barEnd, trading_day: '2026-12-08',
    trade_id: 'archive-trade', action_id: 'archive-action', leg: 'entry', reference_price: '6000.00',
    segment_id: 'archive-segment', revision_id: 'archive-revision', seq: 7, source_bar_sha256: 'a'.repeat(64),
  } }))
  const query = new URLSearchParams({ view: 'free', symbol: 'pr', series_kind: 'contract', contract: 'PR2701',
    frequency: '60m', focus_bar_end: barEnd, ref_trade: 'archive-trade', ref_stream: 'archive-stream',
    ref_leg: 'entry', ref_through: '2026-12-08', ref_cutoff: barEnd, ref_snapshot: 'archive-snapshot',
    ref_day: '2026-12-08' })
  await page.goto('/market/chart?' + query)
  await expect(page.getByRole('heading', { name: '品种已退役' })).toBeVisible()
  await expect(page.getByLabel('参考交易原始端点')).toContainText('历史归档 · 建仓参考价 6000.00')
  await page.getByText('归档证据', { exact: true }).click()
  await expect(page.getByText(/archive-action.*archive-revision/)).toBeVisible()
  expect(marketRequests).toEqual([])
})

function storedDailyRows(page, expireSymbol) {
  return page.evaluate(async (expire) => {
    const name = (await indexedDB.databases()).find(database => database.name?.startsWith('guiyi-home:'))?.name
    if (!name) return 0
    return new Promise((resolve, reject) => {
      const open = indexedDB.open(name)
      open.onerror = () => reject(open.error)
      open.onsuccess = () => {
        const db = open.result
        const transaction = db.transaction('snapshots', expire ? 'readwrite' : 'readonly')
        const store = transaction.objectStore('snapshots')
        const get = store.get('research-v1')
        let count = 0
        get.onsuccess = () => {
          const rows = get.result?.value.daily ?? []
          count = rows.length
          const expired = rows.find(entry => entry.row.symbol === expire)
          if (expired) {
            expired.acceptedAt -= 8 * 86_400_000
            store.put(get.result)
          }
        }
        transaction.oncomplete = () => { db.close(); resolve(count) }
        transaction.onerror = () => { db.close(); reject(transaction.error) }
      }
    })
  }, expireSymbol)
}

test('watch returns with the prior quotes, filters and expanded row without repeating research', async ({ page }) => {
  const { reads } = await mockWatch(page)
  await page.goto('/market')
  await expect(page.getByText('收盘 · ' + day, { exact: true })).toBeVisible()
  await expect.poll(() => new Set(reads.map(row => row.symbol)).size).toBe(4)
  await expect(quote(page, '铜')).toContainText('100.00')
  const filter = page.getByRole('searchbox', { name: '筛选期货行情' })
  await filter.fill('AG2601')
  await quote(page, '白银').getByRole('button', { name: /^白银/ }).click()
  for (const name of ['市场扫描', '消息与信号', '图表工作台', '运行总览']) {
    const before = await homeSocketIndexes(page)
    expect(before).toHaveLength(1)
    await (name === '运行总览' ? shellNav(page, name) : marketNav(page, name)).click()
    if (name === '图表工作台' || name === '运行总览') {
      await expect.poll(async () => (await homeSocketIndexes(page)).includes(before[0])).toBe(false)
    } else await expect.poll(() => homeSocketIndexes(page)).toEqual(before)
    await shellNav(page, '我的看盘').click()
    await expect(filter).toHaveValue('AG2601')
    await expect(page.getByRole('button', { name: /^白银/ })).toHaveAttribute('aria-expanded', 'true')
    await expect(quote(page, '白银')).toContainText('100.00')
    await expect.poll(async () => (await homeSocketIndexes(page)).length).toBe(1)
  }
  expect(reads).toHaveLength(4)
})

test('a partial watch read resumes missing products and reload shows dated data before the network', async ({ page }) => {
  let allowOthers
  const blocked = new Promise(resolve => { allowOthers = resolve })
  const { reads } = await mockWatch(page, symbol => symbol === 'ag' ? Promise.resolve() : blocked)
  try {
    await page.goto('/market')
    await expect(quote(page, '白银')).toContainText('100.00')
    await shellNav(page, '运行总览').click()
    allowOthers()
    await shellNav(page, '我的看盘').click()
    await expect(quote(page, '铜')).toContainText('100.00')
    expect(reads.filter(row => row.symbol === 'ag')).toHaveLength(1)

    await expect.poll(() => storedDailyRows(page)).toBe(4)
    await page.route('**/api/v1/market/research/product?**', route => route.abort())
    await page.reload()
    await expect(quote(page, '白银')).toContainText('100.00')
    await expect(page.getByText('保留截至 ' + day + ' 的日周数据，部分品种待核验。')).toBeVisible()
  } finally { allowOthers() }
})

test('an expired product is not revived by a newer aggregate snapshot', async ({ page }) => {
  await mockWatch(page)
  await page.goto('/market')
  await expect(quote(page, '白银')).toContainText('100.00')
  await expect.poll(() => storedDailyRows(page)).toBe(4)
  await storedDailyRows(page, 'ag')
  await page.route('**/api/v1/market/research/product?**', route => route.abort())
  await page.reload()
  await expect(quote(page, '焦煤')).toContainText('100.00')
  await expect(quote(page, '白银')).not.toContainText('100.00')
})

test('manual revalidation replaces a same-day correction and drops the old physical owner', async ({ page }) => {
  let block = Promise.resolve(), release = () => {}
  const { reads, contracts, prices } = await mockWatch(page, symbol => symbol === 'ag' ? block : Promise.resolve())
  await page.goto('/market')
  await expect(quote(page, '白银')).toContainText('100.00')
  const refresh = page.getByRole('button', { name: '刷新当前面板' })

  prices.set('ag', 110)
  block = new Promise(resolve => { release = resolve })
  try {
    await refresh.click()
    await expect.poll(() => reads.filter(row => row.symbol === 'ag').length).toBe(2)
    await expect(quote(page, '白银')).toContainText('100.00')
  } finally { release() }
  await expect(quote(page, '白银')).toContainText('110.00')

  contracts.set('ag', 'AG2602')
  prices.set('ag', 120)
  block = new Promise(resolve => { release = resolve })
  try {
    await refresh.click()
    await expect.poll(() => reads.filter(row => row.contract === 'AG2602').length).toBe(1)
    await expect(quote(page, '白银')).not.toContainText('AG2601')
    await expect(quote(page, '白银')).not.toContainText('110.00')
  } finally { release() }
  await expect(quote(page, '白银')).toContainText('AG2602')
  await expect(quote(page, '白银')).toContainText('120.00')
})

test('a new mapping day invalidates the prior research even when the contract is unchanged', async ({ page }) => {
  await page.clock.install({ time: new Date('2026-09-03T08:00:00Z') })
  const { reads, prices, market } = await mockWatch(page)
  await page.goto('/market')
  await expect(quote(page, '白银')).toContainText('100.00')
  await expect.poll(() => reads.length).toBe(4)
  market.tradingDay = '2026-09-04'
  prices.set('ag', 104)
  await page.clock.fastForward(120_001)
  await expect(quote(page, '白银')).toContainText('104.00')
  await expect(page.getByText('收盘 · 2026-09-04', { exact: true })).toBeVisible()
  expect(reads.filter(row => row.symbol === 'ag').map(row => [row.asOf, row.contract])).toEqual([
    ['2026-09-03', 'AG2601'], ['2026-09-04', 'AG2601'],
  ])
})

test('a same-day live owner reset supersedes a retained mapping when the owner read is unavailable', async ({ page }) => {
  const { market } = await mockWatch(page)
  await page.goto('/market')
  await expect(quote(page, '白银')).toContainText('100.00')
  const send = (type, contract, price, second) => page.evaluate(({ type, contract, price, second, day }) => {
    const socket = window.__marketDetailSockets.find(item => item.url.includes('/research/home-live/ws') && !item.closed)
    socket.onmessage({ data: JSON.stringify({
      type, schema_version: 1, observed_at: day + 'T02:31:' + second + 'Z',
      ...(type === 'snapshot' ? { scope: 'operational' } : { reason: 'AUTHORITY_CHANGED' }),
      items: [{ symbol: 'ag', physical_contract: contract, trading_day: day, bar_end: day + 'T02:31:00Z',
        price, previous_close: '100', price_change: '0.30', source: 'completed_1m', availability: 'live', phase: 'TRADING', reason: null }],
    }) })
  }, { type, contract, price, second, day })
  await send('snapshot', 'AG2601', '130', '01')
  await expect(quote(page, '白银')).toContainText('AG2601')
  market.ownersUnavailable = true
  await send('reset', 'AG2602', '130', '02')
  await expect(quote(page, '白银')).toContainText('AG2602')
  await expect(quote(page, '白银')).toContainText('130.00')
})

test('a reopened chart displays its dated price preview while the canonical page is pending', async ({ page }) => {
  await mockWatch(page)
  const chart = '/market/chart?view=free&symbol=ag&series_kind=contract&contract=AG2601&frequency=1d'
  await page.goto(chart)
  await expect(page.getByRole('tab', { name: '自由看盘' })).toHaveAttribute('aria-selected', 'true')
  await expect(page.locator('[data-kline-contract="AG2601"]')).toHaveCount(1)
  await shellNav(page, '我的看盘').click()

  let release
  const wait = new Promise(resolve => { release = resolve })
  await page.route('**/api/v1/market/bars/page?**', async route => {
    const query = new URL(route.request().url()).searchParams
    if (query.get('contract') === 'AG2601' && query.get('limit') === '300') await wait
    return route.fallback()
  })
  try {
    await marketNav(page, '图表工作台').click()
    await expect(page.getByRole('region', { name: '价格预览' })).toContainText('历史缓存价格预览 · 截止 2026-09-03')
    await expect(page.getByRole('region', { name: '价格预览' }).getByRole('button', { name: /委托|成交/ })).toHaveCount(0)
  } finally { release() }
  await expect(page.getByRole('region', { name: '价格预览' })).toHaveCount(0)
  await expect(page.locator('[data-kline-contract="AG2601"]')).toHaveCount(1)
})

test('scan filters survive navigation and only request hourly inputs for the selected sector', async ({ page }) => {
  await page.addInitScript(() => Object.defineProperty(window, 'indexedDB', { configurable: true, value: undefined }))
  const { reads } = await mockWatch(page)
  await page.goto('/market')
  await expect(quote(page, '铜')).toContainText('100.00')
  await marketNav(page, '市场扫描').click()
  await page.getByLabel('品种范围').selectOption('precious')
  await page.getByLabel('观察周期').selectOption('60m')
  await page.getByRole('button', { name: '执行筛选' }).click()
  await expect(page.getByRole('columnheader', { name: /60 分钟方向/ })).toBeVisible()
  const result = page.getByRole('row').filter({ hasText: 'AG2601' })
  await expect(result).toContainText('偏多')
  await expect(result.getByRole('cell', { name: '4.00', exact: true })).toBeVisible()
  await shellNav(page, '我的看盘').click()
  await expect(quote(page, '白银')).toContainText('100.00')
  await marketNav(page, '市场扫描').click()
  await expect(page.getByLabel('品种范围')).toHaveValue('precious')
  await expect(page.getByLabel('观察周期')).toHaveValue('60m')
  await expect(page.getByRole('row').filter({ hasText: 'AG2601' })).toContainText('偏多')
  expect(reads.filter(row => row.hourly).map(row => row.symbol)).toEqual(['ag'])
})
