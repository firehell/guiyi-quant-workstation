import { expect, test } from '@playwright/test'
import { detailBar, mockMarketDetail } from './market-detail.helpers.mjs'

const trend = 'a'.repeat(32)
const oscillation = 'b'.repeat(32)
const digest = 'c'.repeat(64)
const tradeDay = '2026-09-03'
const chartUrl = (symbol, frequency = '30m') => '/market/chart?' + new URLSearchParams({
  view: 'newow', symbol, strategy: 'trend', frequency, series_kind: 'actual_dominant', newow_source: 'after-market',
})
const latestPath = '**/api/v1/backtests/chart-runs/latest?*'
const fillPath = '**/api/v1/backtests/runs/*/fills?*'
const group = page => page.getByRole('group', { name: '回测成交', exact: true })
const shell = page => page.getByTestId('kline-shell')
const marker = id => new RegExp(id + ':I2601:')
const ready = page => expect(shell(page)).toHaveAttribute('data-chart-viewport-ready', 'true')

function latest(strategyId, override = {}) {
  return { result: {
    run_id: strategyId === 'newow_trend' ? trend : oscillation,
    result_digest: digest, product: 'i', strategy_id: strategyId, signal_frequency: '30m',
    source: 'local', completed_at: '2026-09-03T08:00:00Z',
    since: tradeDay, through: tradeDay, contracts: ['I2601'], ...override,
  } }
}

function fillPage(route, strategyId) {
  const url = new URL(route.request().url())
  const query = url.searchParams
  const contract = query.get('contract')
  expect(query.get('chart_anchors')).toBe('true')
  expect(query.get('chart_source')).toBe('local')
  expect(query.get('expected_result_digest')).toBe(digest)
  return {
    run_id: url.pathname.split('/').at(-2), result_digest: digest,
    product: 'i', strategy_id: strategyId, signal_frequency: '30m',
    contract, after: query.get('after'), through: query.get('through'), total: 2,
    items: [
      { native_trade_id: 'opening', contract, trading_day: tradeDay, chart_bar_end: '2026-09-03T03:00:00Z',
        native_fill_at: '2026-09-03T02:40:00Z', modeled_fill_at: '2026-09-03T02:40:00Z',
        position_effect: 'OPEN', side: 'BUY', price: '200', quantity: 1 },
      { native_trade_id: 'closing', contract, trading_day: tradeDay, chart_bar_end: '2026-09-03T03:00:00Z',
        native_fill_at: '2026-09-03T02:55:00Z', modeled_fill_at: '2026-09-03T02:55:00Z',
        position_effect: 'CLOSE', side: 'SELL', price: '201', quantity: 1, closed_trade_net_pnl: '44.15' },
    ],
  }
}

async function mockChart(page) {
  await mockMarketDetail(page, {
    products: [
      { product: 'i', product_name: '铁矿石', sector: '黑色', exchange: 'DCE' },
      { product: 'ma', product_name: '甲醇', sector: '化工', exchange: 'CZCE' },
      { product: 'bz', product_name: '纯苯', sector: '化工', exchange: 'DCE' },
    ],
    barsPage: ({ url, symbol }) => {
      if (!['5m', '30m'].includes(url.searchParams.get('frequency'))) return undefined
      return { bars: [detailBar(symbol, 0, 200), detailBar(symbol, 2, 201)] }
    },
  })
}

test('K 线先绘制，策略切换撤下旧成交，返回时复用同一回测结果', async ({ page }) => {
  await mockChart(page)
  const lookups = [], reads = []
  let releaseTrend, releaseOscillation
  const holdTrend = new Promise(resolve => { releaseTrend = resolve })
  const holdOscillation = new Promise(resolve => { releaseOscillation = resolve })
  await page.route(latestPath, async route => {
    const { searchParams } = new URL(route.request().url())
    const strategy = searchParams.get('strategy_id')
    lookups.push(strategy)
    expect(searchParams.get('product')).toBe('i')
    expect(searchParams.get('signal_frequency')).toBe('30m')
    if (strategy === 'newow_trend') await holdTrend
    await route.fulfill({ json: latest(strategy) })
  })
  await page.route(fillPath, async route => {
    const strategy = route.request().url().includes(oscillation) ? 'newow_oscillation' : 'newow_trend'
    reads.push(strategy)
    if (strategy === 'newow_oscillation') await holdOscillation
    await route.fulfill({ json: fillPage(route, strategy) }).catch(() => undefined)
  })

  try {
    await page.goto(chartUrl('i'))
    await ready(page)
    await expect.poll(() => lookups).toEqual(['newow_trend'])
    await expect(group(page)).toContainText('正在匹配回测')
    const link = page.getByRole('link', { name: '新建回测', exact: true })
    await expect(link).toBeVisible()
    const dest = new URL(await link.getAttribute('href'), page.url())
    expect(dest.pathname).toBe('/backtests')
    expect(Object.fromEntries(dest.searchParams)).toEqual({ view: 'new', product: 'i', strategy: 'newow_trend', frequency: '30m' })
    await expect(page.getByRole('group', { name: '切换首个副图' })).toBeVisible()
    const from = await shell(page).getAttribute('data-visible-from')
    releaseTrend()
    await expect(shell(page)).toHaveAttribute('data-rendered-marker-ids', marker(trend))
    await expect(group(page).getByRole('link')).toHaveAttribute('href', '/backtests/' + trend)
    await page.getByRole('button', { name: '震荡', exact: true }).click()
    await expect.poll(() => reads).toEqual(['newow_trend', 'newow_oscillation'])
    await expect(shell(page)).not.toHaveAttribute('data-rendered-marker-ids', marker(trend))
    await expect(shell(page)).toHaveAttribute('data-visible-from', from)

    await page.getByRole('button', { name: '趋势', exact: true }).click()
    releaseOscillation()
    await expect(shell(page)).toHaveAttribute('data-rendered-marker-ids', marker(trend))
    await expect(shell(page)).not.toHaveAttribute('data-rendered-marker-ids', marker(oscillation))
    expect(lookups).toEqual(['newow_trend', 'newow_oscillation'])
    expect(reads).toEqual(['newow_trend', 'newow_oscillation'])

    await page.getByRole('button', { name: '震荡', exact: true }).click()
    await expect(shell(page)).toHaveAttribute('data-rendered-marker-ids', marker(oscillation))
    await expect(shell(page)).not.toHaveAttribute('data-rendered-marker-ids', marker(trend))
    await page.getByRole('button', { name: '四周期', exact: true }).click()
    await expect(group(page)).toHaveCount(0)
    await expect(page.locator('.four .period')).toHaveCount(4)
    expect(lookups).toEqual(['newow_trend', 'newow_oscillation'])
  } finally {
    releaseTrend()
    releaseOscillation()
  }
})

test('甲醇无匹配回测时仅显示指标，且不请求成交', async ({ page }) => {
  await mockChart(page)
  const fills = []
  page.on('request', request => {
    if (new URL(request.url()).pathname.endsWith('/fills')) fills.push(request.url())
  })
  await page.route(latestPath, route => route.fulfill({ json: { result: null } }))
  const response = page.waitForResponse(url => url.url().includes('/chart-runs/latest?'))
  await page.goto(chartUrl('ma'))
  await ready(page)
  expect(new URL((await response).url()).searchParams.get('product')).toBe('ma')
  await expect(page.getByRole('group', { name: '切换首个副图' })).toBeVisible()
  await expect(page.getByRole('button', { name: '历史回看', exact: true })).toHaveCount(0)
  await expect(page.getByRole('checkbox', { name: '委托/成交' })).toHaveCount(0)
  await expect(page.locator('.reference-callouts')).toHaveCount(0)
  await expect(group(page)).toContainText('暂无已完成回测')
  await expect(shell(page)).toHaveAttribute('data-research-marker-count', '0')
  expect(fills).toEqual([])
})

test('退役品种跳过查询，5m 也按真实回测查询', async ({ page }) => {
  await mockChart(page)
  const requests = []
  page.on('request', request => {
    if (new URL(request.url()).pathname.startsWith('/api/v1/backtests/')) requests.push(request.url())
  })
  await page.route(latestPath, route => route.fulfill({ json: { result: null } }))
  await page.goto(chartUrl('bz'))
  await expect(page.getByRole('heading', { name: '品种已退役' })).toBeVisible()
  await expect(group(page)).toHaveCount(0)
  expect(requests).toEqual([])
  await page.goto(chartUrl('i', '5m'))
  await ready(page)
  await expect(group(page)).toContainText('暂无已完成回测')
  expect(requests).toHaveLength(1)
  expect(new URL(requests[0]).searchParams.get('signal_frequency')).toBe('5m')
  await expect(shell(page)).toHaveAttribute('data-research-marker-count', '0')
})

test('查询失败时 K 线仍可用，并可独立重读回测', async ({ page }) => {
  await mockChart(page)
  let lookups = 0
  await page.route(latestPath, route => {
    lookups++
    return lookups === 1 ? route.fulfill({ status: 503, json: { detail: { code: 'BACKTEST_STORE_UNAVAILABLE' } } })
      : route.fulfill({ json: latest('newow_trend') })
  })
  await page.route(fillPath, route => route.fulfill({ json: fillPage(route, 'newow_trend') }))
  await page.goto(chartUrl('i'))
  await ready(page)
  await expect(group(page).getByRole('status')).toHaveText('回测成交暂不可用')
  await expect(shell(page)).toHaveAttribute('data-research-marker-count', '0')
  await group(page).getByRole('button', { name: '重读成交' }).click()
  await expect(shell(page)).toHaveAttribute('data-rendered-marker-ids', new RegExp(trend + ':I2601:closing'))
  const canvas = await shell(page).locator('canvas').first().boundingBox()
  const hover = page.getByTestId('kline-hover-marker')
  for (let x = canvas.x + canvas.width - 4; x >= canvas.x + 4 && !(await hover.isVisible()); x -= 5) {
    await page.mouse.move(x, canvas.y + 100)
  }
  await expect(hover).toContainText('回测开仓')
  await expect(hover).toContainText('回测平仓')
  await expect(hover).toContainText('净收益 44.15')
})
