import { expect, test } from '@playwright/test'

const base = '/api/v1/statistics-research/htdy-portfolios'
const view = '?view=htdy-portfolios'
const a = 'a'.repeat(64)
const b = 'b'.repeat(64)
const config = {
  slip: 1, capital: 200000, delay: 2, max_positions: 6, max_margin: '1', max_lots: 100, commission: '1', risk_policy: 'none',
  frequencies: { al: '60m', oi: '60m', pk: '60m', ta: '60m', ur: '60m', zn: '5m' },
  modes: { al: 'both', oi: 'both', pk: 'both', ta: 'both', ur: 'both', zn: 'both' },
}
const summary = {
  config, label: 'B1', run_id: a, net: '100', return_rate: '0.0005', drawdown: '0.01', minute_drawdown: '0.014',
  avg_margin: '4000', peak_margin: '8000', peak_usage: '0.04', avg_usage: '0.02', min_cash: '192000',
  max_held: 1, fees: '2', closed: 1, win_rate: '1', contribution: { al: '0', oi: '0', pk: '0', ta: '0', ur: '0', zn: '100' },
}
const second = { ...summary, run_id: b, label: 'U2', execution_policy: 'htdy_independent_cost_v2',
  fees: '102', commission: '2', execution_cost: '100', config: { ...config, slip: 2, risk_policy: 'sector', max_margin: '0.4' } }
const report = {
  diagnostics: {
    rolling_days: 60, net: '-200', previous_net: '300', drawdown: '0.01', loss_days: 18, underwater_days: 7,
    worst_day: '2023-12-28', worst_pnl: '-250', flags: ['NEGATIVE_60D', 'LOWER_60D_NET', 'UNRECOVERED_AT_END'],
    paper: { mode: 'HISTORICAL_LEDGER_REPLAY', days: 726, fills: 2, equity: '200100', restart_verified: true, natural_days: 0 },
  },
  days: [{ day: '2024-01-02', equity: '200100', pnl: '100', drawdown: '0', margin: '0', peak_usage: '0.04',
    held: 0, changes: summary.contribution }],
  years: [{ start: '2024-01-02', end: '2024-01-02', net: '100', drawdown: '0' }],
  overlap: [{ a: 'al', b: 'zn', days: 0 }],
  trades: [{ product: 'zn', contract: 'ZN2401', direction: 'SHORT', quantity: 1, entry_at: '2024-01-02T09:03:00+08:00',
    exit_at: '2024-01-02T09:23:00+08:00', modeled_entry_at: '2024-01-02T09:02:00+08:00',
    modeled_exit_at: '2024-01-02T09:22:00+08:00', entry_id: 'fill-1', exit_id: 'fill-2',
    entry_price: '20770', exit_price: '20750', fees: '2', net: '98', role: 'REVERSE_CLOSE' }],
}

test('shared portfolio review compares runs, filters trades and submits an explicit six-leg request', async ({ page }) => {
  const jobs = []
  let hasLedger = false
  await page.route('**' + base + '**', route => {
    const req = route.request()
    if (req.method() === 'POST') {
      jobs.push({ config: req.postDataJSON(), status: 'running', job_id: 'job-test' })
      return route.fulfill({ status: 202, json: jobs[0] })
    }
    const path = new URL(req.url()).pathname
    if (path === base) return route.fulfill({ json: { can_create: true, items: [summary, second], unavailable: [], jobs } })
    if (path === base + '/' + a) return route.fulfill({ json: { ...report, ...summary,
      diagnostics: hasLedger ? report.diagnostics : { ...report.diagnostics, paper: null } } })
    if (path === base + '/' + b) return route.fulfill({ json: { ...report, ...second,
      diagnostics: { ...report.diagnostics, paper: null, flags: [] } } })
    return route.abort()
  })
  await page.goto('/backtests' + view)
  await expect(page.getByRole('heading', { name: '火天大有 · 六品种共享账户' })).toBeVisible()
  await expect(page.getByRole('table', { name: '组合收益与风险' })).toContainText('同板块限一个品种')
  const limit = '预估保证金 ≤ 上次标记权益的 40.00%'
  await expect(page.getByRole('table', { name: '组合收益与风险' })).toContainText(limit)
  const ledger = page.getByRole('table', { name: '历史模拟账本' })
  await expect(ledger).toContainText('暂无核平记录')
  hasLedger = true
  await page.getByRole('button', { name: '刷新记录' }).click()
  await expect(ledger).toContainText('200,100.00')
  await page.getByRole('button', { name: /对照 U2/ }).click()
  await expect(page.locator('.hp-chart polyline')).toHaveCount(2)
  await expect(page.locator('.hp-series.hp-contrast')).toContainText(limit)
  await expect(page.locator('.hp-series.hp-contrast')).toContainText('滑点独立扣费')
  await expect(page.getByRole('table', { name: '主组交易记录' })).toContainText('已计入成交价')
  const recent = page.getByRole('table', { name: '近期表现' })
  await expect(recent).toContainText('近 60 日净亏损 · 净损益低于前 60 日 · 期末未回到前高')
  await expect(recent).toContainText('-200.00')
  await expect(recent).toContainText('无标记')
  await expect(ledger).toContainText('200,100.00')
  await expect(ledger.getByText('0 天', { exact: true })).toHaveCount(1)
  await expect(ledger).toContainText('暂无核平记录')
  await expect(page.getByText('持续模拟未启用')).toBeVisible()
  await page.getByRole('button', { name: '日结回撤', exact: true }).click()
  await expect(page.getByRole('img', { name: '日结回撤曲线' })).toBeVisible()
  const trades = page.getByRole('table', { name: '主组交易记录' })
  await expect(trades).toContainText('ZN2401')
  await expect(trades.getByRole('link').first()).toHaveAttribute('href', /contract=ZN2401.*frequency=1m.*focus_bar_end=/)
  await trades.getByText('原始成交').click()
  await expect(trades).toContainText('fill-1')
  await page.getByLabel('持仓状态').selectOption('open')
  await expect(page.getByText('当前条件下没有交易。')).toBeVisible()
  await page.getByRole('button', { name: '套用配置' }).last().click()
  await expect(page.getByLabel('风险规则')).toHaveValue('sector')
  await page.getByLabel('沪锌周期').selectOption('15m')
  await page.getByLabel('尿素方向').selectOption('short_only')
  await page.getByLabel('手续费倍数').fill('1.5000')
  const margin = page.getByLabel('预估保证金 / 上次标记权益')
  await expect(margin).toHaveValue('0.4')
  await expect(page.getByText(/首次标记前使用本金/)).toBeVisible()
  await margin.fill('0.0000')
  await page.getByRole('button', { name: '提交组合回测' }).click()
  expect(jobs).toHaveLength(0)
  await margin.fill('0.40')
  await page.getByLabel('单边滑点').selectOption('3')
  await page.getByRole('button', { name: '提交组合回测' }).click()
  await expect(page.getByRole('table', { name: '组合任务' })).toContainText('计算中')
  await expect(page.getByRole('table', { name: '组合任务' })).toContainText(limit)
  expect(jobs[0].config).toEqual({ ...second.config, commission: '1.5', slip: 3,
    frequencies: { ...config.frequencies, zn: '15m' }, modes: { ...config.modes, ur: 'short_only' } })
})

test('research view prevents disabled execution and rejects unverified details', async ({ page }) => {
  await page.route('**' + base + '**', route => route.fulfill({ json: route.request().url().endsWith(base)
    ? { can_create: false, items: [summary], unavailable: ['B2'], jobs: [] } : { ...report, ...second } }))
  await page.route('**/api/v1/statistics-research/tasks**', route => route.fulfill({ json: { items: [] } }))
  await page.route('**/api/v1/statistics-research/sources', route => route.fulfill({ json: { sources: [], worker: false } }))
  await page.goto('/research/statistics' + view)
  await expect(page.getByText(/组合明细或原始证据不可用/)).toBeVisible()
  await expect(page.getByText(/未参与比较。B2/)).toBeVisible()
  await expect(page.locator('.hp-chart')).toHaveCount(0)
  await page.getByRole('button', { name: '新建组合' }).click()
  await expect(page.getByRole('button', { name: '提交组合回测' })).toBeDisabled()
})

test('reads the original A1 and B1 accounts through an isolated API', async ({ page }) => {
  test.skip(process.env.GUIYI_HTDY_READONLY !== '1', 'Requires local verified six-product archives')
  await page.goto('/backtests' + view)
  const matrix = page.getByRole('table', { name: '组合收益与风险' })
  await expect(matrix).toContainText('235,804.74')
  await matrix.getByRole('button', { name: /复盘 B1 · 233d60aa/ }).click()
  await matrix.getByRole('button', { name: /对照 A1 · 7039d225/ }).click()
  await expect(page.locator('.hp-chart polyline')).toHaveCount(2)
  const settlement = page.getByRole('table', { name: '当日结算' })
  await expect(settlement).toContainText('474,139.74')
  await expect(settlement).toContainText('435,804.74')
  const ledger = page.getByRole('table', { name: '历史模拟账本' })
  await expect(ledger).toContainText('474,139.74')
  await expect(ledger).toContainText('435,804.74')
  await expect(ledger.getByText('0 天', { exact: true })).toHaveCount(2)
  const recent = page.getByRole('table', { name: '近期表现' })
  const first = recent.getByRole('row').filter({ hasText: '7039d225' })
  const second = recent.getByRole('row').filter({ hasText: '233d60aa' })
  await expect(first).toContainText('10,080.01')
  await expect(first).toContainText('26,468.98')
  await expect(first).toContainText('净损益低于前 60 日')
  await expect(second).toContainText('13,975.01')
  await expect(second).toContainText('7,448.98')
  await expect(second).not.toContainText('净损益低于前 60 日')
  await expect(second).toContainText('-6,513.00')
  await expect(second).toContainText('2026-11-19')
  await page.getByRole('button', { name: '主组最大日结回撤日' }).click()
  await expect(settlement).toContainText('9.43%')
  await page.getByLabel('持仓状态').selectOption('open')
  await expect(page.getByText('共 5 笔')).toBeVisible()
  for (const label of ['周报', '月报', '年报']) {
    await page.getByRole('button', { name: label }).click()
    await expect(page.getByRole('table', { name: label })).toContainText('2026-12-02')
  }
  await page.getByLabel('持仓状态').selectOption('closed')
  await expect(page.getByText('共 1803 笔')).toBeVisible()
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
})
