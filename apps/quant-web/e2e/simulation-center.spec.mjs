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
  await expect(page.getByRole('region', { name: '账户来源与快照' })).toContainText('SimNow 柜台 · VeighNa CTP')
  await expect(page.getByRole('navigation', { name: '模拟来源' }).getByRole('link', { name: '本地 Paper' })).toBeVisible()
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

test('old Paper links open historical research without loading a simulation account', async ({ page }) => {
  const accountRequests = []
  const writes = []
  page.on('request', request => {
    if (['POST', 'PATCH', 'PUT', 'DELETE'].includes(request.method())) writes.push(request.url())
    const path = new URL(request.url()).pathname
    if (path === '/api/v1/simulations' || path === '/api/v1/subing-portfolio/status') accountRequests.push(path)
  })
  await page.route('**/api/v1/subing-portfolio/history**', route => route.fulfill({ json: {
    status: 'NOT_REGISTERED', run_id: null, products: [], account: {}, auto_order: false,
  } }))
  await page.goto('/simulations?source=paper&view=performance')
  await expect(page).toHaveURL(/\/research\/subing-decision\?mode=history$/)
  await expect(page.getByRole('button', { name: '历史回放' })).toHaveAttribute('aria-pressed', 'true')
  expect(accountRequests).toEqual([])
  expect(writes).toEqual([])
})

test('Paper commit evidence remains readable by exact run and sequence', async ({ page }) => {
  await page.route('**/api/v1/subing-portfolio/status', route => route.fulfill({ json: {
    status: 'RUNNING', run_id: 'new-paper-run', products: [], account: {}, auto_order: false,
    predecessor: { run_id: 'paper-run', sequence: 12, equity: '900.123', net: '35.50', observed_at: now },
  } }))
  await page.route('**/api/v1/subing-portfolio/runs/paper-run/commits/12', route => route.fulfill({ json: {
    source: 'SUBING_PORTFOLIO_JOURNAL', run_id: 'paper-run', sequence: 12, trading_day: '2026-11-27',
    observed_at: now, event_id: 'commit-12', event_hash: 'fixture-hash',
    account: { equity: '900.123', margin: '110.55', valuation_unproven: ['JM2701'] },
  } }))
  await page.goto('/research/subing-decision')
  const sealed = page.getByRole('link', { name: '查看封存账本证据' })
  await expect(sealed).toHaveAttribute('href', '/simulations/evidence?source=paper&run=paper-run&seq=12')
  await sealed.click()
  await expect(page.getByRole('heading', { name: '苏冰共享 Paper 组合' })).toBeVisible()
  await expect(page.getByText(/Run paper-run · 账本序号 12/)).toBeVisible()
  await expect(page.getByText(/组合权益 待核验.*估值待核验 JM2701/)).toBeVisible()
  await expect(page.getByRole('link', { name: '返回苏冰历史回放' })).toHaveAttribute('href', '/research/subing-decision?mode=history')
})

test('shared account keeps the opening owner when portfolio risk closes a position', async ({ page }) => {
  const pilot = { strategies: ['htdy_60m', 'subing_portfolio_16'], status: 'RUNNING', current: true,
    contract: 'JM2701', observed_at: now, risk_policy_version: 'policy-test', day_locked: true }
  const order = { id: '2026-11-30:DCE:1:1:2', contract: 'JM2701', exchange: 'DCE', status: '0',
    direction: 'LONG', offset: 'CLOSE', price: '101', filled: 1, quantity: 1 }
  const fill = { ...order, id: '2026-11-30:DCE:2', order_id: order.id, occurred_at: now, fee: null }
  const attribution = { strategy: 'htdy_60m', strategy_version: 'htdy-test', risk_policy_version: 'policy-test',
    signal_id: 'confirmed-hour', decision_id: 'risk-exit', signal_known_at: now,
    trigger: 'RISK', reasons: ['DAY_LOSS'], opening_order: '2026-11-30:DCE:1:1:1' }
  const sample = { observed_at: now, trading_day: '2026-11-30', generation: 3, orders: [order],
    positions: [], account: { equity: '100', available: '100', margin: '0', currency: 'CNY' }, fills: [fill] }
  await page.route('**/api/v1/simulations**', route => route.fulfill({ json:
    route.request().url().includes('/sample?') ? { source: 'SIMNOW_CTP', alias: 'shared', sample } : {
      source: 'SIMNOW_CTP', status: 'AVAILABLE', selected: 'shared',
      accounts: [{ alias: 'shared', deployment: null, status: 'OBSERVING', status_at: now, pilot }],
      readback: sample, equity: [], fills: [{ ...fill, attribution }], next_fill: null,
    } }))
  await page.goto('/simulations?view=deployments')
  await expect(page.getByText(/共享账户 shared.*模拟执行中/)).toBeVisible()
  await expect(page.getByRole('link', { name: '苏冰', exact: true })).toBeVisible()
  await page.getByRole('link', { name: '成交', exact: true }).click()
  await expect(page.getByText('火天大有 60m · 风控 · 账户日亏限制')).toBeVisible()
  await page.getByRole('button', { name: order.id }).click()
  await expect(page.getByRole('dialog')).toContainText('risk-exit')
  await expect(page.getByRole('dialog')).toContainText(attribution.opening_order)
  await page.keyboard.press('Escape')
  await expect(page.getByRole('link', { name: '逐笔复盘' })).toHaveAttribute('href', /fillScope=shared.*fillId=2026-11-30/)
  await page.getByRole('link', { name: '成交研究' }).click()
  await expect(page.getByLabel('来源范围')).toHaveValue('shared')
  await expect(page.getByLabel('物理合约', { exact: true })).toHaveValue('JM2701')
  await expect(page.getByLabel('交易日', { exact: true })).toHaveValue('2026-11-30')
})

test('shared pilot shows current retry and then its resolved history', async ({ page }) => {
  let recovered = false
  await page.route('**/api/v1/simulations**', route => {
    const status = recovered ? 'OBSERVING' : 'QUERY_RETRY'
    const pilot = { strategies: ['htdy_60m', 'subing_portfolio_16'], contract: 'JM2701',
      status: recovered ? 'RUNNING' : status, current: recovered, observed_at: now }
    const last_readback_failure = {
      reason: 'SUBING_SIMNOW_NATIVE_QUERY_TIMEOUT', failed_at: now, section: 'positions',
      native_code: 0, request_id: 42, elapsed_ms: 8010, retries: 1, reconnects: 0,
      generation: 3, missing_sections: ['positions', 'orders', 'fills'], recovered_at: recovered ? now : null,
      evaluations: { htdy_60m: { at: now, actions: ['buy'], reconciled: false } },
    }
    return route.fulfill({ json: { source: 'SIMNOW_CTP', status: 'AVAILABLE', selected: 'shared',
      accounts: [{ alias: 'shared', status, status_at: now, observed_at: now, pilot, last_readback_failure }],
      readback: null, equity: [], fills: [], next_fill: null } })
  })
  await page.goto('/simulations')
  await expect(page.getByText(/当前故障.*柜台查询超时.*持仓.*请求 42.*8010 毫秒/)).toBeVisible()
  await expect(page.getByLabel('共享仿真进度')).toContainText('仅行情观察')
  recovered = true
  await page.getByRole('button', { name: '刷新', exact: true }).click()
  await expect(page.getByText(/历史故障.*已恢复/)).toBeVisible()
  await expect(page.getByText(/当前故障/)).toHaveCount(0)
})

test('HTDY Paper separates account, minute valuation, fills and settlement from the cabinet', async ({ page }) => {
  const reads = []
  await page.route('**/api/v1/simulations**', route => {
    const url = new URL(route.request().url())
    reads.push(url.pathname)
    expect(route.request().method()).toBe('GET')
    if (url.pathname === '/api/v1/simulations') {
      expect(url.searchParams.has('account')).toBe(false)
      return route.fulfill({ json: { source: 'SIMNOW_CTP', status: 'NOT_CONFIGURED',
        accounts: [], selected: null, fills: [], equity: [], readback: null } })
    }
    const account = url.pathname.split('/').at(-1)
    const earlier = url.searchParams.has('before')
    const contract = account === 'A' ? 'OI2705' : 'ZN2701'
    const metrics = { equity: '199537', net: '-463', return_pct: '-0.2315', floating: '-855', margin: '19511.8' }
    return route.fulfill({ json: {
      source: 'HTDY_LOCAL_PAPER', account, run_id: 'fixture-run', activated: now, observed_at: now,
      trading_day: '2026-11-30', partial_day: false, execution_transition_day: true, last_command_at: now, capital: '200000',
      valuation: account === 'A' ? 'MISSING' : 'MINUTE', metrics: account === 'A' ? null : metrics,
      fees: '33', commission: '8', execution_cost: '25', execution_policy: 'htdy_independent_cost_v2',
      fill_count: 2, closed: 1, next_before: earlier ? null : 4,
      frequencies: { zn: account === 'A' ? '60m' : '5m' },
      positions: [{ contract, entered: '2026-11-30', signed_quantity: -1, basis: '23595',
        mark: account === 'A' ? null : '23730', mark_at: account === 'A' ? null : now, floating: account === 'A' ? null : '-675' }],
      fills: [{ sequence: earlier ? 2 : 4, trading_day: '2026-11-30', contract, signed_quantity: earlier ? 1 : -1,
        effect: earlier ? 'open' : 'close_today', price: '23245', fee: earlier ? '4' : '29', commission: '4',
        execution_policy: earlier ? 'htdy_range_v1' : 'htdy_independent_cost_v2', execution_cost: earlier ? '0' : '25',
        fill_at: now, known_at: now }],
      settlements: account === 'B_SECTOR' ? [{ day: '2026-11-27', equity: '200050', net: '50', return_pct: '0.025', qualified: false }] : [],
    } })
  })
  await page.goto('/simulations?source=htdy-paper&account=A&view=positions')
  await expect(page.getByRole('status').filter({ hasText: '暂不计算当前权益与收益' })).toBeVisible()
  await expect(page.getByText(/撮合切换日，不计入配对样本/)).toBeVisible()
  const positions = page.getByRole('region', { name: 'Paper 持仓' })
  await expect(positions).toContainText('OI2705')
  const accounts = page.getByRole('navigation', { name: '本地 Paper 账户' })
  await accounts.getByText('B', { exact: true }).click()
  await expect(positions).toContainText('ZN2701')
  await expect(positions).not.toContainText('OI2705')
  await expect(page.getByText('-0.2315%')).toBeVisible()
  await page.getByRole('link', { name: '成交', exact: true }).click()
  await expect(page.getByText('卖出 · 平今')).toBeVisible()
  const paperFills = page.getByRole('region', { name: 'Paper 成交' })
  await expect(paperFills).toContainText('¥ 25.00')
  await expect(paperFills).toContainText('¥ 4.00')
  await page.getByRole('button', { name: '更早成交' }).click()
  await expect(paperFills).toContainText('已计入成交价')
  await expect(page.getByText('买入 · 开仓')).toBeVisible()
  await accounts.getByText('B_SECTOR').click()
  await expect(page.getByText('卖出 · 平今')).toBeVisible()
  await page.getByRole('link', { name: '绩效', exact: true }).click()
  await page.reload()
  await expect(page.getByText('未计入', { exact: true })).toBeVisible()
  await expect(page.getByText('¥ 50.00', { exact: true })).toBeVisible()
  await expect(page.getByText('¥ -463.00', { exact: true })).toBeVisible()
  expect(reads.every(path => path.startsWith('/api/v1/simulations/htdy-paper/'))).toBe(true)
  await page.getByRole('link', { name: 'SimNow', exact: true }).click()
  await expect(page.getByText('尚未配置 SimNow 账户读回。')).toBeVisible()
  await expect(accounts).toHaveCount(0)
  await page.getByRole('link', { name: '本地 Paper' }).click()
  await expect(page.getByText('尚无日结记录。')).toBeVisible()
  await expect(page.getByText('尚未配置 SimNow 账户读回。')).toHaveCount(0)
})

test('HTDY Paper refuses unknown and mismatched accounts without falling back to SimNow', async ({ page }) => {
  await page.route('**/api/v1/simulations/htdy-paper/B', route => route.fulfill({ json: {
    source: 'HTDY_LOCAL_PAPER', account: 'A', run_id: 'other',
  } }))
  await page.goto('/simulations?source=htdy-paper&account=BAD')
  await expect(page.getByRole('alert')).toContainText('未知')
  await page.getByRole('link', { name: 'B', exact: true }).click()
  await expect(page.getByRole('alert')).toContainText('B 账本无法读取或核验')
  await expect(page.getByText('当前空仓。')).toHaveCount(0)
  await expect(page.getByText('SimNow 柜台 · VeighNa CTP')).toHaveCount(0)
})

test('shared Paper shows the correct cap and rejects crossed books', async ({ page }) => {
  let mismatch = false
  await page.route('**/api/v1/simulations/htdy-paper/*', route => {
    const account = new URL(route.request().url()).pathname.split('/').at(-1)
    expect(route.request().method()).toBe('GET')
    return route.fulfill({ json: {
      source: 'SHARED_LOCAL_PAPER', account, run_id: 'paired', activated: now, observed_at: now,
      trading_day: '2026-12-21', partial_day: true, capital: '200000', valuation: 'LEDGER',
      metrics: { equity: '200000', net: '0', return_pct: '0', floating: '0', margin: '0' },
      fees: '0', pending: 0, frozen: '0', paired_days: 0, margin_rejections: account === 'CAP30' ? 3 : 0,
      margin_cap: account === 'CAP30' || mismatch ? '0.30' : null, fill_count: 0, closed: 0,
      fills: [], positions: [], settlements: [], frequencies: { zn: '60m', jm: '15m' },
    } })
  })
  await page.goto('/simulations?source=htdy-paper&account=CAP30')
  const panel = page.getByRole('region', { name: '共享资金验证' })
  await expect(panel).toContainText('开仓预估保证金上限 30%')
  await expect(panel).toContainText('限开拒绝 3 次')
  await page.getByRole('link', { name: '共享 · 不限开' }).click()
  await expect(panel).toContainText('仅检查可用资金和策略自身风控')
  await expect(panel).toContainText('限开拒绝 0 次')
  mismatch = true
  await page.getByRole('button', { name: '刷新', exact: true }).click()
  await expect(page.getByRole('alert')).toContainText('UNCAPPED 账本无法读取或核验')
  await expect(panel).toHaveCount(0)
})
