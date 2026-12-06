import { expect, test } from '@playwright/test'

const now = '2026-11-27T21:03:00+08:00'

test('simulation center reports absent cabinet configuration', async ({ page }) => {
  await page.route('**/api/v1/simulations?*', route => route.fulfill({ json: {
    version: '0.1.0', source: 'SIMNOW_CTP', status: 'NOT_CONFIGURED', selected: null,
    accounts: [], readback: null, equity: [], fills: [], next_fill: null,
  } }))
  await page.goto('/simulations')
  await expect(page.getByRole('heading', { name: '模拟交易中心' })).toBeVisible()
  await expect(page.getByText('尚未配置 SimNow 账户读回。')).toBeVisible()
  await expect(page.getByRole('navigation', { name: '模拟交易中心导航' }).getByRole('link')).toHaveCount(9)
})

test('account selection only renders that account and native read status', async ({ page }) => {
  let accountStatus = 'OBSERVING'
  await page.route('**/api/v1/simulations**', route => {
    const alias = new URL(route.request().url()).searchParams.get('account') ?? 'trial-a'
    const accounts = [
      { alias: 'trial-a', deployment: { strategy_id: 'htdy_60m', formula_version: 'test-v1',
        profile_id: 'fixed-one-lot', risk_policy_version: 'risk-v1', instruments: ['SHFE:RB2701'] },
        status: accountStatus, status_at: now },
      { alias: 'trial-b', deployment: null, status: 'DISCONNECTED', status_at: now },
    ]
    return route.fulfill({ json: {
      version: '0.1.0', source: 'SIMNOW_CTP', status: 'AVAILABLE', selected: alias, accounts,
      readback: alias === 'trial-a' ? { observed_at: now, trading_day: '2026-11-30',
        account: { equity: '100.01', available: '84', margin: '16.01', currency: 'CNY' },
        positions: [], orders: [] } : null,
      equity: alias === 'trial-a' ? [{ observed_at: now, equity: '100.01' }] : [],
      fills: [], next_fill: null,
    } })
  })
  await page.goto('/simulations')
  await expect(page.getByText('¥ 100.01', { exact: true })).toBeVisible()
  const source = page.getByRole('region', { name: '账户来源与快照' })
  await expect(source).toContainText('SimNow 柜台 · VeighNa CTP')
  await expect(source.locator('time')).toHaveAttribute('datetime', now)
  await expect(source.getByRole('status')).toHaveText('已取得完整柜台读回')
  await page.getByRole('link', { name: '持仓', exact: true }).click()
  await expect(page.getByText(/最近完整读回为空仓。.*快照 2026-11-27 21:03:00/)).toBeVisible()
  await expect(source.locator('time')).toHaveAttribute('datetime', now)
  await page.getByRole('link', { name: '委托', exact: true }).click()
  await expect(page.getByText(/该交易日截至读回无柜台委托。.*快照 2026-11-27 21:03:00/)).toBeVisible()
  accountStatus = 'STALE'
  await source.getByRole('button', { name: '刷新' }).click()
  await expect(source.getByRole('status')).toHaveText('读回已过期，显示最后完整读回')
  await expect(source.locator('time')).toHaveAttribute('datetime', now)
  await page.getByRole('link', { name: '策略运行' }).click()
  await expect(page.getByText('火天大有 60m', { exact: true })).toBeVisible()
  await page.getByRole('combobox', { name: '账户' }).selectOption('trial-b')
  await expect(page.getByText('连接中断', { exact: true })).toBeVisible()
  await expect(page.getByText('尚无完整柜台读回')).toBeVisible()
  await expect(source.locator('time')).toHaveCount(0)
  await expect(page.getByText('火天大有 60m', { exact: true })).toHaveCount(0)
  await page.getByRole('link', { name: '绩效', exact: true }).click()
  await expect(page.getByText('暂无权益采样。')).toBeVisible()
})

test('registered account is selectable before its first native readback', async ({ page }) => {
  await page.route('**/api/v1/simulations**', route => route.fulfill({ json: {
    version: '0.1.1', source: 'SIMNOW_CTP', status: 'AVAILABLE', selected: 'registered-only',
    accounts: [{ alias: 'registered-only', deployment: null, status: 'REGISTERED', status_at: now }],
    readback: null, equity: [], fills: [], next_fill: null,
  } }))
  await page.goto('/simulations')
  await expect(page.getByRole('combobox', { name: '账户' })).toHaveValue('registered-only')
  await expect(page.getByText('已登记', { exact: true })).toBeVisible()
  await expect(page.getByText('尚无完整柜台读回')).toBeVisible()
  await expect(page.getByRole('region', { name: '账户摘要' }).locator('dd')).toHaveText(['—', '—', '—', '—', '—'])
  await page.getByRole('link', { name: '持仓', exact: true }).click()
  await expect(page.getByText('最近完整读回为空仓。')).toHaveCount(0)
})


test('cabinet and archive order details use exact account evidence', async ({ page }) => {
  const order = { id: 'order-1', exchange: 'SHFE', contract: 'RB2701', direction: 'LONG',
    offset: 'OPEN', quantity: 2, filled: 1, price: '101', status: '1' }
  const archivedOrder = { ...order, id: 'order-earlier', filled: 1 }
  const fill = { ...order, id: '2026-11-30:SHFE:match-1', order_id: order.id,
    quantity: 1, occurred_at: now, fee: null }
  const older = { ...fill, id: '2026-11-27:SHFE:older', order_id: archivedOrder.id }
  const readback = { observed_at: now, trading_day: '2026-11-30', generation: 3,
    account: { equity: '100.01', available: '84', margin: '16.01', currency: 'CNY' },
    positions: [], orders: [order] }
  await page.route('**/api/v1/simulations**', route => {
    const url = new URL(route.request().url())
    if (url.pathname.endsWith('/samples/trial-a')) {
      expect(url.searchParams.get('observed_at')).toBe(now)
      return route.fulfill({ json: { source: 'SIMNOW_CTP', alias: 'trial-a',
        sample: { ...readback, fills: [fill, { ...older, id: 'unrelated' }] } } })
    }
    if (url.pathname.endsWith('/fills/trial-a/sample')) {
      expect(url.searchParams.get('fill')).toBe(older.id)
      return route.fulfill({ json: { source: 'SIMNOW_CTP', alias: 'trial-a',
        sample: { ...readback, observed_at: '2026-11-27T14:45:00+08:00',
          orders: [archivedOrder], fills: [older] } } })
    }
    return route.fulfill({ json: { version: '0.1.3', source: 'SIMNOW_CTP', status: 'AVAILABLE', selected: 'trial-a',
      accounts: [{ alias: 'trial-a', deployment: null, status: 'OBSERVING', status_at: now }],
      readback, equity: [], daily_equity: [], fills: [fill, older], next_fill: null } })
  })
  await page.goto('/simulations?view=orders')
  await page.getByRole('button', { name: order.id }).click()
  const detail = page.getByRole('dialog', { name: '委托详情' })
  await expect(detail.getByText(fill.id)).toBeVisible()
  await expect(detail.getByText('unrelated')).toHaveCount(0)
  await page.keyboard.press('Escape')
  await expect(detail).not.toBeVisible()
  await page.getByRole('link', { name: '成交', exact: true }).click()
  await page.getByRole('button', { name: archivedOrder.id }).click()
  await expect(detail.getByText(older.id)).toHaveCount(2)
  await expect(detail.getByRole('link', { name: '查看该次完整采样' })).toHaveAttribute('href', /account=trial-a.*at=2026-11-27/)
})

test('Paper valuation gaps and future live confirmation stay read-only', async ({ page }) => {
  let modelReads = 0
  const writes = []
  page.on('request', request => { if (['POST', 'PATCH', 'PUT', 'DELETE'].includes(request.method())) writes.push(request.url()) })
  await page.route('**/api/v1/subing-portfolio/status?*', route => {
    const window = new URL(route.request().url()).searchParams.get('simulation_days')
    expect(window).toBe(modelReads++ === 0 ? '20' : '5')
    return route.fulfill({ json: {
      run_id: 'paper-run', status: 'STALE_OR_STOPPED', auto_order: false, products: [], sequence: 12,
      trading_day: '2026-11-30', observed_at: now, account: { equity: '900.123', margin: '110.55', valuation_unproven: ['JM2701'] },
      simulation: { positions: [], intents: [], fills: [], risk_records: [], floating: null, realized: null,
        daily_equity: [{ trading_day: '2026-11-30', equity: null }] },
    } })
  })
  await page.goto('/simulations?source=paper')
  const source = page.getByRole('region', { name: '账户来源与快照' })
  await expect(source).toContainText('苏冰共享 Paper · 本地独立账本')
  await expect(source).toContainText('paper-run')
  await expect(source.locator('time')).toHaveAttribute('datetime', now)
  await expect(source.getByRole('status')).toHaveText('心跳过期或已停止，显示最后提交的账本')
  await expect(source).toContainText('未提供已核验估值')
  await expect(page.getByText('缺少独立估值凭证的交易日留空。')).toBeVisible()
  await expect(page.getByText('¥ 900.123')).toHaveCount(0)
  await expect(page.getByText('¥ 110.55')).toHaveCount(0)
  await page.getByRole('link', { name: '近 5 个交易日' }).click()
  await expect.poll(() => modelReads).toBe(2)
  await page.getByRole('link', { name: '持仓', exact: true }).click()
  await expect(page.getByText(/该账本快照为空仓。.*快照 2026-11-27 21:03:00/)).toBeVisible()
  await page.getByRole('link', { name: '委托', exact: true }).click()
  await expect(page.getByText(/该账本快照无待执行模型意图。.*快照 2026-11-27 21:03:00/)).toBeVisible()
  await page.getByRole('link', { name: '实盘 · 规划' }).click()
  await page.getByRole('button', { name: '查看确认单样式' }).click()
  const dialog = page.getByRole('dialog', { name: '人工确认单 · 样式预览' })
  await expect(dialog).toBeVisible()
  const dialogBox = await dialog.boundingBox()
  const viewport = page.viewportSize()
  expect(Math.abs(dialogBox.x + dialogBox.width / 2 - viewport.width / 2)).toBeLessThan(2)
  expect(Math.abs(dialogBox.y + dialogBox.height / 2 - viewport.height / 2)).toBeLessThan(2)
  await expect(dialog.getByRole('button')).toHaveCount(1)
  await page.keyboard.press('Escape')
  await expect(dialog).not.toBeVisible()
  expect(writes).toEqual([])
})

test('Paper exposes a proven position valuation separately from the ledger commit', async ({ page }) => {
  const valued = '2026-11-27T21:00:00+08:00'
  await page.route('**/api/v1/subing-portfolio/status?*', route => route.fulfill({ json: {
    run_id: 'paper-run', status: 'RUNNING', auto_order: false, products: [], sequence: 12,
    trading_day: '2026-11-30', observed_at: now, account: { equity: '900.123', margin: '110.55', valuation_unproven: ['JM2701'] },
    simulation: { positions: [
      { contract: 'JM2701', direction: 'LONG', quantity: 1, mark: null, valuation_at: now },
      { contract: 'RB2701', direction: 'LONG', quantity: 1, mark: '4140', valuation_at: valued },
    ], intents: [], fills: [], risk_records: [], floating: null, realized: null, daily_equity: [] },
  } }))
  await page.goto('/simulations?source=paper&view=performance')
  const source = page.getByRole('region', { name: '账户来源与快照' })
  await expect(source.locator(`time[datetime="${now}"]`)).toBeVisible()
  await expect(source.locator(`time[datetime="${valued}"]`)).toBeVisible()
  await expect(source.getByText(/21:00:00.*RB2701/)).toBeVisible()
  await expect(source.getByRole('status')).toHaveText('已提交模型账本快照')
})
