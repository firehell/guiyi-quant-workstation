import { expect, test } from '@playwright/test'
import { matchingNewowFillRuns } from '../src/utils/newowBacktestFills.ts'

const runs = {
  '15m': ['d7f02e7774e6420cb7b5e34cd91c7ae3', 'fe5223fa43d247698e59f0d14f66199e'],
  '30m': ['b81d97fa07a2414494487803aa3aeffe', '9044f40544f4463195b1cfebe4832717'],
  '60m': ['f27f1de13f3b4ad29567ca9faecf7ff1', '8a91c65030d145fcb3c53dcbfcb02691'],
}
const chartUrl = (symbol, frequency, tradingDay) => '/market/chart?' + new URLSearchParams({
  view: 'newow', symbol, frequency, series_kind: 'actual_dominant',
  ...(tradingDay ? { newow_source: 'canonical-recompute', trading_day: tradingDay } : {}),
})
const executionPath = url => /\/(backtests|subing-portfolio)\//.test(new URL(url).pathname)
const backtestMarker = /(?:^|,)[0-9a-f]{32}:[A-Z]+[0-9]+:/
const fillPath = id => '/api/v1/backtests/runs/' + id + '/fills'
const chartReadyTimeout = 30_000

test.skip(process.env.REAL_BACKEND !== '1', 'Requires the local registered Backtest Center Runs.')

test('registered JM positions use their published executions and other charts stay idle', async ({ page }) => {
  test.setTimeout(120_000)
  const requests = []
  page.on('request', request => { if (executionPath(request.url())) requests.push(new URL(request.url())) })
  const chart = page.getByTestId('kline-shell')
  const controls = page.getByRole('group', { name: '回测成交', exact: true })
  for (const [frequency, [trend, oscillation]] of Object.entries(runs)) {
    requests.length = 0
    await page.goto(chartUrl('jm', frequency, '2026-12-02'))
    await expect(chart).toHaveAttribute('data-rendered-marker-ids', new RegExp(trend + ':'))
    const from = await chart.getAttribute('data-visible-from')
    await controls.getByRole('button', { name: '震荡', exact: true }).click()
    await expect(chart).toHaveAttribute('data-rendered-marker-ids', new RegExp(oscillation + ':'))
    await expect(chart).not.toHaveAttribute('data-rendered-marker-ids', new RegExp(trend + ':'))
    await expect(chart).toHaveAttribute('data-visible-from', from)
    await expect(controls.getByText(/回测成交截至/)).toBeVisible()
    if (await controls.getByRole('link').count()) {
      await expect(controls.getByRole('link')).toHaveAttribute('href', '/backtests/' + oscillation)
    }
    expect(new Set(requests.map(request => request.pathname))).toEqual(new Set([fillPath(trend), fillPath(oscillation)]))
    expect(requests.every(request => request.searchParams.get('contract') === 'JM2701')).toBe(true)
    const count = requests.length
    await controls.getByRole('button', { name: '趋势', exact: true }).click()
    await expect(chart).toHaveAttribute('data-rendered-marker-ids', new RegExp(trend + ':'))
    expect(requests).toHaveLength(count)
  }
  requests.length = 0
  await page.goto(chartUrl('jm', '60m', '2026-08-19'))
  await expect(chart).toHaveAttribute('data-rendered-marker-ids', /:JM2609:/)
  await expect.poll(() => [...new Set(requests.map(request => request.searchParams.get('contract')))].sort())
    .toEqual(['JM2609', 'JM2701'])

  for (const [symbol, frequency] of [['rb', '30m'], ['jm', '5m'], ['jm', '1d'], ['jm', '1w']]) {
    requests.length = 0
    await page.goto(chartUrl(symbol, frequency))
    await expect(chart).toHaveAttribute('data-chart-viewport-ready', 'true', { timeout: chartReadyTimeout })
    await expect(controls).toHaveCount(0)
    await expect(chart).not.toHaveAttribute('data-rendered-marker-ids', backtestMarker)
    await page.waitForTimeout(300)
    expect(requests).toEqual([])
  }
})

test('a partial registration remains idle until its available strategy is selected', async ({ page }) => {
  const period = ['15m', '30m', '60m'].find(frequency => {
    const matches = matchingNewowFillRuns('si', frequency)
    return matches.length === 1 && matches[0].strategy === 'oscillation'
  })
  test.skip(!period, 'Requires a silicon period with only the oscillation Run registered.')
  const [oscillation] = matchingNewowFillRuns('si', period)
  const requests = []
  page.on('request', request => { if (executionPath(request.url())) requests.push(new URL(request.url()).pathname) })

  await page.goto(chartUrl('si', period))
  const chart = page.getByTestId('kline-shell')
  await expect(chart).toHaveAttribute('data-chart-viewport-ready', 'true', { timeout: chartReadyTimeout })
  const controls = page.getByRole('group', { name: '回测成交', exact: true })
  const option = controls.getByRole('button', { name: '震荡', exact: true })
  await expect(option).toHaveAttribute('aria-pressed', 'false')
  await expect(controls.getByRole('link')).toHaveCount(0)
  await expect(chart).not.toHaveAttribute('data-rendered-marker-ids', backtestMarker)
  await page.waitForTimeout(300)
  expect(requests).toEqual([])

  await option.click()
  await expect(option).toHaveAttribute('aria-pressed', 'true')
  await expect.poll(() => requests.includes(fillPath(oscillation.runId))).toBe(true)
  expect(new Set(requests)).toEqual(new Set([fillPath(oscillation.runId)]))
})

test('zooming past the registered cutoff clears the overlay and makes no trade reads', async ({ page }) => {
  const reads = []
  page.on('request', request => { if (executionPath(request.url())) reads.push(request.url()) })
  await page.goto(chartUrl('jm', '15m', '2026-12-04'))
  const chart = page.getByTestId('kline-shell')
  const busy = page.getByText(/NEWOW_RESOURCE_BUSY|复算资源繁忙/)
  await expect(chart.or(busy)).toBeVisible({ timeout: chartReadyTimeout })
  await expect(async () => {
    if (await busy.isVisible()) await page.getByRole('button', { name: '重新读取当前窗口' }).click()
    await expect(chart).toHaveAttribute('data-rendered-marker-ids', new RegExp(runs['15m'][0] + ':'), { timeout: 2500 })
  }).toPass({ timeout: 22_000, intervals: [600, 1200, 2400] })
  const priceCanvas = chart.locator('canvas').first()
  await priceCanvas.scrollIntoViewIfNeeded()
  const canvas = await priceCanvas.boundingBox()
  expect(canvas).not.toBeNull()
  await page.mouse.move(canvas.x + canvas.width - 4, canvas.y + 140)
  for (let index = 0; index < 30; index++) await page.mouse.wheel(0, -210)
  await expect.poll(async () => Date.parse(await chart.getAttribute('data-visible-from')))
    .toBeGreaterThan(Date.parse('2026-12-03T09:00:00+08:00'))
  await expect(chart).not.toHaveAttribute('data-rendered-marker-ids', backtestMarker)
  reads.length = 0
  await page.mouse.wheel(0, -210)
  await page.waitForTimeout(300)
  expect(reads).toEqual([])
})

test('switching away cancels stale rendering and the four-period view makes no trade requests', async ({ page }) => {
  const [trend, oscillation] = runs['30m']
  const chart = page.getByTestId('kline-shell')
  await page.goto(chartUrl('jm', '30m'))
  await expect(chart).toHaveAttribute('data-rendered-marker-ids', new RegExp(trend + ':'))
  const requests = []
  page.on('request', request => { if (executionPath(request.url())) requests.push(new URL(request.url()).pathname) })

  let release
  const held = new Promise(resolve => { release = resolve })
  await page.route('**' + fillPath(oscillation) + '?*', async route => {
    const response = await route.fetch()
    await held
    await route.fulfill({ response }).catch(() => undefined)
  })
  await page.getByRole('group', { name: '回测成交', exact: true }).getByRole('button', { name: '震荡' }).click()
  await expect.poll(() => requests.includes(fillPath(oscillation))).toBe(true)
  try {
    await page.getByRole('button', { name: '四周期', exact: true }).click()
    await expect(page.getByRole('button', { name: '四周期', exact: true })).toHaveAttribute('aria-pressed', 'true')
    await expect(page.getByRole('group', { name: '回测成交', exact: true })).toHaveCount(0)
    requests.length = 0
    release()
    await page.waitForTimeout(350)
    expect(requests).toEqual([])
  } finally {
    release()
  }
})
