import { test, expect } from '@playwright/test'
import { mockMarketDetail, subingEvent, subingRule } from './market-detail.helpers.mjs'
const frequencies = ['5m', '15m', '30m', '60m', '1d', '1w']
test('legacy SuBing links open the Free alert layer and read saved Events for the same six periods', async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem('guiyi.workstation.desk.v1.quad', 'true'))
  const rule = { ...subingRule(true), input_frequencies: frequencies, enabled_frequencies: frequencies }
  const requests = await mockMarketDetail(page, { alertRules: [rule], alertEvents: ({ url }) => [
    { ...subingEvent('jm'), frequency: url.searchParams.get('frequency') ?? '15m' },
  ] })
  const forward = [], historical = []
  await page.route('**/api/v1/market/*/subing/reference**', route => {
    historical.push(route.request().url())
    return route.fulfill({ status: 503, json: { detail: 'Explicit fixture: history unavailable' } })
  })
  await page.route('**/api/v1/reference-trading/**', route => {
    forward.push(new URL(route.request().url()))
    return route.fulfill({ status: 503, json: { detail: 'Explicit fixture: reference unavailable' } })
  })
  for (const frequency of frequencies) {
    await page.goto(`/market/chart?symbol=jm&view=subing&frequency=${frequency}`)
    const workspace = page.locator('[data-detail-workspace="free"]')
    await expect(workspace.getByRole('button', { name: '苏冰预警', exact: true })).toHaveAttribute('aria-pressed', 'true')
    await expect(page.getByRole('button', { name: '四周期', exact: true })).toBeEnabled()
    await expect(page).toHaveURL(new RegExp(`view=free.*subing_alerts=1.*frequency=${frequency}`))
    await expect(workspace.getByRole('region', { name: '苏冰预警记录', exact: true })).toBeVisible()
    await expect.poll(() => requests.alertRequests.some(({ url, method }) =>
      method === 'GET' && url.searchParams.get('rule_code') === 'subing_ths_alert_15m_v1'
      && url.searchParams.get('frequency') === frequency)).toBe(true)
  }
  expect(historical).toEqual([])
  expect(forward).toEqual([])
})
