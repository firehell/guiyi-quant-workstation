import { test, expect } from '@playwright/test'
test.skip(process.env.REAL_BACKEND !== '1', 'requires explicit local read-only market backend')
test.use({ launchOptions: { args: ['--js-flags=--max-old-space-size=384'] } })

test('Free and HTDY retain their chart indicators', async ({ page }) => {
  await page.goto('/market/chart?view=free&symbol=jm&series_kind=actual_dominant&frequency=15m')
  const chart = page.getByTestId('kline-shell')
  await expect.poll(async () => Number(await chart.getAttribute('data-macd-point-count'))).toBeGreaterThan(30)
  await page.getByRole('tab', { name: '火天大有', exact: true }).click()
  await expect(page.getByTestId('htdy-chart-legend')).toBeVisible()
  await expect.poll(async () => Number(await chart.getAttribute('data-macd-point-count'))).toBeGreaterThan(30)
  await page.setViewportSize({ width: 390, height: 844 })
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 2)).toBe(true)
})
