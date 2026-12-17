import { expect, test } from '@playwright/test'

const config = {
  strategy_id: 'newow_trend', product: 'FU', contract: 'FU2603', signal_frequency: '5m',
  formula_version: 'trend-v1', profile_id: 'profile-v1', warmup_start: '2026-01-05',
  start: '2026-02-02', end: '2026-02-03', initial_capital: '100000',
}
const run = (run_id, status = 'SUCCEEDED') => ({
  config, run_id, status, created_at: '2026-11-28T11:00:00+08:00',
  updated_at: '2026-11-28T11:01:00+08:00', phase: 'PUBLISHED', qualification: 'TRIAL',
  summary: { metrics: { net_return: { value: '0.012', definition: '扣费后的结算权益变化' } } },
})
const trade = {
  trade_id: 'trade-A', contract: 'FU2603', direction: 'LONG', quantity: 1,
  entry_at: '2026-02-02T09:06:00+08:00', entry_price: '2800', entry_signal_id: 'signal-A',
  status: 'OPEN', unrealized_pnl: '35', fees: '3',
}

test('keeps the open result and its Quant Chart replay bound to the selected Run', async ({ page }, testInfo) => {
  const requests = []
  let recent = ['A']
  await page.route('**/api/v1/backtests/**', async route => {
    const { pathname, searchParams } = new URL(route.request().url())
    const path = pathname.replace('/api/v1/backtests', '')
    requests.push([route.request().method(), path, searchParams.get('offset')])
    if (path === '/eligibility' || path === '/templates' || path === '/experiments') return route.fulfill({ json: { items: [] } })
    if (path === '/runs') return route.fulfill({ json: {
      items: recent.map(id => run(id)), total: recent.length, counts: { SUCCEEDED: recent.length },
      latest_attempt: run(recent[0]), latest_success: run(recent[0]),
    } })
    if (path === '/runs/A/events') return route.fulfill({ json: { run_id: 'A', items: [] } })
    if (path === '/runs/A') return route.fulfill({ json: run('A') })
    if (path === '/runs/A/equity') return route.fulfill({ json: { run_id: 'A', total: 2, items: [
      { at: '2026-02-02T15:00:00+08:00', equity: '100000', trading_day: '2026-02-02' },
      { at: '2026-02-03T15:00:00+08:00', equity: '101200', trading_day: '2026-02-03' },
    ] } })
    if (path === '/runs/A/trades') return route.fulfill({ json: {
      run_id: 'A', total: 51,
      items: [searchParams.get('offset') === '50' ? trade : { ...trade, trade_id: 'trade-first', unrealized_pnl: '29' }],
    } })
    if (path === '/runs/A/replay/trade-A') return route.fulfill({ json: {
      available: true, run_id: 'A', contract: 'FU2603', frequency: '5m', revision: 'plus-frozen-A',
      trade, bars: [
        { at: '2026-02-02T09:05:00+08:00', open: '2808', high: '2810', low: '2800', close: '2803' },
        { at: '2026-02-02T09:10:00+08:00', open: '2803', high: '2807', low: '2798', close: '2805' },
      ],
      markers: [{ at: '2026-02-02T09:10:00+08:00', kind: 'ENTRY', price: '2800', trade_id: 'trade-A' }],
      native_fills: [{
        native_trade_id: 'native-A', signal_id: 'signal-A', position_effect: 'OPEN', price: '2800', fee: '3',
        native_order_at: '2026-02-02T09:06:00+08:00', modeled_fill_at: '2026-02-02T09:06:00+08:00',
        native_fill_at: '2026-02-02T09:07:00+08:00',
      }],
      attempts: [{
        signal_id: 'signal-A', signal_bar_end: '2026-02-02T09:05:00+08:00', signal_available_at: '2026-02-02T09:05:02+08:00',
      }],
    } })
    return route.fulfill({ status: 404, json: {detail: {code: 'NOT_FOUND'}} })
  })

  await page.goto('/backtests')
  const workbench = page.getByRole('main')
  await expect(workbench.getByRole('heading', { name: '回测中心', exact: true })).toBeVisible()
  await workbench.getByRole('link', { name: 'A', exact: true }).first().click()
  await expect(page.getByRole('img', { name: '本 Run 的资金曲线' })).toBeVisible()
  await page.getByRole('button', { name: '资金曲线与结算' }).click()
  await expect(page.getByRole('button', { name: '查看结算' })).toHaveCount(2)
  await page.getByRole('button', { name: '交易与回放' }).click()
  await expect(page.getByRole('button', { name: 'trade-first' })).toBeVisible()
  recent = ['B', 'A']
  await page.getByRole('button', { name: '下一页' }).click()
  await page.getByRole('button', { name: 'trade-A' }).click()
  await expect(page.getByRole('img', { name: '同 Run 的成交回放' })).toBeVisible()
  await expect(page.locator('.backtest-chart canvas').first()).toBeVisible()
  await expect(page.getByText('plus-frozen-A', { exact: true })).toBeVisible()
  await expect(page.getByText('未实现盈亏', { exact: true }).last()).toBeVisible()
  const clocks = page.getByRole('table', { name: '成交时钟与对账' })
  await expect(clocks.getByText('2026-02-02T09:05:02+08:00', { exact: true })).toBeVisible()
  await expect(clocks.getByText('2026-02-02T09:06:00+08:00', { exact: true })).toHaveCount(2)
  await expect(clocks.getByText('2026-02-02T09:07:00+08:00', { exact: true })).toBeVisible()
  await clocks.scrollIntoViewIfNeeded()
  await page.screenshot({ path: testInfo.outputPath('backtest-results.png') })
  expect(requests.some(([, path, offset]) => path === '/runs/A/trades' && offset === '50')).toBe(true)
  expect(requests.every(([method]) => method === 'GET')).toBe(true)
  expect(requests.some(([, path]) => path.startsWith('/runs/B'))).toBe(false)
})

test('diagnoses strategy eligibility and submits a frozen historical configuration through the native entry', async ({ page }) => {
  const entries = [
    ['newow_trend', '牛哇趋势', 'TRIAL', 'FU 已核验试验'],
    ['newow_oscillation', '牛哇震荡', 'UNVERIFIED', '同 Bar 执行待核验'],
    ['newow_main_rise', '牛哇主升浪', 'UNVERIFIED', '减仓政策待核验'],
    ['newow_dual_fusion', '牛哇双策略', 'UNVERIFIED', '合成政策待核验'],
    ['htdy_60m', '火天大有 60m', 'BLOCKED', '回看重绘'],
    ['subing_v5', '苏冰 V5', 'UNAVAILABLE', 'SUBING_V5_RESEARCH_ONLY'],
  ]
  let firstRequest
  let submitted
  await page.route('**/api/v1/backtests/**', async route => {
    const path = new URL(route.request().url()).pathname.replace('/api/v1/backtests', '')
    if (path === '/eligibility') return route.fulfill({ json: { items: entries.map(([strategy_id, label, status, reason]) => ({
      strategy_id, label, status, reason, ...(strategy_id === 'newow_trend' ? {
        product: 'FU', signal_frequency: '5m', execution_frequency: '1m', formula_version: 'trend-v1', profile_id: 'profile-v1',
        research_parameters: { execution_delay_minutes: { min: 0, max: 3, default: 0 } },
      } : {}),
    })).concat([
      { strategy_id: 'bd_luyao', label: 'BD 路遥趋势策略', status: 'TRIAL', product: 'rb', signal_frequency: '30m',
        reason: 'PLUS_INPUT_AND_EXECUTION_COVERAGE_REQUIRED' },
      { strategy_id: 'bd_luyao', label: 'BD 路遥趋势策略', status: 'UNAVAILABLE', product: 'i', signal_frequency: '30m',
        reason: 'PLUS_POINT_IN_TIME_TRADING_PARAMETERS_UNAVAILABLE' },
    ]) } })
    if (path === '/templates') return route.fulfill({ json: { items: [] } })
    if (path === '/runs' && route.request().method() === 'POST') {
      if (!firstRequest) {
        firstRequest = route.request().postDataJSON()
        return route.abort('failed')
      }
      submitted = route.request().postDataJSON()
      return route.fulfill({ status: 202, json: run('new-run', 'QUEUED') })
    }
    if (path === '/runs') return route.fulfill({ json: { items: [], total: 0, counts: {} } })
    if (path === '/runs/new-run/events') return route.fulfill({ json: { run_id: 'new-run', items: [] } })
    if (path === '/runs/new-run') return route.fulfill({ json: run('new-run', 'QUEUED') })
    return route.fulfill({ status: 404, json: {detail: {code: 'NOT_FOUND'}} })
  })

  await page.goto('/backtests?view=config&strategy=newow_trend')
  await expect(page.getByLabel('回测接入资格').getByRole('row')).toHaveCount(9)
  const evaluationDate = page.getByLabel('评价开始')
  await expect(evaluationDate).toHaveAttribute('type', 'date')
  await expect(evaluationDate).toHaveCSS('color-scheme', 'dark')
  await expect(evaluationDate).toHaveCSS('border-color', 'rgb(117, 137, 160)')
  await expect(evaluationDate).toHaveCSS('border-radius', '6px')
  await evaluationDate.focus()
  await expect(evaluationDate).toHaveCSS('outline-color', 'rgb(142, 180, 253)')
  const strategy = page.getByRole('combobox', { name: '策略', exact: true })
  await expect(strategy.getByRole('option', { name: /BD 双仓趋势|路遥机械/ })).toHaveCount(0)
  await expect(page.locator('a[href*="view=new"][href*="strategy=bd_luyao"][href*="product=rb"]')).toHaveCount(1)
  await strategy.selectOption('newow_trend')
  await expect(page.getByText('回看重绘', { exact: true })).toBeVisible()
  async function fillConfig() {
    await page.getByLabel('物理合约').fill('FU2603')
    await page.getByLabel('预热开始').fill('2026-01-05')
    await page.getByLabel('评价开始').fill('2026-02-02')
    await page.getByLabel('评价结束').fill('2026-02-03')
  }
  await fillConfig()
  const delay = page.getByLabel('执行延迟（分钟）')
  await expect(delay).toHaveValue('0')
  await expect(delay.getByRole('option')).toHaveText(['0', '1', '2', '3'])
  await delay.selectOption('3')
  await page.getByRole('button', { name: '提交回测' }).click()
  await expect(page.getByRole('alert')).toContainText('提交结果未确认')
  await page.reload()
  await fillConfig()
  await delay.selectOption('3')
  await page.getByRole('button', { name: '提交回测' }).click()
  await expect(page).toHaveURL(/\/backtests\/new-run/)
  expect(submitted).toEqual(firstRequest)
  expect(submitted.config).toMatchObject({ ...config, parameters: { execution_delay_minutes: 3 } })
})

test('submits fixed OOS windows and reads the selected fold and member Run', async ({ page }) => {
  const fold = {
    train_warmup_start: '2026-01-05', train_start: '2026-02-02', train_end: '2026-02-03',
    test_warmup_start: '2026-01-06', test_start: '2026-02-04', test_end: '2026-02-05',
  }
  const definition = [
    { template_id: 'base', name: '原始成本', config },
    { template_id: 'delayed', name: '延迟两分钟', config: { ...config, parameters: { execution_delay_minutes: '2' } } },
  ]
  const experiment = { experiment_id: 'a'.repeat(32), kind: 'oos', status: 'SUCCEEDED', created_at: '2026-11-28T11:00:00+08:00' }
  let submitted
  await page.route('**/api/v1/backtests/**', async route => {
    const path = new URL(route.request().url()).pathname.replace('/api/v1/backtests', '')
    if (path === '/templates') return route.fulfill({ json: { items: definition } })
    if (path === '/experiments' && route.request().method() === 'POST') {
      submitted = route.request().postDataJSON()
      return route.fulfill({ status: 202, json: experiment })
    }
    if (path === '/experiments') return route.fulfill({ json: { items: submitted ? [experiment] : [], total: Number(Boolean(submitted)) } })
    if (path === `/experiments/${experiment.experiment_id}`) return route.fulfill({ json: {
      ...experiment, definition: submitted,
      members: [{
        member_id: 'member-test', run_id: 'oos-run', phase: 'test', fold: 1,
        research_config: { ...config, start: fold.test_start, end: fold.test_end }, status: 'SUCCEEDED',
        metrics: { net_return: '0.029', max_drawdown: '0.004', trade_count: 6 },
      }],
      folds: [{
        fold: 1, selection_cutoff: '2026-02-03T18:00:00+08:00', selected_member_id: 'selected-train', test_member_id: 'member-test',
        status: 'SUCCEEDED', boundary_policy: 'settlement_mark_then_flat_start_v1', test_initial_position: 'FLAT', test_initial_equity: '100000',
      }],
    } })
    if (path === `/experiments/${experiment.experiment_id}/evidence`) return route.fulfill({ json: {
      ...experiment, metrics: { net_return: '0.029', max_drawdown: '0.004' }, run_ids: ['oos-run'], missing_folds: [],
    } })
    if (path === '/runs/oos-run/events') return route.fulfill({ json: { run_id: 'oos-run', items: [] } })
    if (path === '/runs/oos-run') return route.fulfill({ json: run('oos-run') })
    return route.fulfill({ status: 404, json: {detail: {code: 'NOT_FOUND'}} })
  })

  await page.goto('/backtests?view=validation&mode=advanced')
  await page.getByLabel('执行参数', { exact: true }).check()
  await page.getByLabel('原始成本').check()
  await page.getByLabel('延迟两分钟').check()
  await expect(page.getByText(/执行延迟 2 分钟/)).toBeVisible()
  for (const [label, key] of [
    ['训练预热', 'train_warmup_start'], ['训练开始', 'train_start'], ['训练结束', 'train_end'],
    ['测试预热', 'test_warmup_start'], ['测试开始', 'test_start'], ['测试结束', 'test_end'],
  ]) await page.getByLabel(label).fill(fold[key])
  await page.getByRole('button', { name: '冻结定义并提交' }).click()
  await expect(page.getByText('样本外证据 · 成功')).toBeVisible()
  await expect(page.getByText('selected-train', { exact: true })).toBeVisible()
  expect(submitted).toMatchObject({ kind: 'oos', axes: ['parameters'], configs: definition.map(item => item.config), folds: [fold] })
  await page.getByRole('link', { name: 'member-test', exact: true }).click()
  await expect(page).toHaveURL(/\/backtests\/oos-run/)
})

test('compares execution delays using two templates with the same formula', async ({ page }) => {
  const configs = [config, { ...config, parameters: { execution_delay_minutes: '2' } }]
  const experiment = { experiment_id: 'b'.repeat(32), kind: 'comparison', status: 'SUCCEEDED', created_at: '2026-11-28T11:00:00+08:00' }
  let submitted
  let lostKey
  await page.route('**/api/v1/backtests/**', async route => {
    const path = new URL(route.request().url()).pathname.replace('/api/v1/backtests', '')
    if (path === '/templates') return route.fulfill({ json: {
      items: configs.map((row, index) => ({ template_id: `delay-${index}`, name: index ? '延迟模板' : '基准模板', config: row })),
    } })
    if (path === '/experiments' && route.request().method() === 'POST') {
      if (!lostKey) {
        lostKey = route.request().postDataJSON().request_key
        return route.abort('failed')
      }
      submitted = route.request().postDataJSON()
      return route.fulfill({ status: 202, json: experiment })
    }
    if (path === '/experiments') return route.fulfill({ json: { items: submitted ? [experiment] : [], total: Number(Boolean(submitted)) } })
    if (path === `/experiments/${experiment.experiment_id}`) return route.fulfill({ json: {
      ...experiment, definition: submitted,
      comparison: { comparable: true, metric: 'net_return', ranked_member_ids: ['delay-1', 'delay-0'] },
      members: configs.map((row, index) => ({
        member_id: `delay-${index}`, run_id: `run-${index}`, phase: 'comparison', research_config: row, status: 'SUCCEEDED',
      })),
    } })
    return route.fulfill({ status: 404, json: { detail: { code: 'NOT_FOUND' } } })
  })
  await page.goto('/backtests?view=experiments')
  async function submit() {
    await page.getByLabel('执行参数', { exact: true }).check()
    await page.getByLabel('基准模板').check()
    await page.getByLabel('延迟模板').check()
    await page.getByRole('button', { name: '冻结定义并提交' }).click()
  }
  await submit()
  await expect(page.getByText('实验提交未确认。再次提交相同定义将沿用原请求。')).toBeVisible()
  await page.reload()
  await submit()
  await expect(page.getByText('同口径比较', { exact: true })).toBeVisible()
  await expect(page.getByRole('row').filter({ hasText: 'delay-0' }).getByRole('cell', { name: '0 分钟' })).toBeVisible()
  await expect(page.getByRole('row').filter({ hasText: 'delay-1' }).getByRole('cell', { name: '2 分钟' })).toBeVisible()
  expect(submitted).toMatchObject({ kind: 'comparison', axes: ['parameters'], configs })
  expect(submitted.folds).toBeUndefined()
  expect(submitted.request_key).toBe(lostKey)
})

test('shows a failed Plus preflight without a report or admission snapshot', async ({ page }) => {
  await page.route('**/api/v1/backtests/runs/no-rates', route => route.fulfill({ json: {
    ...run('no-rates', 'FAILED'), qualification: 'UNVERIFIED', snapshot: null, phase: 'ENGINE_STOPPED',
    diagnostic: 'PLUS_POINT_IN_TIME_TRADING_PARAMETERS_UNAVAILABLE',
  } }))
  await page.route('**/api/v1/backtests/runs/no-rates/events', route => route.fulfill({ json: { run_id: 'no-rates', items: [] } }))
  await page.goto('/backtests/no-rates')
  await expect(page.getByRole('status')).toHaveText('当前 Plus 本地数据缺少按交易日生效的手续费和保证金依据。')
  await expect(page.getByText('研究资格 未核验')).toBeVisible()
  await expect(page.getByText('提交时冻结的配置请求')).toBeVisible()
  await expect(page.getByText('引擎准入快照')).toHaveCount(0)
  await expect(page.getByRole('button', { name: '报告', exact: true })).toHaveCount(0)
  await expect(page.getByText('净累计收益', { exact: true })).toHaveCount(0)
})

test('keeps each partial fill and the old-contract valuation visible through same-Run pagination', async ({ page }) => {
  const interrupted = {
    ...trade, trade_id: 'rollover-A', status: 'ROLLOVER_INTERRUPTED', quantity: 3,
    native_entry_ids: ['open-1', 'open-2'], native_exit_ids: ['close-1'],
    net_pnl: '12', unrealized_pnl: '35', mark_price: '2807', marked_at: '2026-02-02T15:00:00+08:00',
  }
  const fill = (native_trade_id, position_effect, quantity, minute) => ({
    native_trade_id, native_order_id: 'order-' + native_trade_id, position_effect, quantity, contract: 'FU2603',
    signal_id: 'signal-' + native_trade_id, price: '2801', fee: '3',
    modeled_fill_at: `2026-02-02T09:${minute}:00+08:00`, native_fill_at: `2026-02-02T09:${minute}:30+08:00`,
  })
  const fills = [fill('open-1', 'OPEN', 1, '06'), fill('open-2', 'OPEN', 2, '07'), fill('close-1', 'CLOSE_TODAY', 1, '08')]
  const requests = []
  let newest = 'rollover-run'
  await page.route('**/api/v1/backtests/**', async route => {
    const { pathname, searchParams } = new URL(route.request().url())
    const path = pathname.replace('/api/v1/backtests', '')
    requests.push([route.request().method(), path])
    if (path === '/experiments') return route.fulfill({ json: { items: [] } })
    if (path === '/runs') return route.fulfill({ json: {
      items: [run(newest)], total: 1, counts: { SUCCEEDED: 1 }, latest_attempt: run(newest), latest_success: run(newest),
    } })
    if (path === '/runs/rollover-run') return route.fulfill({ json: run('rollover-run') })
    if (path === '/runs/rollover-run/events') return route.fulfill({ json: { run_id: 'rollover-run', items: [] } })
    if (path === '/runs/rollover-run/trades') return route.fulfill({ json: {
      run_id: 'rollover-run', total: 51,
      items: [searchParams.get('offset') === '50' ? { ...trade, trade_id: 'trade-on-page-2' } : interrupted],
    } })
    if (path === '/runs/rollover-run/replay/rollover-A') return route.fulfill({ json: {
      run_id: 'rollover-run', contract: 'FU2603', frequency: '5m', revision: 'old-month-revision',
      available: false, reason: 'RUN_CHART_WINDOW_UNAVAILABLE', trade: interrupted, bars: [], markers: [],
      native_fills: fills, attempts: [],
    } })
    if (path === '/runs/rollover-run/replay/trade-on-page-2') return route.fulfill({ json: {
      run_id: 'rollover-run', contract: 'FU2603', frequency: '5m', revision: 'old-month-revision',
      available: true, trade: { ...interrupted, trade_id: 'trade-on-page-2' }, native_fills: fills, attempts: [],
      bars: [
        { at: '2026-02-02T09:10:00+08:00', open: '2808', high: '2810', low: '2800', close: '2803', in_position: true },
        { at: '2026-02-02T15:00:00+08:00', open: '2803', high: '2807', low: '2798', close: '2805', in_position: true },
      ],
      markers: [
        ...fills.map((item, index) => ({
          native_trade_id: item.native_trade_id, at: '2026-02-02T09:10:00+08:00', event_at: item.modeled_fill_at,
          kind: index === 2 ? 'EXIT' : 'ENTRY', price: item.price,
        })),
        { trade_id: 'trade-on-page-2', at: '2026-02-02T15:00:00+08:00', kind: 'VALUATION', price: '2807' },
      ],
    } })
    return route.fulfill({ status: 404, json: { detail: { code: 'NOT_FOUND' } } })
  })

  await page.goto('/backtests')
  await page.getByRole('link', { name: 'rollover-run', exact: true }).first().click()
  await page.getByRole('button', { name: '交易与回放' }).click()
  await page.getByRole('button', { name: 'rollover-A' }).click()
  const replay = page.getByRole('region', { name: /逐笔回放 · FU2603/ })
  await expect(replay.getByText('原修订的归档图窗不可重建。')).toBeVisible()
  await expect(replay.getByRole('img')).toHaveCount(0)
  await expect(replay.getByText('换月中断')).toBeVisible()
  await expect(replay.getByText('估值合约')).toBeVisible()
  await expect(replay.getByRole('definition').filter({ hasText: /^FU2603$/ })).toBeVisible()
  await expect(replay.getByText('2807', { exact: true })).toBeVisible()
  await expect(replay.getByText('35', { exact: true })).toBeVisible()
  await expect(replay.getByText('12', { exact: true })).toBeVisible()
  const executions = replay.getByRole('table', { name: '成交时钟与对账' })
  await expect(executions.getByRole('row')).toHaveCount(4)
  await expect(executions.getByRole('row').filter({ hasText: 'open-2' }).getByRole('cell', { name: '2 手' })).toBeVisible()
  await expect(executions.getByRole('row').filter({ hasText: 'close-1' }).getByRole('cell', { name: '1 手' })).toBeVisible()

  newest = 'new-run'
  await page.getByRole('button', { name: '刷新状态' }).click()
  await page.getByRole('button', { name: '下一页' }).click()
  await expect(page.getByRole('button', { name: 'trade-on-page-2' })).toBeVisible()
  await expect(replay.getByText('2807', { exact: true })).toBeVisible()
  await expect(page).toHaveURL(/\/backtests\/rollover-run$/)
  await page.getByRole('button', { name: 'trade-on-page-2' }).click()
  await expect(replay.locator('canvas').first()).toBeVisible()
  const markers = replay.getByRole('list', { name: '图上成交与估值标记' })
  await expect(markers.getByRole('listitem')).toHaveCount(4)
  for (const label of ['进场 · 1 手 · 2801', '进场 · 2 手 · 2801', '出场 · 1 手 · 2801', '估值 · 2807']) {
    await expect(markers.getByText(label, { exact: true })).toBeVisible()
  }
  expect(requests.every(([method, path]) => method === 'GET' && !path.includes('new-run'))).toBe(true)
})

test('persists unconfirmed rerun keys across reload and reads bounded task events', async ({ page }) => {
  const rerunKeys = []
  await page.route('**/api/v1/backtests/runs/**', async route => {
    const path = new URL(route.request().url()).pathname.replace('/api/v1/backtests', '')
    if (path === '/runs/source') return route.fulfill({ json: run('source', 'CANCELED') })
    if (path === '/runs/source/events') return route.fulfill({ json: {
      run_id: 'source', items: [
        { at: '2026-11-28T11:02:00+08:00', status: 'QUEUED', phase: 'QUEUED' },
        { at: '2026-11-28T11:03:00+08:00', status: 'CANCELED', phase: 'ENGINE_STOPPED' },
      ],
    } })
    if (path === '/runs/source/rerun') {
      rerunKeys.push(route.request().postDataJSON().request_key)
      if (rerunKeys.length === 1) return route.fulfill({ status: 202, json: {} })
      return route.fulfill({ status: 202, json: { ...run('retry', 'QUEUED'), source_run_id: 'source' } })
    }
    if (path === '/runs/retry') return route.fulfill({ json: { ...run('retry', 'QUEUED'), source_run_id: 'source' } })
    if (path === '/runs/retry/events') return route.fulfill({ json: { run_id: 'retry', items: [] } })
    return route.fulfill({ status: 404, json: { detail: { code: 'NOT_FOUND' } } })
  })

  await page.goto('/backtests/source')
  await page.getByText('任务日志 （最近 2 条）').click()
  const events = page.getByRole('list', { name: '任务状态事件' })
  await expect(events.getByRole('listitem')).toHaveCount(2)
  await expect(events.getByText(/已取消 · ENGINE_STOPPED/)).toBeVisible()
  await page.getByRole('button', { name: '按原配置重跑' }).click()
  await expect(page.getByRole('alert')).toContainText('重跑提交未确认')
  await page.reload()
  await page.getByRole('button', { name: '按原配置重跑' }).click()
  await expect(page).toHaveURL(/\/backtests\/retry$/)
  expect(rerunKeys).toHaveLength(2)
  expect(rerunKeys[0]).toBe(rerunKeys[1])
  await page.getByRole('link', { name: '来源 Run source' }).click()
  await page.getByRole('button', { name: '按原配置重跑' }).click()
  await expect(page).toHaveURL(/\/backtests\/retry$/)
  expect(rerunKeys[2]).not.toBe(rerunKeys[0])
})

test('extends an eligible Run and keeps the same request key after a lost acknowledgement', async ({ page }) => {
  const sourceId = 'extend-source'
  const childId = 'extend-child'
  const newEnd = '2026-02-06'
  const accepted = []
  await page.route('**/api/v1/backtests/runs/**', async route => {
    const path = new URL(route.request().url()).pathname.replace('/api/v1/backtests/runs/', '')
    if (path.endsWith('/events')) return route.fulfill({ json: { run_id: path.split('/')[0], items: [] } })
    if (path.endsWith('/equity')) return route.fulfill({ json: { run_id: path.split('/')[0], total: 0, items: [] } })
    if (path === sourceId) return route.fulfill({ json: { ...run(sourceId), can_extend: true } })
    if (path === 'missing-checkpoint') return route.fulfill({ json: run('missing-checkpoint') })
    if (path === childId) return route.fulfill({ json: {
      ...run(childId), config: { ...config, end: newEnd }, source_run_id: sourceId,
      incremental: {
        source_run_id: sourceId, through: config.end,
        appended_trading_days: ['2026-02-04', '2026-02-05', newEnd], executed_minutes: 721,
      },
    } })
    if (path === sourceId + '/extend') {
      const body = route.request().postDataJSON()
      if (body.end === '2026-02-04') return route.fulfill({ status: 409, json: { detail: { code: 'BACKTEST_INCREMENTAL_PREFIX_CHANGED' } } })
      accepted.push(body)
      if (accepted.length === 1) return route.abort('failed')
      return route.fulfill({ status: 202, json: { ...run(childId, 'QUEUED'), source_run_id: sourceId } })
    }
    return route.fulfill({ status: 404, json: { detail: { code: 'NOT_FOUND' } } })
  })

  await page.goto('/backtests/missing-checkpoint')
  await expect(page.getByText('Run missing-checkpoint', { exact: true })).toBeVisible()
  await expect(page.getByRole('button', { name: '延长回测', exact: true })).toHaveCount(0)

  await page.goto('/backtests/' + sourceId)
  await page.getByRole('button', { name: '延长回测', exact: true }).click()
  const endDate = page.getByLabel('新的评价结束日')
  await endDate.fill(config.end)
  await page.getByRole('button', { name: '提交延长' }).click()
  await expect(page.getByRole('alert')).toContainText('晚于来源 Run 的评价结束日')
  expect(accepted).toHaveLength(0)
  await endDate.fill('2026-02-04')
  await page.getByRole('button', { name: '提交延长' }).click()
  await expect(page.getByRole('alert')).toContainText('来源 Run 的区间数据已变化')
  await expect(page.getByText('Run ' + sourceId, { exact: true })).toBeVisible()
  await endDate.fill(newEnd)
  await page.getByRole('button', { name: '提交延长' }).click()
  await expect(page.getByRole('alert')).toContainText('延长提交未确认')

  await page.reload()
  await page.getByRole('button', { name: '延长回测', exact: true }).click()
  await endDate.fill(newEnd)
  await page.getByRole('button', { name: '提交延长' }).click()
  await expect(page).toHaveURL(new RegExp('/backtests/' + childId + '$'))
  const scope = page.getByRole('region', { name: '延长范围' })
  await expect(page.getByRole('button', { name: '按原配置重跑' })).toHaveCount(0)
  await expect(page.getByRole('link', { name: '来源 Run ' + sourceId })).toBeVisible()
  await expect(scope.getByText(config.end, { exact: true })).toBeVisible()
  await expect(scope.getByText(/2026-02-04.*2026-02-05.*2026-02-06/)).toBeVisible()
  await expect(scope.getByText('721 合约分钟', { exact: true })).toBeVisible()
  expect(accepted).toHaveLength(2)
  expect(accepted[0].end).toBe(newEnd)
  expect(accepted[0]).toEqual(accepted[1])
})

test('shows the old-contract mark only for a failed rollover Run', async ({ page }) => {
  const requests = []
  const interruption = {
    status: 'ROLLOVER_INTERRUPTED', contract: 'FU2603', trading_day: '2026-03-13',
    marked_at: '2026-03-13T14:59:47+08:00', mark_price: '2754', quantity: 1, direction: 'LONG',
    entry_at: '2026-03-12T09:06:00+08:00', entry_price: '2751', unrealized_pnl: '30',
  }
  await page.route('**/api/v1/backtests/runs/**', async route => {
    const [id, resource] = new URL(route.request().url()).pathname.replace('/api/v1/backtests/runs/', '').split('/')
    requests.push(resource)
    if (resource === 'events') return route.fulfill({ json: { run_id: id, items: [] } })
    if (resource) return route.fulfill({ status: 404, json: { detail: { code: 'NOT_FOUND' } } })
    return route.fulfill({ json: {
      ...run(id, 'FAILED'), config: { ...config, end: interruption.trading_day }, interruption,
      diagnostic: id === 'rollover-failed' ? 'ROLLOVER_INTERRUPTED' : 'BACKTEST_CHECKPOINT_VERSION_CHANGED',
    } })
  })

  await page.goto('/backtests/rollover-failed')
  await expect(page.getByRole('status')).toHaveText('原合约仍有未平仓仓位，回测在换月边界中断。')
  const mark = page.getByRole('region', { name: '换月中断估值' })
  await expect(mark.getByText('原物理合约')).toBeVisible()
  await expect(mark.getByText('FU2603', { exact: true })).toBeVisible()
  await expect(mark.getByText('2026-03-13T14:59:47+08:00', { exact: true })).toBeVisible()
  await expect(mark.getByText('2754', { exact: true })).toBeVisible()
  await expect(mark.getByText('未实现盈亏', { exact: true })).toBeVisible()
  await expect(mark.getByText('30', { exact: true })).toBeVisible()
  await expect(page.getByText('失败', { exact: true })).toBeVisible()
  await expect(page.getByRole('button', { name: '交易与回放' })).toHaveCount(0)
  await expect(page.getByRole('button', { name: '报告' })).toHaveCount(0)
  await expect(page.getByText('净累计收益', { exact: true })).toHaveCount(0)
  expect(requests.every(resource => !resource || resource === 'events')).toBe(true)

  await page.goto('/backtests/checkpoint-version')
  await expect(page.getByRole('status')).toHaveText('当前执行代码与生成检查点时的版本不同。')
  await expect(mark).toHaveCount(0)
})

test('rechecks a stale rerun using the archived selection and leaves its Run open', async ({ page }) => {
  const selection = { product: 'fu', strategy_id: 'newow_trend', signal_frequency: '5m', start: config.start, end: config.end }
  const segment = { contract: config.contract, start: config.start, end: config.end }
  const source = { ...run('old-run', 'FAILED'), submission_identity: {
    selection_proof: { selection, preflight_id: 'a'.repeat(64), segments: [segment], data_revision: 'original-revision' },
  } }
  const posts = []
  await page.route('**/api/v1/backtests/**', async route => {
    const path = new URL(route.request().url()).pathname.replace('/api/v1/backtests', '')
    if (route.request().method() === 'POST') posts.push([path, route.request().postDataJSON()])
    if (path === '/runs/old-run') return route.fulfill({ json: source })
    if (path === '/runs/old-run/events') return route.fulfill({ json: { run_id: 'old-run', items: [] } })
    if (path === '/runs/old-run/rerun') return route.fulfill({ status: 409, json: { detail: { code: 'BACKTEST_PREFLIGHT_INPUT_CHANGED' } } })
    if (path === '/preflight') return route.fulfill({ json: posts.length === 2 ? {
      status: 'BLOCKED', diagnostic: { code: 'POINT_IN_TIME_RANK1_EVIDENCE_MISSING', trading_day: config.start, contract: config.contract }, segments: [segment],
    } : {
      status: 'READY', qualification: 'TRIAL', license_check: 'ON_ENGINE_ADMISSION', segments: [segment],
      preflight_id: 'b'.repeat(64), data_revision: 'fresh-revision', warmup_start: config.warmup_start,
    } })
    return route.fulfill({ status: 404, json: { detail: { code: 'NOT_FOUND' } } })
  })

  await page.goto('/backtests/old-run')
  await page.getByRole('button', { name: '按原配置重跑' }).click()
  const recovery = page.getByRole('region', { name: '重跑资格' })
  await expect(recovery.getByRole('alert')).toHaveText('资格检查后证据发生变化，请重新核对。')
  await expect(recovery.getByText('FU · newow_trend · 5m')).toBeVisible()
  await expect(recovery.getByText('2026-02-02 至 2026-02-03')).toBeVisible()
  await recovery.getByRole('button', { name: '按原参数重新核对资格' }).click()
  await expect(recovery.getByText('2026-02-02 · FU2603')).toBeVisible()
  await recovery.getByRole('button', { name: '按原参数重新核对资格' }).click()
  await expect(recovery.getByText('fresh-revision')).toBeVisible()
  await expect(recovery.getByRole('alert')).toHaveText('资格检查后证据发生变化，请重新核对。')
  await expect(page).toHaveURL(/\/backtests\/old-run$/)
  expect(posts.map(([path]) => path)).toEqual(['/runs/old-run/rerun', '/preflight', '/preflight'])
  expect(posts.slice(1).map(([, body]) => body)).toEqual([selection, selection])
})

async function provideGuidedChoices(page) {
  await page.route('**/api/v1/backtests/eligibility', route => route.fulfill({ json: { items: [], guided: [
    { product: 'fu', product_label: '燃料油', strategy_id: 'newow_trend', strategy_label: '趋势', frequencies: ['5m'] },
  ] } }))
}

test('new backtest shows missing rank1 days and submits verified rollover with the same five fields', async ({ page }, testInfo) => {
  let blocked = true
  let revision = 'a'
  const checks = []
  const submissions = []
  await page.route('**/api/v1/backtests/**', async route => {
    const url = new URL(route.request().url())
    if (url.pathname.endsWith('/preflight')) {
      checks.push(route.request().postDataJSON())
      return route.fulfill({ json: blocked ? {
        status: 'BLOCKED', diagnostic: { code: 'POINT_IN_TIME_RANK1_EVIDENCE_MISSING', trading_day: '2026-02-02', contract: 'FU2603',
          missing_rank1: [{ trading_day: '2026-02-02', contract: 'FU2603' }, { trading_day: '2026-02-03', contract: 'FU2605' }] },
        segments: [
          { contract: 'FU2603', start: '2026-02-02', end: '2026-02-02' },
          { contract: 'FU2605', start: '2026-02-03', end: '2026-02-03' },
        ],
      } : {
        status: 'READY', preflight_id: revision.repeat(64), qualification: 'TRIAL', data_revision: revision.repeat(64),
        license_check: 'ON_ENGINE_ADMISSION', warmup_start: '2026-01-29', rollover_policy: 'verified_rollover',
        segments: [
          { contract: 'FU2603', start: '2026-02-02', end: '2026-02-02' },
          { contract: 'FU2605', start: '2026-02-03', end: '2026-02-03' },
        ],
      } })
    }
    if (url.pathname.endsWith('/runs') && route.request().method() === 'POST') {
      submissions.push(route.request().postDataJSON())
      if (submissions.length === 1) return route.abort('failed')
      return route.fulfill({ status: 202, json: run('selection-run', 'QUEUED') })
    }
    if (url.pathname.endsWith('/selection-run')) return route.fulfill({ json: run('selection-run', 'QUEUED') })
    if (url.pathname.endsWith('/selection-run/events')) return route.fulfill({ json: { run_id: 'selection-run', items: [] } })
    return route.fulfill({ json: { items: [], total: 0, counts: {} } })
  })

  await provideGuidedChoices(page)
  await page.goto('/backtests?view=new')
  const form = page.getByRole('group', { name: '回测范围' })
  const fields = form.locator('input, select')
  await expect(fields).toHaveCount(5)
  const action = page.getByRole('button', { name: '核对资格' })
  await expect(action).toBeDisabled()
  await page.getByLabel('开始日期').fill('2026-02-02')
  await page.getByLabel('结束日期').fill('2026-02-03')
  await action.click()
  await expect(page.getByText('当前范围不可运行')).toBeVisible()
  await page.getByText('查看全部 2 个缺证交易日').click()
  await expect(page.getByRole('listitem').filter({ hasText: '2026-02-03 · FU2605' })).toBeVisible()
  await expect(page.getByRole('table', { name: '历史主力合约' }).getByText('FU2605')).toBeVisible()
  expect(submissions).toHaveLength(0)
  await page.screenshot({ path: testInfo.outputPath('backtest-preflight-blocked.png') })

  blocked = false
  await action.click()
  const start = page.getByRole('button', { name: '开始回测' })
  await expect(start).toBeEnabled()
  await expect(page.getByText(/共 1 次换月/)).toBeVisible()
  await page.screenshot({ path: testInfo.outputPath('backtest-preflight-ready.png') })
  await page.getByLabel('开始日期').fill('2026-02-01')
  await expect(start).toHaveCount(0)
  await page.getByLabel('开始日期').fill('2026-02-02')
  await action.click()
  await start.click()
  await expect(page.getByRole('alert')).toContainText('再次点击将沿用原请求')
  revision = 'c'
  await page.reload()
  await expect(page.getByLabel('开始日期')).toHaveValue('2026-02-02')
  await expect(page.getByLabel('结束日期')).toHaveValue('2026-02-03')
  await expect(page.getByLabel('结束日期')).toBeDisabled()
  await page.getByRole('button', { name: '确认上次提交' }).click()
  await expect(page).toHaveURL(/\/backtests\/selection-run$/)
  expect(checks).toHaveLength(3)
  expect(checks[1]).toEqual({ strategy_id: 'newow_trend', product: 'fu', signal_frequency: '5m', start: '2026-02-02', end: '2026-02-03' })
  expect(submissions[1]).toEqual({ selection: checks[1], preflight_id: 'a'.repeat(64), request_key: submissions[0].request_key })
})

test('keeps the same request key when a rejected proof must be replaced', async ({ page }) => {
  const submissions = []
  let revision = 'a'
  await page.route('**/api/v1/backtests/**', async route => {
    const { pathname } = new URL(route.request().url())
    if (pathname.endsWith('/preflight')) return route.fulfill({ json: {
      status: 'READY', preflight_id: revision.repeat(64), qualification: 'TRIAL', data_revision: revision.repeat(64),
      license_check: 'ON_ENGINE_ADMISSION', warmup_start: '2026-01-29', segments: [],
    } })
    if (pathname.endsWith('/runs') && route.request().method() === 'POST') {
      submissions.push(route.request().postDataJSON())
      if (submissions.length === 1) return route.abort('failed')
      if (submissions.length === 2) return route.fulfill({ status: 409, json: { detail: { code: 'BACKTEST_PREFLIGHT_INPUT_CHANGED' } } })
      return route.fulfill({ status: 202, json: run('confirmed-run', 'QUEUED') })
    }
    if (pathname.endsWith('/confirmed-run')) return route.fulfill({ json: run('confirmed-run', 'QUEUED') })
    if (pathname.endsWith('/confirmed-run/events')) return route.fulfill({ json: { run_id: 'confirmed-run', items: [] } })
    return route.fulfill({ json: { items: [] } })
  })
  await provideGuidedChoices(page)
  await page.goto('/backtests?view=new')
  await page.getByLabel('开始日期').fill('2026-02-02')
  await page.getByLabel('结束日期').fill('2026-02-02')
  await page.getByRole('button', { name: '核对资格' }).click()
  await page.getByRole('button', { name: '开始回测' }).click()
  await expect(page.getByRole('alert')).toContainText('再次点击将沿用原请求')
  await page.reload()
  await page.getByRole('button', { name: '确认上次提交' }).click()
  await expect(page.getByRole('alert')).toContainText('资格检查后证据发生变化')
  revision = 'b'
  await page.getByRole('button', { name: '核对资格' }).click()
  await page.getByRole('button', { name: '开始回测' }).click()
  await expect(page).toHaveURL(/\/backtests\/confirmed-run$/)
  expect(submissions).toHaveLength(3)
  expect(submissions[1]).toEqual(submissions[0])
  expect(submissions[2]).toEqual({ ...submissions[0], preflight_id: 'b'.repeat(64) })
})

test('can return to a blank new backtest while loading a source Run', async ({ page }) => {
  let unblock
  const blocked = new Promise(resolve => { unblock = resolve })
  await page.route('**/api/v1/backtests/**', async route => {
    if (route.request().url().endsWith('/runs/source')) {
      await blocked
      return route.fulfill({ json: run('source') }).catch(() => {})
    }
    return route.fulfill({ json: { items: [] } })
  })
  try {
    await provideGuidedChoices(page)
    await page.goto('/backtests?view=new&source_run=source')
    await expect(page.getByRole('button', { name: '读取回测' })).toBeDisabled()
    await page.getByRole('link', { name: '新建回测', exact: true }).click()
    await expect(page.getByLabel('开始日期')).toBeEnabled()
    await expect(page.getByRole('button', { name: '核对资格' })).toBeDisabled()
  } finally {
    unblock()
  }
})

test('fixed holdout from a Run asks for the future interval and labels a revisited sample', async ({ page }) => {
  let submitted
  let blocked = true
  const historyQueries = []
  const proof = { holdout: { source_run_id: 'source', prior_run_overlap: true } }
  const holdout = { ...run('holdout', 'QUEUED'), config: { ...config, sample_type: 'oos' },
    source_run_id: 'source', submission_identity: { selection_proof: proof } }
  await page.route('**/api/v1/backtests/**', async route => {
    const { pathname: path, searchParams } = new URL(route.request().url())
    if (path.endsWith('/source/holdout/preflight')) return route.fulfill({ json: blocked ? {
      status: 'BLOCKED', diagnostic: { code: 'POINT_IN_TIME_RANK1_EVIDENCE_MISSING', trading_day: '2026-02-05', contract: 'FU2605' },
      segments: [],
    } : { status: 'READY', preflight_id: 'a'.repeat(64), segments: [{ contract: 'FU2603' }] } })
    if (path.endsWith('/source/holdout')) {
      submitted = route.request().postDataJSON()
      return route.fulfill({ status: 202, json: holdout })
    }
    if (path.endsWith('/runs/source')) return route.fulfill({ json: run('source') })
    if (path.endsWith('/runs/holdout')) return route.fulfill({ json: holdout })
    if (path.endsWith('/source/events')) return route.fulfill({ json: { run_id: 'source', items: [] } })
    if (path.endsWith('/holdout/events')) return route.fulfill({ json: { run_id: 'holdout', items: [] } })
    if (path.endsWith('/runs') && searchParams.get('sample_type') === 'fixed_oos') {
      historyQueries.push(searchParams.get('offset'))
      return route.fulfill({ json: { items: [searchParams.get('offset') === '0' ? holdout : { ...holdout, run_id: 'older-holdout' }], total: 31, counts: {} } })
    }
    return route.fulfill({ json: { items: [], total: 0, counts: {} } })
  })
  await page.goto('/backtests/source')
  await page.getByRole('link', { name: '样本外验证', exact: true }).click()
  await expect(page.getByRole('heading', { name: '固定配置样本外验证' })).toBeVisible()
  await expect(page.getByLabel('来源回测')).toHaveCount(0)
  await expect(page.getByLabel('测试预热')).toHaveCount(0)
  await expect(page.getByText('排队 · 回顾性样本外')).toBeVisible()
  await page.getByRole('button', { name: '下一页' }).click()
  await expect(page.getByRole('link', { name: '2026-02-02 至 2026-02-03' })).toHaveAttribute('href', '/backtests/older-holdout')
  expect(historyQueries).toEqual(['0', '30'])
  const action = page.getByRole('button', { name: '核对样本外资格' })
  await page.getByLabel('测试开始日期').fill('2026-02-03')
  await page.getByLabel('测试结束日期').fill('2026-02-08')
  await expect(action).toBeDisabled()
  await page.getByLabel('测试开始日期').fill('2026-02-04')
  await action.click()
  await expect(page.getByText(/缺少当时可知的主力映射证据。.*2026-02-05.*FU2605/)).toBeVisible()
  expect(submitted).toBeUndefined()
  blocked = false
  await action.click()
  await page.getByRole('button', { name: '开始样本外验证' }).click()
  await expect(page).toHaveURL(/\/backtests\/holdout$/)
  await expect(page.getByText(/回顾性样本外/)).toBeVisible()
  expect(submitted).toEqual({ request_key: expect.any(String), start: '2026-02-04', end: '2026-02-08', preflight_id: 'a'.repeat(64) })
})

test('starts a one-field comparison against the existing baseline Run', async ({ page }) => {
  const id = 'c'.repeat(32)
  const experiment = { experiment_id: id, kind: 'comparison', status: 'QUEUED', created_at: '2026-11-28T11:00:00+08:00' }
  let submitted
  await page.route('**/api/v1/backtests/**', async route => {
    const path = new URL(route.request().url()).pathname
    if (path.endsWith('/runs/source')) return route.fulfill({ json: run('source') })
    if (path.endsWith('/source/events')) return route.fulfill({ json: { run_id: 'source', items: [] } })
    if (path.endsWith('/experiments') && route.request().method() === 'POST') {
      submitted = route.request().postDataJSON()
      return route.fulfill({ status: 202, json: experiment })
    }
    if (path.endsWith(id)) return route.fulfill({ json: { ...experiment, definition: { baseline_run_id: 'source' } } })
    return route.fulfill({ json: { items: [], total: 0, counts: {} } })
  })
  await page.goto('/backtests/source')
  await page.getByRole('link', { name: '以此 Run 对比' }).click()
  await expect(page.getByRole('heading', { name: '单项对比' })).toBeVisible()
  await page.getByLabel('对比延迟').selectOption('2')
  await page.getByLabel('调整项').selectOption('slippage')
  await page.getByLabel('对比滑点').selectOption('2')
  await page.getByRole('button', { name: '开始对比' }).click()
  await expect(page).toHaveURL(new RegExp('experiment=' + id))
  await expect(page.getByRole('link', { name: 'source', exact: true })).toHaveAttribute('href', '/backtests/source')
  expect(submitted).toEqual({ request_key: expect.any(String), kind: 'comparison', metric: 'net_return',
    baseline_run_id: 'source', axes: ['slippage'], configs: [config, { ...config, slippage_ticks: 2 }] })
})

test('shows ordinary rollover records, separate settlements, and the new leg replay', async ({ page }) => {
  const id = 'guided-rollover'
  const day = '2026-02-03'
  const old = 'FU2603'
  const next = 'FU2604'
  const revision = 'fixed-rollover-revision'
  const hash = 'a'.repeat(64)
  const at = `${day}T15:00:00+08:00`
  const nextTrade = { ...trade, trade_id: 'new-leg', contract: next, entry_at: `${day}T09:07:00+08:00` }
  const oldClose = { native_trade_id: 'close-old', contract: old, position_effect: 'CLOSE', quantity: 1,
    modeled_fill_at: `${day}T09:02:00+08:00`, price: '2700', fee: '2' }
  const newEntry = { ...oldClose, native_trade_id: 'open-new', contract: next, position_effect: 'OPEN',
    modeled_fill_at: nextTrade.entry_at, price: '2800', fee: '3', role: 'ROLL_OPEN_NEW' }
  const switchRecord = { trading_day: day, old_contract: old, new_contract: next, switch_at: `${day}T09:00:00+08:00`,
    old_flat_at: oldClose.modeled_fill_at, close_fill_id: oldClose.native_trade_id, close_at: oldClose.modeled_fill_at,
    close_price: oldClose.price, close_fee: oldClose.fee, open_fill_id: newEntry.native_trade_id,
    open_at: newEntry.modeled_fill_at, open_price: newEntry.price, open_fee: newEntry.fee, outcome: 'REOPENED' }
  const source = run(id)
  const current = { ...source, summary: { ...source.summary, rollovers: [switchRecord] }, snapshot: {
    physical_contracts: [old, next], data_revision: revision, input_sha256: hash,
    contract_segments: [{ contract: old, start: config.start, end: config.start }, { contract: next, start: day, end: day }],
  } }
  const rows = [{ trading_day: day, at, equity: '100045', drawdown: '0' }]
  const bar = { at, open: '2800', high: '2808', low: '2798', close: '2806' }
  await page.route('**/api/v1/backtests/**', route => {
    const path = new URL(route.request().url()).pathname.replace(`/api/v1/backtests/runs/${id}`, '')
    if (path === '') return route.fulfill({ json: current })
    if (path === '/events') return route.fulfill({ json: { run_id: id, items: [] } })
    if (path === '/equity') return route.fulfill({ json: { run_id: id, items: rows, total: 1 } })
    if (path === `/settlements/${day}`) return route.fulfill({ json: {
      run_id: id, trading_day: day, contract: next, data_revision: revision, previous_equity: '100000', equity: '100045',
      change: '45', fees: '5', fills: [oldClose, newEntry], trade_links: { 'open-new': nextTrade }, bars: [bar],
      bars_by_contract: { [old]: [{ ...bar, open: '2700', low: '2690', high: '2708', close: '2706' }], [next]: [bar] },
      settlement: { settlement_price: '2806', after: { native_position: { [next]: 1 }, native_equity: { repr: '100045' } },
        marks: [
          { contract: old, previous_settlement: '2701', settlement: '2706', quantity: 0, previous_quantity: 1, gross: '-10', fees: '2', net: '-12' },
          { contract: next, previous_settlement: '2805', settlement: '2806', quantity: 1, previous_quantity: 0, gross: '60', fees: '3', net: '57' },
        ] },
    } })
    if (path === '/replay/new-leg') return route.fulfill({ json: {
      run_id: id, contract: next, trade: nextTrade, available: true, frequency: '5m', revision, input_sha256: hash,
      bars: [bar], markers: [], native_fills: [newEntry], attempts: [],
    } })
    return route.fulfill({ json: { items: [], total: 0, counts: {} } })
  })

  await page.goto(`/backtests/${id}`)
  await expect(page.getByRole('heading', { name: /FU2603 → FU2604/ })).toBeVisible()
  const rollover = page.getByRole('region', { name: '主力换月记录' })
  await expect(rollover.getByRole('row').nth(1)).toContainText('2800 · 费用 3')
  await rollover.getByRole('button', { name: '查看切换日结算' }).click()
  const settlement = page.getByRole('region', { name: '原生结算详情' })
  await expect(settlement.getByRole('table', { name: '物理合约结算明细' }).getByRole('row').nth(1)).toContainText('-12')
  await expect(settlement.getByRole('table', { name: '物理合约结算明细' }).getByRole('row').nth(2)).toContainText('57')
  await settlement.getByRole('button', { name: old }).click()
  await expect(settlement.getByRole('button', { name: old })).toHaveAttribute('aria-pressed', 'true')
  await expect(settlement.getByText(/Run 图窗 · FU2603/)).toBeVisible()

  await page.goto(`/backtests/${id}?trade=new-leg`)
  const replay = page.getByRole('region', { name: /逐笔回放 · FU2604/ })
  await expect(replay.getByRole('img', { name: '同 Run 的成交回放' })).toBeVisible()
  await expect(replay.getByText(/open-new · 切换后首次建仓/)).toBeVisible()
  await expect(replay.getByText(old, { exact: true })).toHaveCount(0)
})

test('BD Luyao uses guided preflight and keeps legacy and ablation accounts read only', async ({ page }) => {
  const fusion = { product: 'jm', strategy_id: 'bd_luyao', signal_frequency: '30m', start: '2025-11-01', end: '2026-10-31' }
  const writes = []
  await page.route('**/api/v1/backtests/**', async route => {
    const path = new URL(route.request().url()).pathname.split('/backtests/')[1]
    if (route.request().method() !== 'GET') writes.push([path, route.request().postDataJSON()])
    if (path === 'eligibility') return route.fulfill({ json: { guided: ['rb', 'i', 'jm', 'ur'].map(product => ({
      strategy_id: 'bd_luyao', strategy_label: 'BD 路遥趋势策略', product, product_label: product.toUpperCase(), frequencies: ['30m'],
    })) } })
    if (path === 'preflight') return route.fulfill({ json: { status: 'BLOCKED', segments: [],
      diagnostic: { code: 'PLUS_HISTORICAL_ORDER_RULES_UNVERIFIED', trading_day: '2025-11-03', contract: 'JM2601' } } })
    if (path === 'runs/old' || path === 'runs/experiment') {
      const old = path.endsWith('/old')
      return route.fulfill({ json: { ...run(old ? 'old' : 'experiment'), can_extend: true,
        config: { ...config, ...fusion, strategy_id: old ? 'luyao_mechanical' : 'bd_luyao',
          sample_type: old ? 'historical' : 'experiment', profile_id: old ? 'old' : 'bd_luyao_study_C_BOTH_v1' },
        submission_identity: { selection_proof: { selection: fusion } } } })
    }
    return route.fulfill({ json: { items: [], total: 0 } })
  })
  await page.goto('/backtests?view=new&product=jm&strategy=bd_luyao&frequency=30m')
  await expect(page.getByLabel('信号周期')).toHaveValue('30m')
  await page.getByLabel('开始日期').fill(fusion.start)
  await page.getByLabel('结束日期').fill(fusion.end)
  await page.getByRole('button', { name: '核对资格' }).click()
  await expect(page.getByText(/委托规则依据.*2025-11-03.*JM2601/)).toBeVisible()
  for (const id of ['old', 'experiment']) {
    await page.goto('/backtests/' + id)
    await expect(page.getByText(/仅供复盘/)).toBeVisible()
    await expect(page.getByRole('button', { name: /按原配置重跑|延长回测/ })).toHaveCount(0)
    await expect(page.getByRole('link', { name: /用此范围新建|高级回测配置/ })).toHaveCount(0)
  }
  expect(writes).toEqual([['preflight', fusion]])
})
