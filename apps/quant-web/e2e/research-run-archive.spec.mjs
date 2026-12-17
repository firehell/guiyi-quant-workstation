import { randomUUID } from 'node:crypto'
import { expect, test } from '@playwright/test'

test('Rollover archive reads each native leg, settlement and an explicitly linked journal case', async ({ page, baseURL }) => {
  test.skip(process.env.GUIYI_TRADE_JOURNAL_E2E !== '1' || !process.env.GUIYI_TEST_ROLLOVER_RUN,
    'Requires isolated journal and read-only rollover Run fixture.')
  expect(baseURL).toBe('http://127.0.0.1:5191')
  const run = process.env.GUIYI_TEST_ROLLOVER_RUN
  const api = '/api/v1'
  const result = await page.request.get(api + '/statistics-research/backtests/' + run + '/archive')
  expect(result.ok()).toBe(true)
  const archive = await result.json()
  expect(archive.strategy_id).toBe('newow_trend')
  expect(archive.rollover).toBe(true)
  const trade = archive.items.find(row => row.complete && row.status === 'CLOSED')
  const day = trade.legs.find(leg => leg.role === 'ENTRY').trading_day
  const id = randomUUID()
  const title = '换月逐笔对照 ' + id
  const write = (path, data) => page.request.put(api + '/trade-journal/cases/' + id + path, {
    data, headers: { 'Idempotency-Key': randomUUID(), Origin: baseURL },
  })
  expect((await write('/create', { title, trading_day: day, product: trade.contract.replace(/\d+$/, ''), contract: trade.contract, direction: trade.direction })).ok()).toBeTruthy()
  expect((await write('/links/' + randomUUID(), { trading_day: day, scope: run,
    source: 'RQALPHA_BACKTEST', native_id: trade.trade_id })).ok()).toBeTruthy()

  await page.goto('/research/statistics?view=backtest&archive=' + run)
  const rows = page.getByRole('table', { name: '逐笔原生成交' })
  for (const item of archive.items) {
    for (const leg of item.legs) {
      await rows.getByRole('button', { name: new RegExp(leg.native_id) }).click()
      const settlement = page.getByRole('region', { name: '原生结算详情' })
      await expect(settlement).toContainText(leg.trading_day)
      await expect(settlement).toContainText('成交 ' + leg.native_id)
    }
  }
  await rows.getByRole('link', { name: trade.trade_id }).click()
  await expect(page.getByRole('heading', { name: /逐笔回放/ })).toContainText(trade.contract)
  await page.getByRole('link', { name: new RegExp(id) }).click()
  await expect(page).toHaveURL(new RegExp('/trade-journal/' + id))
  await expect(page.getByRole('link', { name: '回看原始交易' })).toHaveAttribute('href', new RegExp(run + '.*' + trade.trade_id))
  await page.getByRole('link', { name: '成交与结算研究' }).click()
  await expect(rows).toContainText(trade.trade_id)
  await page.goto('/research/statistics?view=backtest&archive=' + run + '&digest=wrong')
  await expect(page.getByText(/无法核实该 Run/)).toBeVisible()
  await expect(rows).toHaveCount(0)
})

test('offline Run archive cannot render contracts, trades or settlement links', async ({ page }) => {
  await page.route('**/api/v1/statistics-research/**', route => {
    const path = new URL(route.request().url()).pathname
    if (!path.endsWith('/backtests/old/archive')) return route.fulfill({ status: 503, json: {} })
    return route.fulfill({ json: {
      run_id: 'old', result_digest: 'digest', strategy_id: 'luyao_mechanical', formula_version: 'old-version',
      contracts: ['JM2601'], offset: 0, total: 0, groups: [], items: [],
    } })
  })
  await page.goto('/research/statistics?view=backtest&archive=old')
  await expect(page.getByText(/无法核实该 Run/)).toBeVisible()
  await expect(page.getByText(/JM2601|old-version|luyao_mechanical/)).toHaveCount(0)
  await expect(page.getByRole('table', { name: '逐笔原生成交' })).toHaveCount(0)
  await expect(page.locator('a[href*="/backtests/old"]')).toHaveCount(0)
})
