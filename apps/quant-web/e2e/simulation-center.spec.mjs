import { expect, test } from '@playwright/test'

const now = '2026-11-27T21:03:00+08:00'

test('simulation center reports absent cabinet configuration', async ({ page }) => {
  await page.route('**/api/v1/simulations?*', route => route.fulfill({ json: {
    version: '0.1.0', source: 'SIMNOW_CTP', status: 'NOT_CONFIGURED', selected: null,
    accounts: [], readback: null, equity: [], fills: [], next_fill: null,
  } }))
  await page.goto('/simulations')
  await expect(page.getByRole('heading', { name: 'SimNow 历史对账' })).toBeVisible()
  await expect(page.getByText('尚未配置 SimNow 账户读回。')).toBeVisible()
  await expect(page.getByRole('navigation', { name: '模拟交易中心导航' }).getByRole('link')).toHaveCount(9)
  await expect(page.getByRole('region', { name: '账户来源与快照' })).toContainText('SimNow 柜台 · VeighNa CTP')
  await expect(page.getByRole('navigation', { name: '模拟来源' }).getByRole('link')).toHaveText(['全部账户', '苏冰', '火天大有'])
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
  page.on('request', request => {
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
})

test('daily navigation keeps Paper sources separate and reviews the exact overnight fill without writing', async ({ page }) => {
  const reads = [], writes = []
  const day = '2026-11-30'
  const fill = { trading_day: day, contract: 'JM2701', fill_at: now, fill_id: 'jm:fill-1', price: '1100', fee: '1', action: 'OPEN' }
  const portfolio = { run_id: 'paper-run', auto_order: false, trading_day: '2026-12-01', worker_at: now, account: {},
    products: [{ product: 'jm', enabled: true, accounts: [{ contract: 'JM2701', open_layers: [], summary: { open_quantity: 0 }, fills: [
      fill, { ...fill, fill_id: 'other-contract', contract: 'JM2705' },
      { ...fill, fill_id: 'invalid-date', trading_day: '2026-11-31' }, { ...fill, fill_id: null },
    ] }] }] }
  let wrongScope = false
  await page.route('**/api/**', route => {
    const request = route.request()
    const { pathname, searchParams } = new URL(request.url())
    if (!pathname.startsWith('/api/')) return route.continue()
    if (request.method() !== 'GET') { writes.push(request.method()); return route.abort() }
    reads.push(pathname)
    if (pathname.endsWith('/subing-portfolio/status')) return route.fulfill({ json: { ...portfolio, status: 'RUNNING' } })
    if (pathname.endsWith('/subing-portfolio/history')) return route.fulfill({ json: { ...portfolio, status: 'HISTORICAL_RESULT' } })
    if (pathname.endsWith('/trade-journal/fills')) {
      expect(Object.fromEntries(searchParams)).toEqual({ day, source: 'SUBING_PAPER', scope: portfolio.run_id, native_id: fill.fill_id })
      return route.fulfill({ json: { status: 'AVAILABLE', scope: wrongScope ? 'another-run' : portfolio.run_id,
        scopes: [portfolio.run_id], items: [fill.fill_id, 'unrelated'].map(native_id => ({
          native_id, occurred_at: now, trading_day: day, contract: fill.contract, direction: 'LONG', action: 'OPEN', quantity: 1, price: fill.price, case_id: null,
        })) } })
    }
    if (pathname.endsWith('/trade-journal')) return route.fulfill({ json: { plans: [], cases: [], summary: null, next_offset: null } })
    if (pathname.endsWith('/library')) return route.fulfill({ json: { entries: [], tags: [] } })
    return route.fulfill({ status: 503, json: {} })
  })
  await page.goto('/simulations?source=htdy-paper&account=FOUR644')
  const sources = page.getByRole('navigation', { name: '模拟来源' })
  const main = page.getByRole('navigation', { name: '工作站主导航' })
  await expect(sources.locator('[aria-current=page]')).toHaveText(['火天大有'])
  await sources.getByRole('link', { name: '苏冰' }).click()
  await expect(page).toHaveURL(/\/research\/subing-decision$/)
  await expect(sources.locator('[aria-current=page]')).toHaveText(['苏冰'])
  await expect(main.locator('[aria-current=page]')).toHaveText(['交易'])
  await expect(page.getByRole('region', { name: '苏冰最近成交' }).getByRole('link', { name: '逐笔复盘' })).toHaveCount(1)
  await page.getByText('按品种查看决策、行情与交易记录').click()
  await page.getByRole('button', { name: '模型成交' }).click()
  const review = page.locator('.records').getByRole('link', { name: '逐笔复盘' })
  await expect(review).toHaveCount(1)
  await page.getByRole('button', { name: '历史回放' }).click()
  await expect(main.locator('[aria-current=page]')).toHaveText(['研究'])
  await expect(page.getByText(/历史结果身份/)).toBeVisible()
  await expect(page.getByRole('link', { name: '逐笔复盘' })).toHaveCount(0)
  await page.getByRole('button', { name: '持续模型' }).click()
  await page.getByText('按品种查看决策、行情与交易记录').click()
  await review.click()
  const create = page.getByRole('button', { name: '建案例并归案' })
  await expect(create).toHaveCount(1)
  await expect(page.getByText(/指定成交 jm:fill-1/)).toBeVisible()
  await expect(main.locator('[aria-current=page]')).toHaveText(['复盘'])
  wrongScope = true
  await page.reload()
  await expect(page.getByText('成交来源与指定账户不一致，无法核对。')).toBeVisible()
  await expect(create).toHaveCount(0)
  const malformed = new URL(page.url())
  malformed.searchParams.append('fillId', 'unexpected')
  const count = () => reads.filter(path => path.endsWith('/trade-journal/fills')).length
  const previous = count()
  await page.goto(malformed.href)
  await expect(page.getByText('指定成交缺少有效的来源、账户、交易日或成交编号。')).toBeVisible()
  await expect(create).toHaveCount(0)
  expect(count()).toBe(previous)
  expect(reads).not.toContain('/api/v1/simulations')
  expect(reads).not.toContain('/api/v1/simulations/option-paper')
  expect(writes).toEqual([])
})

test('Paper commit evidence remains readable by exact run and sequence', async ({ page }) => {
  await page.route('**/api/v1/subing-portfolio/runs/paper-run/commits/12', route => route.fulfill({ json: {
    source: 'SUBING_PORTFOLIO_JOURNAL', run_id: 'paper-run', sequence: 12, trading_day: '2026-11-27',
    observed_at: now, event_id: 'commit-12', event_hash: 'fixture-hash',
    account: { equity: '900.123', margin: '110.55', valuation_unproven: ['JM2701'] },
  } }))
  await page.goto('/simulations/evidence?source=paper&run=paper-run&seq=12')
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
  await expect(page.getByText('苏冰（原 16 品种，已归档）', { exact: true })).toBeVisible()
  await expect(page.locator('a[href*="/strategies/subing"]')).toHaveCount(0)
  await expect(page.getByRole('link', { name: '火天大有 60m', exact: true })).toHaveAttribute('href', /strategies\/htdy_60m/)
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
  await expect(page.getByLabel('共享仿真历史')).toContainText('仅行情观察')
  recovered = true
  await page.getByRole('button', { name: '刷新', exact: true }).click()
  await expect(page.getByText(/历史故障.*已恢复/)).toBeVisible()
  await expect(page.getByText(/当前故障/)).toHaveCount(0)
})

test('HTDY Paper separates account, minute valuation, fills and settlement from the cabinet', async ({ page }) => {
  await page.clock.setFixedTime(new Date(now))
  const reads = []
  let missing = true, settled = true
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
    if (account === 'comparison') return route.fulfill({ json: { account: 'FOUR644', run_id: 'fixture-run',
      capital: '200000', days: [], progress: { days: 0, paired: 0, different: 0, excluded: 0, reports: [] } } })
    expect(account).toBe('FOUR644')
    const earlier = url.searchParams.has('before')
    const contract = missing ? 'OI2705' : 'EB2701'
    const metrics = { equity: '199537', net: '-463', return_pct: '-0.2315', floating: '-855', margin: '19511.8' }
    return route.fulfill({ json: {
      source: 'HTDY_LOCAL_PAPER', account, run_id: 'fixture-run', activated: now, observed_at: now,
      runtime: account === 'FOUR644' ? { status: 'RUNNING_WAITING_DAY_SESSION', heartbeat_at: now, ready: 0 } : undefined,
      trading_day: '2026-11-30', partial_day: false, execution_transition_day: true, last_command_at: now, capital: '200000',
      valuation: missing ? 'MISSING' : 'MINUTE', metrics: missing ? null : metrics,
      fees: '33', commission: '8', execution_cost: '25', execution_policy: 'htdy_independent_cost_v2',
      fill_count: 2, closed: 1, next_before: earlier ? null : 4,
      frequencies: { oi:'60m', pk:'60m', ur:'60m', eb:'60m' },
      positions: [{ contract, entered: '2026-11-30', signed_quantity: -1, basis: '23595',
        mark: missing ? null : '23730', mark_at: missing ? null : now, floating: missing ? null : '-675' }],
      fills: [{ sequence: earlier ? 2 : 4, trading_day: '2026-11-30', contract, signed_quantity: earlier ? 1 : -1,
        effect: earlier ? 'open' : 'close_today', price: '23245', fee: earlier ? '4' : '29', commission: '4',
        execution_policy: earlier ? 'htdy_range_v1' : 'htdy_independent_cost_v2', execution_cost: earlier ? '0' : '25',
        fill_at: now, known_at: now }],
      settlements: settled ? [{ day: '2026-11-27', equity: '200050', net: '50', return_pct: '0.025', qualified: false }] : [],
    } })
  })
  await page.goto('/simulations?source=htdy-paper&view=positions')
  await expect(page.getByRole('navigation', { name: '模拟交易中心导航' }).getByRole('link')).toHaveText(['账户概览', '持仓', '成交', '绩效'])
  await expect(page.getByRole('status').filter({ hasText: '暂不计算当前权益与收益' })).toBeVisible()
  await expect(page.getByText(/撮合切换日，不计入配对样本/)).toBeVisible()
  const positions = page.getByRole('region', { name: 'Paper 持仓' })
  await expect(positions).toContainText('OI2705')
  const accounts = page.getByRole('navigation', { name: '模拟来源' })
  missing = false
  await page.getByRole('button', { name:'刷新', exact:true }).click()
  await expect(positions).toContainText('EB2701')
  await expect(positions).not.toContainText('OI2705')
  await expect(page.getByText('-0.2315%')).toBeVisible()
  await page.getByRole('link', { name: '成交', exact: true }).click()
  await expect(page.getByText('卖出 · 平今')).toBeVisible()
  const paperFills = page.getByRole('region', { name: 'Paper 成交' })
  await expect(paperFills).toContainText('¥ 25.00')
  await expect(paperFills).toContainText('¥ 4.00')
  await expect(paperFills.getByRole('link', { name: '逐笔复盘' })).toHaveAttribute('href', /day=2026-11-30.*fillSource=HTDY_LOCAL_PAPER.*fillScope=fixture-run.*fillId=4$/)
  await paperFills.getByText('账本 #4').click()
  await expect(paperFills.getByText(/账本费用 ¥ 29.00（含独立滑点）/)).toBeVisible()
  await page.getByRole('button', { name: '更早成交' }).click()
  await expect(paperFills).toContainText('已计入成交价')
  await expect(paperFills.getByRole('link', { name: '逐笔复盘' })).toHaveAttribute('href', /fillId=2$/)
  await expect(page.getByText('买入 · 开仓')).toBeVisible()
  await expect(accounts.getByRole('link')).toHaveText(['全部账户', '苏冰', '火天大有'])
  await expect(page.getByText(/四品种 6\/4\/4 · FOUR644/)).toBeVisible()
  await page.getByRole('link', { name: '绩效', exact: true }).click()
  await page.reload()
  await expect(page.getByText('未计入', { exact: true })).toBeVisible()
  await expect(page.getByText('¥ 50.00', { exact: true })).toBeVisible()
  await expect(page.getByText('¥ -463.00', { exact: true })).toBeVisible()
  await expect(page.getByRole('region', { name: '前向验证' })).toContainText('距第 5 天还差 5 天')
  await expect(page.getByRole('heading', { name: '每日差异' })).toHaveCount(0)
  settled = false
  await page.getByRole('link', { name: '账户概览', exact: true }).click()
  await expect(page.getByText('等待日盘', { exact: true })).toBeVisible()
  await expect(page.getByText('最近心跳', { exact: true })).toBeVisible()
  await page.getByRole("link", { name: "绩效", exact: true }).click()
  await page.getByRole("button", { name: "刷新", exact: true }).click()
  await expect(page.getByText('尚无日结记录。')).toBeVisible()
  await expect(page.getByText('¥ 50.00', { exact: true })).toHaveCount(0)
  await page.reload()
  await expect(page.getByText('等待日盘', { exact: true })).toBeVisible()
  expect(reads.every(path => path.startsWith('/api/v1/simulations/htdy-paper/'))).toBe(true)
  await page.getByRole('link', { name: '全部账户', exact: true }).click()
  await page.getByRole('link', { name: 'SimNow 历史对账', exact: true }).click()
  await expect(page.getByText('尚未配置 SimNow 账户读回。')).toBeVisible()
  await expect(accounts.locator('[aria-current=page]')).toHaveCount(0)
  await page.getByRole('link', { name: '火天大有', exact: true }).click()
  await page.getByRole('link', { name: '绩效', exact: true }).click()
  await expect(page.getByText('尚无日结记录。')).toBeVisible()
  await expect(page.getByText('尚未配置 SimNow 账户读回。')).toHaveCount(0)
})

test('HTDY Paper refuses unknown and mismatched accounts without falling back to SimNow', async ({ page }) => {
  await page.route('**/api/v1/simulations/htdy-paper/FOUR644', route => route.fulfill({ json: {
    source: 'HTDY_LOCAL_PAPER', account: 'A', run_id: 'other',
  } }))
  await page.goto('/simulations?source=htdy-paper&account=BAD')
  await expect(page.getByRole('alert')).toContainText('未知')
  await page.getByRole('link', { name: '四品种 6/4/4', exact: true }).click()
  await expect(page.getByRole('alert')).toContainText('FOUR644 账本无法读取或核验')
  await expect(page.getByText('当前空仓。')).toHaveCount(0)
  await expect(page.getByText('SimNow 柜台 · VeighNa CTP')).toHaveCount(0)
})

test('retired local Paper accounts cannot open a live view', async ({ page }) => {
  const requests = []
  await page.route('**/api/v1/simulations/htdy-paper/*', route => {
    requests.push(route.request().url())
    return route.abort()
  })
  for (const account of ['A', 'B', 'B_SECTOR', 'CAP30', 'UNCAPPED']) {
    await page.goto('/simulations?source=htdy-paper&account=' + account)
    await expect(page.getByRole('alert')).toContainText('已封存')
    await expect(page.getByRole('navigation', { name: '本地 Paper 账户' }).getByRole('link')).toHaveText(['四品种 6/4/4'])
  }
  expect(requests).toEqual([])
})

test('FOUR644 compares both settlement paths, gaps and equal-count mismatches without leaking into A', async ({ page }) => {
  const side = (net) => ({ equity: String(200000 + net), net: String(net), pnl: String(net), margin: '0', return_pct: String(net / 2000) })
  const stats = { paper: 1, native: 1, paper_only: [], native_only: [] }
  let mismatch = false
  await page.route('**/api/v1/simulations/htdy-paper/**', route => {
    const account = route.request().url().split('/').at(-1)
    if (account !== 'comparison') return route.fulfill({ json: {
      account, run_id: 'run', capital: '200000', source: 'HTDY_LOCAL_PAPER', activated: now, observed_at: now,
      last_command_at: now, frequencies: {}, positions: [], fills: [], settlements: [], metrics: side(0),
    } })
    const first = { day: '2026-12-21', status: 'INCOMPLETE', qualified: false, issues: ['PARTIAL_ACTIVATION_DAY'],
      paper: side(0), native: side(0), delta: side(0), run_id: 'first', positions: stats, signals: stats, fills: stats }
    return route.fulfill({ json: { account: 'FOUR644', run_id: mismatch ? 'different' : 'run', capital: '200000',
      progress: { days: 2, paired: 1, different: 1, excluded: 1, reports: [] },
      days: [first, { day: '2026-12-22', status: 'PENDING', paper: side(1), native: null, qualified: true, issues: [] },
        { ...first, day: '2026-12-23', qualified: true, issues: [], status: 'DIFFERENCE', paper: side(80),
          native: side(120), delta: side(-40), run_id: 'last',
          analysis: { pending: true, carry: '0', commission: '-3', slippage: '0', price: '0', residual: '-37',
            findings: [{ title: '信号不同', detail: '模拟为买，回测为卖。', at: now, contract: 'EB2701', pending: true }] },
          signals: { ...stats,
            paper_only: [[now, 'EB2701', 'buy']], native_only: [[now, 'EB2701', 'sell']] } }] } })
  })
  await page.goto('/simulations?source=htdy-paper&account=FOUR644')
  await page.getByRole('link', { name: '同期对比' }).click()
  await expect(page.getByRole('region', { name: '前向验证' })).toContainText('已对账 1/2 天 · 有差异 1 天 · 待补 1 天')
  const plot = page.getByRole('img', { name: '模拟与同期回测累计收益曲线' })
  await expect(plot.locator('path')).toHaveCount(2)
  await expect(plot.locator('path.native')).toHaveAttribute('d', /^M[^L]+ M/)
  await expect(page.getByText(/累计差额 ¥ -40.00/)).toBeVisible()
  await expect(page.getByText(/仅模拟.*EB2701.*买/)).toBeVisible()
  const analysis = page.getByRole('region', { name: '差异原因分析' })
  await expect(analysis).toContainText('EB2701 信号不同')
  await expect(analysis).toContainText('模拟为买，回测为卖。')
  await expect(analysis).toContainText('当日待解释¥ -37.00')
  await expect(analysis).toContainText('部分原因待核实')
  await page.getByLabel('累计收益口径').selectOption({ label: '净收益（元）' })
  await page.getByRole('button', { name: '2026-12-21' }).click()
  await expect(page.getByText(/回测 Run · first/)).toBeVisible()
  await expect(analysis).toHaveCount(0)
  await page.getByLabel('只看有差异').check()
  await expect(page.getByRole('button', { name: '2026-12-22' })).toHaveCount(0)
  mismatch = true
  await page.reload()
  await expect(page.getByText(/同期结果无法核验/)).toBeVisible()
  await expect(page.getByRole('link', { name: 'A', exact: true })).toHaveCount(0)
  await expect(page.getByRole('region', { name: '前向验证' })).toHaveCount(0)
})

test('FOUR644 selects fixed checkpoints, lists missing evidence and drills into the original day', async ({ page }) => {
  const cutoff = { net:'10000', return_pct:'5', equity:'210000', margin:'0', pnl:'0' }
  const paired = { endpoints:96, signals:0, blocked:1, fills:0, commission:'0', slippage:'0' }
  const risk = { daily:'0', intraday:'13.63636', gaps:[] }
  const missing = '2026-12-24'
  const reports = [5,20,60,120].map(target => ({
    target, through:'2027-06-25', paired:target-1, actual_endpoints:100, endpoints_by_product:{oi:25,pk:25,ur:25,eb:25}, actual_fills:0, invalid:[], missing:[missing],
    different:[], pending:[], excluded:[], mismatches:{signals:0, fills:0, positions:0}, pnl_days:0,
    paper:{cutoff,paired,risk:target<60 ? null : risk}, delta:{net:'0',return_pct:'0'},
    native:{cutoff,paired,risk:target<60 ? null : {daily:'0', intraday:null, gaps:[{day:missing, contract:'OI2705', reason:'旧仓分钟缺价'}]}},
    risk_delta:target<60 ? undefined : {daily:'0',intraday:null},
  }))
  const data = {account:'FOUR644', run_id:'run', capital:'200000'}
  await page.route('**/api/v1/simulations/htdy-paper/**', route => route.fulfill({json:route.request().url().endsWith('/comparison')
    ? {...data, days:[{day:missing,paper:cutoff,native:null,status:'PENDING',qualified:true,issues:[]}],
      progress:{days:121,paired:120,different:0,excluded:1,reports}}
    : {...data,source:'HTDY_LOCAL_PAPER',activated:now,observed_at:now,frequencies:{},positions:[],fills:[],settlements:[],metrics:cutoff}}))
  await page.goto('/simulations?source=htdy-paper&account=FOUR644&view=comparison')
  const stage = page.getByRole('region', { name:'前向验证' })
  await expect(stage).toContainText('交由人工评估')
  await expect(stage).toContainText('苯乙烯 25')
  await stage.getByRole('button',{name:/20 天 · 成交核验/}).click()
  await expect(stage).toContainText('已对账 19/20 天')
  await expect(stage).toContainText('成交样本不足')
  await expect(stage.getByText('盘中最大回撤',{exact:true})).toHaveCount(0)
  await stage.getByRole('button',{name:/60 天 · 收益与回撤/}).click()
  await expect(stage).toContainText('13.6364%')
  await expect(stage).toContainText('0.0000 个百分点')
  await stage.getByText(/回测回撤证据不足/).click()
  await expect(stage.getByText(/OI2705.*旧仓分钟缺价/)).toBeVisible()
  await page.setViewportSize({width:390,height:844})
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(390)
  await page.getByLabel('只看有差异').check()
  await stage.getByRole('link',{name:missing}).click()
  await expect(page.getByLabel('只看有差异')).not.toBeChecked()
  await expect(page.locator('#four-day')).toContainText(missing)
})

test('option buyer uses an isolated read-only ledger and clears failed readback', async ({ page }) => {
  let blocked = false
  let cabinet = 0
  await page.route('**/api/v1/simulations**', route => {
    if (!route.request().url().endsWith('/option-paper')) {
      cabinet++
      return route.abort()
    }
    if (blocked) return route.fulfill({ status: 503, json: {} })
    return route.fulfill({ json: {
      source: 'OEB10_PAPER', auto_order: false, broker_enabled: false, start: '2026-12-20T17:29:27+08:00',
      through: null, days: 0, sha: '1'.repeat(64), intraday: null, streams: [{ product: 'p', status: 'NOT_STARTED' }],
      accounts: ['A1','A2','B1','B2','C1','C2','AG1','AG2'].map(key => ({
        key, cash: '100000', premium: '0', equity: '100000', realized: '0', fees: '0', slippage: '0',
        intraday_drawdown_pct: '0', closed_groups: 0, positions: {}, recent: [], alerts: [], orders: 0, fills: 0,
      })),
    } })
  })
  await page.goto('/simulations?source=option-paper')
  await expect(page.getByRole('navigation', { name: '研究导航' }).locator('[aria-current=page]')).toHaveText('验证')
  await expect(page).toHaveTitle('研究 · 验证 · 归一量化')
  await expect(page.getByText(/等待首个日结/)).toBeVisible()
  const table = page.getByRole('region', { name: '期权账户对照' })
  await expect(table.locator('tbody tr')).toHaveCount(8)
  await table.getByRole('button', { name: '白银 · 2 跳' }).click()
  await expect(page.getByRole('heading', { name: /白银 · 2 跳/ })).toBeVisible()
  blocked = true
  await page.getByRole('button', { name: '刷新', exact: true }).click()
  await expect(page.getByText(/期权前瞻账本未能核验/)).toBeVisible()
  await expect(table).toHaveCount(0)
  expect(cabinet).toBe(0)
})

function subingAccount() {
  const trading_day = '2026-11-30'
  const fill = { contract: 'JM2701', fill_id: 'jm:101', fill_at: now, trading_day, quantity: 1,
    side: 'LONG', order_side: 'BUY', action: 'OPEN', price: '1209.5', fee: '3.1', decision_id: 'jm:99',
    decision_at: '2026-11-27T21:02:00+08:00', reasons: ['ORIGINAL_ENTRY_FACTS_READY'] }
  const position = { contract: 'JM2701', direction: 'LONG', quantity: 1, average: '1209.5', today: 1, yesterday: 0,
    mark: '1210', floating: '30', valuation_at: now }
  return {
    run_id: 'subing-15', sequence: 10, status: 'RUNNING', worker_at: now, observed_at: now, auto_order: false, trading_day,
    day_net: '26.9', products: [], account: {
      equity: '1000026.9', margin: '9210', policy: { daily_loss_budget: '20000', margin_fraction: '0.7' },
      pending_exit_contracts: [], valuation_unproven: [],
    },
    simulation: {
      positions: [position], intents: [{ contract: 'JM2701', kind: 'CLOSE', side: 'LONG', at: now, cancel_requested: false }],
      fills: [fill], risk_records: [{ at: now, reason: 'PORTFOLIO_MARGIN_LIMIT', contract: 'TA2701' }],
      daily_equity: [], realized: '-3.1', floating: '30',
    },
  }
}
function fourAccount() {
  return {
    source: 'HTDY_LOCAL_PAPER', account: 'FOUR644', run_id: 'forward-644', activated: now, observed_at: now,
    runtime: { status: 'RUNNING', heartbeat_at: now, ready: 4 }, capital: '200000',
    trading_day: '2026-12-01', valuation: 'LEDGER', day_net: '-2.25', margin_cap: '0.40',
    metrics: { equity: '199900', margin: '0', net: '-100', return_pct: '-0.05', floating: '0' },
    positions: [], pending: 0, rejected: 2, margin_rejections: 1, fill_count: 1, settlements: [],
    fills: [{ sequence: 39, trading_day: '2026-11-30', contract: 'OI2705', signed_quantity: -6, effect: 'close',
      price: '8670', commission: '12', fee: '72', execution_cost: '60', execution_policy: 'htdy_independent_cost_v2',
      fill_at: now, known_at: now, role: 'ROLL_CLOSE', signal: null }],
  }
}

test('transaction overview reads both forward accounts independently without loading cabinet, options or comparison', async ({ page }) => {
  await page.clock.setFixedTime(new Date(now))
  const reads = []
  const subing = subingAccount()
  const four = fourAccount()
  let subingFailed = false
  let release
  const slow = new Promise(resolve => { release = resolve })
  await page.route('**/api/v1/**', async route => {
    const { pathname, search } = new URL(route.request().url())
    expect(route.request().method()).toBe('GET')
    reads.push(pathname + search)
    if (pathname.endsWith('/subing-portfolio/status')) return subingFailed
      ? route.fulfill({ status: 503, json: {} }) : route.fulfill({ json: subing })
    if (pathname.endsWith('/htdy-paper/FOUR644')) {
      await slow
      return route.fulfill({ json: four })
    }
    return route.abort()
  })
  await page.goto('/simulations?source=overview')
  const a = page.getByRole('region', { name: '苏冰模拟账户' })
  const b = page.getByRole('region', { name: '火天大有模拟账户' })
  await expect(a).toContainText('¥ 1,000,026.90')
  await expect(b).toContainText('正在读取账户')
  release()
  await expect(a).toContainText('¥ 26.90')
  await expect(a).toContainText('¥ 9,210.00')
  await expect(a).toContainText('保证金超限')
  await expect(a).toContainText('JM2701')
  await expect(a).toContainText('1 / 1')
  await expect(b).toContainText('¥ 199,900.00')
  await expect(b).toContainText('¥ -2.25')
  await expect(b).toContainText('0 / 0')
  await expect(b).toContainText('开仓保证金上限 40.00%')
  await expect(b).toContainText('OI2705')
  await expect(b).toContainText('最近心跳')
  await expect(a.getByRole('link', { name: '苏冰账户详情' })).toHaveAttribute('href', '/research/subing-decision')
  await expect(b.getByRole('link', { name: '火天大有账户详情' })).toHaveAttribute('href', '/simulations?source=htdy-paper&account=FOUR644')
  await expect(page.getByRole('link', { name: '期权买方' })).toHaveCount(0)
  const bounds = await Promise.all([a.boundingBox(), b.boundingBox()])
  expect(bounds[0].y).toEqual(bounds[1].y)
  expect(bounds[0].x + bounds[0].width).toBeLessThan(bounds[1].x)
  expect(reads.sort()).toEqual(['/api/v1/simulations/htdy-paper/FOUR644', '/api/v1/subing-portfolio/status?simulation_days=20'])
  await page.setViewportSize({ width: 390, height: 844 })
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(390)
  expect(await page.locator('.ws-content').evaluate(el => el.scrollWidth)).toBe(390)
  subingFailed = true
  await a.getByRole('button', { name: '刷新苏冰' }).click()
  await expect(a.getByRole('alert')).toContainText('读取或核验失败')
  await expect(a).not.toContainText('1,000,026.90')
  await expect(b).toContainText('¥ 199,900.00')
  await b.getByRole('link', { name: '火天大有账户详情' }).click()
  await expect(page.getByRole('heading', { name: '火天大有模拟账户' })).toBeVisible()
  await expect(page.getByLabel('Paper 账户摘要')).toContainText('¥ -2.25')
})

test('overview flags stale heartbeats and unproven marks and refuses crossed account identities', async ({ page }) => {
  const subing = subingAccount()
  const four = fourAccount()
  subing.status = 'STALE_OR_STOPPED'
  subing.account.valuation_unproven = ['JM2701']
  four.runtime.status = 'STALE'
  four.valuation = 'MISSING'
  await page.route('**/api/v1/subing-portfolio/status?*', route => route.fulfill({ json: subing }))
  await page.route('**/api/v1/simulations/htdy-paper/FOUR644', route => route.fulfill({ json: four }))
  await page.goto('/simulations?source=overview')
  const a = page.getByRole('region', { name: '苏冰模拟账户' })
  const b = page.getByRole('region', { name: '火天大有模拟账户' })
  await expect(a).toContainText('已停止或状态过期')
  await expect(b).toContainText('心跳已超时')
  for (const card of [a, b]) {
    await expect(card).toContainText('估值待核验')
    await expect(card).toContainText('仅看最近快照')
    await expect(card.locator('dd').first()).toHaveText('—')
    await expect(card.locator('dd').nth(1)).toHaveText('—')
    await expect(card.locator('dd').nth(2)).toHaveText('—')
    await expect(card).not.toContainText('运行中')
  }
  subing.auto_order = true
  four.account = 'A'
  await a.getByRole('button').click()
  await b.getByRole('button').click()
  await expect(a.getByRole('alert')).toBeVisible()
  await expect(b.getByRole('alert')).toBeVisible()
  await expect(page.locator('.paper-card dd')).toHaveCount(0)
  subing.auto_order = false
  subing.run_id = null
  subing.status = 'WAITING_EXECUTION_FACTS'
  subing.account = {}
  delete subing.simulation
  await a.getByRole('button').click()
  await expect(a).toContainText('等待当日执行事实')
  await expect(a).toContainText('尚未建账')
  await expect(a).not.toContainText('暂无成交')
  await expect(a).not.toContainText('0 / 0')
})

test('shared Paper details keep the decision, risk, valuation and fill tied to the selected account', async ({ page }) => {
  const row = subingAccount()
  const fill = row.simulation.fills[0]
  row.simulation.fills.push({ ...fill, fill_id: 'jm:102', trading_day: null }, { ...fill, fill_id: null },
    { ...fill, fill_id: 'jm:103', trading_day: '2026-11-31' })
  await page.route('**/api/v1/subing-portfolio/status**', route => {
    if (route.request().url().endsWith('?simulation_days=20')) return route.fulfill({ json: row })
    const { simulation, ...normal } = row
    return route.fulfill({ json: { ...normal, account: { ...normal.account,
      daily: { '2026-11-30': { day_start: '1000000', equity: normal.account.equity, margin: '9210', halted: false } } } } })
  })
  await page.goto('/research/subing-decision?view=positions')
  const tabs = page.getByRole('navigation', { name: '模拟交易中心导航' })
  await expect(tabs.getByRole('link')).toHaveText(['账户概览', '持仓', '成交', '绩效'])
  await expect(page.getByLabel('苏冰持仓')).toContainText('JM2701')
  await expect(page.getByLabel('苏冰持仓')).toContainText('1 / 0')
  await expect(page.getByLabel('苏冰持仓')).toContainText('¥ 30.00')
  await page.getByText('风控记录 · 最近 50 条').click()
  await expect(page.getByText(/TA2701.*保证金超限/)).toBeVisible()
  await tabs.getByRole('link', { name: '成交' }).click()
  const table = page.getByLabel('苏冰成交')
  await table.getByText('查看决策').first().click()
  await expect(table.getByText('决策编号 jm:99').first()).toBeVisible()
  await expect(table.getByText('原首仓事实齐全').first()).toBeVisible()
  const link = table.getByRole('link', { name: '逐笔复盘' })
  await expect(link).toHaveCount(1)
  await expect(link).toHaveAttribute('href', /day=2026-11-30.*tab=cases.*caseMode=fills.*fillSource=SUBING_PAPER.*fillScope=subing-15.*fillId=jm(%3A|:)101$/)
  row.account.valuation_unproven = ['JM2701']
  await tabs.getByRole('link', { name: '绩效' }).click()
  await expect(page.getByLabel('苏冰组合账目')).toContainText('估值待核验')
  await expect(page.getByLabel('共享账户摘要')).not.toContainText('1,000,026.90')
  row.status = 'SCOPE_HANDOFF_PENDING'
  await tabs.getByRole('link', { name: '成交' }).click()
  await expect(page.getByText(/范围交接未完成/)).toBeVisible()
  await expect(link).toHaveCount(0)
})

test('FOUR644 overnight rollover review requires original run, positive sequence and valid trading day', async ({ page }) => {
  const row = fourAccount()
  const fill = row.fills[0]
  row.fills.push({ ...fill, trading_day: '2026-11-31', sequence: 30 }, { ...fill, sequence: 0 },
    { ...fill, sequence: -1 }, { ...fill, sequence: 1.5 }, { ...fill, sequence: 9007199254740992 },
    { ...fill, sequence: 17, trading_day: null }, { ...fill, sequence: 11, contract: 'RB2701' })
  let requested
  await page.route('**/api/v1/**', route => {
    const { pathname, searchParams } = new URL(route.request().url())
    expect(route.request().method()).toBe('GET')
    if (pathname.endsWith('/htdy-paper/FOUR644')) return route.fulfill({ json: row })
    if (pathname.endsWith('/trade-journal/fills')) {
      requested = Object.fromEntries(searchParams)
      return route.fulfill({ json: { status: 'AVAILABLE', scope: row.run_id, scopes: [row.run_id], items: [{
        trading_day: fill.trading_day, native_id: '39', occurred_at: fill.fill_at, contract: fill.contract, action: 'CLOSE',
        direction: 'LONG', quantity: 6, fee: fill.fee, commission: fill.commission, execution_cost: fill.execution_cost, case_id: null,
      }] } })
    }
    if (pathname.endsWith('/trade-journal')) return route.fulfill({ json: { plans: [], cases: [], summary: null, next_offset: null } })
    if (pathname.endsWith('/library')) return route.fulfill({ json: { entries: [], tags: [] } })
    return route.fulfill({ status: 503, json: {} })
  })
  await page.goto('/simulations?source=htdy-paper&account=FOUR644&view=fills')
  const table = page.getByLabel('Paper 成交')
  await table.getByText('账本 #39').click()
  await expect(table.locator('details[open]').getByText('换月平仓')).toBeVisible()
  const link = table.getByRole('link', { name: '逐笔复盘' })
  await expect(link).toHaveCount(1)
  await link.click()
  await expect(page.getByText('指定成交 39')).toBeVisible()
  await expect(page.getByText(/成交费用 72 元/)).toBeVisible()
  expect(requested).toEqual({ day: fill.trading_day, source: 'HTDY_LOCAL_PAPER', scope: row.run_id, native_id: '39' })
})

test('an older fill page from another run cannot replace the selected FOUR644 ledger', async ({ page }) => {
  const initial = fourAccount()
  initial.next_before = 39
  await page.route('**/api/v1/simulations/htdy-paper/FOUR644**', route => {
    const before = new URL(route.request().url()).searchParams.get('before')
    return route.fulfill({ json: before ? {
      ...initial, run_id: 'another-run', fills: [{ ...initial.fills[0], sequence: 1 }], next_before: null,
    } : initial })
  })
  await page.goto('/simulations?source=htdy-paper&account=FOUR644&view=fills')
  const link = page.getByRole('link', { name: '逐笔复盘' })
  await expect(link).toHaveAttribute('href', /fillScope=forward-644.*fillId=39$/)
  await page.getByRole('button', { name: '更早成交' }).click()
  await expect(page.getByRole('alert')).toContainText('账本无法读取或核验')
  await expect(link).toHaveCount(0)
  await page.getByRole('button', { name: '刷新', exact: true }).click()
  await expect(link).toHaveAttribute('href', /fillScope=forward-644.*fillId=39$/)
})

test('an open FOUR644 detail downgrades an expired heartbeat and recovers on a fresh read', async ({ page }) => {
  await page.clock.install({ time: new Date(now) })
  const account = fourAccount()
  let count = 0
  await page.route('**/api/v1/simulations/htdy-paper/FOUR644*', route => {
    count++
    return route.fulfill({ json: account })
  })
  await page.goto('/simulations?source=htdy-paper&account=FOUR644&view=positions')
  await expect(page.getByText('当前空仓。')).toBeVisible()
  await page.clock.fastForward(91000)
  await expect(page.getByText('心跳已超时')).toBeVisible()
  await expect(page.getByText('当前空仓。')).toHaveCount(0)
  await expect(page.getByText('账本快照为空仓。')).toBeVisible()
  expect(count).toBeGreaterThan(1)
  account.runtime.heartbeat_at = new Date(Date.parse(now) + 91000).toISOString()
  await page.clock.fastForward(11000)
  await expect(page.getByText('当前空仓。')).toBeVisible()
})

for (const view of ['performance', 'comparison']) {
  for (const scenario of ['previous run', 'unavailable after run change', 'previous capital']) {
    test(`FOUR644 ${view} clears prior evidence during a poll with ${scenario}`, async ({ page }) => {
      await page.clock.install({ time: new Date(now) })
      const account = fourAccount()
      const original = {
        account: account.account, run_id: account.run_id, capital: account.capital,
        days: [{ day: '2026-11-26', paper: account.metrics, native: null, status: 'PENDING', qualified: true, issues: [] }],
        progress: { days: 1, paired: 0, different: 0, excluded: 0, reports: [] },
      }
      let comparisons = 0, release
      const pending = new Promise(resolve => { release = resolve })
      await page.route('**/api/runtime/health', route => route.fulfill({ json: { status: 'ok', generated_at: now, components: {} } }))
      await page.route('**/api/v1/simulations/htdy-paper/FOUR644', route => route.fulfill({ json: account }))
      await page.route('**/api/v1/simulations/htdy-paper/FOUR644/comparison', async route => {
        comparisons++
        if (comparisons === 2) {
          await pending
          if (scenario === 'unavailable after run change') return route.fulfill({ status: 503, json: {} })
        }
        return route.fulfill({ json: original })
      })
      await page.goto('/simulations?source=htdy-paper&account=FOUR644&view=' + view)
      const stages = page.getByRole('region', { name: '前向验证' })
      const detail = page.getByRole('heading', { name: '2026-11-26 核对明细' })
      const milestone = stages.getByRole('button', { name: /20 天 · 成交核验/ })
      const actions = page.getByText('未决动作', { exact: true }).locator('..').locator('dd')
      await expect(stages).toContainText('已对账 0/1 天')
      if (view === 'comparison') {
        await expect(detail).toBeVisible()
        await milestone.click()
      }
      account.pending = 1
      await page.clock.fastForward(11_000)
      await expect(actions).toHaveText('1')
      expect(comparisons).toBe(1)
      if (view === 'comparison') await expect(milestone).toHaveAttribute('aria-pressed', 'true')

      account.pending = 2
      if (scenario === 'previous capital') account.capital = '250000'
      else account.run_id = 'forward-644-B'
      try {
        await page.clock.fastForward(11_000)
        await expect(actions).toHaveText('2')
        await expect(stages).toHaveCount(0)
        await expect(detail).toHaveCount(0)
        await expect(page.getByText('正在核对日结账本…')).toBeVisible()
      } finally { release() }
      await expect(page.getByText(/同期结果无法核验/)).toBeVisible()
      await expect(stages).toHaveCount(0)
      await expect(detail).toHaveCount(0)
      await expect(actions).toHaveText('2')
      expect(comparisons).toBe(2)
    })
  }
}
