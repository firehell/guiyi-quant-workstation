import { test, expect } from '@playwright/test'

const pages = [
  ['我的看盘', '/market/chart'], ['运行总览', '/workstation'], ['策略中心', '/strategies'],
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
for (const [width, height] of [[1366, 768], [1920, 1080]]) {
  test(`desktop navigates all eight areas and preserves a physical chart at ${width}`, async ({ page }) => {
    await mockSources(page)
    const failures = []
    page.on('pageerror', error => failures.push(error.name))
    await page.setViewportSize({ width, height })
    await page.addInitScript(() => {
      localStorage.setItem('guiyi.workstation.chart.v1', JSON.stringify({
        view: 'free', symbol: 'jm', series_kind: 'contract', contract: 'JM2701', frequency: '15m',
      }))
    })
    await page.goto('/')
    await expect(page).toHaveURL(/\/market\/chart\?/)
    expect(new URL(page.url()).searchParams.get('contract')).toBe('JM2701')
    const nav = page.getByRole('navigation', { name: '工作站主导航' })
    for (const [title, path] of pages) {
      const link = nav.getByRole('link', { name: title, exact: true })
      await link.click()
      await expect.poll(() => new URL(page.url()).pathname).toBe(path)
      await expect(link).toHaveAttribute('aria-current', 'page')
      await expect(page.locator('.ws-content').locator('h1, [role=alert], .market-detail-page').first()).toBeVisible()
      expect(await page.locator('.ws-content').evaluate(el => el.scrollWidth <= el.clientWidth + 1)).toBe(true)
      expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
    }
    const system = page.getByRole('main')
    await expect(system.locator('#versions').getByText('fixture-api', { exact: true })).toBeVisible()
    await expect(system.getByText('fixture-strategy')).toBeVisible()
    await expect(system.getByText('读取失败', { exact: true })).toBeVisible()
    await system.getByLabel('Quant API 部署身份与诊断').click()
    await expect(system.getByText('fixture-sha')).toBeVisible()
    await expect(system.getByRole('row', { name: /Quant API.*业务待核验/ })).toBeVisible()
    await nav.getByRole('link', { name: '运行总览' }).click()
    const issue = page.getByRole('button', { name: /盘中行情.*live_heartbeat_stale/ })
    await issue.click()
    await page.getByRole('dialog').getByRole('link', { name: /查看原始诊断/ }).click()
    await expect(page).toHaveURL(/\/system#runtime$/)
    expect(failures).toEqual([])
  })
}

test('system status shows process, business health, deployment, and partial read failures', async ({ page }) => {
  let reads = 0
  const commit = 'a'.repeat(40)
  const runtime = {
    status: 'degraded',
    generated_at: '2026-11-27T08:06:00Z',
    components: {
      db: { status: 'ok' },
      redis: { status: 'ok' },
      live_market: { status: 'degraded', error_type: 'live_heartbeat_stale', last_heartbeat_at: '2026-11-27T07:59:00Z' },
      after_market: { status: 'ok', last_successful_trading_day: '2026-11-26',
        last_run: { status: 'passed', trading_day: '2026-11-26', finished_at: '2026-11-26T10:12:00Z' } },
    },
    runtime_identity: { status: 'matched', services: {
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
  await expect(services.getByRole('row', { name: /预警.*已停用/ })).toBeVisible()
  await expect(page.locator('#quality')).toContainText('2026-11-26')
  await expect(page.locator('#versions')).toContainText('fixture-api')
  for (const section of ['quality', 'versions']) {
    await page.evaluate(id => { window.location.hash = id }, section)
    await expect(page.locator('#' + section).getByRole('heading', { level: 2 })).toBeInViewport()
  }
  expect(reads).toBe(1)

  await page.getByRole('button', { name: '刷新读回' }).click()
  await expect(page.getByRole('alert').filter({ hasText: 'Runtime 快照不可用' })).toBeVisible()
  await expect(services).toHaveCount(0)
  await expect(page.locator('#versions')).toContainText('fixture-api')
  expect(reads).toBe(2)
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
  await expect(page.getByRole('button', { name: '交易案例', exact: true })).toHaveAttribute('aria-pressed', 'true')
  await expect(page.locator('#statistics-analysis-form input[required]').first()).toHaveValue('case-identity')
  await page.getByRole('button', { name: '因子实验', exact: true }).click()
  await expect(page).toHaveURL(/statistics\?mode=factor$/)
  await page.reload()
  await expect(page.getByRole('button', { name: '因子实验', exact: true })).toHaveAttribute('aria-pressed', 'true')
  await page.goBack()
  await expect(page.locator('#statistics-analysis-form input[required]').first()).toHaveValue('case-identity')
  expect(reads).not.toContain('/api/v1/statistics-research/backtests')
  await page.goto('/research/statistics?mode=backtest&run=run-identity')
  await expect(page.getByLabel('已发布 Run')).toHaveValue('run-identity')
  expect(writes).toEqual([])
})

test('operations keeps verified coverage and task links when other sources fail', async ({ page }) => {
  const bar = minute => `2026-11-27T14:${minute}:00+08:00`
  let backtestReads = 0
  await mockSources(page, route => route.fulfill({ json: {
    status: 'degraded', generated_at: bar(32),
    runtime_identity: { services: { api: { process_state: 'running' }, archive: { process_state: 'idle' } } },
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
  await page.route('**/api/v1/subing-portfolio/status', route => route.fulfill({ json: {
    run_id: 'older-run', status: 'STALE_OR_STOPPED', observed_at: bar(28), products: [], sequence: 42,
    account: { equity: '1234.00' }, auto_order: false,
  } }))
  await page.setViewportSize({ width: 1164, height: 960 })
  await page.goto('/workstation')
  await expect(page.getByLabel('运行读回摘要')).toContainText('1 / 2 在线')
  await expect(page.getByLabel('运行读回摘要')).toContainText('0 / 2 品种')
  await expect(page.locator('.op-strip .missing')).toHaveCount(3)
  await expect(page.getByText('应到 — · 实际 — · 首缺 —')).toBeVisible()
  const gap = page.getByRole('button', { name: /行情完成分钟缺口/ })
  await expect(gap).toHaveCount(1)
  await expect(gap).toContainText('影响 2 个品种')
  await expect(page.getByLabel('运行读回摘要').locator('.op-metric').last()).toContainText('4 项')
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
  await expect(page.getByRole('heading', { name: '行情与策略推进' })).toBeVisible()
  await page.goto('/workstation?view=account&section=actions')
  await expect(page.getByRole('link', { name: '待处理动作', exact: true })).toHaveAttribute('aria-current', 'page')
  await expect(page.getByRole('row', { name: /苏冰共享 Paper/ })).toContainText('最近可读权益')
  await expect(page.getByRole('row', { name: /SimNow/ })).toContainText('账户读取失败')
  await page.setViewportSize({ width: 390, height: 844 })
  expect(await page.locator('.ws-content').evaluate(el => el.scrollWidth <= el.clientWidth + 1)).toBe(true)
})
