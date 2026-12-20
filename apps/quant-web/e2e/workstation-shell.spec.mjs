import { test, expect } from '@playwright/test'

const pages = [
  ['我的看盘', '/market'], ['运行总览', '/workstation'], ['策略中心', '/strategies'],
  ['模拟交易', '/simulations'], ['回测中心', '/backtests'], ['研究中心', '/research'],
  ['交易复盘', '/trade-journal'], ['数据与系统', '/system'],
]
async function mockSources(page, readRuntime) {
  await page.route('**/api/**', route => {
    const path = new URL(route.request().url()).pathname
    if (!path.startsWith('/api/')) return route.continue()
    if (path === '/api/health') return route.fulfill({ json: { status: 'ok', version: 'fixture-api' } })
    if (path === '/api/runtime/health' && readRuntime) return readRuntime(route)
    if (path === '/api/runtime/health') return route.fulfill({ json: {
      status: 'degraded', generated_at: '2026-11-27T08:00:00Z', components: {
        db: { status: 'ok' }, redis: { status: 'ok' }, live_market: { status: 'degraded', error_type: 'live_heartbeat_stale', subscribed_count: 2, operational_count: 3 },
        after_market: { status: 'ok', last_successful_trading_day: '2026-11-26' },
      }, runtime_identity: { status: 'matched', services: { api: { status: 'matched', runtime_tag: 'fixture-tag', runtime_commit: 'fixture-sha' } } },
    } })
    if (path.endsWith('/product-directory')) return route.fulfill({ status: 503, json: {} })
    if (path === '/api/v1/strategies') return route.fulfill({ json: { items: [], version: 'fixture-strategy' } })
    return route.fulfill({ status: 503, json: {} })
  })
}
test('system services keeps API and Web alerts and deployment details outside the service table', async ({ page }) => {
  const services = {
    api: { status: 'matched', process_state: 'running', runtime_commit: 'fixture-sha' },
    web: { status: 'matched', process_state: 'running', runtime_tag: 'fixture-web' },
    live_market: { status: 'matched', process_state: 'running' },
  }
  await mockSources(page, route => route.fulfill({ json: {
    status: 'ok', generated_at: '2026-12-20T07:00:00Z',
    components: { live_market: { status: 'ok' } }, runtime_identity: { status: services.api.status, services },
  } }))
  await page.goto('/system#runtime')
  const table = page.getByRole('table', { name: '服务运行情况' })
  const summary = page.getByLabel('系统摘要')
  const alert = page.locator('#runtime').getByRole('alert')
  await expect(table.getByRole('rowheader')).toHaveText(['盘中行情 Runtime'])
  await expect(summary.getByText('0', { exact: true })).toBeVisible()
  await expect(alert).toHaveCount(0)
  services.api = { status: 'mismatch', error_type: 'runtime_identity_mismatch', runtime_commit: 'fixture-sha' }
  services.web.process_state = 'unloaded'
  await page.getByRole('button', { name: '刷新读回' }).click()
  await expect(summary.getByText('2', { exact: true })).toBeVisible()
  await expect(alert).toContainText(/Quant API.*身份不一致/)
  await expect(alert).toContainText(/工作台 Web.*未加载/)
  await expect(table.getByRole('rowheader')).toHaveText(['盘中行情 Runtime'])
  await alert.getByRole('link', { name: '查看部署版本' }).click()
  const deployments = page.getByRole('table', { name: 'Runtime 部署' })
  await expect(deployments.getByRole('row', { name: /Quant API.*fixture-sha/ })).toBeVisible()
  await expect(deployments.getByRole('row', { name: /工作台 Web.*fixture-web/ })).toBeVisible()
})

for (const [width, height] of [[1366, 768], [1440, 900], [1920, 1080]]) {
  test(`desktop navigates all eight areas and preserves a physical chart at ${width}`, async ({ page }) => {
    await mockSources(page)
    const failures = []
    page.on('pageerror', error => failures.push(error.name))
    await page.setViewportSize({ width, height })
    await page.emulateMedia({ colorScheme: width === 1440 ? 'dark' : 'light' })
    await page.addInitScript(() => {
      localStorage.setItem('guiyi.workstation.chart.v1', JSON.stringify({
        view: 'free', symbol: 'jm', series_kind: 'contract', contract: 'JM2701', frequency: '15m',
      }))
    })
    await page.goto('/')
    await expect(page).toHaveURL(/\/market\/chart\?/)
    await expect(page.locator('html')).toHaveCSS('color-scheme', 'dark')
    expect(new URL(page.url()).searchParams.get('contract')).toBe('JM2701')
    const nav = page.getByRole('navigation', { name: '工作站主导航' })
    const market = nav.getByRole('link', { name: '我的看盘', exact: true })
    await expect(market).toHaveAttribute('href', '/market')
    await expect(market).toHaveAttribute('aria-current', 'page')
    for (const [title, path] of pages) {
      const link = nav.getByRole('link', { name: title, exact: true })
      await link.click()
      await expect.poll(() => new URL(page.url()).pathname).toBe(path)
      await expect(link).toHaveAttribute('aria-current', 'page')
      await expect(page.locator('.ws-shell')).toHaveCSS('background-color', 'rgb(13, 19, 27)')
      await expect(page.locator('.ws-content').locator('h1, [role=alert], .market-detail-page').first()).toBeVisible()
      expect(await page.locator('.ws-content').evaluate(el => el.scrollWidth <= el.clientWidth + 1)).toBe(true)
      expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
    }
    const system = page.getByRole('main')
    const sections = system.getByRole('navigation', { name: '数据与系统导航' })
    await expect(sections.getByRole('link')).toHaveCount(6)
    await expect(sections.getByRole('link', { name: '数据资产' })).toHaveAttribute('aria-current', 'page')
    await expect(system.getByText('品种目录读取失败', { exact: true })).toBeVisible()
    await sections.getByRole('link', { name: '版本管理' }).click()
    await expect(system.getByRole('heading', { name: '当前 Web 构建' })).toBeVisible()
    await expect(system.getByRole('heading', { name: '当前连接的 API' })).toBeVisible()
    await expect(system.getByRole('heading', { name: 'Runtime 部署' })).toBeVisible()
    await expect(system.locator('#versions').getByText('fixture-api', { exact: true })).toBeVisible()
    await expect(system.getByText('fixture-strategy')).toBeVisible()
    await sections.getByRole('link', { name: '日志审计' }).click()
    await expect(system.getByText('页面尚未接入')).toBeVisible()
    await expect(system.getByText('服务原始日志、操作审计、备份与恢复记录')).toBeVisible()
    await sections.getByRole('link', { name: '系统服务' }).click()
    const table = system.getByRole('table', { name: '服务运行情况' })
    await expect(table.getByText('盘中行情 Runtime')).toBeVisible()
    await expect(table.getByText(/Quant API|工作台 Web/)).toHaveCount(0)
    await nav.getByRole('link', { name: '运行总览' }).click()
    const issue = page.getByRole('button', { name: /盘中行情.*live_heartbeat_stale/ })
    await issue.click()
    await page.getByRole('dialog').getByRole('link', { name: /查看原始诊断/ }).click()
    await expect(page).toHaveURL(/\/system#runtime$/)
    expect(failures).toEqual([])
  })
}

test('desktop sidebar keeps its eight links and remembers collapse', async ({ page }) => {
  await mockSources(page)
  await page.setViewportSize({ width: 1164, height: 1315 })
  await page.goto('/workstation')
  const rail = page.locator('.ws-rail')
  const nav = page.getByRole('navigation', { name: '工作站主导航' })
  const collapse = page.getByRole('button', { name: '收起主导航' })
  await expect(rail).toHaveCSS('width', '188px')
  await expect(nav.getByRole('link')).toHaveCount(8)
  await expect(nav.locator('.ws-nav-group')).toHaveText(['工作台', '量化运行', '研究分析', '基础设施'])
  await collapse.press('Enter')
  const expand = page.getByRole('button', { name: '展开主导航' })
  await expect(expand).toBeFocused()
  await expect(expand).toHaveAttribute('aria-expanded', 'false')
  await expect(rail).toHaveCSS('width', '64px')
  await expect(nav.getByRole('link', { name: '运行总览' })).toHaveAttribute('aria-current', 'page')
  await nav.getByRole('link', { name: '研究中心' }).click()
  await expect(page).toHaveURL(/\/research$/)
  await page.reload()
  await expect(rail).toHaveCSS('width', '64px')
  await expand.click()
  await expect(rail).toHaveCSS('width', '188px')
  await expect(nav.getByRole('link', { name: '研究中心' })).toHaveAttribute('aria-current', 'page')
  expect(await page.locator('.ws-content').evaluate(el => el.scrollWidth <= el.clientWidth + 1)).toBe(true)

  await page.setViewportSize({ width: 390, height: 844 })
  await expect(rail).toBeHidden()
  const picker = page.getByRole('combobox', { name: '切换页面' })
  await expect(picker).toBeVisible()
  await picker.selectOption('backtests')
  await expect(page).toHaveURL(/\/backtests$/)
  await picker.selectOption('market')
  await expect(page).toHaveURL(/\/market$/)
})

test('system status shows process, business health, deployment, and partial read failures', async ({ page }) => {
  let reads = 0
  const commit = 'a'.repeat(40)
  const runtime = {
    status: 'degraded',
    generated_at: '2026-11-27T08:06:00Z',
    components: {
      db: { status: 'ok' },
      redis: { status: 'ok' },
      weekly_audit: { status: 'findings', finding_count: 2, through: '2026-11-25' },
      live_market: { status: 'degraded', error_type: 'live_heartbeat_stale', last_heartbeat_at: '2026-11-27T07:59:00Z' },
      after_market: { status: 'ok', last_successful_trading_day: '2026-11-26',
        last_run: { status: 'passed', trading_day: '2026-11-26', finished_at: '2026-11-26T10:12:00Z' } },
    },
    runtime_identity: { status: 'matched', services: {
      weekly_audit: { status: 'matched', process_state: 'idle' },
      live_market: { status: 'matched', loaded_pid: 7201, process_state: 'running',
        runtime_tag: 'v1.2.3', runtime_commit: commit, runtime_generation: 7 },
      after_market: { status: 'matched', process_state: 'idle', runtime_tag: 'v1.2.2', runtime_generation: 6 },
    } },
  }
  await mockSources(page, route => {
    reads += 1
    expect(route.request().method()).toBe('GET')
    return reads === 1 ? route.fulfill({ json: runtime }) : route.fulfill({ status: 503, json: {} })
  })
  await page.goto('/system#runtime')
  const services = page.getByRole('table', { name: '服务运行情况' })
  await expect(services.getByRole('rowheader')).toHaveCount(2)
  await expect(page.getByLabel('系统摘要').getByText('1', { exact: true })).toBeVisible()
  const live = services.getByRole('row', { name: /盘中行情 Runtime/ })
  await expect(live.getByText('运行中', { exact: true })).toBeVisible()
  await expect(live.getByText('7201')).toBeVisible()
  await expect(live.getByText('降级')).toBeVisible()
  await expect(live.getByText(/2026-11-27 15:59/)).toBeVisible()
  await live.getByLabel('盘中行情 Runtime 部署身份与诊断').click()
  await expect(live.getByText(commit)).toBeVisible()
  await expect(live.getByText('v1.2.3')).toBeVisible()
  await expect(live.getByText('7', { exact: true })).toBeVisible()
  await expect(live.getByText('盘中行情心跳已过期', { exact: false })).toBeVisible()

  const archive = services.getByRole('row', { name: /盘后归档/ })
  await expect(archive.getByText('等待调度')).toBeVisible()
  await archive.getByLabel('盘后归档 部署身份与诊断').click()
  await expect(archive.getByText('2026-11-26 · 通过')).toBeVisible()
  await expect(archive.getByText('v1.2.2')).toBeVisible()
  await expect(services.getByRole('row', { name: /预警/ })).toHaveCount(0)
  const sections = page.getByRole('navigation', { name: '数据与系统导航' })
  for (const [name, id] of [['数据质量', 'quality'], ['数据维护', 'maintenance'], ['版本管理', 'versions'], ['日志审计', 'logs']]) {
    const section = sections.getByRole('link', { name })
    await section.click()
    await expect(section).toHaveAttribute('aria-current', 'page')
    await expect(page.locator('#' + id).getByRole('heading', { level: 2 }).first()).toBeInViewport()
    if (id === 'maintenance') await expect(page.locator('#maintenance')).toContainText('2026-11-26')
    if (id === 'versions') await expect(page.locator('#versions')).toContainText('fixture-api')
    if (id === 'logs') await expect(page.locator('#logs')).toContainText('2026-11-25')
  }
  await sections.getByRole('link', { name: '系统服务' }).click()
  expect(reads).toBe(1)

  await page.getByRole('button', { name: '刷新读回' }).click()
  await expect(page.getByRole('alert').filter({ hasText: '正式 Runtime 状态来源不可用' })).toBeVisible()
  await expect(services).toHaveCount(0)
  await sections.getByRole('link', { name: '版本管理' }).click()
  await expect(page.locator('#versions')).toContainText('fixture-api')
  expect(reads).toBe(2)
})

test('messages identify the published reference source', async ({ page }) => {
  await mockSources(page)
  await page.route('**/api/market/messages?**', route => {
    expect(route.request().method()).toBe('GET')
    return route.fulfill({ json: {
      dataset_hash: 'fixture', items: [], next_cursor: null, available_count: 0, coverage: 'complete',
      sources: { newow: { status: 'ready', truncated: false, limit: 500 } },
      snapshot: { cutoff: '2026-11-28T00:00:00Z' },
    } })
  })
  await page.goto('/market?panel=messages')
  await expect(page.getByLabel('历史消息').getByText('来源读取正常，当前查询范围暂无匹配消息。')).toBeVisible()
  await expect(page.getByRole('heading', { name: '消息与信号' })).toBeVisible()
  await expect(page.getByText('牛哇已保存参考动作 · 按交易日查询')).toBeVisible()
})

test('system follows a contract from the directory through a historical gap and back', async ({ page }) => {
  await mockSources(page)
  const missing = '2026-11-26T13:02:00Z'
  const first = '2026-11-26T13:01:00Z'
  const other = { state: 'not_applicable', expected: [], verified: [] }
  const frequencies = ['1m', '5m', '15m', '30m', '60m', '1d', '1w']
  await page.route('**/api/v1/market/**', route => {
    expect(route.request().method()).toBe('GET')
    const url = new URL(route.request().url())
    const { pathname, searchParams } = url
    if (pathname.endsWith('/product-directory')) return route.fulfill({ json: {
      items: [{ product: 'jm', product_name: '焦煤', exchange: 'DCE', sector: '黑色' }],
    } })
    if (pathname.endsWith('/contracts')) return route.fulfill({ json: {
      items: [{ contract: 'JM2701', month: '2027-01', listed_date: '2026-01-02',
        expired_date: '2027-01-15', multiplier: 60, frequencies: ['1m'] }],
      next_before: null,
    } })
    if (pathname.endsWith('/coverage')) {
      expect(searchParams.get('contract')).toBe('JM2701')
      const partitions = { '1m': { rows: 1, start: first, end: first } }
      const cells = Object.fromEntries(frequencies.map(frequency => [frequency,
        frequency === '1m' ? { state: 'missing', expected: [first, missing], verified: [first], first_missing: missing } : other]))
      return route.fulfill({ json: {
        contract: 'JM2701', as_of: '2026-11-28T00:00:00Z', partitions,
        days: searchParams.get('catalog_only') === 'true' ? [] : [{ day: '2026-11-27', cells }],
      } })
    }
    if (pathname.endsWith('/maintenance')) {
      expect(searchParams.get('month')).toBe('2026-11')
      return route.fulfill({ json: { state: 'no_evidence', items: [] } })
    }
    return route.fulfill({ status: 503, json: {} })
  })
  await page.goto('/system')
  await page.getByRole('button', { name: 'JM', exact: true }).click()
  await page.getByRole('link', { name: 'JM2701', exact: true }).click()
  await page.getByLabel('交易月份', { exact: true }).fill('2026-11')
  await page.getByRole('button', { name: '查询Catalog 分区' }).click()
  await expect(page.getByRole('table', { name: 'Catalog 分区' })).toContainText('已登记')
  await page.getByRole('link', { name: '查看该合约历史覆盖' }).click()
  await page.getByRole('button', { name: '2026-11-27 1m 缺失' }).click()
  await expect(page.getByText('首缺端点 2026-11-26 21:02')).toBeVisible()
  await expect(page.getByText('查看应有与实有端点')).toHaveCount(0)
  await expect(page.getByRole('link', { name: '查看人工维护记录' })).toHaveCount(0)
  await expect(page.getByRole('heading', { name: '历史质量', exact: true })).toHaveCount(0)
  await page.reload()
  await expect(page.getByRole('button', { name: '2026-11-27 1m 缺失' })).toHaveAttribute('aria-pressed', 'true')
  await expect(page.getByLabel('交易月份', { exact: true })).toHaveValue('2026-11')
})

test('system follows a live gap through historical evidence and the archive readback', async ({ page }) => {
  const endpoint = '2026-11-27T13:01:00Z'
  const latest = '2026-11-27T13:08:00Z'
  const expected = '2026-11-27T13:10:00Z'
  const tradingDay = '2026-11-30'
  await page.setViewportSize({ width: 390, height: 844 })
  await mockSources(page, route => route.fulfill({ json: {
    status: 'degraded', generated_at: expected, components: {
      live_market: { status: 'degraded', coverage_state: 'lagging', coverage: {
        jm: { state: 'lagging', trading_day: tradingDay, contract: 'JM2701', expected_bar_end: expected,
          last_observed_bar_end: latest, first_missing_bar_end: endpoint,
          sessions: [{ start: '2026-11-27T13:00:00Z', end: '2026-11-27T15:00:00Z' }] },
        rb: { state: 'ok', trading_day: tradingDay, contract: 'RB2701', last_observed_bar_end: latest },
        cu: { state: 'unverified', trading_day: tradingDay, contract: 'CU2701' },
      } },
      after_market: { status: 'ok', run_state: 'completed', last_successful_trading_day: tradingDay,
        last_run: { trading_day: tradingDay, status: 'passed', products: ['jm'], attempts: 2 } },
    },
  } }))
  await page.route(/\/api\/v1\/market\/data-system\/coverage\?/, route => {
    const params = new URL(route.request().url()).searchParams
    expect(route.request().method()).toBe('GET')
    expect(params.get('symbol')).toBe('jm')
    expect(params.get('contract')).toBe('JM2701')
    expect(params.get('month')).toBe('2026-11')
    const cells = Object.fromEntries(['1m', '5m', '15m', '30m', '60m', '1d', '1w'].map(frequency => [
      frequency, frequency === '1m' ? { state: 'complete', expected: [endpoint], verified: [endpoint] }
        : { state: 'not_applicable', expected: [], verified: [] },
    ]))
    return route.fulfill({ json: {
      contract: 'JM2701', as_of: expected, partitions: {}, days: [{ day: tradingDay, cells }],
    } })
  })
  await page.goto('/system#quality')
  const table = page.getByRole('table', { name: '盘中覆盖' })
  const row = table.getByRole('row', { name: /JM2701/ })
  await expect(row.getByText('2026-11-27 21:10')).toBeVisible()
  await expect(row.getByText('2026-11-27 21:08')).toBeVisible()
  await expect(row.getByText('2026-11-27 21:01')).toBeVisible()
  await page.getByRole('button', { name: '筛选 1 个覆盖待核验品种' }).click()
  await expect(table.getByRole('row', { name: /CU2701/ })).toBeVisible()
  await expect(row).toHaveCount(0)
  await page.getByRole('button', { name: '筛选 1 个缺口品种' }).click()
  await expect(page.getByRole('combobox', { name: '覆盖筛选' })).toHaveValue('gap')
  await expect(table.getByRole('row', { name: /RB2701/ })).toHaveCount(0)
  await page.getByRole('searchbox', { name: '筛选品种或合约' }).fill('JM2701')
  const opener = row.getByRole('button', { name: '查看 JM 覆盖证据' })
  await opener.click()
  const drawer = page.getByRole('dialog', { name: 'JM 覆盖证据' })
  await expect(drawer.getByText('首缺 1m 端点')).toBeVisible()
  await expect(drawer.getByRole('button', { name: '关闭' })).toBeFocused()
  await drawer.press('Escape')
  await expect(drawer).toBeHidden()
  await expect(opener).toBeFocused()

  await opener.click()
  await drawer.getByRole('link', { name: '核对历史窗口' }).click()
  const cell = page.getByRole('button', { name: tradingDay + ' 1m 已核验' })
  await expect(cell).toHaveAttribute('aria-pressed', 'true')
  await expect(page.getByRole('heading', { name: '60 分钟窗口核对' })).toHaveCount(0)
  await opener.click()
  await drawer.getByRole('link', { name: '查看维护任务' }).click()
  await expect(page.getByRole('heading', { name: '待核对端点' })).toBeVisible()
  await expect(page.getByText(/任务范围包含该品种和交易日.*端点覆盖以历史窗口核对为准/)).toBeVisible()
  await expect(page.getByText(tradingDay + ' · 通过')).toBeVisible()
  await page.getByRole('link', { name: '返回历史窗口核对' }).click()
  await expect(cell).toHaveAttribute('aria-pressed', 'true')
  await expect(page.getByRole('combobox', { name: '覆盖筛选' })).toHaveValue('gap')
  await expect(page.getByRole('searchbox', { name: '筛选品种或合约' })).toHaveValue('JM2701')
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
})

test('system labels stale live coverage and gaps without a verified contract or trading day', async ({ page }) => {
  const heartbeat = '2026-12-02T13:01:00Z'
  const coverage = { jm: {
    state: 'ok', contract: 'JM2701', trading_day: '2026-12-03',
    sessions: [{ start: '2026-12-02T13:00:00Z', end: '2026-12-02T15:00:00Z' }],
  } }
  let live = { status: 'degraded', configured_enabled: true, coverage_state: 'ok', coverage,
    error_type: 'live_heartbeat_stale', last_heartbeat_at: heartbeat }
  await mockSources(page, route => route.fulfill({ json: {
    status: 'degraded', generated_at: '2026-12-02T14:20:00Z', components: { live_market: live },
  } }))
  await page.goto('/system#quality')
  const metrics = page.locator('#quality .ws-metrics > div')
  const table = page.getByRole('table', { name: '盘中覆盖' })
  const row = table.getByRole('row', { name: /JM2701/ })
  const refresh = page.getByRole('button', { name: '刷新读回' })
  await expect(page.getByText(/盘中行情心跳已过期.*最近心跳.*2026-12-02 21:01/)).toBeVisible()
  await expect(metrics.filter({ hasText: '盘中覆盖状态' })).toContainText('待核验')
  await expect(metrics.filter({ hasText: '缺口品种' }).locator('strong')).toHaveText('—')
  await expect(metrics.filter({ hasText: '覆盖待核验' }).locator('strong')).toHaveText('—')
  await expect(table.getByRole('columnheader', { name: '上次报告覆盖' })).toBeVisible()
  await expect(row.getByText('正常')).toHaveAttribute('data-tone', 'neutral')

  const drawer = page.getByRole('dialog', { name: 'JM 覆盖证据' })
  const openEvidence = () => row.getByRole('button', { name: '查看 JM 覆盖证据' }).click()
  await openEvidence()
  await expect(drawer.getByText(/以下为上次报告，当前覆盖待核验/)).toBeVisible()
  await drawer.getByRole('button', { name: '关闭' }).click()

  live = { ...live, error_type: 'live_unavailable' }
  await refresh.click()
  await expect(page.getByText(/盘中行情来源不可用/)).toBeVisible()
  live = { ...live, status: 'disabled', configured_enabled: false, error_type: null }
  await refresh.click()
  await expect(metrics.filter({ hasText: '盘中覆盖状态' })).toContainText('已停用')

  live = {
    ...live, status: 'degraded', configured_enabled: true, coverage_state: 'lagging', error_type: null,
    coverage: { jm: { ...coverage.jm, state: 'lagging', first_missing_bar_end: '2026-12-01T13:01:00Z' } },
  }
  await refresh.click()
  await expect(row.getByText('合约或交易日归属待核验')).toBeVisible()
  await expect(row.getByText('2026-12-01 21:01', { exact: false })).toBeVisible()
  await openEvidence()
  await expect(drawer.getByText('合约或交易日归属待核验')).toBeVisible()
  await expect(drawer.getByRole('link', { name: '核对历史窗口' })).toHaveCount(0)
})

test('system keeps archive scope, outcome and last recorded progress separate', async ({ page }) => {
  const day = '2026-12-03'
  const endpoint = '2026-12-02T13:01:00Z'
  const archive = {
    status: 'failed', run_state: 'failed', expected_trading_day: day, current_run: null,
    last_run: { trading_day: day, status: 'failed', products: ['jm'], attempts: 0,
      error_code: 'CALENDAR_NIGHT_AUTHORITY_MISSING', started_at: endpoint, finished_at: endpoint },
  }
  await mockSources(page, route => route.fulfill({ json: {
    status: 'degraded', generated_at: '2026-12-02T14:20:00Z', components: { after_market: archive },
  } }))
  const query = new URLSearchParams({ symbol: 'jm', contract: 'JM2701', trading_day: day, endpoint, endpoint_kind: 'minute' })
  await page.goto('/system?' + query.toString() + '#maintenance')
  await expect(page.getByText(/任务范围包含.*任务结果为「失败」.*端点覆盖以历史窗口核对为准/)).toBeVisible()
  await expect(page.getByText('覆盖品种', { exact: true })).toHaveCount(0)
  await expect(page.getByText('CALENDAR_NIGHT_AUTHORITY_MISSING', { exact: true })).toBeVisible()

  archive.status = 'degraded'
  archive.run_state = 'stuck'
  archive.current_run = { scheduled_date: day, current_symbol: 'jm', stage: 'canonical_1m', started_at: endpoint, updated_at: endpoint }
  await page.getByRole('button', { name: '刷新读回' }).click()
  await expect(page.getByText('停滞', { exact: true })).toBeVisible()
  await expect(page.getByRole('heading', { name: /最近记录的进度/ })).toBeVisible()
  await expect(page.getByText('最后记录的品种', { exact: true })).toBeVisible()
  await expect(page.getByText('正在处理品种', { exact: true })).toHaveCount(0)
})

test('research links retain the selected run and case without starting a task', async ({ page }) => {
  const writes = []
  const reads = []
  await page.route('**/api/**', route => {
    if (!new URL(route.request().url()).pathname.startsWith('/api/')) return route.continue()
    if (route.request().method() !== 'GET') writes.push(route.request().method())
    else reads.push(new URL(route.request().url()).pathname)
    return route.fulfill({ status: 503, json: {} })
  })
  await page.goto('/research/statistics?mode=case&case=case-identity')
  await expect(page.getByRole('button', { name: '交易案例统计', exact: true })).toHaveAttribute('aria-pressed', 'true')
  await expect(page.getByLabel('案例 ID', { exact: true })).toHaveValue('case-identity')
  await page.getByRole('button', { name: '策略配对比较' }).click()
  await expect(page).toHaveURL(/statistics\?view=paired$/)
  await expect(page.getByRole('heading', { name: '牛哇趋势与 Donchian 配对比较' })).toBeVisible()
  await page.goBack()
  await expect(page.getByLabel('案例 ID', { exact: true })).toHaveValue('case-identity')
  await page.getByRole('button', { name: '因子研究', exact: true }).click()
  await page.getByRole('button', { name: '因子实验', exact: true }).click()
  await expect(page).toHaveURL(/research\?view=factor$/)
  await page.reload()
  await expect(page.getByRole('button', { name: '因子实验', exact: true })).toHaveAttribute('aria-pressed', 'true')
  await page.goBack()
  await page.goBack()
  await expect(page.getByLabel('案例 ID', { exact: true })).toHaveValue('case-identity')
  expect(reads).not.toContain('/api/v1/statistics-research/backtests')
  await page.goto('/research/statistics?mode=backtest&run=run-identity')
  await expect(page.getByLabel('已发布 Run')).toHaveValue('run-identity')
  expect(writes).toEqual([])
})

test('trade journal retains the selected week through reload and browser history', async ({ page }) => {
  await mockSources(page)
  await page.goto('/trade-journal?day=2026-11-26')
  const reviews = page.getByRole('button', { name: '日周复盘', exact: true })
  await reviews.click()
  await expect(reviews).toHaveAttribute('aria-pressed', 'true')
  const dayUrl = page.url()
  await page.getByRole('button', { name: '交易周', exact: true }).click()
  await expect(page).toHaveURL(url => url.searchParams.get('tab') === 'reviews'
    && url.searchParams.get('day') === '2026-11-26' && url.searchParams.get('period') === 'week')
  await page.reload()
  await expect(reviews).toHaveAttribute('aria-pressed', 'true')
  await expect(page.getByRole('button', { name: '交易周', exact: true })).toHaveAttribute('aria-pressed', 'true')
  await expect(page.getByText('周起始 2026-11-23')).toBeVisible()
  await expect(page.getByLabel('选择日期')).toHaveValue('2026-11-26')
  await page.goBack()
  await expect(page).toHaveURL(dayUrl)
  await expect(reviews).toHaveAttribute('aria-pressed', 'true')
  await expect(page.getByRole('button', { name: '交易日', exact: true })).toHaveAttribute('aria-pressed', 'true')
  await expect(page.getByLabel('选择日期')).toHaveValue('2026-11-26')
})

test('operations keeps verified coverage and task links when other sources fail', async ({ page }) => {
  const bar = minute => `2026-11-27T14:${minute}:00+08:00`
  let backtestReads = 0
  let paperReads = 0
  await mockSources(page, route => route.fulfill({ json: {
    status: 'degraded', generated_at: bar(32),
    runtime_identity: { services: { api: { process_state: 'running' }, archive: { process_state: 'idle' }, weekly_audit: { process_state: 'idle' } } },
    components: { db: { status: 'ok' }, redis: { status: 'ok' },
      after_market: { status: 'ok', last_successful_trading_day: '2026-11-26' },
      live_market: { status: 'degraded', operational_count: 3, coverage: {
        jm: { state: 'lagging', trading_day: '2026-11-27', contract: 'JM2701', expected_bar_end: bar(31),
          last_observed_bar_end: bar(28), first_missing_bar_end: bar(29), sessions: [{ start: bar('00'), end: bar(59) }] },
        cu: { state: 'unverified', contract: 'CU2701' },
        sf: { state: 'lagging', trading_day: '2026-11-27', contract: 'SF2701', expected_bar_end: bar(31),
          last_observed_bar_end: bar(31), first_missing_bar_end: bar('05'), sessions: [{ start: bar('00'), end: bar(59) }] },
      } },
    },
  } }))
  await page.route('**/api/v1/backtests/runs?*', route => {
    backtestReads++
    return route.fulfill({ json: { items: [{ run_id: 'recent-run', status: 'RUNNING', config: { product: 'JM', contract: 'JM2701' }, updated_at: bar(30) }] } })
  })
  await page.route('**/api/v1/subing-portfolio/status', route => {
    paperReads++
    return route.fulfill({ json: {
      run_id: 'older-run', status: 'STALE_OR_STOPPED', observed_at: bar(28), products: [], sequence: 42,
      account: { equity: '1234.00' }, auto_order: false,
    } })
  })
  await page.setViewportSize({ width: 1164, height: 960 })
  await page.goto('/workstation')
  await expect(page.getByLabel('运行读回摘要')).toContainText('1 / 2 在线')
  await expect(page.getByLabel('运行读回摘要')).toContainText('0 / 2 品种')
  await expect(page.getByRole('link', { name: '2 个分钟缺口' })).toHaveAttribute('href', '/system?live_coverage=gap#quality')
  await page.getByRole('link', { name: '1 个覆盖待核验' }).click()
  await expect(page.getByRole('table', { name: '盘中覆盖' }).getByRole('row', { name: /CU2701/ })).toBeVisible()
  await expect(page.getByRole('table', { name: '盘中覆盖' }).getByRole('row', { name: /JM2701/ })).toHaveCount(0)
  await page.goBack()
  await expect(page.locator('.op-strip .missing')).toHaveCount(3)
  await expect(page.getByText('应到 — · 实际 — · 首缺 —')).toBeVisible()
  const gap = page.getByRole('button', { name: /行情完成分钟缺口/ })
  await expect(gap).toHaveCount(1)
  await expect(gap).toContainText('影响 2 个品种')
  await expect(page.getByLabel('运行读回摘要').locator('.op-metric').last()).toContainText('3 项')
  await gap.click()
  const dialog = page.getByRole('dialog')
  await expect(dialog).toContainText('1 / 2 个受影响品种')
  await expect(dialog.getByRole('article').filter({ hasText: 'JM2701' })).toContainText('14:29')
  await expect(dialog.getByRole('article').filter({ hasText: 'SF2701' })).toContainText('14:05')
  await expect(dialog.getByRole('link', { name: '诊断 JM2701' })).toHaveAttribute('href', /\/system\?.*contract=JM2701.*#quality/)
  await page.keyboard.press('Escape')
  await expect(dialog).not.toBeVisible()
  expect(backtestReads).toBe(0)
  await page.getByRole('link', { name: '任务与异常', exact: true }).click()
  await expect(page.getByRole('row', { name: /回测运行 JM/ }).getByRole('link')).toHaveAttribute('href', '/backtests/recent-run')
  await expect(page.getByRole('row', { name: /研究任务 读取失败/ })).toBeVisible()
  await page.goBack()
  await expect(page.getByRole('heading', { name: '行情推进' })).toBeVisible()
  expect(paperReads).toBe(0)
  await expect(page.getByText(/苏冰策略计算|苏冰策略运行|牛哇策略运行/)).toHaveCount(0)
  await page.goto('/workstation?view=account&section=actions')
  await expect(page.getByRole('link', { name: '待处理动作', exact: true })).toHaveAttribute('aria-current', 'page')
  await expect(page.getByRole('table', { name: '账户快照' }).getByRole('row')).toHaveCount(2)
  await expect(page.getByRole('row', { name: /SimNow/ })).toContainText('账户读取失败')
  await page.getByRole('button', { name: '刷新', exact: true }).click()
  await expect(page.getByRole('row', { name: /SimNow/ })).toContainText('账户读取失败')
  expect(paperReads).toBe(0)
  await page.setViewportSize({ width: 390, height: 844 })
  expect(await page.locator('.ws-content').evaluate(el => el.scrollWidth <= el.clientWidth + 1)).toBe(true)
})

test('operations reports backtests and SimNow without legacy paper or Newow monitoring', async ({ page }) => {
  await mockSources(page, route => route.fulfill({ json: {
    status: 'degraded', generated_at: '2026-12-07T11:30:00Z',
    components: {
      db: { status: 'ok' }, redis: { status: 'degraded' }, live_market: { status: 'ok' }, after_market: { status: 'ok' },
      reference_worker: { status: 'degraded', indicator_archive_stage: 'partial',
        indicator_archive_unavailable: 38, error_type: 'newow_indicator_archive_partial' },
    },
  } }))
  await page.route('**/api/v1/strategies/runtime', route => route.fulfill({ json: { domains: {
    newow: { status: 'UNKNOWN', domain_status: 'calculation_paused' },
    subing: { status: 'STALE', domain_status: 'STALE_OR_STOPPED' },
    htdy: { status: 'AVAILABLE' },
  } } }))
  await page.route('**/api/v1/subing-portfolio/status', route => route.fulfill({ json: {
    run_id: 'older-run', status: 'STALE_OR_STOPPED', products: [], sequence: 42,
    account: { equity: '1234.00' }, auto_order: false,
  } }))
  await page.route('**/api/v1/backtests/runs?*', route => route.fulfill({ json: { items: [
    { run_id: 'newow-run', status: 'SUCCEEDED', phase: 'PUBLISHED', config: { product: 'jm', contract: 'JM2701' } },
  ] } }))
  await page.route('**/api/v1/simulations**', route => route.fulfill({ json: {
    source: 'SIMNOW_CTP', status: 'AVAILABLE', selected: 'trial-a',
    accounts: [{
      alias: 'trial-a', status: 'STALE', status_at: '2026-12-07T11:25:00Z',
      observed_at: '2026-12-07T08:01:00Z',
      last_readback_failure: { reason: 'NATIVE_AUTH_NOT_READY', failed_at: '2026-12-07T11:25:00Z' },
    }], readback: null, equity: [], fills: [],
  } }))
  await page.goto('/workstation?view=tasks&section=exceptions')
  const finding = page.getByRole('button', { name: /Redis/ })
  await expect(finding).toContainText('降级')
  await expect(page.getByRole('button', { name: /牛哇指标归档/ })).toHaveCount(0)
  const simnow = page.getByRole('button', { name: /SimNow · trial-a/ })
  await expect(simnow).toContainText('读回已过期')
  await simnow.click()
  const detail = page.getByRole('dialog')
  await expect(detail).toContainText('柜台尚未初始化（CTP 7）')
  await expect(detail).toContainText('失败时间')
  await expect(detail).toContainText('19:25')
  await expect(detail).toContainText('最近读回')
  await expect(detail).toContainText('16:01')
  await page.keyboard.press('Escape')
  await expect(page.getByRole('button', { name: '刷新', exact: true })).toBeEnabled()
  await expect(page.getByRole('button', { name: /苏冰/ })).toHaveCount(0)
  await expect(page.getByRole('button', { name: /牛哇策略运行/ })).toHaveCount(0)
  await finding.click()
  await expect(detail).toContainText('Redis')
  await expect(detail.getByRole('link', { name: /查看原始诊断/ })).toHaveAttribute('href', '/system#runtime')
  await page.keyboard.press('Escape')
  await page.getByRole('link', { name: '任务监控', exact: true }).click()
  const tasks = page.getByRole('table', { name: '任务监控' })
  await expect(tasks.getByRole('row', { name: /回测运行 jm · JM2701/ }).getByRole('link'))
    .toHaveAttribute('href', '/backtests/newow-run')
  await expect(tasks.getByRole('row', { name: /策略计算 苏冰/ })).toHaveCount(0)
  await expect(tasks.getByRole('row', { name: /策略计算 牛哇/ })).toHaveCount(0)
  await page.getByRole('link', { name: '策略运行', exact: true }).click()
  const strategies = page.getByRole('table', { name: '策略运行概览' })
  await expect(strategies.getByRole('row', { name: /火天大有/ })).toContainText('可用')
  await expect(strategies.getByRole('row', { name: /苏冰/ })).toHaveCount(0)
  await expect(strategies.getByRole('row', { name: /牛哇/ })).toHaveCount(0)
  await expect(page.getByRole('heading', { name: '最近信号' })).toHaveCount(0)
  await page.getByRole('link', { name: '运行概览', exact: true }).click()
  await expect(page.getByRole('row', { name: /SimNow · trial-a/ })).toBeVisible()
  await expect(page.getByRole('link', { name: /苏冰/ })).toHaveCount(0)
  await expect(page.getByRole('link', { name: /^牛哇 策略域状态/ })).toHaveCount(0)
})


test('verified SimNow break leaves exceptions and expires when the next session is missed', async ({ page }) => {
  await mockSources(page)
  let waiting = true
  const at = '2026-12-15T07:00:06Z'
  await page.route('**/api/v1/strategies/runtime', route => route.fulfill({ json: {
    domains: { htdy: { status: waiting ? 'WAITING_SESSION' : 'STALE', source_as_of: at } },
  } }))
  await page.route('**/api/v1/simulations**', route => route.fulfill({ json: {
    source: 'SIMNOW_CTP', status: 'AVAILABLE', selected: 'trial-a',
    accounts: [{ alias: 'trial-a', status: waiting ? 'WAITING_SESSION' : 'STALE', status_at: at,
      observed_at: at }],
    readback: { observed_at: at, account: { equity: '1000' }, positions: [], orders: [] }, equity: [], fills: [],
  } }))
  await page.goto('/workstation?view=strategy')
  await expect(page.getByRole('row', { name: /火天大有/ })).toContainText('休市等待')
  await page.goto('/workstation?view=account')
  await expect(page.getByRole('row', { name: /SimNow · trial-a/ })).toContainText('休市等待')
  await page.goto('/workstation?view=tasks&section=exceptions')
  await expect(page.getByRole('button', { name: /盘中行情.*live_heartbeat_stale/ })).toBeVisible()
  const account = page.getByRole('button', { name: /SimNow · trial-a/ })
  const strategy = page.getByRole('button', { name: /火天大有策略运行/ })
  await expect(account).toHaveCount(0)
  await expect(strategy).toHaveCount(0)
  waiting = false
  await page.reload()
  await expect(account).toContainText('读回已过期')
  await expect(strategy).toContainText('状态过期')
})

test('历史准备按合约展示待补窗口、核验进度及维护凭证', async ({ page }) => {
  await mockSources(page)
  const frequencies = ['1m', '5m', '15m', '30m', '60m', '1d', '1w']
  const ready = Object.fromEntries(frequencies.map(f => [f, {status: 'READY', validated_at: '2026-12-17T14:35:30Z'}]))
  const common = { trading_day: '2026-12-18', through: '2026-12-17' }
  await page.route('**/api/runtime/contract-preparation', route => route.fulfill({json: {
    readonly: true, as_of: '2026-12-17T14:35:30Z', operational_count: 2, waiting: [],
    current: {trading_day: '2026-12-18', confirmed: 2, changed: 1, ready: 1, blocked: 1, pending: 0},
    rows: [
      {...common, product: 'a', previous: 'A2703', contract: 'A2703', units: ready},
      {...common, product: 'zn', previous: 'ZN2701', contract: 'ZN2702', units: {
        ...ready, '1m': {status: 'READBACK_REQUIRED', missing_bars: 42765, missing_months: ['2026-08'], stage: 'APPLY'},
      }},
    ],
  }}))
  await page.goto('/system#maintenance')
  const panel = page.locator('section.prep')
  await expect(panel).toContainText('ZN2701')
  await expect(panel).not.toContainText('A2703')
  await panel.getByRole('button', {name:'查看 ZN2702 准备详情'}).click()
  await expect(panel).toContainText('2026-08')
  await expect(panel).toContainText('6 / 7')
  await expect(panel.getByRole('link', {name:'查询维护回执'})).toHaveAttribute('href', /contract=ZN2702/)
  await panel.getByRole('button', {name:/查看全部/}).click()
  await expect(panel).toContainText('A2703')
})

test('主力准备区分日线源价异常、周线依赖与普通待核验', async ({ page }) => {
  await mockSources(page)
  const minutes = Object.fromEntries(['1m', '5m', '15m', '30m', '60m'].map(f => [f, { status: 'READY' }]))
  const row = (product, contract, reason) => ({
    product, contract, previous: contract, trading_day: '2026-12-21', through: '2026-12-18',
    units: { ...minutes, '1d': { status: 'READBACK_REQUIRED', reason, missing_bars: 0 },
      '1w': { status: 'WAITING_DEPENDENCY', reason: 'PRIOR_ATTEMPT_UNRESOLVED',
        inspection_error: 'DATASET_OR_PARTITION_MISSING' } },
  })
  await page.route('**/api/runtime/contract-preparation', route => route.fulfill({ json: {
    readonly: true, as_of: '2026-12-19T12:48:00Z', operational_count: 2, waiting: [],
    current: { trading_day: '2026-12-21', confirmed: 2, changed: 0, ready: 0, blocked: 2, pending: 0 },
    rows: [row('eg', 'EG2702', 'PRICE_UNAVAILABLE'), row('cu', 'CU2702', 'READBACK_FAILED')],
  } }))
  await page.goto('/system#maintenance')
  const panel = page.locator('section.prep')
  const eg = panel.getByRole('row').filter({ hasText: 'EG2702' })
  await expect(eg).toContainText('源价异常')
  await expect(eg).toContainText('等日线核验')
  await expect(eg).toContainText('待处理')
  const cu = panel.getByRole('row').filter({ hasText: 'CU2702' })
  await expect(cu).toContainText('待核验')
  await expect(cu).toContainText('等依赖')
  await eg.getByRole('button').click()
  await expect(panel).toContainText('5 / 7')
  await expect(panel).toContainText('待源端更正后重新核验')
  await expect(panel).toContainText('暂不能生成完整周线')
  await expect(panel).toContainText('PRICE_UNAVAILABLE')
  await expect(panel).toContainText('DATASET_OR_PARTITION_MISSING')
})

test('weekly audit distinguishes a retained result from a missed run and keeps failures visible', async ({ page }) => {
  const predecessor = { status: 'passed', completed: 43, total: 43, through: '2026-12-18',
    finding_count: 0, finished_at: '2026-12-19T10:02:16+08:00' }
  let audit = { status: 'not_run', error_type: 'WEEKLY_AUDIT_PREDECESSOR_ATTEMPT', predecessor }
  await mockSources(page, route => route.fulfill({ json: {
    status: 'ok', generated_at: '2026-12-19T11:00:00Z', components: {
      db: { status: 'ok' }, redis: { status: 'ok' }, live_market: { status: 'ok' },
      after_market: { status: 'ok' }, weekly_audit: audit,
    },
  } }))
  const url = '/workstation?view=tasks&section=exceptions'
  const issue = page.getByRole('button', { name: /历史质量审计/ })
  await page.goto(url)
  await expect(page.getByText(/健康快照.*2026-12-19/)).toBeVisible()
  await expect(issue).toHaveCount(0)
  await page.goto('/system#logs')
  const card = page.locator('#logs section').filter({ has: page.getByRole('heading', { name: '历史质量审计' }) })
  await expect(card).toContainText('本周结果（旧版本）通过')
  await expect(card).toContainText('43 / 43')
  await expect(card).toContainText('2026-12-18')
  audit = { ...audit, predecessor: { ...predecessor, status: 'failed', finding_count: null } }
  await page.goto(url)
  await expect(issue).toContainText('本周旧版本 · 失败')
  audit = { status: 'missed' }
  await page.reload()
  await expect(issue).toContainText('错过执行')
})

test('retired pilot cannot trigger live alerts or mask a Paper issue', async ({ page }) => {
  const account = {
    alias: 'trial-a', status: 'MANUAL_REQUIRED', status_at: '2026-12-18T08:09:22Z',
    observed_at: '2026-12-17T14:10:57Z',
    pilot: { status: 'MANUAL_REQUIRED', contract: 'JM2705', current: false, strategies: ['htdy_60m'] },
    last_readback_failure: {
      reason: 'SIMNOW_SHARED_DELAYED_AFTER_ACTIVATION', generation: 11,
      failed_at: '2026-12-17T14:10:58.514687Z', unresolved_order: false,
    },
  }
  const bound = structuredClone(account)
  await mockSources(page, route => route.fulfill({ json: {
    status: 'ok', generated_at: '2026-12-19T12:00:00Z', components: {
      db: { status: 'ok' }, redis: { status: 'ok' }, live_market: { status: 'closed' }, after_market: { status: 'ok' },
    },
  } }))
  await page.route('**/api/v1/strategies/runtime', route => route.fulfill({ json: {
    domains: { htdy: { status: 'UNVERIFIED', accounts: [bound] } },
  } }))
  await page.route('**/api/v1/simulations**', route => route.fulfill({ json: {
    source: 'SIMNOW_CTP', status: 'AVAILABLE', selected: account.alias, accounts: [account], readback: null,
  } }))
  await page.goto('/workstation?view=tasks&section=exceptions')
  await expect(page.getByRole('button', { name: /火天大有策略运行/ })).toBeVisible()
  await expect(page.getByRole('button', { name: /SimNow · trial-a/ })).toHaveCount(0)
  await expect(page.getByText(/行情迟到，已暂停报单/)).toHaveCount(0)
})
