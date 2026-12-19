import { expect, test } from '@playwright/test'

// Opt-in smoke for a local, read-only API with all three archives. No mock account data.
test('browse a verified product pair, shared account and original paper settlements', async ({ page }) => {
  const backend = process.env.PRODUCT_MATRIX_LOCAL_API
  test.skip(!backend, 'requires the local research archives and a read-only API')
  expect(backend).toMatch(/^http:\/\/127\.0\.0\.1:\d+$/)
  const prefix = '/api/v1/statistics-research/product-matrix'
  await page.route('**' + prefix + '**', async route => {
    const req = route.request()
    expect(req.method()).toBe('GET')
    const path = new URL(req.url()).pathname
    const response = await route.fetch({ url: backend + path })
    expect(response.ok(), path).toBeTruthy()
    await route.fulfill({ response })
  })
  const unrelated = []
  for (const key of ['sources','tasks']) {
    await page.route('**/api/v1/statistics-research/' + key + '**', route => {
      unrelated.push(key)
      return route.fulfill({ json: key === 'tasks' ? {items:[], next_offset:null} : {sources:[], version:'test', worker_available:false} })
    })
  }
  await page.goto('/research/statistics?view=product-matrix')
  const view = page.getByRole('region', { name: '多品种研究', exact: true })
  const grid = view.getByRole('table', { name: '品种两档对照' })
  await expect(grid.locator('tbody tr')).toHaveCount(43)
  await view.getByRole('button', { name: /461 日 · 1 跳/ }).click()
  await expect(view.getByRole('img', { name: '日结权益走势' })).toBeVisible()
  await view.getByRole('button', { name: '收起' }).click()
  for (const [tab, product] of [['火天大有', 'ur'], ['苏冰 V5', 'jm'], ['Donchian', 'ta']]) {
    await view.getByRole('button', { name: new RegExp(tab) }).click()
    await view.getByRole('searchbox').fill(product)
    await expect(grid.locator('tbody tr')).toHaveCount(1)
    await grid.getByRole('button').first().click()
    await expect(view.getByRole('img', { name: '日结权益走势' })).toBeVisible()
    await expect(view.getByRole('table', { name: '回测成交明细' })).toBeVisible()
    await view.getByRole('button', { name: '收起' }).click()
  }
  await view.getByRole('button', { name: '共享资金' }).click()
  await expect(view.getByRole('table', { name: '共享资金比较' }).locator('tbody tr')).toHaveCount(8, { timeout: 30000 })
  await expect(view.getByRole('table', { name: '共同账户贡献' })).toBeVisible()
  await expect(view.getByRole('img', { name: '共享账户日结权益走势' })).toBeVisible()
  await view.getByText(/查看限开前后/).click()
  await expect(view.getByRole('table', { name: '限开交易差异' }).locator('tbody tr')).toHaveCount(29)
  if (process.env.PRODUCT_MATRIX_V2) {
    const request = page.waitForResponse(r => r.url().endsWith('/portfolios-v2') && r.ok())
    await view.getByLabel('执行版本').selectOption('v2')
    await request
    await expect(view.getByRole('table', { name: '共享资金比较' }).locator('tbody tr')).toHaveCount(8)
  }
  await view.getByLabel('初始资金').selectOption('100000')
  await expect(view.getByText(/资金或保证金检查未通过/).first()).toBeVisible()
  await view.getByRole('button', { name: '模拟复盘' }).click()
  await expect(view.getByRole('region', { name: '火天大有本地模拟复盘' })).toContainText('2026-12-18')
  if (process.env.PRODUCT_MATRIX_FIVE) {
    const review = view.getByRole('region', { name: '火天大有本地模拟复盘' })
    await expect(review.getByRole('table', { name: '三组模拟账户日结' }).locator('tbody tr')).toHaveCount(3)
    await review.getByRole('button', { name: /共享 CAP30/ }).click()
    if (process.env.PRODUCT_MATRIX_FIVE === 'pending') {
      await expect(review.getByRole('status')).toContainText('共享两组尚无已核验日结')
      await expect(review.getByRole('table')).toHaveCount(0)
    } else {
      await expect(review.getByRole('table', { name: '共享模拟账户日结' }).locator('tbody tr')).toHaveCount(2)
      await review.getByRole('button', { name: /^UNCAPPED/ }).click()
      await expect(review.getByRole('table', { name: '品种持仓与净贡献' }).locator('tbody tr')).toHaveCount(7)
      await expect(review).toContainText('火天 A 净贡献')
    }
    await review.getByRole('button', { name: /火天 A \/ B/ }).click()
    await expect(review.getByRole('table', { name: '三组模拟账户日结' })).toBeVisible()
  }
  expect(unrelated).toEqual([])
  await page.getByRole('button', { name: '研究总览', exact: true }).click()
  await expect.poll(() => unrelated.slice().sort()).toEqual(['sources','tasks'])
})
