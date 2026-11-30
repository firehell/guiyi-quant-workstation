import { expect, test } from '@playwright/test'
import { detailBar, mockMarketDetail } from './market-detail.helpers.mjs'

const chartUrl = '/market/chart?symbol=rb&view=newow&strategy=trend&series_kind=actual_dominant&frequency=1d'
const tradingDay = '2026-09-03'
const previousDay = '2026-09-02'
const windows = [
  { start: tradingDay + 'T09:00:00+08:00', end: tradingDay + 'T10:15:00+08:00' },
  { start: tradingDay + 'T10:30:00+08:00', end: tradingDay + 'T11:30:00+08:00' },
  { start: tradingDay + 'T13:30:00+08:00', end: tradingDay + 'T15:00:00+08:00' },
]
const bars = Array.from({ length: 90 }, (_, i) => ({
  ...detailBar('rb', i, 200 + Math.round(15 * Math.sin(i / 5)) + i / 10),
  bar_end: new Date(Date.parse(windows[0].start) + (i + 1 + (i >= 75 ? 15 : 0)) * 60_000).toISOString(),
}))

async function fixture(page) {
  await mockMarketDetail(page, {
    barsPage({ url }) {
      if (url.searchParams.get('frequency') === '1m') return { bars }
      if (url.searchParams.get('frequency') === '1d' && url.searchParams.get('series_kind') === 'contract') {
        return { bars: [{ ...detailBar('rb', 0, 199), trading_day: previousDay, bar_end: previousDay + 'T07:00:00Z' }] }
      }
    },
  })
  await page.route('**/market/minute-session?**', route => route.fulfill({ json: {
    symbol: 'rb', trading_day: tradingDay, previous_trading_day: previousDay, windows,
  } }))
}

for (const mobile of [false, true]) {
  test('minute modes, linked panes and return to K · ' + (mobile ? 'touch' : 'desktop'), async ({ browser }, info) => {
    const context = await browser.newContext({
      baseURL: info.project.use.baseURL,
      viewport: mobile ? { width: 390, height: 844 } : { width: 1440, height: 900 },
      isMobile: mobile, hasTouch: mobile, deviceScaleFactor: mobile ? 2 : 1,
    })
    try {
      const page = await context.newPage()
      await fixture(page)
      await page.goto(chartUrl)
      const tabs = page.getByRole('group', { name: '牛哇图表类型' })
      await tabs.getByRole('button', { name: '分时', exact: true }).click()
      const chart = page.getByTestId('newow-minute-chart')
      await expect(chart).toBeVisible()
      const price = page.getByTestId('newow-minute-price')
      for (const name of ['price', 'volume', 'trend', 'force']) {
        const pane = page.getByTestId('newow-minute-' + name)
        await expect(pane).toBeVisible()
        const box = await pane.boundingBox()
        expect(box.width).toBeGreaterThan(170)
        expect(box.height).toBeGreaterThan(30)
      }
      await expect(chart.getByRole('button', { name: '分时1' })).toHaveAttribute('aria-pressed', 'true')
      await chart.getByRole('button', { name: '分时2' }).click()
      await expect(chart.getByRole('button', { name: '分时2' })).toHaveAttribute('aria-pressed', 'true')
      const point = { x: 120, y: 80 }
      if (mobile) {
        await price.scrollIntoViewIfNeeded()
        const rect = await price.boundingBox()
        const x = Math.round(rect.x + rect.width / 2), y = Math.round(rect.y + 80)
        const device = await context.newCDPSession(page)
        const touch = (type, xs) => device.send('Input.dispatchTouchEvent', {
          type, touchPoints: xs.map((x, id) => ({ x, y, id: id + 1 })),
        })
        await touch('touchStart', [x])
        await expect(page.getByTestId('newow-minute-crosshair')).toBeVisible()
        await touch('touchEnd', [])
        const fullEnd = await chart.getAttribute('data-window-end')
        await touch('touchStart', [x - 20, x + 20])
        await touch('touchMove', [x - 55, x + 55])
        await touch('touchEnd', [])
        await expect(chart).not.toHaveAttribute('data-window-end', fullEnd)
        await device.detach()
      } else {
        await price.hover({ position: point })
        await expect(page.getByTestId('newow-minute-crosshair')).toBeVisible()
        const initialEnd = await chart.getAttribute('data-window-end')
        await page.mouse.wheel(0, -180)
        await expect(chart).not.toHaveAttribute('data-window-end', initialEnd)
        await price.dblclick({ position: point })
        await expect(chart).toHaveAttribute('data-window-end', initialEnd)
      }
      await page.locator('html').evaluate(el => el.setAttribute('data-theme', 'dark'))
      await expect(chart).toHaveClass(/minute-dark/)
      await chart.screenshot({ path: info.outputPath('minute-2.png') })
      await chart.getByRole('button', { name: '分时1' }).click()
      await tabs.getByRole('button', { name: 'K线' }).click()
      await expect(chart).toHaveCount(0)
      await expect(page.getByRole('region', { name: '我的看盘' })).toBeVisible()
      expect(new URL(page.url()).searchParams.get('frequency')).toBe('1d')
    } finally {
      await context.close()
    }
  })
}

test('historical K selection without verified evidence never opens current minutes', async ({ page }) => {
  await fixture(page)
  const minuteRequests = []
  page.on('request', request => {
    const url = new URL(request.url())
    if (url.pathname.endsWith('/minute-session') ||
      (url.pathname.endsWith('/bars/page') && url.searchParams.get('frequency') === '1m')) minuteRequests.push(url)
  })
  await page.goto(chartUrl + '&newow_source=canonical-recompute')
  await page.getByRole('group', { name: '牛哇图表类型' }).getByRole('button', { name: '分时', exact: true }).click()
  await expect(page.getByRole('status').filter({ hasText: /复算/ }).first()).toBeVisible()
  await expect(page.getByTestId('newow-minute-workspace')).toHaveCount(0)
  expect(minuteRequests).toHaveLength(0)
})
