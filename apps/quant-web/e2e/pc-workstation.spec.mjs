import { mkdir } from 'node:fs/promises'
import { expect, test } from '@playwright/test'
import { detailBar, installDetailFakeWebSocket, mockMarketDetail } from './market-detail.helpers.mjs'

const newowTab = process.env.VITE_GUIYI_MARKET_FOUNDATION === '1' ? '牛哇' : '牛哇参考'
const at = '2026-09-03T02:30:00.000Z'
const simnowAlias = 'fixture-simnow'
function portfolio() {
  return {
    run_id: 'fixture-paper', status: 'RUNNING', observed_at: at, trading_day: '2026-09-03', auto_order: false, day_net: '20',
    account: { equity: '100020', policy: { products: ['jm'] } }, products: [{ product: 'jm', enabled: true, accounts: [
      { contract: 'JM2601', valuation_at: at, summary: { open_quantity: 1 }, open_layers: [{ side: 'LONG' }], pending: { kind: 'CLOSE', at }, fills: [] },
      { contract: 'JM2701', valuation_at: at, summary: { open_quantity: 0 }, open_layers: [], pending: { kind: 'OPEN', at }, fills: [] },
      { contract: 'JM2705', valuation_at: at, summary: { open_quantity: 0 }, open_layers: [], pending: null, fills: [] },
    ] }],
  }
}
const fillTime = detailBar('jm', 110).bar_end
async function fixtures(page, { live = true, paperFill = false, simnowActivity = false } = {}) {
  const requests = await mockMarketDetail(page, {
    live,
    barsPage({ url, symbol }) {
      const frequency = url.searchParams.get('frequency')
      if (frequency === '1d') return
      return { bars: Array.from({ length: 180 }, (_, i) => ({
        ...detailBar(symbol, i), physical_contract: url.searchParams.get('contract') || symbol.toUpperCase() + '2601',
      })) }
    },
  })
  await page.route('**/api/v1/market/dominants', route => route.fulfill({ json: { items: [
    { product: 'jm', product_name: '焦煤', exchange: 'DCE', sector: '黑色', actual_contract: 'JM2701', dominant_mapping_date: '2026-09-03' },
    { product: 'rb', product_name: '螺纹钢', exchange: 'SHFE', sector: '黑色', actual_contract: 'RB2601', dominant_mapping_date: '2026-09-03' },
  ] } }))
  await page.route('**/api/v1/market/contract-directory?*', route => {
    const symbol = new URL(route.request().url()).searchParams.get('symbol')
    const contracts = symbol === 'jm' ? ['JM2601', 'JM2701'] : ['RB2601']
    return route.fulfill({ json: { symbol, items: contracts.map(contract => ({ contract, frequencies: ['30m'] })) } })
  })
  let stale = false
  let model = portfolio()
  if (paperFill) model.products[0].accounts[0].fills.push({ fill_at: fillTime, price: '209', action: 'OPEN' })
  await page.route('**/api/v1/subing-portfolio/status', route => route.fulfill({ json: model }))
  await page.route('**/api/v1/subing-portfolio/history', route => route.fulfill({ json: { ...model, status: 'NOT_REGISTERED', run_id: null } }))
  await page.route('**/api/v1/simulations', route => route.fulfill({ json: {
    version: 'simulation_center_v1', source: 'SIMNOW_CTP', status: 'AVAILABLE', selected: simnowAlias,
    accounts: [{ alias: simnowAlias, deployment: null, status: stale ? 'STALE' : simnowActivity ? 'OBSERVING' : 'REGISTERED', status_at: at }],
    readback: simnowActivity ? {
      observed_at: at, trading_day: '2026-09-03',
      account: { equity: '100020', available: '99800', margin: '220', currency: 'CNY' },
      positions: [{ id: 'position', exchange: 'DCE', contract: 'JM2601', direction: 'LONG', quantity: 1 }],
      orders: [{ id: 'order', exchange: 'DCE', contract: 'JM2701', direction: 'LONG', quantity: 2, filled: 1, status: '1' }],
    } : null, equity: [], fills: [], next_fill: null,
  } }))
  await installDetailFakeWebSocket(page)
  return { requests, setStale() { stale = true; model = { ...model, run_id: null, status: 'NOT_STARTED', products: [] } } }
}

async function chartProbe(page) {
  const path = '**/src/utils/detailChartSession.ts*'
  await page.route(path, async route => {
    const response = await route.fetch()
    const source = await response.text()
    const instrumented = source.replace('chart = dependencies.createChart(surface, options);', `chart = dependencies.createChart(surface, options);
      const probe = globalThis.workstationProbe = { native: chart, creates: (globalThis.workstationProbe?.creates ?? 0) + 1, adds: {}, data: {}, fits: 0, cursor: null, macdWrites: 0 };
      const add = chart.addSeries.bind(chart);
      chart.addSeries = (definition, settings, pane) => {
        const series = add(definition, settings, pane);
        const role = definition.type === 'Candlestick' ? 'candles' : settings?.priceScaleId === 'volume' ? 'volume' : null;
        if (role) {
          probe.adds[role] = (probe.adds[role] ?? 0) + 1;
          const setData = series.setData.bind(series);
          series.setData = rows => { probe.data[role] = (probe.data[role] ?? 0) + 1; return setData(rows); };
          probe[role] = series;
        }
        if (definition.type === 'Histogram' && settings?.base === 0 && !role) {
          const setData = series.setData.bind(series);
          series.setData = rows => { probe.macdWrites++; return setData(rows); };
        }
        return series;
      };
      const crosshair = chart.setCrosshairPosition.bind(chart);
      chart.setCrosshairPosition = (price, time, series) => {
        probe.restoredCursor = { time, price };
        return crosshair(price, time, series);
      };
      const projected = new Map();
      for (const primitive of [tqExecutions, paperExecutions]) {
        const setData = primitive.setData.bind(primitive);
        primitive.setData = points => {
          projected.set(primitive, points);
          probe.executionPoints = [...projected.values()].flat();
          return setData(points);
        };
      }
      const scale = chart.timeScale();
      const fit = scale.fitContent.bind(scale);
      scale.fitContent = () => { probe.fits++; return fit(); };
      chart.subscribeCrosshairMove(event => {
        if (event.time !== undefined && event.point && event.paneIndex === 0) probe.cursor = {time:event.time, price:probe.candles.coordinateToPrice(event.point.y)};
      });`)
    expect(instrumented).not.toBe(source)
    await route.fulfill({ response, body: instrumented })
  })
}
const reading = (page) => page.evaluate(timestamp => {
  const probe = globalThis.workstationProbe
  const scale = probe.native.timeScale()
  return { creates: probe.creates, adds: probe.adds, data: probe.data, fits: probe.fits, viewport: scale.getVisibleRange(),
    volumeData: probe.volume.data(),
    order: [scale.timeToCoordinate(Math.floor(Date.parse(timestamp) / 1000)), probe.candles.priceToCoordinate(209)],
    subscriptions: window.__marketDetailSockets.map(socket => socket.url), cursor: probe.cursor, restoredCursor: probe.restoredCursor, points: probe.executionPoints }
}, fillTime)
const desktopEvidence = process.env.PLAYWRIGHT_WORKSTATION_SCREENSHOTS

test('Free, HTDY and Newow apply their specified colors on one price chart', async ({ page }) => {
  await mockMarketDetail(page, {
    live: false,
    barsPage({ url, symbol }) {
      if (url.searchParams.get('frequency') !== '60m') return
      const rising = detailBar(symbol, 0)
      const falling = detailBar(symbol, 1)
      return { bars: [rising, { ...falling, open: falling.close + 1 }] }
    },
  })
  await chartProbe(page)
  await page.goto('/market/chart?view=free&symbol=jm&series_kind=actual_dominant&frequency=60m')
  const chart = page.getByTestId('kline-shell')
  const readColors = () => page.evaluate(() => {
    const { candles, volume, creates } = globalThis.workstationProbe
    const options = candles.options()
    return { creates, up: options.upColor, down: options.downColor, priceLine: options.priceLineColor,
      volume: volume.data().map(point => point.color) }
  })
  await expect(chart.locator('[data-kline-count]')).toHaveAttribute('data-kline-count', '2')
  const review = page.getByRole('link', { name: '品种复盘' })
  await expect(review).toHaveAttribute('href', '/trade-journal?tab=pending&product=JM')
  const more = page.getByRole('button', { name: '更多工具' })
  const plan = page.getByRole('button', { name: '品种观察计划' })
  await expect(more).toHaveAttribute('aria-expanded', 'false')
  await expect(plan).toBeHidden()
  await more.click()
  await expect(plan).toBeVisible()
  await more.click()
  await expect(plan).toBeHidden()
  await expect(page.getByRole('link', { name: '新建回测' })).toHaveCount(0)
  const initial = await readColors()
  expect(initial).toMatchObject({
    up: '#f93c37', down: '#35c45f', priceLine: '#5e738d', volume: ['#a13131', '#2b8247'],
  })
  for (const name of ['火天大有', newowTab, '自由看盘']) {
    await page.getByRole('tab', { name, exact: true }).click()
    await expect(page.getByRole('tab', { name, exact: true })).toHaveAttribute('aria-selected', 'true')
    if (name !== newowTab) await expect(page.getByRole('link', { name: '新建回测' })).toHaveCount(0)
    const expected = name === newowTab ? {
      ...initial, up: '#f74244', down: '#38c679', volume: ['#a73d48', '#2e855b'],
    } : initial
    await expect.poll(readColors).toEqual(expected)
  }
})

test('free chart toggles overlays without rewriting candles or MACD and can reopen the product list', async ({ page }) => {
  await fixtures(page, { live: false })
  await chartProbe(page)
  await page.goto('/market/chart?view=free&symbol=jm&series_kind=actual_dominant&frequency=60m')
  await expect(page.getByTestId('kline-shell')).toHaveAttribute('data-chart-viewport-ready', 'true')
  const writes = () => page.evaluate(() => ({
    candles: globalThis.workstationProbe.data.candles,
    macd: globalThis.workstationProbe.macdWrites,
  }))
  const before = await writes()
  expect(before.macd).toBeGreaterThan(0)
  await page.getByRole('button', { name: /EMA60/ }).click()
  await page.getByRole('button', { name: /BOLL/ }).click()
  expect(await writes()).toEqual(before)

  const toggle = page.getByRole('button', { name: '品种 W', exact: true })
  const close = page.getByRole('button', { name: '收起侧栏', exact: true })
  await close.click()
  await expect(close).toHaveCount(0)
  await expect(toggle).toBeFocused()
  await toggle.click()
  await expect(close).toBeVisible()
  await close.click()
  await page.keyboard.press('w')
  await expect(close).toBeVisible()
})

test('Free chart shrinks when either sidebar is reopened', async ({ page }) => {
  await page.setViewportSize({ width: 1368, height: 1315 })
  await fixtures(page, { live: false })
  await page.goto('/market/chart?view=free&symbol=jm&series_kind=actual_dominant&frequency=15m')
  await expect(page.getByTestId('kline-shell')).toHaveAttribute('data-chart-viewport-ready', 'true')
  const chart = page.locator('.desk-plot .tv-lightweight-charts')
  const sidebar = page.locator('.desk-columns aside')
  const close = page.getByRole('button', { name: '收起侧栏', exact: true })
  for (const label of ['品种 W', '指标 I']) {
    await close.click()
    await expect(sidebar).toHaveCount(0)
    const fullWidth = (await page.locator('.desk-plot').boundingBox()).width
    await expect.poll(async () => (await chart.boundingBox()).width).toBeGreaterThan(fullWidth - 2)
    await page.getByRole('button', { name: label, exact: true }).click()
    await expect.poll(async () => {
      const bounds = await chart.boundingBox()
      const dock = await sidebar.boundingBox()
      return bounds.x + bounds.width - dock.x
    }).toBeLessThanOrEqual(1)
  }
})

async function screenshot(page, name) {
  if (!desktopEvidence) return
  await mkdir(desktopEvidence, { recursive: true })
  await page.screenshot({ path: `${desktopEvidence}/${name}.png`, animations: 'disabled' })
}

test('execution layer diagnostics report the Paper fill and clear it when hidden', async ({ page }) => {
  await fixtures(page, { live: false, paperFill: true })
  await chartProbe(page)
  await page.goto('/market/chart?view=free&symbol=jm&series_kind=actual_dominant&frequency=15m')
  await expect(page.getByTestId('kline-shell')).toHaveAttribute('data-chart-viewport-ready', 'true')
  const toggle = page.getByRole('checkbox', { name: '委托/成交' })
  await toggle.check()
  await expect(page.getByRole('region', { name: '只读委托与成交' })).toContainText('苏冰模型成交')
  // The production workspace hides the diagnostics drawer. Inspect the rendered primitives directly.
  const details = page.getByRole('region', { name: '只读委托与成交' })
  await expect(details).toContainText('fixture-paper')
  await expect(details).toContainText('JM2601')
  await expect(details).toContainText(fillTime)
  const points = () => page.evaluate(() => globalThis.workstationProbe.executionPoints)
  await expect.poll(points).toHaveLength(1)
  expect((await points())[0]).toMatchObject({ id: 'fixture-paper:JM2601:' + fillTime + ':0', at: fillTime, physicalContract: 'JM2601', price: 209, source: '苏冰模型成交' })
  await toggle.uncheck()
  await expect(details).toHaveCount(0)
  await expect.poll(points).toEqual([])
})

test('operations lists only SimNow activity and remembers the chart of the held contract', async ({ page }) => {
  const fixture = await fixtures(page, { simnowActivity: true })
  await page.goto('/workstation')
  await expect(page.getByRole('heading', { name: '运行总览' })).toBeVisible()
  await page.getByRole('link', { name: 'SimNow 对账', exact: true }).click()
  await page.getByRole('link', { name: '待处理动作', exact: true }).click()
  const account = page.getByRole('table', { name: '账户快照' })
  const activity = page.getByRole('table', { name: '账户活动' })
  await expect(account.getByRole('row')).toHaveCount(2)
  await expect(account.getByRole('row', { name: /SimNow · fixture-simnow/ })).toContainText('已读回')
  const order = activity.getByRole('row', { name: /JM2701/ })
  await expect(activity.getByRole('row')).toHaveCount(2)
  await expect(order).toContainText('部分成交 · 排队 · 1/2 手')
  await expect(order).toContainText('SimNow · fixture-simnow')
  await expect(order).toContainText('2026-09-03 10:30 北京时间')
  await expect(page.getByRole('link', { name: '查看 SimNow 原生持仓与委托' })).toHaveAttribute('href', '/simulations?view=accounts&account=fixture-simnow')
  await page.getByRole('link', { name: '当前持仓', exact: true }).click()
  const position = activity.getByRole('row', { name: /JM2601/ })
  await expect(activity.getByRole('row')).toHaveCount(2)
  await expect(position).toContainText('多 1 手')
  await expect(position).toContainText('SimNow · fixture-simnow')
  await screenshot(page, '运行台-隔离样本')
  await position.getByRole('link', { name: /看图/ }).click()
  await expect(page).toHaveURL(/view=free.*contract=JM2601/)
  await expect(page.getByTestId('kline-shell')).toBeVisible()
  await expect.poll(async () => Number(await page.locator('[data-kline-count]').getAttribute('data-kline-count'))).toBe(180)
  await page.getByRole('button', { name: '合约列表', exact: true }).click()
  const strip = page.getByRole('region', { name: '合约列表' })
  const search = strip.getByRole('searchbox')
  await strip.getByRole('button', { name: '持仓/挂单' }).click()
  await expect(strip.getByRole('button', { name: /JM2601/ }).first()).toBeVisible()
  await strip.getByRole('button', { name: '全部', exact: true }).click()
  await search.fill('螺纹')
  await expect(strip.getByRole('row', { name: /螺纹钢 RB2601/ })).toBeVisible()
  await strip.getByRole('button', { name: '关注 RB2601' }).click()
  await page.reload()
  await page.getByRole('button', { name: '合约列表', exact: true }).click()
  await strip.getByRole('button', { name: '重点关注', exact: true }).click()
  await expect(strip.getByRole('row', { name: /螺纹钢 RB2601/ })).toBeVisible()
  await strip.getByRole('button', { name: '取消关注 RB2601' }).click()
  await expect(strip.getByText('尚未添加关注合约')).toBeVisible()
  await page.keyboard.press('Escape')
  await expect(strip).not.toBeVisible()
  fixture.setStale()
  await page.getByRole('link', { name: '运行总览', exact: true }).click()
  await page.getByRole('link', { name: 'SimNow 对账', exact: true }).click()
  await expect(account.getByRole('row', { name: /SimNow · fixture-simnow/ })).toContainText('读回已过期')
  await expect(page.getByText('SimNow · 最近快照 · 待核验')).toBeVisible()
  await page.getByRole('link', { name: '看盘', exact: true }).click()
  await expect(page).toHaveURL(/view=free.*contract=JM2601/)
})

test('strategy and indicator changes preserve a panned chart, requests and Paper fill coordinates', async ({ page }) => {
  const { requests } = await fixtures(page, { paperFill: true })
  await chartProbe(page)
  const calls = []
  page.on('request', request => {
    if (new URL(request.url()).pathname.startsWith('/api/')) calls.push(request.method())
  })
  await page.goto('/market/chart?view=free&symbol=jm&series_kind=actual_dominant&frequency=15m')
  const canvas = page.locator('.tv-lightweight-charts').first()
  await expect(canvas).toBeVisible()
  await expect(page.getByTestId('kline-shell')).toHaveAttribute('data-chart-viewport-ready', 'true')
  const controls = page.getByRole('group', { name: '图表视窗' })
  const initialViewport = (await reading(page)).viewport
  await controls.getByRole('button', { name: '放大' }).click()
  await expect.poll(async () => (await reading(page)).viewport).not.toEqual(initialViewport)
  const magnified = (await reading(page)).viewport
  await controls.getByRole('button', { name: '缩小' }).click()
  await expect.poll(async () => (await reading(page)).viewport).not.toEqual(magnified)
  await controls.getByRole('button', { name: '回到最新' }).click()
  await page.getByRole('checkbox', { name: '委托/成交' }).check()
  await expect(page.getByRole('region', { name: '只读委托与成交' })).toContainText('苏冰模型成交')
  await expect.poll(async () => (await reading(page)).points?.length).toBe(1)
  for (const name of ['EMA10', 'EMA21', 'EMA60', '箱体识别', '形态识别', '震荡／趋势']) {
    const control = page.getByRole('button', { name: new RegExp(name) }).first()
    await expect(control).toBeVisible()
    await control.click()
  }
  await canvas.scrollIntoViewIfNeeded()
  const bounds = await canvas.boundingBox()
  const y = Math.min(bounds.y + 160, page.viewportSize().height - 32)
  await page.mouse.move(bounds.x + bounds.width * .5, y)
  await page.mouse.down()
  await page.mouse.move(bounds.x + bounds.width * .66, y, { steps: 8 })
  await page.mouse.up()
  await page.mouse.wheel(0, -550)
  await page.mouse.move(bounds.x + bounds.width * .62, y)
  await expect.poll(async () => (await reading(page)).cursor).not.toBeNull()
  await expect.poll(async () => (await reading(page)).order[0]).not.toBeNull()
  await page.waitForTimeout(250)
  const before = await reading(page)
  const counts = () => requests.filter(url => url.pathname.endsWith('/bars/page') && url.searchParams.get('frequency') === '15m').length
  const initialRequests = counts()
  expect(before.points).toHaveLength(1)
  expect(before.cursor).not.toBeNull()
  await page.getByRole('tab', { name: '火天大有' }).click()
  await expect.poll(async () => (await reading(page)).points).toEqual(before.points)
  await page.getByRole('tab', { name: '自由看盘' }).click()
  await page.getByRole('tab', { name: newowTab }).click()
  await expect(canvas).toBeVisible()
  await page.getByRole('tab', { name: '自由看盘' }).click()
  await expect(page.locator('[data-detail-workspace="free"]')).toBeVisible()
  await expect(page.getByTestId('kline-shell')).toHaveAttribute('data-chart-viewport-ready', 'true')
  const after = await reading(page)
  expect(after.creates).toBe(before.creates)
  expect(after.adds).toEqual(before.adds)
  expect(after.data.candles).toBe(before.data.candles)
  expect(after.volumeData).toEqual(before.volumeData)
  expect(after.cursor.time).toBe(before.cursor.time)
  expect(after.cursor.price).toBeCloseTo(before.cursor.price, 10)
  expect(after.restoredCursor.time).toBe(before.cursor.time)
  expect(after.restoredCursor.price).toBeCloseTo(before.cursor.price, 10)
  expect(after.points).toEqual(before.points)
  expect(after.fits).toBe(before.fits)
  expect(after.viewport).toEqual(before.viewport)
  expect(after.subscriptions).toEqual(before.subscriptions)
  expect(counts()).toBe(initialRequests)
  expect(after.order[0]).toBeCloseTo(before.order[0], 0)
  expect(after.order[1]).toBeCloseTo(before.order[1], 0)
  expect(calls.every(method => method === 'GET')).toBe(true)
  await screenshot(page, '行情-隔离样本')
  await page.getByRole('tab', { name: newowTab }).click()
  await expect(page.getByRole('checkbox', { name: '委托/成交' })).toHaveCount(0)
  await expect.poll(async () => (await reading(page)).points).toEqual([])
  await page.getByRole('tab', { name: '自由看盘' }).click()
  await expect.poll(async () => (await reading(page)).points).toEqual(before.points)
  await page.getByRole('checkbox', { name: '委托/成交' }).uncheck()
  await expect.poll(async () => (await reading(page)).points).toEqual([])
  await page.getByRole('checkbox', { name: '委托/成交' }).check()
  await expect.poll(async () => (await reading(page)).points).toEqual(before.points)
  await page.getByRole('button', { name: '合约列表', exact: true }).click()
  const strip = page.getByRole('region', { name: '合约列表' })
  await strip.getByRole('row', { name: /螺纹钢 RB2601/ }).getByRole('button', { name: '指定合约' }).click()
  await expect(page).toHaveURL(/contract=RB2601/)
  await expect.poll(async () => (await reading(page)).points).toEqual([])
  await expect(page.getByRole('region', { name: '只读委托与成交' }).locator('li')).toHaveCount(0)
  await page.getByRole('link', { name: '研究', exact: true }).click()
  await page.getByRole('link', { name: '研究档案', exact: true }).click()
  await expect(page.getByRole('link', { name: '牛哇历史实验' })).toHaveAttribute('href', /backtests.*view=archive/)
  await page.getByRole('link', { name: '苏冰历史回放' }).click()
  await expect(page.getByRole('button', { name: '历史回放' })).toHaveAttribute('aria-pressed', 'true')
})
