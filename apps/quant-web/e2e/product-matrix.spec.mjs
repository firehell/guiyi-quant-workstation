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
  for (const [tab, product] of [['火天大有', 'ur'], ['苏冰历史研究', 'jm'], ['Donchian', 'ta']]) {
    await view.getByRole('button', { name: new RegExp(tab) }).click()
    if (product === 'jm') await expect(view.getByText(/结果不计入现役共享 Paper/)).toBeVisible()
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
  await view.getByRole('button', { name: '历史模拟复盘' }).click()
  await expect(view.getByRole('region', { name: '火天大有本地模拟复盘' })).toContainText('2026-12-18')
  const review = view.getByRole('region', { name: '火天大有本地模拟复盘' })
  await expect(review.getByRole('table', { name: 'A、B 模拟账户日结' }).locator('tbody tr')).toHaveCount(2)
  await expect(review.getByRole('table', { name: '停用共享账户归档' }).locator('tbody tr')).toHaveCount(2)
  await review.getByRole('button', { name: 'B_SECTOR · 停用归档' }).first().click()
  await expect(review.getByRole('table', { name: 'B_SECTOR 历史日结' })).toBeVisible()
  await view.getByRole('button', { name: '资金与成本复核' }).click()
  await expect(view.getByRole('table', { name: '第八批回测账户' }).locator('tbody tr')).toHaveCount(2)
  await view.getByRole('combobox', {name:'实验', exact:true}).selectOption('capital')
  await expect(view.getByRole('table', { name: '第八批回测账户' }).locator('tbody tr')).toHaveCount(24)
  if (process.env.PRODUCT_MATRIX_V9) {
    await view.getByRole('button', { name: '品种与因子检验' }).click()
    const ninth = view.getByRole('region', { name: '第九批研究' })
    const rows = name => ninth.getByRole('table', { name }).locator('tbody tr')
    await expect(rows('第九批品种适配')).toHaveCount(43)
    await ninth.getByRole('searchbox').fill('ZN')
    await expect(rows('第九批品种适配')).toHaveCount(1)
    await ninth.getByLabel('单边滑点').selectOption('2')
    await expect(ninth.locator('meter')).toHaveCount(7)
    await ninth.getByText('查看独立因子检验').click()
    await ninth.getByLabel('因子周期').selectOption('15m')
    await ninth.getByLabel('因子环境').selectOption('趋势低波')
    await expect(rows('独立因子检验')).toHaveCount(5)
    await ninth.getByRole('button', { name: '共享资金' }).click()
    await expect(rows('共享资金对照')).toHaveCount(8)
    await ninth.getByLabel('独立窗口').selectOption('561')
    await expect(rows('共享资金对照')).toHaveCount(8)
    await ninth.getByRole('button', { name: '回吐保护' }).click()
    await expect(rows('回吐保护对照')).toHaveCount(2)
    await ninth.getByRole('button', { name: '12 月回测' }).click()
    await expect(rows('12 月回测对照')).toHaveCount(2)
    await ninth.getByText('查看六品种').first().click()
    await expect(rows('12 月回测对照').first().locator('p')).toHaveCount(6)
    await ninth.getByLabel('单边滑点').selectOption('1')
    await expect(rows('12 月回测对照')).toHaveCount(6)
    await ninth.getByRole('button', { name: '模拟对账' }).click()
    await expect(rows('模拟对账对照')).toHaveCount(4)
    await expect(ninth.getByText(/TA -207.*ZN 778/)).toBeVisible()
  }
  expect(unrelated).toEqual([])
  await page.getByRole('combobox', { name: '档案与研究工具' }).selectOption('workspace')
  await expect.poll(() => unrelated.slice().sort()).toEqual(['sources','tasks'])
})
