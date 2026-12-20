import { expect, test } from '@playwright/test'
import { installNewowProductFixtures, newowRoute } from './newow-product.helpers.mjs'
import { mockMarketDetail, navigateClient } from './market-detail.helpers.mjs'

test('Newow, HTDY and Free paint the same dark price canvas across view and period changes', async ({ page }) => {
  await mockMarketDetail(page)
  const workspace = page.locator('.market-detail-page__workspace')
  async function expectDarkChart(view) {
    await expect(workspace).toHaveAttribute('data-active-view', view)
    const canvas = workspace.locator('.tv-lightweight-charts canvas').first()
    await expect(canvas).toBeVisible()
    // Check the painted price pane, since an opaque canvas can hide a dark wrapper.
    await expect.poll(() => canvas.evaluate(element => {
      const { data } = element.getContext('2d').getImageData(0, 0, 64, 64)
      let dark = 0
      for (let i = 0; i < data.length; i += 4) {
        if (data[i] === 16 && data[i + 1] === 23 && data[i + 2] === 32 && data[i + 3] === 255) dark++
      }
      return dark / (64 * 64)
    })).toBeGreaterThan(0.5)
  }

  await page.goto('/market/chart?view=htdy&symbol=jm&series_kind=actual_dominant&frequency=15m')
  await expectDarkChart('htdy')
  await installNewowProductFixtures(page)
  await page.goto(newowRoute())
  await expectDarkChart('newow')
  await page.getByRole('button', { name: '震荡', exact: true })
    .or(page.getByRole('tab', { name: '震荡策略', exact: true })).click()
  await expect(page).toHaveURL(/strategy=oscillation/)
  await expectDarkChart('newow')
  await page.getByRole('tab', { name: '火天大有' }).click()
  await expectDarkChart('htdy')
  await page.getByRole('tab', { name: '自由看盘' }).click()
  await expectDarkChart('free')
  await navigateClient(page, '/market/chart?view=htdy&symbol=rb&series_kind=actual_dominant&frequency=60m')
  await expectDarkChart('htdy')
})

test('saved chart keeps one price canvas through pane selection, order, resizing and strategy changes', async ({page}) => {
  const errors = []
  page.on('pageerror', error => errors.push(error.message))
  await mockMarketDetail(page)
  await page.goto('/market/chart?view=newow&newow_source=after-market&symbol=jm&series_kind=actual_dominant&frequency=15m')
  const shell = page.getByTestId('kline-shell')
  const panes = shell.locator('[data-workstation-pane]')
  await expect(panes).toHaveCount(1)
  await expect(panes.first()).toContainText('历史回看，会重绘')
  await shell.locator('canvas').first().evaluate(canvas => { window.workstationPriceCanvas = canvas })
  await page.getByRole('button', { name: '指标 I', exact: true }).click()
  const settings = page.locator('.workstation-chart-settings')
  await expect(settings).toHaveAttribute('open', '')
  await settings.getByLabel('EMA21').check()
  await settings.getByLabel('调整线条').selectOption('ema_21')
  await settings.getByLabel('线宽').selectOption('4')
  await settings.getByLabel('颜色').fill('#308951')
  await settings.getByLabel('主图对数价格轴').check()
  await settings.getByRole('button',{name:'添加副图'}).click()
  await settings.getByRole('button',{name:'添加副图'}).click()
  await settings.getByRole('button',{name:'添加副图'}).click()
  await expect(panes).toHaveCount(4)
  await expect(settings.getByRole('button',{name:'添加副图'})).toBeDisabled()
  await expect(panes.nth(1)).toContainText('涨跌动能')
  await settings.getByRole('button',{name:'上移'}).nth(1).click()
  await expect(panes.first()).toContainText('涨跌动能')
  await settings.getByLabel('高度').first().selectOption('200')
  await settings.getByRole('button',{name:'移除'}).last().click()
  await settings.getByRole('button',{name:'移除'}).last().click()
  await expect(panes).toHaveCount(2)
  await page.getByRole('button',{name:'震荡',exact:true}).click()
  await expect(page).toHaveURL(/strategy=oscillation/)
  await expect(panes).toHaveCount(1)
  await expect(panes.first()).toContainText('历史回看，会重绘')
  expect(await shell.locator('canvas').first().evaluate(canvas => window.workstationPriceCanvas === canvas)).toBe(true)
  const quick = page.getByRole('group',{name:'切换首个副图'})
  await quick.getByRole('button',{name:'主力控盘'}).click()
  await expect(panes.first()).toContainText('主力控盘')
  const enlarge = panes.first().getByRole('button', { name: '放大主力控盘' })
  await enlarge.click()
  await expect(panes.first().getByRole('button', { name: '还原主力控盘' })).toHaveAttribute('aria-pressed', 'true')
  await page.getByRole('button',{name:'趋势',exact:true}).click()
  await expect(panes).toHaveCount(2)
  await expect(panes.first()).toContainText('涨跌动能')
  await page.getByRole('button',{name:'震荡',exact:true}).click()
  await expect(panes).toHaveCount(1)
  await expect(panes.first()).toContainText('主力控盘')
  const persisted = await page.evaluate(() => JSON.parse(localStorage.getItem('guiyi.workstation.chart.layers.v1')))
  expect(persisted.strokes.ema_21).toEqual({color:'#308951', lineWidth:4})
  expect(persisted.logPrice).toBe(true)
  expect(errors).toEqual([])
})

test('the bare chart address reopens the last chart and malformed addresses remain explicit', async ({page}) => {
  await mockMarketDetail(page)
  await page.goto('/market/chart')
  await expect(page).toHaveURL(/view=free&symbol=jm&series_kind=actual_dominant&frequency=60m/)
  await page.goto('/market/chart?view=newow&newow_source=after-market&symbol=jm&series_kind=actual_dominant&frequency=15m')
  await expect(page.getByTestId('kline-shell')).toBeVisible()
  await page.goto('/market/chart')
  await expect(page).toHaveURL(/view=newow.*frequency=15m/)
  await page.goto('/market/chart?view=unknown')
  await expect(page.getByText('详情页地址无效', { exact: true })).toBeVisible()
})

test('a saved historical link keeps its selected day and recovers the same Canonical window', async ({ page }) => {
  await mockMarketDetail(page)
  const requested = []
  await page.route('**/api/v1/market/newow/historical-chart?*', route => {
    const query = new URL(route.request().url()).searchParams
    requested.push(query.get('trading_day'))
    return route.fulfill({ status: 409, json: { detail: { code: 'NEWOW_HISTORICAL_SNAPSHOT_UNAVAILABLE' } } })
  })
  await page.goto('/market/chart?view=newow&newow_source=canonical-recompute&trading_day=2026-11-26&source_revision=aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa&symbol=jm&series_kind=actual_dominant&frequency=15m')
  await expect(page.getByText(/NEWOW_HISTORICAL_SNAPSHOT_UNAVAILABLE/).first()).toBeVisible()
  await expect(page.getByRole('button', { name: '历史回看', exact: true })).toHaveCount(0)
  await expect(page.getByLabel('复算交易日')).toHaveCount(0)
  await expect(page.getByRole('checkbox', { name: '委托/成交', exact: true })).toHaveCount(0)
  await page.getByRole('button', { name: '重新读取当前交易日' }).click()
  await expect.poll(() => requested).toEqual(['2026-11-26', '2026-11-26'])
  await expect(page).toHaveURL(/trading_day=2026-11-26/)
  expect(new URL(page.url()).searchParams.get('source_revision')).toBe('a'.repeat(64))
})

test('four periods use the same dark canvas under a light system preference', async ({ page }, testInfo) => {
  await page.emulateMedia({ colorScheme: 'light' })
  await mockMarketDetail(page)
  await page.goto('/market/chart?view=free&symbol=jm&series_kind=actual_dominant&frequency=15m')
  await page.getByRole('button', { name: '四周期' }).click()
  const panes = page.locator('.four .period')
  await expect(panes).toHaveCount(4)
  await expect(page.locator('.chart-desk aside')).toHaveCount(0)
  for (const pane of await panes.all()) {
    await expect(pane.locator('.pane-source')).toContainText('Canonical · ')
    await expect(pane).toHaveCSS('background-color', 'rgb(16, 23, 32)')
    await expect(pane.locator('canvas').first()).toBeVisible()
  }
  await page.screenshot({ path: testInfo.outputPath('four-period-chart.png') })
  await panes.filter({ has: page.getByRole('button', { name: '展开5分钟', exact: true }) }).locator('.canvas').dblclick()
  await expect(page).toHaveURL(/frequency=5m/)
  await expect(page.getByRole('button', { name: '单图', exact: true })).toHaveAttribute('aria-pressed', 'true')
  await expect(page.getByTestId('kline-shell')).toBeVisible()
})
