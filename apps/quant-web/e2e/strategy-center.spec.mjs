import { test, expect } from '@playwright/test'

test('opens the strategy directory and preserves domain evidence during partial failure', async ({ page }) => {
  const definitions = [
    ['newow_trend', 'newow', '趋势', 'BASE', []],
    ['newow_oscillation', 'newow', '震荡', 'BASE', []],
    ['newow_main_rise', 'newow', '主升浪', 'BASE', []],
    ['newow_dual_fusion', 'newow', '双策略融合', 'COMPOSITE', ['newow_trend', 'newow_oscillation']],
    ['bd_luyao', 'bd_luyao', 'BD 路遥趋势策略', 'DOMAIN_STRATEGY', []],
    ['htdy_60m', 'htdy', '火天大有 60m', 'DOMAIN_STRATEGY', []],
    ['subing_v5', 'subing', '苏冰 V5', 'DOMAIN_STRATEGY', []],
  ].map(([strategy_id, domain, name, kind, dependencies]) => ({
    strategy_id, domain, name, kind, dependencies, description: name, lifecycle: ['bd_luyao', 'subing'].includes(domain) ? 'RESEARCH' : 'ACTIVE',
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
        bd_luyao: status('RESEARCH_ONLY', '历史研究'),
        htdy: status('STALE', 'TQKQ simulation monitor', { readback_status: 'stale' }),
        subing: status('UNAVAILABLE', '历史研究', { diagnostic: 'SOURCE_TIMEOUT' }),
      } } })
    }
    const strategy = definitions.find(item => item.strategy_id === id)
    if (id === 'subing_v5') {
      if (!resource) return route.fulfill({ json: { strategy, source: '回测中心', capability: { '15m': null },
        research_notes: ['空头要求此前已确认的牛哇 60 分钟趋势为蓝色。'] } })
      if (resource === 'evidence') return route.fulfill({ json: status('HISTORICAL_RESULT', '回测中心', { items: [
        { product: 'jm', label: '焦煤 · JM', start: '2023-01-03', end: '2024-03-29', status: 'COMPLETE',
          primary: { slippage_ticks: 1, run_id: 'one-tick', closed: 29, open: 0, net_pnl: '36261.31', max_drawdown_pct: '2.37' },
          stress: { slippage_ticks: 2, run_id: 'two-tick', closed: 29, open: 0, net_pnl: '29301.48', max_drawdown_pct: '2.63' } },
        { product: 'lc', label: '碳酸锂 · LC', start: '2024-01-03', end: '2025-03-29', status: 'ROLL_EXIT_UNFILLED' },
      ] }) })
      return route.fulfill({ json: status('RESEARCH_ONLY', '回测中心') })
    }
    if (id === 'bd_luyao') {
      if (!resource) return route.fulfill({ json: { strategy, source: '历史研究',
        capability: { '30m': ['rb', 'ur', 'i', 'jm'] }, research_notes: ['已确认形态的突破与回踩'] } })
      if (resource === 'evidence') return route.fulfill({ json: status('HISTORICAL_RESULT', '历史研究', { study: {
        study: 'bd_luyao_v1', start: '2025-11-01', end: '2026-10-31', items: [
          { product: 'jm', stage: 'F', direction: 'BOTH', slippage_ticks: 1, status: 'COMPLETE',
            net_pnl: '555.23', linked: true, run_id: 'fusion' },
          { product: 'rb', stage: 'C', direction: 'BOTH', slippage_ticks: 2, status: 'BLOCKED', reason: 'MISSING_INPUT' },
        ] } }) })
      if (resource === 'archive') return route.fulfill({ json: status('RESEARCH_SAMPLE', '历史形态观察', { samples: [{
        physical_contract: 'AP2701', segment_id: 'sample', since: '2026-11-02', through: '2026-11-30',
        bars: 168, warmup_bars: 288, source_revision: 'sample-revision', setups: [{
          pattern_id: 'test', kind: 'double_bottom', trigger: 'BREAKOUT', side: 'LONG', available_at: stamp, reference_price: '6000.0',
        }],
      }], intraday_research: { status: 'UNAVAILABLE' } }) })
      return route.fulfill({ json: status('RESEARCH_ONLY', '路遥形态研究') })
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
  await page.getByRole('link', { name: '策略中心', exact: true }).click()
  const directory = page.getByLabel('策略目录')
  await expect(directory.getByRole('article')).toHaveCount(7)
  await expect(directory.getByText('2 个品种 · 1 个完成')).toBeVisible()
  await page.getByRole('button', { name: '对照表' }).click()
  await expect(directory.getByRole('link')).toHaveCount(7)
  await expect(directory.getByRole('link', { name: '苏冰 V5' })).toHaveCount(1)
  await expect(directory.getByText(/共享 Paper|15 品种共享/)).toHaveCount(0)
  await expect(directory.getByText('读取失败')).toBeVisible()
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
  await expect(detail.getByText(/SimNow · shared.*已停止.*JM2701/)).toBeVisible()
  await detail.getByRole('link', { name: '策略介绍' }).click()
  await detail.getByRole('combobox', { name: '策略', exact: true }).selectOption('subing_v5')
  await detail.getByRole('link', { name: '查看分品种回测' }).click()
  await expect(detail.getByRole('row', { name: /焦煤.*1 跳.*2.37%/ })).toBeVisible()
  await expect(detail.getByText('2.63%')).toHaveCount(0)
  await detail.getByRole('checkbox', { name: /2 跳压力测试/ }).check()
  await expect(detail.getByRole('row', { name: /焦煤.*2 跳.*2.63%/ })).toBeVisible()
  await detail.getByText(/未完成的 1 个品种/).click()
  await expect(detail.getByText(/碳酸锂.*换月未平旧仓/)).toBeVisible()
  await detail.getByText('技术详情').click()
  await detail.getByRole('link', { name: '策略逻辑' }).click()
  await expect(detail.getByText(/牛哇 60 分钟趋势为蓝色/)).toBeVisible()
  await detail.getByRole('link', { name: '运行状态' }).click()
  await expect(detail.getByText(/SimNow|共享 Paper/)).toHaveCount(0)
  await detail.getByRole('link', { name: '策略介绍' }).click()
  await detail.getByRole('combobox', { name: '策略', exact: true }).selectOption('bd_luyao')
  await expect(detail.getByText('研究策略')).toBeVisible()
  await expect(detail.getByRole('link', { name: '新建融合策略回测' })).toHaveAttribute('href', /view=new.*strategy=bd_luyao.*frequency=30m/)
  await detail.getByText('技术详情').click()
  await detail.getByRole('link', { name: '品种与周期' }).click()
  await expect(detail.getByText('支持品种 · RB / UR / I / JM')).toBeVisible()
  await detail.getByRole('link', { name: '策略逻辑' }).click()
  await expect(detail.getByText('已确认形态的突破与回踩')).toBeVisible()
  await detail.getByRole('link', { name: '历史表现', exact:true }).click()
  const comparison = detail.getByRole('region', { name: 'BD 路遥分步对照' })
  await expect(comparison.getByRole('row', { name: /焦煤.*555.23/ })).toBeVisible()
  await expect(comparison.getByRole('link', { name: '逐笔复盘' })).toHaveAttribute('href', /backtests\/fusion/)
  await comparison.getByLabel('方案').selectOption('C')
  await comparison.getByLabel('单边滑点').selectOption('2')
  await expect(comparison.getByText(/受阻.*MISSING_INPUT/)).toBeVisible()
  await comparison.getByText('原路遥形态与分时研究样本').click()
  await expect(detail.getByRole('row', { name: /双底.*已突破.*6000/ })).toBeVisible()
  await expect(detail.getByText('分时样本暂不可读。')).toBeVisible()
  expect(seen.every(method => method === 'GET')).toBe(true)
})

const fixtures = [
  { strategy_id: 'newow_trend', domain: 'newow', name: '趋势', kind: 'BASE', owner_key: 'trend' },
  { strategy_id: 'bd_luyao', domain: 'bd_luyao', name: 'BD 路遥趋势策略', kind: 'DOMAIN_STRATEGY', owner_key: 'bd_luyao', lifecycle: 'RESEARCH' },
].map(item => ({ lifecycle: 'ACTIVE', dependencies: [], description: item.name, ...item }))

test('strategy navigation retains scope and archived reference endpoint identity', async ({ page }) => {
  await page.route('**/api/v1/strategies**', async route => {
    const url = new URL(route.request().url())
    const [, , , , id, view] = url.pathname.split('/')
    const item = fixtures.find(value => value.strategy_id === id)
    if (!id) return route.fulfill({ json: { version: 'test', items: fixtures } })
    if (id === 'runtime') return route.fulfill({ json: { domains: { bd_luyao: { status: 'RESEARCH_ONLY' } } } })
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
  await page.getByRole('link', { name: /策略库/ }).click()
  await page.getByRole('button', { name: '对照表' }).click()
  await page.getByRole('searchbox', { name: '搜索策略' }).fill('BD')
  await expect(page.getByRole('row', { name: /BD 路遥趋势策略/ })).toBeVisible()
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
    return route.fulfill({ json: { source: '当前策略结果', status: 'HISTORICAL_RESULT', run_id: 'bd-test-run' } })
  })
  try {
    await page.goto('/strategies/newow_trend')
    await requested
    await page.getByRole('combobox', { name: '策略', exact: true }).selectOption('bd_luyao')
    await page.getByRole('link', { name: '历史表现', exact: true }).click()
    await expect(page.getByRole('link', { name: '查看最近成功的历史回测' })).toHaveAttribute('href', /bd-test-run/)
    finish()
    await expect(page.getByText('旧策略结果')).toHaveCount(0)
    await page.setViewportSize({ width: 390, height: 844 })
    await page.getByRole('link', { name: /策略库/ }).click()
    await expect(page.getByRole('link', { name: 'BD 路遥', exact: true })).toBeVisible()
    await page.getByRole('button', { name: '对照表' }).click()
    await expect(page.getByRole('row', { name: /BD 路遥趋势策略/ })).toBeVisible()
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
      account:id === 'A' ? 'invalid' : id, source:'HTDY_LOCAL_PAPER', run_id:mismatch && id === 'B_SECTOR' ? 'other' : 'first',
      trading_day:'2026-12-17', capital:'200000', frequencies:{zn:'5m'}, valuation:'SETTLEMENT', fill_count:2,
      positions:[], metrics:{ equity:'200044', net:'44', return_pct:'0.022' },
      example:url.searchParams.get('include_example') ? { entry, exit, net:'44', points:[entry,exit].map(f=>({at:f.fill_at,close:f.price})) } : null,
    } })
  })
  await page.goto('/strategies')
  await page.getByRole('link', { name:'火天大有', exact:true }).click()
  await expect(page.getByText('为什么分成三个账户？')).toBeVisible()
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
  await expect(page.getByText('账本读取或核验失败')).toBeVisible()
  await page.getByRole('button',{ name:'B_SECTOR' }).click()
  await expect(page.getByRole('link',{ name:/成交 ↗/ })).toHaveAttribute('href',/source=htdy-paper&account=B_SECTOR&view=fills/)
  await expect(page.getByText('+44.00')).toHaveCount(2)
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(390)
  mismatch = true
  await page.getByRole('button',{ name:'刷新', exact:true }).click()
  await expect(page.getByText(/暂停对照/)).toBeVisible()
  await expect(page.getByText('+44.00')).toHaveCount(0)
})
