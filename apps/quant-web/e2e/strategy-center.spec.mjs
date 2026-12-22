import { test, expect } from '@playwright/test'

test('opens the strategy directory and preserves domain evidence during partial failure', async ({ page }) => {
  const definitions = [
    ['newow_trend', 'newow', '趋势', 'BASE', []],
    ['newow_oscillation', 'newow', '震荡', 'BASE', []],
    ['newow_main_rise', 'newow', '主升浪', 'BASE', []],
    ['newow_dual_fusion', 'newow', '双策略融合', 'COMPOSITE', ['newow_trend', 'newow_oscillation']],
    ['htdy_60m', 'htdy', '火天大有 60m', 'DOMAIN_STRATEGY', []],
    ['subing_portfolio', 'subing', '苏冰', 'DOMAIN_STRATEGY', []],
  ].map(([strategy_id, domain, name, kind, dependencies]) => ({
    strategy_id, domain, name, kind, dependencies, description: name, lifecycle: 'ACTIVE',
  }))
  const seen = []
  let firstBusy = true
  await page.route('**/api/v1/strategies**', async route => {
    const url = new URL(route.request().url())
    const [, id, resource] = url.pathname.split('/strategies')[1].split('/')
    seen.push(route.request().method())
    const stamp = '2026-11-27T07:00:00+00:00'
    const status = (state, source, data = {}) => ({ status: state, source, source_as_of: stamp, ...data })
    if (!id) return route.fulfill({ json: { items: definitions, version: '0.1.0' } })
    if (id === 'runtime') {
      return route.fulfill({ json: { domains: {
        newow: status('WAITING', 'ReferenceTrading', { domain_status: 'waiting_archive' }),
        htdy: status('STALE', 'TQKQ simulation monitor', { readback_status: 'stale' }),
        subing: status('UNAVAILABLE', '共享 Paper', { diagnostic: 'SOURCE_TIMEOUT' }),
      } } })
    }
    const strategy = definitions.find(item => item.strategy_id === id)
    if (id === 'subing_portfolio') {
      expect(resource).toBeUndefined()
      return route.fulfill({ json: { strategy, source: '共享 Paper', capability: { '1m': ['jm', 'lc'] },
        research_notes: ['每个品种最多一手。'] } })
    }
    const source = strategy.domain === 'newow' ? 'ReferenceTrading' : 'TQKQ simulation monitor'
    if (!resource) {
      return route.fulfill({ json: { strategy, source, capability: { '60m': ['jm', 'rb'], '1d': ['jm'] } } })
    }
    if (resource === 'bindings' && strategy.domain === 'newow') {
      if (firstBusy) {
        firstBusy = false
        return route.fulfill({ json: status('UNAVAILABLE', source, { diagnostic: 'SOURCE_BUSY' }) })
      }
      return route.fulfill({ json: status('NOT_REGISTERED', source, {
        references: [{ kind: 'formula', value: 'newow-formula-test', source }],
      }) })
    }
    if (resource === 'evidence' && strategy.domain === 'newow') {
      return route.fulfill({ json: status('HISTORICAL_RESULT', source, {
        current_publication: 'NOT_PUBLISHED', action_trading_day: '2026-11-27', trade_cutoff: stamp,
        result: { revision_id: 'history-revision', seq: 24 },
        actions: [{ kind: 'BUILD', signal_id: 'saved-action', bar_end: stamp }],
        hints: [{ quantity_effect: 'none', hint_id: 'saved-hint', bar_end: stamp }],
        reference_trades: [],
      }) })
    }
    return route.fulfill({ json: status('NOT_REGISTERED', source) })
  })

  await page.route('**/api/v1/simulations', route => route.fulfill({ json: {
    accounts: [{ alias: 'shared', status: 'OBSERVING', deployment: null, pilot: {
      strategies: ['htdy_60m', 'subing_portfolio_16'], status: 'STOPPED', contract: 'JM2701', observed_at: '2026-11-27T07:00:00+00:00',
    } }],
  } }))
  await page.goto('/workstation')
  await page.getByRole('link', { name: '研究', exact: true }).click()
  const directory = page.getByLabel('策略目录')
  await expect(directory.getByRole('article')).toHaveCount(6)
  await expect(directory.getByText('15 个品种 · 1 个 Paper 账户')).toBeVisible()
  await page.getByRole('button', { name: '对照表' }).click()
  await expect(directory.getByRole('link')).toHaveCount(6)
  await expect(directory.getByRole('link', { name: '苏冰' })).toHaveCount(1)
  await expect(directory.getByText(/V5|独立回测/)).toHaveCount(0)
  await expect(directory.getByText(/本地 Paper · 读取失败/)).toBeVisible()
  await directory.getByRole('link', { name: /双策略融合/ }).click()
  const detail = page.getByRole('article', { name: '策略详情', exact: true })
  await expect(detail.getByText('当前盘后凭证尚无已发布结果')).toBeVisible()
  await detail.getByText('技术详情').click()
  await detail.getByLabel('策略详情分区').getByRole('link', { name: '版本与证据' }).click()
  await expect(detail.getByText('newow-formula-test')).toBeVisible()
  await detail.getByRole('link', { name: '运行状态' }).click()
  await expect(detail.getByText('waiting_archive', { exact: true })).toBeVisible()
  await detail.getByLabel('策略详情分区').getByRole('link', { name: '信号记录' }).click()
  await detail.getByRole('button', { name: '查看依据' }).first().click()
  await expect(page.getByText('saved-action')).toBeVisible()
  await page.keyboard.press('Escape')
  await detail.getByLabel('周期').selectOption('60m')
  await detail.getByLabel('品种').selectOption('rb')
  await expect(detail.getByRole('row', { name: /辅助提示/ })).toBeVisible()
  await detail.getByRole('combobox', { name: '策略', exact: true }).selectOption('htdy_60m')
  await detail.getByRole('link', { name: '策略逻辑' }).click()
  await expect(detail.getByText(/原始公式有重绘/)).toBeVisible()
  await detail.getByRole('link', { name: '运行状态' }).click()
  await expect(detail.getByText('原生读回', { exact: true })).toBeVisible()
  await expect(detail.getByRole("link", { name: "核对四品种 6/4/4 账户" })).toBeVisible()
  await expect(detail.getByText(/SimNow · shared|JM2701/)).toHaveCount(0)
  await detail.getByRole('link', { name: '策略介绍' }).click()
  await detail.getByRole('combobox', { name: '策略', exact: true }).selectOption('subing_portfolio')
  await detail.getByRole('link', { name: /查看共享 Paper/ }).click()
  await expect(detail.getByText(/未取得可核验的当前账户快照/)).toContainText('SOURCE_TIMEOUT')
  await expect(detail.getByText(/组合权益|暂无可归属|最近模拟成交/)).toHaveCount(0)
  await detail.getByRole('link', { name: '核对运行状态' }).click()
  await expect(detail.getByText('SOURCE_TIMEOUT')).toBeVisible()
  await detail.getByRole('link', { name: '策略逻辑' }).click()
  await expect(detail.getByRole('listitem').filter({ hasText: '每个品种最多一手。' })).toBeVisible()
  await expect(detail.getByText(/SimNow|V5|牛哇 60 分钟趋势/)).toHaveCount(0)
  expect(seen.every(method => method === 'GET')).toBe(true)
})

const fixtures = [
  { strategy_id: 'newow_trend', domain: 'newow', name: '趋势', kind: 'BASE', owner_key: 'trend' },
  { strategy_id: 'subing_portfolio', domain: 'subing', name: '苏冰', kind: 'DOMAIN_STRATEGY', owner_key: 'subing_portfolio' },
].map(item => ({ lifecycle: 'ACTIVE', dependencies: [], description: item.name, ...item }))

test('SuBing has one Paper entry, one runtime read and separate historical evidence', async ({ page }) => {
  const paths = []
  let stale = false
  await page.route('**/api/v1/strategies**', route => {
    const path = new URL(route.request().url()).pathname.split('/strategies')[1]
    paths.push(path)
    if (!path) return route.fulfill({ json: { version: 'test', items: [...fixtures,
      { ...fixtures[1], strategy_id: 'subing_v5', name: '苏冰 V5', lifecycle: 'RESEARCH' }] } })
    if (path === '/runtime') return route.fulfill({ json: { domains: { subing: {
      status: stale ? 'STALE' : 'WAITING_SESSION', domain_status: stale ? 'STALE_OR_STOPPED' : 'SESSION_BREAK',
      source: '共享 Paper', source_as_of: '2026-12-22T04:00:00Z', run_id: 'paper-15', sequence: 688,
      trading_day: '2026-12-22', account_policy: 'subing_portfolio_one_lot_v3', authorization: { auto_order: false },
      paper: { equity: '999263.19400', day_net: '0', position_count: 0, pending_count: 0,
        last_fill: { fill_at: '2026-12-21T06:15:00Z', contract: 'JM2705', action: 'CLOSE', quantity: 1, price: '1394.5' } },
    } } } })
    if (path === '/subing_portfolio') return route.fulfill({ json: { strategy: fixtures[1],
      research_focus: { research_id: 'subing_jm_v5_atr', name: '焦煤 JM · 苏冰 V5 + ATR', product: 'jm', frequency: '15m',
        scope: '15 分钟双向入场', entry_filter: '5 分钟 ATR', qualification: '历史留出仅闭合 18 笔',
        runs: { holdout: ['holdout-1', 'holdout-2'], development: ['dev-1', 'dev-2'] } },
      source: '共享 Paper', capability: { '1m': ['jm', 'lc'], '30m': ['jm', 'lc'], '60m': ['jm', 'lc'] } } })
    return route.fulfill({ status: 404 })
  })
  await page.goto('/strategies')
  const card = page.getByLabel('策略目录').getByRole('article').filter({ hasText: '苏冰' })
  await expect(card).toHaveCount(1)
  await expect(card).not.toContainText('V5')
  await card.getByRole('link', { name: '模拟表现' }).click()
  const panel = page.getByRole('region', { name: '苏冰共享 Paper' })
  await expect(panel).toContainText('时段间休市')
  await expect(panel).toContainText('paper-15')
  await expect(panel).toContainText('999,263.19')
  await expect(panel).toContainText(/JM2705.*退出 1 手.*1394.5/)
  await expect(panel.getByRole('link', { name: /查看共享账户与逐笔成交/ })).toHaveAttribute('href', '/research/subing-decision')
  expect(paths).toEqual(expect.arrayContaining(['', '/runtime', '/subing_portfolio']))
  expect(paths).toHaveLength(3)
  stale = true
  await page.getByRole('button', { name: '刷新', exact: true }).click()
  await expect(panel).toContainText('已停止或状态过期')
  await expect(panel).not.toContainText(/999,263|最近模拟成交|暂无模拟成交/)
  await panel.getByRole('link', { name: '核对运行状态' }).click()
  await expect(page.getByText('subing_portfolio_one_lot_v3')).toBeVisible()
  await page.getByRole('link', { name: '品种与周期' }).click()
  await expect(page.getByText('JM / LC')).toBeVisible()
  const focus = page.getByRole('region', { name: '苏冰研究主线' })
  await expect(focus).toHaveCount(0)
  await page.getByRole('link', { name: '策略介绍', exact: true }).last().click()
  await expect(focus).toContainText('焦煤 JM · 苏冰 V5 + ATR')
  await expect(focus).toContainText('18 笔')
  await page.getByRole('link', { name: '历史表现', exact: true }).last().click()
  await focus.locator('summary').click()
  await expect(focus.locator('code')).toHaveText(['holdout-1', 'holdout-2', 'dev-1', 'dev-2'])
  await expect(focus).not.toContainText('paper-15')
  await page.goto('/strategies/subing_v5?section=performance')
  await expect(page.getByText(/苏冰 V5 已归档/)).toBeVisible()
  await expect(page.getByRole('link', { name: '查阅历史研究' })).toHaveAttribute('href', '/research/statistics?view=product-matrix&tab=subing')
  await expect(panel).toHaveCount(0)
  expect(paths.some(path => path.startsWith('/subing_v5'))).toBe(false)
})

test('strategy navigation retains scope and archived reference endpoint identity', async ({ page }) => {
  await page.route('**/api/v1/strategies**', async route => {
    const url = new URL(route.request().url())
    const [, , , , id, view] = url.pathname.split('/')
    const item = fixtures.find(value => value.strategy_id === id)
    if (!id) return route.fulfill({ json: { version: 'test', items: fixtures } })
    if (id === 'runtime') return route.fulfill({ json: { domains: { subing: { status: 'NOT_REGISTERED' } } } })
    if (!view) return route.fulfill({ json: { strategy: item, source: '测试', capability: { '1d': ['jm', 'rb'], '60m': ['jm', 'rb'], '5m': ['jm'] } } })
    if (id !== 'newow_trend' || view === 'bindings') return route.fulfill({ json: { source: '测试', status: 'NOT_REGISTERED' } })
    const product = url.searchParams.get('product')
    return route.fulfill({ json: {
      source: '归档测试', status: 'HISTORICAL_RESULT', presentation_status: 'not_materialized',
      result: { stream_id: 'stream', cutoff: '2026-11-20T07:00:00Z', through: '2026-11-20' },
      trade_snapshot: 'snapshot',
      actions: [{ kind: 'BUILD', signal_id: 'entry', bar_end: '2026-11-20T07:00:00Z', physical_contract: product.toUpperCase() + '2701', calculation_segment_id: 'calc' }],
      reference_trades: [{
        reference_trade_id: 'trade', status: 'CLOSED', entry_action_id: 'entry:open', calculation_segment_id: 'calc',
        physical_contract: product.toUpperCase() + '2701', entry_bar_end: '2026-11-20T07:00:00Z',
        entry_trading_day: '2026-11-20', entry_reference_price: '1500', reference_return: '2',
      }],
    } })
  })

  await page.goto('/strategies/newow_trend?tab=signals&product=rb&frequency=1d')
  await expect(page.getByLabel('品种', { exact: false })).toHaveValue('rb')
  await expect(page.getByRole('cell', { name: 'RB2701' })).toBeVisible()
  await page.getByRole('button', { name: '查看依据' }).click()
  await page.getByRole('button', { name: /查看关联参考交易/ }).click()
  const endpoint = page.getByRole('link', { name: '查看建仓 K 线' })
  await expect(endpoint).toHaveAttribute('href', /ref_snapshot=snapshot/)
  await expect(page.getByText('+2%', { exact: false })).toBeVisible()
  await page.keyboard.press('Escape')
  await expect(endpoint).toHaveCount(0)

  await page.getByLabel('品种', { exact: false }).selectOption('jm')
  await expect(page.getByRole('cell', { name: 'JM2701' })).toBeVisible()
  await page.goBack()
  await expect(page.getByRole('cell', { name: 'RB2701' })).toBeVisible()
  await page.getByRole('combobox', { name: '周期' }).selectOption('60m')
  await expect(page.getByLabel('品种', { exact: false })).toHaveValue('rb')
  await expect(page).toHaveURL(/product=rb/)
  await page.getByRole('combobox', { name: '周期' }).selectOption('5m')
  await expect(page.getByLabel('品种', { exact: false })).toHaveValue('jm')
  await page.getByRole('link', { name: /← 策略库/ }).click()
  await page.getByRole('button', { name: '对照表' }).click()
  await page.getByRole('searchbox', { name: '搜索策略' }).fill('苏冰')
  await expect(page.getByRole('row', { name: /苏冰/ })).toBeVisible()
  await expect(page.getByRole('row', { name: /牛哇趋势/ })).toHaveCount(0)
})

test('switching strategy during a pending read keeps only the selected source', async ({ page }) => {
  let finish
  let started
  const pending = new Promise(resolve => { finish = resolve })
  const requested = new Promise(resolve => { started = resolve })
  await page.route('**/api/v1/strategies**', async route => {
    const [, , , , id, view] = new URL(route.request().url()).pathname.split('/')
    if (!id) return route.fulfill({ json: { version: 'test', items: fixtures } })
    if (id === 'runtime') return route.fulfill({ status: 503 })
    if (!view) {
      return route.fulfill({ json: { strategy: fixtures.find(item => item.strategy_id === id), source: '目录', capability: { '1d': ['jm'] } } })
    }
    if (id === 'newow_trend' && view === 'evidence') {
      started()
      await pending
      await route.fulfill({ json: { source: '旧策略结果', status: 'PUBLISHED' } }).catch(() => {})
      return
    }
    return route.fulfill({ json: { source: '当前策略结果', status: 'HISTORICAL_RESULT' } })
  })
  try {
    await page.goto('/strategies/newow_trend')
    await requested
    await page.getByRole('combobox', { name: '策略', exact: true }).selectOption('subing_portfolio')
    await page.getByRole('link', { name: '历史表现', exact: true }).click()
    await expect(page.getByRole('link', { name: /打开历史回放/ })).toHaveAttribute('href', '/research/subing-decision?mode=history')
    await expect(page.getByText(/当前策略结果/)).toHaveCount(0)
    finish()
    await expect(page.getByText('旧策略结果')).toHaveCount(0)
    await page.setViewportSize({ width: 390, height: 844 })
    await page.getByRole('link', { name: /← 策略库/ }).click()
    await expect(page.getByRole('link', { name: '苏冰', exact: true })).toBeVisible()
    await page.getByRole('button', { name: '对照表' }).click()
    await expect(page.getByRole('row', { name: /苏冰/ })).toBeVisible()
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(390)
  } finally {
    finish()
  }
})

test('history filters, pages and locates trades within the same archive snapshot', async ({ page }) => {
  const strategy = fixtures[0]
  const cutoff = '2026-11-20T07:00:00Z'
  const since = '2026-11-01'
  const through = '2026-11-20'
  await page.route('**/api/v1/strategies**', async route => {
    const [, , , , id, view] = new URL(route.request().url()).pathname.split('/')
    if (!id) return route.fulfill({ json: { version: 'test', items: [strategy] } })
    if (id === 'runtime') return route.fulfill({ json: { domains: {} } })
    if (!view) return route.fulfill({ json: { strategy, source: '目录', capability: { '60m': ['jm'] } } })
    if (view === 'bindings') return route.fulfill({ json: { source: '绑定', status: 'REGISTERED' } })
    return route.fulfill({ json: { source: '归档', status: 'HISTORICAL_RESULT',
      result: { stream_id: 'archive', since, through, cutoff, revision_id: 'v1', seq: 4 }, reference_trades: [] } })
  })
  const queries = []
  await page.route('**/api/v1/reference-trading/streams/archive/**', route => {
    const url = new URL(route.request().url())
    const query = Object.fromEntries(url.searchParams)
    queries.push(query)
    const window = { since: query.since, through: query.through }
    if (url.pathname.endsWith('/summary')) return route.fulfill({ json: {
      snapshot: 'signed', closed_count: 5, open_count: 1, interrupted_count: 2,
      win_rate_pct: '60', mean_return_pct: '2.5', sum_return_percentage_points: '12.5',
    } })
    const next = query.cursor === 'next'
    return route.fulfill({ json: {
      items: [{ reference_trade_id: next ? 'second-trade' : 'first-trade', status: 'CLOSED',
        public_reference_trade_id: next ? '第二页交易' : '第一页交易', physical_contract: next ? 'JM2609' : 'JM2701',
        entry_bar_end: cutoff, entry_trading_day: through, entry_action_id: 'action', entry_reference_price: '1500',
        exit_bar_end: cutoff, exit_trading_day: through, exit_action_id: 'exit', exit_reference_price: '1510', reference_return: '0.66' }],
      snapshot: 'signed', revision_id: 'v1', seq: 4, window, cutoff, next_cursor: next ? null : 'next',
      coverage: { complete_window_proven: false },
    } })
  })
  await page.goto('/strategies/newow_trend?tab=trades&product=jm&frequency=60m')
  await page.getByRole('button', { name: '查阅历史归档' }).click()
  await page.getByLabel('开始交易日').fill(since)
  await page.getByLabel('结束交易日').fill(through)
  await page.getByRole('button', { name: '查询归档' }).click()
  await expect(page.getByText('第 1 页', { exact: true })).toBeVisible()
  await page.getByRole('button', { name: '下一页' }).click()
  await expect(page.getByText('第 2 页', { exact: true })).toBeVisible()
  expect(queries.at(-1)).toMatchObject({ snapshot: 'signed', since, through, cursor: 'next' })
  await page.getByRole('button', { name: '查看归档配对' }).click()
  const endpoint = page.getByRole('link', { name: '查看建仓 K 线' })
  await expect(endpoint).toHaveAttribute('href', /ref_trade=second-trade/)
  await expect(endpoint).toHaveAttribute('href', /ref_since=2026-11-01/)
  await expect(endpoint).toHaveAttribute('href', /ref_cursor=next/)
  await page.keyboard.press('Escape')
  await page.goto('/strategies/newow_trend?tab=detail&section=performance&product=jm&frequency=60m')
  await page.getByLabel('开始交易日').fill(since)
  await page.getByRole('button', { name: '查询归档' }).click()
  await expect(page.getByText('12.50 pp')).toBeVisible()
  expect(queries.at(-1)).toMatchObject({ snapshot: 'signed', since, through })
})

test('shows exact experimental members and separately registered research evidence', async ({ page }) => {
  const strategy = fixtures[0]
  const experimentId = 'a'.repeat(32)
  const memberId = experimentId + ':0:comparison:2'
  const stamp = '2026-11-20T09:00:00+08:00'
  await page.route('**/api/v1/strategies**', async route => {
    const [, , , , id, view] = new URL(route.request().url()).pathname.split('/')
    if (!id) return route.fulfill({ json: { version: 'test', items: [strategy] } })
    if (id === 'runtime') return route.fulfill({ json: { domains: {} } })
    if (!view) return route.fulfill({ json: { strategy, source: '目录', capability: { '60m': ['jm'] } } })
    if (view === 'research-records') return route.fulfill({ json: {
      source: '记录登记',
      reviews: [{ strategy_id: id, experiment_id: experimentId, member_id: memberId,
        review_id: 'r1', reviewed_at: stamp, reviewer: 'owner', decision: 'CONTINUE_RESEARCH', reason: '继续独立窗口验证' }],
      shadow: [{ strategy_id: id, evidence_id: 's1', run_id: 'shadow1', formula_version: 'v1', profile_id: 'p1',
        source: '观察档案', source_sha256: 'b'.repeat(64), since: '2026-11-05', through: '2026-11-19',
        recorded_at: stamp, outcome: 'INSUFFICIENT', note: '观察样本不足' }],
    } })
    return route.fulfill({ json: { source: '归档', status: 'NOT_PUBLISHED' } })
  })
  await page.route('**/api/v1/backtests/**', route => {
    const url = new URL(route.request().url())
    if (url.pathname.endsWith('/runs')) return route.fulfill({ json: { items: [], total: 0 } })
    const overview = { experiment_id: experimentId, kind: 'comparison', status: 'SUCCEEDED', updated_at: stamp }
    if (url.pathname.endsWith('/experiments')) return route.fulfill({ json: { items: [overview], total: 1 } })
    return route.fulfill({ json: { ...overview, members: [
      { member_id: memberId, phase: 'comparison', run_id: 'run1', status: 'SUCCEEDED',
        research_config: { strategy_id: strategy.strategy_id, formula_version: 'v1', profile_id: 'p1',
          product: 'jm', signal_frequency: '60m', start: '2026-11-01', end: '2026-11-20' } },
      { member_id: 'unrelated', phase: 'comparison', status: 'SUCCEEDED', research_config: { strategy_id: 'different', product: 'rb' } },
    ] } })
  })
  await page.goto('/strategies/newow_trend?tab=versions')
  await page.getByRole('button', { name: '验证记录' }).click()
  await expect(page.getByText(/证据不足 · 2026-11-05/)).toBeVisible()
  await page.getByText(/证据不足 · 2026-11-05/).click()
  await expect(page.getByText('观察样本不足', { exact: true })).toBeVisible()
  await page.getByRole('button', { name: '候选记录' }).click()
  await page.getByText(/JM · 60m · 提交比较/).click()
  await expect(page.getByRole('link', { name: '查看 Run' })).toHaveAttribute('href', /run1/)
  await page.getByText(/继续研究 ·/).click()
  await expect(page.getByText('继续独立窗口验证', { exact: true })).toBeVisible()
  await expect(page.getByText('unrelated', { exact: true })).toHaveCount(0)
})

test('strategy cards link to audited Paper, separate incomplete accounts and keep history independent', async ({ page }) => {
  const strategy = { strategy_id: 'htdy_60m', name: '火天大有 60m', domain:'htdy', dependencies:[], lifecycle:'ACTIVE' }
  await page.route('**/api/v1/strategies**', route => {
    const path = new URL(route.request().url()).pathname
    if (path.endsWith('/strategies')) return route.fulfill({ json:{ items:[strategy] } })
    if (path.endsWith('/runtime')) return route.fulfill({ json:{ domains:{} } })
    if (path.endsWith('/prefix32')) return route.fulfill({ json:{
      status:'HISTORICAL_RESULT', study:'htdy60-43-3y-20261215', start:'2023-12-03', first_settlement:'2023-12-04', end:'2026-12-02',
      items:[{ product:'zn', label:'沪锌', status:'COMPLETE',
        primary:{run_id:'primary', net_pnl:'99', max_drawdown_pct:'2', closed:1},
        stress:{run_id:'stress', net_pnl:'-73', max_drawdown_pct:'3', closed:2} }],
    } })
    return route.fulfill({ json:{ strategy, capability:{'60m':null}, status:'NOT_CONFIGURED' } })
  })
  let mismatch = false
  await page.route('**/api/v1/simulations/htdy-paper/**', route => {
    const url = new URL(route.request().url())
    const id = url.pathname.split('/').pop()
    const entry = { contract:'ZN2701', price:'100', signed_quantity:1, trading_day:'2026-12-17', fill_at:'2026-12-17T01:05:00Z', fee:'3' }
    const exit = { ...entry, price:'110', signed_quantity:-1, fill_at:'2026-12-17T01:06:00Z' }
    return route.fulfill({ json:{
      account:mismatch ? 'A' : id, source:'HTDY_LOCAL_PAPER', run_id:'first',
      trading_day:'2026-12-17', capital:'200000', frequencies:{zn:'5m'}, valuation:'SETTLEMENT', fill_count:2,
      positions:[], metrics:{ equity:'200044', net:'44', return_pct:'0.022' },
      example:url.searchParams.get('include_example') ? { entry, exit, net:'44', points:[entry,exit].map(f=>({at:f.fill_at,close:f.price})) } : null,
    } })
  })
  await page.goto('/strategies')
  await page.getByRole('link', { name:'火天大有', exact:true }).click()
  await expect(page.getByText('四品种如何分配仓位？')).toBeVisible()
  await page.getByRole('link',{ name:'图解交易' }).click()
  await expect(page.getByRole('img',{ name:/ZN2701/ })).toBeVisible()
  await page.setViewportSize({ width: 390, height: 844 })
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(390)
  await page.getByRole('button',{ name:'卖出平今' }).click()
  await expect(page.getByText(/成交价 110/)).toBeVisible()
  await page.getByRole('link',{ name:'历史表现', exact:true }).click()
  await expect(page.getByText('+99.00')).toBeVisible()
  await page.getByRole('button',{ name:/单边 2 跳/ }).click()
  await expect(page.getByText('-73.00')).toBeVisible()
  await page.getByRole('link',{ name:'模拟表现' }).click()
  await expect(page.getByText('账本读取或核验失败')).toHaveCount(0)
  await expect(page.getByRole('button',{ name:'B_SECTOR' })).toHaveCount(0)
  await expect(page.getByRole('button',{ name:'B', exact:true })).toHaveCount(0)
  await expect(page.getByRole('link',{ name:/成交 ↗/ })).toHaveAttribute('href',/source=htdy-paper&account=FOUR644&view=fills/)
  await expect(page.getByText('+44.00')).toHaveCount(1)
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(390)
  mismatch = true
  await page.getByRole('button',{ name:'刷新', exact:true }).click()
  await expect(page.getByText(/账本读取或核验失败/)).toBeVisible()
  await expect(page.getByText('+44.00')).toHaveCount(0)
})

test('offline strategy bookmarks cannot open an archive or select a different strategy', async ({ page }) => {
  const ids = ['bd_dual_tranche', 'luyao_price_action', 'luyao_mechanical', 'bd_luyao']
  const stale = ids.map(strategy_id => ({ strategy_id, name: strategy_id, domain: strategy_id }))
  const detailReads = []
  await page.route('**/api/v1/strategies**', route => {
    const [, path] = new URL(route.request().url()).pathname.split('/strategies')
    if (!path) return route.fulfill({ json: { version: 'test', items: [...stale, ...fixtures] } })
    if (path === '/runtime') return route.fulfill({ json: { domains: {} } })
    detailReads.push(path)
    return route.fulfill({ status: 404 })
  })
  for (const id of ids) {
    await page.goto('/strategies/' + id)
    await expect(page.getByText('策略不存在')).toBeVisible()
    await expect(page.getByLabel('策略详情')).toHaveCount(0)
    await expect(page.locator('a[href*="/backtests?"]')).toHaveCount(1)
    await expect(page.locator('a[href*="/backtests?"]')).toHaveAttribute('href', '/backtests?view=experiments')
    await expect(page.locator('.strategy-center a[href*="/backtests"]')).toHaveCount(0)
    expect(new URL(page.url()).pathname).toBe('/strategies/' + id)
  }
  expect(detailReads).toEqual([])
})
