import { mkdir } from 'node:fs/promises'
import { expect, test } from '@playwright/test'
import { detailBar, installDetailFakeWebSocket, mockMarketDetail } from './market-detail.helpers.mjs'

const at = '2026-09-03T02:30:00.000Z'
const account = { key: 'fixture-tq', alias: '快期模拟主账户', environment: 'TQKQ', strategy: '火天大有', scope_product: null, policy_version: 'fixture' }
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
const records = [
  { id: 'order:1', kind: 'order', at, product: 'JM', contract: 'JM2601', status: 'WORKING', label: '已受理',
    order_id: '1', signal_id: null, facts: { offset: 'CLOSE', quantity: '3' } },
  { id: 'fill:1', kind: 'fill', at: fillTime, product: 'JM', contract: 'JM2601', status: 'RECORDED', label: '已成交',
    order_id: '1', signal_id: null, facts: { filled_at: fillTime, price: '208', quantity: '1', native_precision_seconds: '0.000001' } },
]
async function fixtures(page, { live = true, paperFill = false } = {}) {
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
    { product: 'jm', product_name: '焦煤', exchange: 'DCE', actual_contract: 'JM2701' },
    { product: 'rb', product_name: '螺纹钢', exchange: 'SHFE', actual_contract: 'RB2601' },
  ] } }))
  let stale = false
  let model = portfolio()
  if (paperFill) model.products[0].accounts[0].fills.push({ fill_at: fillTime, price: '209', action: 'OPEN' })
  await page.route('**/api/v1/subing-portfolio/status', route => route.fulfill({ json: model }))
  await page.route('**/api/v1/subing-portfolio/history', route => route.fulfill({ json: { ...model, status: 'NOT_REGISTERED', run_id: null } }))
  await page.route('**/api/simulation/monitor/overview', route => route.fulfill({ json: {
    version: 'simulation_monitor_v1', status: 'available', snapshot: 'fixture', generated_at: at, account,
    observer: { status: stale ? 'stale' : 'running', stage: 'OBSERVING', published_at: at, connection: 'LOGGED_IN' },
    readback_at: at, trading_day: '2026-09-03', readback_status: stale ? 'stale' : 'verified', position_projection_complete: !stale,
    metrics: { equity: '100000', net_profit: null }, positions: [], curve: [], issues: [], coverage: 'complete',
    performance_status: 'ACCOUNT_EQUITY_ONLY', source_times: {},
  } }))
  await page.route('**/api/simulation/monitor/records?*', route => route.fulfill({ json: {
    version: 'simulation_monitor_v1', snapshot: 'fixture-records', items: records, available_count: 2, next_cursor: null, coverage: 'complete',
  } }))
  await page.route('**/api/v1/newow/backtests/**', route => route.fulfill({ json: { result: null, last_attempt: null } }))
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
    order: [scale.timeToCoordinate(Math.floor(Date.parse(timestamp) / 1000)), probe.candles.priceToCoordinate(208)],
    subscriptions: window.__marketDetailSockets.map(socket => socket.url), cursor: probe.cursor, restoredCursor: probe.restoredCursor, points: probe.executionPoints }
}, fillTime)
const desktopEvidence = process.env.PLAYWRIGHT_WORKSTATION_SCREENSHOTS

test('Free, HTDY and Newow share the main candle and volume palette', async ({ page }) => {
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
  const initial = await readColors()
  expect(initial).toMatchObject({
    up: '#f93c37', down: '#35c45f', priceLine: '#4db7a2', volume: ['#a13131', '#2b8247'],
  })
  for (const name of ['火天大有', '牛哇参考', '自由看盘']) {
    await page.getByRole('tab', { name, exact: true }).click()
    await expect(page.getByRole('tab', { name, exact: true })).toHaveAttribute('aria-selected', 'true')
    await expect.poll(readColors).toEqual(initial)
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

  const toggle = page.getByRole('button', { name: '品种列表 W', exact: true })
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

test('Subing chart shrinks when either sidebar is reopened', async ({ page }) => {
  await page.setViewportSize({ width: 1368, height: 1315 })
  await fixtures(page, { live: false })
  await page.goto('/market/chart?view=subing&symbol=jm&series_kind=actual_dominant&frequency=15m')
  await expect(page.getByTestId('kline-shell')).toHaveAttribute('data-chart-viewport-ready', 'true')
  const chart = page.locator('.desk-plot .tv-lightweight-charts')
  const sidebar = page.locator('.desk-columns aside')
  const close = page.getByRole('button', { name: '收起侧栏', exact: true })
  for (const label of ['品种列表 W', '指标库 I']) {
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

test('execution layer diagnostics distinguish native and Paper fills and clear when hidden', async ({ page }) => {
  await fixtures(page, { live: false, paperFill: true })
  await page.goto('/market/chart?view=free&symbol=jm&series_kind=actual_dominant&frequency=15m')
  await expect(page.getByTestId('kline-shell')).toHaveAttribute('data-chart-viewport-ready', 'true')
  const toggle = page.getByRole('checkbox', { name: '委托/成交' })
  await toggle.check()
  await expect(page.getByRole('region', { name: '只读委托与成交' })).toContainText('苏冰模型成交')
  const diagnostics = page.locator('.market-kline-stage .chart-layer-diagnostics')
  await diagnostics.getByText('图层诊断', { exact: true }).click()
  for (const [layer, identity] of [
    ['reconciliation_executions', 'fill:1'],
    ['paper_executions', 'fixture-paper:JM2601:'],
  ]) {
    const source = diagnostics.locator('.chart-layer-diagnostics__row').filter({ hasText: `${layer} · 就绪` })
    await source.locator('summary').click()
    await expect(source).toContainText(identity)
    await expect(source).toContainText(fillTime)
  }
  await toggle.uncheck()
  await diagnostics.getByRole('button', { name: '刷新诊断' }).click()
  await expect(diagnostics.getByText('reconciliation_executions · 已隐藏', { exact: true })).toBeVisible()
  await expect(diagnostics.getByText('paper_executions · 已隐藏', { exact: true })).toBeVisible()
  await expect(diagnostics).not.toContainText('fill:1')
  await expect(diagnostics).not.toContainText('fixture-paper:JM2601:')
})

test('research marker diagnostics report the published run and omit mismatched frozen inputs', async ({ page }) => {
  await fixtures(page, { live: false })
  const frozen = { ...detailBar('jm', 110), frequency: '15m', completed: true }
  const decision = { decision_id: 'qualified-decision', action: 'BUILD', frequency: '15m', signal_bar_end: frozen.bar_end, bar: frozen }
  await page.route('**/api/v1/newow/backtests/latest?*', route => route.fulfill({ json: {
    result: {
      run_id: 'published-run', as_of_trading_day: '2026-09-03', qualification: 'QUALIFIED',
      manifest: { physical_contract: 'JM2601', formula_versions: ['published-formula'] },
      summary: { result_kind: 'reference_only', decisions: [
        decision, { ...decision, decision_id: 'wrong-source', bar: { ...frozen, close: 999 } },
      ] },
    },
    last_attempt: null,
  } }))
  await page.goto('/market/chart?view=newow&newow_source=after-market&symbol=jm&series_kind=actual_dominant&frequency=15m')
  const chart = page.getByTestId('kline-shell')
  await expect(chart).toHaveAttribute('data-rendered-marker-ids', 'qualified-decision')
  const diagnostics = page.locator('.market-kline-stage .chart-layer-diagnostics')
  await diagnostics.getByText('图层诊断', { exact: true }).click()
  const source = diagnostics.locator('.chart-layer-diagnostics__row').filter({ hasText: 'research_actions · 就绪' })
  await source.locator('summary').click()
  await expect(source).toContainText('published-run')
  await expect(source).toContainText('published-formula')
  await expect(source).toContainText(frozen.bar_end)
})

test('operations reads two independent accounts, goes directly to the held old contract and restores the watchlist', async ({ page }) => {
  const fixture = await fixtures(page)
  await page.goto('/workstation')
  await expect(page.getByRole('heading', { name: '运行总览' })).toBeVisible()
  const closing = page.getByRole('row').filter({ hasText: '模型动作 · 待平仓' })
  await expect(closing).toContainText('苏冰独立 Paper 模型账本')
  await expect(closing).toContainText('JM2601')
  await expect(closing).toContainText('多 1 手')
  await expect(closing).toContainText('2026-09-03 10:30 北京时间')
  const opening = page.getByRole('row').filter({ hasText: '模型动作 · 待开仓' })
  await expect(opening).toContainText('JM2701')
  await expect(opening).toContainText('空仓')
  await expect(opening).toContainText('2026-09-03 10:30 北京时间')
  await expect(page.getByRole('row').filter({ hasText: '部分成交' })).toContainText('快期模拟主账户')
  await expect(page.getByText(/全部活动委托未核验/)).toBeVisible()
  const sources = page.getByRole('group', { name: '账户来源筛选' })
  await sources.getByRole('button', { name: '快期', exact: true }).click()
  await expect(closing).toHaveCount(0)
  await sources.getByRole('button', { name: '苏冰', exact: true }).click()
  await expect(closing).toBeVisible()
  await expect(page.getByRole('row').filter({ hasText: '部分成交' })).toHaveCount(0)
  await page.getByText('苏冰已核验空仓且无待处理动作（1）').click()
  await expect(page.getByRole('link', { name: /看图 JM2705/ })).toBeVisible()
  await sources.getByRole('button', { name: '全部来源' }).click()
  await screenshot(page, '运行台-隔离样本')
  await closing.getByRole('link', { name: /看图/ }).click()
  await expect(page).toHaveURL(/view=free.*contract=JM2601/)
  await expect(page.getByTestId('kline-shell')).toBeVisible()
  await expect.poll(async () => Number(await page.locator('[data-kline-count]').getAttribute('data-kline-count'))).toBe(180)
  await expect(page.getByRole('checkbox', { name: '委托/成交' })).toBeChecked()
  await page.getByRole('button', { name: '合约列表', exact: true }).click()
  const strip = page.getByRole('region', { name: '合约列表' })
  const search = strip.getByRole('searchbox')
  await strip.getByRole('button', { name: '持仓/挂单' }).click()
  await expect(strip.getByRole('button', { name: /JM2601/ }).first()).toBeVisible()
  await strip.getByRole('button', { name: '全部', exact: true }).click()
  await search.fill('螺纹')
  await expect(strip.getByRole('button', { name: /RB2601\s*螺纹钢/ })).toBeVisible()
  await strip.getByRole('button', { name: '关注 RB2601' }).click()
  await page.reload()
  await page.getByRole('button', { name: '合约列表', exact: true }).click()
  await strip.getByRole('button', { name: '重点关注', exact: true }).click()
  await expect(strip.getByRole('button', { name: /RB2601\s*螺纹钢/ })).toBeVisible()
  await strip.getByRole('button', { name: '取消关注 RB2601' }).click()
  await expect(strip.getByText('尚未添加关注合约')).toBeVisible()
  fixture.setStale()
  await page.getByRole('link', { name: '运行总览', exact: true }).click()
  await expect(page.getByText('苏冰 · 尚无 run')).toBeVisible()
  await expect(page.getByText(/核验过期或未通过/)).toBeVisible()
  await page.getByRole('link', { name: '我的看盘', exact: true }).click()
  await expect(page).toHaveURL(/view=free.*contract=JM2601/)
})

test('SuBing research navigation shows only the shared portfolio', async ({ page }) => {
  await fixtures(page)
  await page.route('**/api/v1/subing-portfolio/history', route => route.fulfill({
    json: { status: 'NOT_REGISTERED', products: [], account: {}, auto_order: false },
  }))
  await page.goto('/research')
  await expect(page.getByRole('link', { name: '新苏冰历史研究' })).toHaveCount(0)
  await page.getByRole('link', { name: '苏冰独立量化回放' }).click()
  await expect(page).toHaveURL(/\/research\/subing-decision\?mode=history$/)
  await expect(page.getByRole('button', { name: '历史回放' })).toHaveAttribute('aria-pressed', 'true')
  await expect(page.getByRole('complementary', { name: '品种列表' }).getByRole('button')).toHaveCount(16)
  await expect(page.getByText('比较历史研究规则')).toHaveCount(0)

  await page.goto('/research/new-subing')
  await expect(page.getByRole('heading', { name: '页面不存在' })).toBeVisible()
})

test('strategy and indicator changes preserve a panned chart, requests, order coordinates and frozen research', async ({ page }) => {
  const { requests } = await fixtures(page)
  await chartProbe(page)
  const calls = []
  page.on('request', request => {
    if (new URL(request.url()).pathname.startsWith('/api/')) calls.push(request.method())
  })
  let releaseTrend
  const trendReady = new Promise(resolve => { releaseTrend = resolve })
  let trendRequested = false
  let replacePublication = false
  const frozen = {
    decision_id: 'ref-1', action: 'BUILD', frequency: '15m', signal_bar_end: fillTime,
    bar: { ...detailBar('jm', 110), frequency: '15m', completed: true },
  }
  const differentSnapshot = {
    ...frozen, decision_id: 'ref-from-different-snapshot',
    bar: { ...frozen.bar, close: 999 },
  }
  const result = run => ({ run_id: run, as_of_trading_day: '2026-09-03', finished_at: at,
    qualification: 'QUALIFIED', manifest: { physical_contract: 'JM2601' },
    summary: { result_kind: 'reference_only', decisions: [frozen, differentSnapshot] } })
  await page.route('**/api/v1/newow/backtests/latest?*', async route => {
    const strategy = new URL(route.request().url()).searchParams.get('strategy')
    if (strategy === 'trend' && !trendRequested) {
      trendRequested = true
      await trendReady
    }
    if (strategy === 'dual_fusion') return route.fulfill({ status: 503, json: {} })
    try { await route.fulfill({ json: { result: result(replacePublication ? 'new-publication' : strategy), last_attempt: null } }) }
    catch { /* The obsolete request may already have been cancelled by the browser. */ }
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
  await expect(page.getByRole('region', { name: '只读委托与成交' })).toContainText('快期原生成交')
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
  await page.getByRole('button', { name: '苏冰预警', exact: true }).click()
  await page.getByRole('button', { name: '苏冰预警', exact: true }).click()
  await page.getByRole('tab', { name: '牛哇参考' }).click()
  await expect.poll(() => trendRequested).toBe(true)
  await page.getByRole('button', { name: '震荡', exact: true }).click()
  await expect(page.getByTestId('newow-backtest-identity')).toContainText('数据截至交易日 2026-09-03')
  await expect(page.getByTestId('kline-shell')).toHaveAttribute('data-research-marker-count', '1')
  releaseTrend()
  const frozenSlices = page.getByRole('button', { name: '冻结行情切片' })
  await expect(frozenSlices).toHaveCount(2)
  await frozenSlices.last().click()
  const isolatedInput = page.getByLabel('冻结参考输入')
  await expect(isolatedInput).toContainText('Run oscillation')
  await expect(isolatedInput).toContainText('"close": 999')
  await page.getByRole('button', { name: '双策略', exact: true }).click()
  await expect(page.getByText('回测结果读取失败，请刷新重试。')).toBeVisible()
  await expect(canvas).toBeVisible()
  await page.getByRole('tab', { name: '自由看盘' }).click()
  await expect(page.locator('[data-detail-workspace="free"]')).toBeVisible()
  await expect(page.getByTestId('kline-shell')).toHaveAttribute('data-chart-viewport-ready', 'true')
  const after = await reading(page)
  expect(after.creates).toBe(before.creates)
  expect(after.adds).toEqual(before.adds)
  expect(after.data).toEqual(before.data)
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
  await page.getByRole('tab', { name: '牛哇参考' }).click()
  await expect(page.getByRole('button', { name: '双策略', exact: true })).toHaveAttribute('aria-pressed', 'true')
  await page.getByRole('checkbox', { name: '委托/成交' }).uncheck()
  await expect.poll(async () => (await reading(page)).points).toEqual([])
  await page.getByRole('checkbox', { name: '委托/成交' }).check()
  await expect.poll(async () => (await reading(page)).points).toEqual(before.points)
  await page.getByRole('button', { name: '合约列表', exact: true }).click()
  const strip = page.getByRole('region', { name: '合约列表' })
  await strip.getByRole('button', { name: /RB2601\s*螺纹钢/ }).click()
  await expect(page).toHaveURL(/contract=RB2601/)
  await expect.poll(async () => (await reading(page)).points).toEqual([])
  await expect(page.getByRole('region', { name: '只读委托与成交' }).locator('li')).toHaveCount(0)
  await page.getByRole('link', { name: '研究中心', exact: true }).click()
  await expect(page.getByRole('heading', { name: '牛哇盘后与固定回测' })).toBeVisible()
  await page.getByRole('combobox', { name: '周期', exact: true }).selectOption('15m')
  const referenceLink = page.getByRole('link', { name: '在行情中查看' })
  await expect(referenceLink).toHaveAttribute('href', /contract=JM2601.*frequency=15m.*reference_run=trend/)
  const pinnedRoute = await referenceLink.getAttribute('href')
  await referenceLink.click()
  await expect(page.getByTestId('newow-backtest-identity')).toContainText('JM2601')
  await expect(page.getByTestId('kline-shell')).toHaveAttribute('data-research-marker-count', '1')
  replacePublication = true
  await page.reload()
  await expect(page).toHaveURL(pinnedRoute)
  await expect(page.getByText('该研究 Run 已无法通过当前发布入口核对，行情保留。')).toBeVisible()
  await expect(page.getByTestId('kline-shell')).toHaveAttribute('data-research-marker-count', '0')
  await page.getByRole('link', { name: '研究中心', exact: true }).click()
  await page.getByRole('link', { name: '苏冰独立量化回放' }).click()
  await expect(page.getByRole('button', { name: '历史回放' })).toHaveAttribute('aria-pressed', 'true')
})
